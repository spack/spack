# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Parent side of the new installer: the :class:`PackageInstaller` event loop.

Runs the selector-based event loop that starts builds, forwards their output, applies UI
commands, and flushes finished builds to the database. See :mod:`spack.installer` for the
overall design."""

import json
import math
import os
import selectors
import signal
import sys
import tempfile
import time
from typing import TYPE_CHECKING, Callable, Dict, Iterable, List, Optional, Set, Union

import spack.binary_distribution
import spack.config
import spack.deprecation
import spack.error
import spack.mirrors.mirror
import spack.report
import spack.spec
import spack.stage
import spack.store
import spack.traverse
import spack.url_buildcache
import spack.util.filesystem as fs
import spack.util.lock
import spack.util.tty
from spack.installer.base import (
    JOBSERVER_EVENT,
    OUTPUT_BUFFER_SIZE,
    SIGNAL_EVENT,
    SIGWINCH_EVENT,
    STDIN_EVENT,
    STOP_SIGNALS,
    BaseTerminalState,
    ExitCode,
    FdInfo,
    InstallPolicy,
    IpcChannel,
    JobServerBase,
)
from spack.installer.build import (
    BuildRequest,
    ChildInfo,
    JobRequest,
    PrefixPivoter,
    PushRequest,
    keeps_prefix,
    start_job,
)
from spack.installer.schedule import (
    AddSpecAction,
    BuildGraph,
    DatabaseAction,
    _node_to_roots,
    schedule_builds,
)
from spack.installer.ui import BuildInfo, InstallerUI, SetEcho, TerminalUI

if sys.platform == "win32":
    from spack.installer.base import NoopJobServer as JobServer
    from spack.installer.windows import WindowsTerminalState as TerminalState
    from spack.installer.windows import create_wakeup_channel, read_connection, write_connection
else:
    from spack.installer.posix import PosixJobServer as JobServer
    from spack.installer.posix import PosixTerminalState as TerminalState
    from spack.installer.posix import create_wakeup_channel, read_connection, write_connection

if TYPE_CHECKING:
    import spack.package_base

#: How often to flush completed builds to the database
DATABASE_WRITE_INTERVAL = 5.0

#: How often Ctrl-C is left to the event loop, which terminates the builds, or kills them if they
#: were told to terminate before. Any further Ctrl-C raises KeyboardInterrupt.
MAX_INTERRUPTS = 2


class ReportData:
    """Data collected for reports during installation."""

    def __init__(self, roots: List[spack.spec.Spec]):
        self.roots = roots
        self.build_records: Dict[str, spack.report.InstallRecord] = {}

    def start_record(self, spec: spack.spec.Spec) -> None:
        """Begin an InstallRecord for a spec that is about to be built."""
        record = spack.report.InstallRecord(spec)
        record.start()
        self.build_records[spec.dag_hash()] = record

    def finish_record(
        self, spec: spack.spec.Spec, exitcode: int, log_path: Optional[str] = None
    ) -> None:
        """Mark the InstallRecord for a spec as succeeded or failed."""
        record = self.build_records.get(spec.dag_hash())
        if record is None:
            return
        if exitcode == ExitCode.SUCCESS:
            record.succeed(log_path)
        else:
            record.fail(
                spack.error.InstallError(
                    f"Installation of {spec.name} failed; see log for details"
                ),
                log_path,
            )

    def finalize(
        self, reports: Dict[str, spack.report.RequestRecord], build_graph: BuildGraph
    ) -> None:
        """Finalize InstallRecords and append them to RequestRecords after all builds finish.

        Args:
            reports: Map of root dag_hash to RequestRecord to append to.
            build_graph: The build graph containing all nodes and their states.
        """
        node_to_roots = _node_to_roots(self.roots)

        for spec in spack.traverse.traverse_nodes(self.roots):
            h = spec.dag_hash()
            if h in self.build_records:
                record = self.build_records[h]
            else:
                record = spack.report.InstallRecord(spec)
                if spec.external:
                    msg = "Spec is external"
                elif h in build_graph.pruned:
                    msg = "Spec was not scheduled for installation"
                elif h in build_graph.nodes:
                    msg = "Dependencies failed to install"
                else:
                    # If not installed or failed (build_records), not statically pruned ahead of
                    # time (build_graph.pruned), and also not scheduled (build_graph.nodes), it
                    # means it was in pending_builds or running_builds but never started/finished.
                    # This branch is followed on KeyboardInterrupt and --fail-fast.
                    msg = "Installation was interrupted"
                record.skip(msg=msg)

            for root_hash in node_to_roots[h]:
                reports[root_hash].append_record(record)


class NullReportData(ReportData):
    """No-op drop-in for ReportData when no reporter is configured.

    Avoids creating InstallRecords and reading log files on every completed build."""

    def __init__(self) -> None:
        super().__init__(roots=[])

    def start_record(self, spec: spack.spec.Spec) -> None:
        pass

    def finish_record(
        self, spec: spack.spec.Spec, exitcode: int, log_path: Optional[str] = None
    ) -> None:
        pass

    def finalize(
        self, reports: Dict[str, spack.report.RequestRecord], build_graph: "BuildGraph"
    ) -> None:
        pass


class SignalEvents:
    """Turns signals that still have their default handler into event loop events, so that they
    never interrupt its bookkeeping. The wakeup fd receives one byte per signal, its number, and
    wakes up select(). Other signals with Python handlers write to it too."""

    def __init__(self, signals: Iterable[signal.Signals]) -> None:
        self.old_handlers = {}
        for sig in signals:
            handler = signal.getsignal(sig)
            if handler is signal.SIG_DFL or handler is signal.default_int_handler:
                self.old_handlers[sig] = handler
        self.reader: Optional[IpcChannel] = None
        self.writer: Optional[IpcChannel] = None
        self.old_wakeup_fd = -1
        self.interrupts = 0

    def setup(self, selector: selectors.BaseSelector) -> None:
        if not self.old_handlers:
            return
        # Set the wakeup fd before the handlers, so that every handled signal wakes up select()
        self.reader, self.writer = create_wakeup_channel()
        selector.register(self.reader, selectors.EVENT_READ, SIGNAL_EVENT)
        self.old_wakeup_fd = signal.set_wakeup_fd(self.writer.fileno())
        for sig in self.old_handlers:
            signal.signal(sig, self._handle)

    def _handle(self, signum: int, frame: object) -> None:
        # The C handler has already written the signal number to the wakeup fd. The event loop
        # acts on the first MAX_INTERRUPTS of Ctrl-C; one more means that it does not respond.
        if signum == signal.SIGINT:
            self.interrupts += 1
            if self.interrupts > MAX_INTERRUPTS:
                raise KeyboardInterrupt

    def read(self) -> bytes:
        """Return the numbers of the signals received since the last read."""
        assert self.reader is not None
        try:
            return read_connection(self.reader, 65536)
        except BlockingIOError:
            return b""

    def teardown(self, signals: Iterable[int]) -> int:
        """Restore the handlers and close the wakeup channel. Return the first of ``signals``
        received since the last read, or 0."""
        for sig, handler in self.old_handlers.items():
            signal.signal(sig, handler)
        if self.reader is None or self.writer is None:
            return 0
        # Read and close the channel only after it is no longer the wakeup fd
        signal.set_wakeup_fd(self.old_wakeup_fd)
        received = self.read()
        self.reader.close()
        self.writer.close()
        return next((s for s in received if s in signals), 0)


def _signal_children(running_builds: Dict[str, ChildInfo], sig: signal.Signals) -> None:
    """Send a signal to the process group of each running build."""
    for child in running_builds.values():
        try:
            pid = child.proc.pid
            if pid is not None:
                os.killpg(pid, sig)
        except OSError:
            pass


def _append_to_log(log_path: str, message: str) -> None:
    """Add an error of the parent process to the log of a build that is not running."""
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"{message}\n")
    except OSError:
        pass


class PackageInstaller:
    explicit: Set[str]

    def __init__(
        self,
        packages: List["spack.package_base.PackageBase"],
        *,
        dirty: bool = False,
        explicit: Union[Set[str], bool] = False,
        overwrite: Optional[Union[List[str], Set[str]]] = None,
        fail_fast: bool = False,
        fake: bool = False,
        include_build_deps: bool = False,
        install_deps: bool = True,
        install_package: bool = True,
        install_source: bool = False,
        debug_source: bool = False,
        debug_symbols: bool = False,
        keep_prefix: bool = False,
        keep_stage: bool = False,
        restage: bool = True,
        skip_patch: bool = False,
        stop_at: Optional[str] = None,
        stop_before: Optional[str] = None,
        tests: Union[bool, List[str], Set[str]] = False,
        unsigned: Optional[bool] = None,
        verbose: bool = False,
        show_log_on_error: bool = False,
        concurrent_packages: Optional[int] = None,
        root_policy: InstallPolicy = "auto",
        dependencies_policy: InstallPolicy = "auto",
        create_reports: bool = False,
        ui: Optional[InstallerUI] = None,
        launcher: Callable[[JobRequest, JobServerBase], ChildInfo] = start_job,
        store: Optional[spack.store.Store] = None,
        terminate_timeout: float = 30.0,
    ) -> None:
        assert install_package or install_deps, "Must install package, dependencies or both"

        self.install_source = install_source
        self.debug_source = debug_source
        self.debug_symbols = debug_symbols
        self.stop_at = stop_at
        self.stop_before = stop_before
        self.tests: Union[bool, List[str], Set[str]] = tests

        self.store = store or spack.store.STORE

        specs = [pkg.spec for pkg in packages]

        self.roots = specs
        self.has_mirrors = bool(spack.mirrors.mirror.MirrorCollection(binary=True))
        self.root_policy: InstallPolicy = root_policy
        self.dependencies_policy: InstallPolicy = dependencies_policy
        self.include_build_deps = include_build_deps
        #: Set of DAG hashes to overwrite (if already installed)
        self.overwrite: Set[str] = set(overwrite) if overwrite else set()
        #: Time at which the overwrite install was requested; used to detect concurrent overwrites.
        self.overwrite_time: float = time.time()
        self.keep_prefix = keep_prefix
        self.fail_fast = fail_fast

        if explicit is True:
            self.explicit = {spec.dag_hash() for spec in specs}
        elif explicit is False:
            self.explicit = set()
        else:
            self.explicit = explicit

        # Build the dependency graph
        self.build_graph = BuildGraph(
            specs,
            root_policy,
            dependencies_policy,
            include_build_deps,
            install_package,
            install_deps,
            self.store,
            self.overwrite,
            tests,
            self.explicit,
            self.has_mirrors,
        )

        #: Per-spec buildcache mirrors; populated in install() from the binary index.
        self.binary_cache_for_spec: Dict[str, List[spack.url_buildcache.MirrorMetadata]] = {}
        self.unsigned = unsigned
        self.dirty = dirty
        self.fake = fake
        self.launcher = launcher
        self.restage = restage
        self.keep_stage = keep_stage
        self.skip_patch = skip_patch

        #: queue of packages ready to install (no children)
        self.pending_builds = [
            parent for parent, children in self.build_graph.parent_to_child.items() if not children
        ]

        # Fail before building anything if the database cannot be modified.
        if self.pending_builds:
            self.store.db.ensure_latest_db_version()

        #: specs awaiting build-dep expansion (deferred until DB read lock is available)
        self.pending_expansions: List[str] = []

        self.verbose = verbose
        self.running_builds: Dict[str, ChildInfo] = {}
        self.log_paths: Dict[str, str] = {}
        #: A list of directories to be removed after the event loop exits; this is deferred to
        #: avoid that the event loop blocks on removing a large prefix while builds are running.
        self.deferred_garbage: List[str] = []
        self.ui = ui or TerminalUI(
            total=0,
            verbose=verbose,
            filter_padding=self.store.has_padding(),
            show_log_on_error=show_log_on_error,
        )
        self.ui.on_total_increased(len(self.build_graph.nodes))
        self.jobs = spack.config.determine_number_of_jobs(parallel=True)
        self.ui.on_jobs_changed(self.jobs, self.jobs)
        if concurrent_packages is None:
            concurrent_packages_config = spack.config.CONFIG.get("config:concurrent_packages", 0)
            # The value 0 in config means no limit (other than self.jobs)
            if concurrent_packages_config == 0:
                self.capacity = sys.maxsize
            else:
                self.capacity = concurrent_packages_config
        else:
            self.capacity = concurrent_packages

        # The reports property is what the old installer has and used as public interface.
        if create_reports:
            self.reports = {spec.dag_hash(): spack.report.RequestRecord(spec) for spec in specs}
            self.report_data = ReportData(specs)
        else:
            self.reports = {}
            self.report_data = NullReportData()

        self.next_database_write = 0.0

        #: Whether the running builds were asked to terminate; no further builds are started
        self.stopping = False
        #: How long builds get to terminate before they are killed
        self.terminate_timeout = terminate_timeout

        #: Specs added to the database by ``install()``, also when it raises
        self.recorded_specs: List[spack.spec.Spec] = []

    def install(self) -> None:
        # Refuse disallowed deprecations before updating any index, so an install that cannot
        # succeed does no work first
        spack.deprecation.check_deprecations(self.roots)

        # check what specs we could fetch from binaries (checks against cache, not remotely)
        try:
            spack.binary_distribution.BINARY_INDEX.update(config=spack.config.CONFIG)
        except spack.binary_distribution.FetchCacheError:
            pass

        self.binary_cache_for_spec = {
            s.dag_hash(): spack.binary_distribution.BINARY_INDEX.find_by_hash(
                s.build_spec.dag_hash()
            )
            for s in self.build_graph.nodes.values()
        }

        self._run_event_loop()

    def _run_event_loop(self) -> None:
        self.store.install_sbang()
        jobserver = JobServer(self.jobs, os.environ.get("MAKEFLAGS", ""))
        selector = selectors.DefaultSelector()

        # Terminal handling (cbreak, suspend/resume signals, stdin registration) is event loop
        # plumbing, enabled only for frontends that read the controlling terminal.
        terminal: Optional[BaseTerminalState] = None
        if self.ui.reads_terminal_input and TerminalState.stdin_is_interactive():
            terminal = TerminalState(
                selector,
                on_headless=self.ui.on_headless_changed,
                on_suspend=lambda: _signal_children(self.running_builds, signal.SIGSTOP),
                on_resume=lambda: _signal_children(self.running_builds, signal.SIGCONT),
            )
            terminal.setup()

        # Finished builds that have not yet been written to the database.
        database_actions: List[DatabaseAction] = []
        # Prefix read locks retained after DB flush (downgraded from write locks in _save_to_db).
        retained_read_locks: List[spack.util.lock.Lock] = []

        failures: List[spack.spec.Spec] = []
        #: Specs that were installed, but not pushed to a build cache
        push_failures: List[spack.spec.Spec] = []
        finished_builds: List[str] = []

        signal_events = SignalEvents(STOP_SIGNALS)
        stop_signals: List[int] = []
        #: The first signal that stopped the builds, which install() ends with
        stop_signal = 0
        #: When the builds that were asked to terminate get killed
        kill_time = math.inf

        try:
            signal_events.setup(selector)

            # Try to schedule builds immediately. The first job does not require a token.
            blocked = False
            if self.pending_builds:
                blocked = self._schedule_builds(
                    selector, jobserver, retained_read_locks, database_actions, failures
                )
                self._run_ui_commands(jobserver)
                self._flush_db_if_due(time.monotonic(), database_actions, retained_read_locks)

            while (
                self.pending_builds
                or self.running_builds
                or database_actions
                or self.pending_expansions
            ):
                # Monitor the jobserver when we have pending builds, capacity, and at least one
                # spec is not locked by another process. Also listen if the target parallelism is
                # reduced.
                wake_on_jobserver = bool(
                    self.pending_builds
                    and self.capacity
                    and not blocked
                    or not jobserver.has_target_parallelism()
                )
                jobserver.update_selector(selector, wake_on_jobserver)

                stdin_ready = False

                # How long the loop may sleep, bounded by whichever owner needs attention soonest:
                # the frontend's redraw cadence (UI-owned), the database flush interval
                # (loop-owned), and, while backgrounded, a poll for the foreground transition
                # (terminal-owned).
                timeout = DATABASE_WRITE_INTERVAL
                refresh_interval = self.ui.refresh_interval()
                if refresh_interval is not None:
                    timeout = min(timeout, refresh_interval)
                wake_interval = terminal.wake_interval() if terminal is not None else None
                if wake_interval is not None:
                    timeout = min(timeout, wake_interval)
                if self.stopping:
                    timeout = min(timeout, max(0.0, kill_time - time.monotonic()))
                events = selector.select(timeout=timeout)

                finished_builds.clear()
                stop_signals.clear()

                # The transition "suspended to foreground/background" is handled in the signal
                # handler, but there's no SIGCONT event in the transition of background to
                # foreground, so the terminal polls for that here (headless case, where the wake
                # interval above bounds the poll rate).
                if terminal is not None:
                    terminal.poll_foreground()

                for key, _ in events:
                    data = key.data
                    if isinstance(data, FdInfo):
                        # Child output (logs and state updates)
                        child_info = self.running_builds[data.build_id]
                        if data.name == "output":
                            self._handle_child_logs(child_info, selector)
                        elif data.name == "state":
                            # EOF on the state channel means the build process has exited.
                            if not self._handle_child_state(child_info, selector):
                                finished_builds.append(data.build_id)
                    elif data == STDIN_EVENT:
                        stdin_ready = True
                    elif data == SIGWINCH_EVENT:
                        assert terminal is not None
                        terminal.drain_sigwinch()
                        self.ui.on_resize()
                    elif data == SIGNAL_EVENT:
                        stop_signals.extend(s for s in signal_events.read() if s in STOP_SIGNALS)
                    elif data == JOBSERVER_EVENT and not jobserver.has_target_parallelism():
                        jobserver.maybe_discard_tokens()
                        self.ui.on_jobs_changed(jobserver.num_jobs, jobserver.target_jobs)

                current_time = time.monotonic()
                for build_id in finished_builds:
                    self._handle_finished_build(
                        build_id,
                        current_time,
                        jobserver,
                        selector,
                        failures,
                        database_actions,
                        push_failures,
                    )

                for signum in stop_signals:
                    # Ctrl-C after the builds were told to terminate kills them without waiting
                    if (stop_signal or self.stopping) and signum == signal.SIGINT:
                        kill_time = current_time
                    stop_signal = stop_signal or signum

                failed = failures or push_failures
                if not self.stopping and (stop_signal or failed and self.fail_fast):
                    # Terminate the running builds on a signal, or to actually fail fast. We
                    # continue in the event loop until they have exited, which may take a little
                    # while, and write the finished builds to the database in the meantime.
                    self.stopping = True
                    kill_time = min(kill_time, current_time + self.terminate_timeout)
                    self.next_database_write = current_time
                    for child in self.running_builds.values():
                        # A build that received the Ctrl-C too cleans up, unless it is terminated
                        if stop_signal != signal.SIGINT or not child.receives_interrupt:
                            child.proc.terminate()
                    if self.running_builds:
                        self.ui.on_stopping()

                if self.stopping:
                    # Builds that finish successfully still enqueue their dependents
                    self.pending_builds.clear()
                    self.pending_expansions.clear()
                    if current_time >= kill_time:
                        self._kill_builds(self.running_builds)
                        kill_time = math.inf

                if stdin_ready and terminal is not None:
                    self.ui.on_input(terminal.read_input())

                # Try to expand build deps for cache-miss specs. This requires a read lock on the
                # database, meaning that it can take several iterations of the event loop in case
                # of contention with other processes.
                if self.pending_expansions:
                    self._try_expand_build_deps()

                # Try to schedule more builds, acquiring per-spec locks and jobserver tokens.
                if self.capacity and self.pending_builds:
                    blocked = self._schedule_builds(
                        selector, jobserver, retained_read_locks, database_actions, failures
                    )

                # Flush finished builds to the database if a write is due. This runs after
                # scheduling so that a final mark-explicit action does not wait for the next
                # select() timeout.
                self._flush_db_if_due(current_time, database_actions, retained_read_locks)

                # Execute commands produced by the UI ahead of rendering.
                self._run_ui_commands(jobserver)

                # Finally update the UI
                self.ui.render()
        finally:
            # Restore input settings and signal handlers. On POSIX this runs TCSADRAIN,
            # ensuring buffered cursor-movement codes from the event loop are transmitted
            # before the final render.
            if terminal is not None:
                terminal.teardown_input()

            # Send SIGTERM to running builds and release their jobserver tokens; this is a no-op in
            # the successful case. It does not wait: builds are joined after the DB flush.
            for child in self.running_builds.values():
                try:
                    child.proc.terminate()
                except Exception:
                    pass
                try:
                    jobserver.release()
                except Exception:
                    pass

            # An exception between SIGCONT and on_resume after Ctrl-Z leaves the builds stopped,
            # and stopped builds do not handle the SIGTERM above until they are continued.
            if sys.platform != "win32":
                _signal_children(self.running_builds, signal.SIGCONT)

            # Flush any not-yet-written successful builds to the DB; save the exception on error
            # to be re-raised after best-effort cleanup.
            db_exc = None
            if database_actions:
                try:
                    db = self.store.db
                    with db.write_transaction():
                        for action in database_actions:
                            action.save_to_db(db)
                    self._extend_recorded_specs(database_actions)
                except Exception as e:
                    db_exc = e

            # Wait for the builds to exit, kill those that do not, and reap them all.
            try:
                stuck = self._wait_for_exit(timeout=self.terminate_timeout)
                self._kill_builds({b: self.running_builds[b] for b in stuck})
                for child in self.running_builds.values():
                    child.proc.join()
            except Exception:
                pass

            # The builds have exited: remove their prefixes if needed, then release all held locks
            # best-effort, so that one failure does not prevent the others from being released.
            for child in self.running_builds.values():
                self._finish_prefix(child, child.exit_code)
                child.release_prefix_lock()

            for lock in retained_read_locks:
                try:
                    lock.release_read()
                except Exception:
                    pass
            for action in database_actions:
                action.release_prefix_lock()

            try:
                self.ui.render(finalize=True)
            except Exception:
                pass
            try:
                selector.close()
            except Exception:
                pass
            try:
                jobserver.close()
            except Exception:
                pass
            late_signal = signal_events.teardown(STOP_SIGNALS)
            stop_signal = stop_signal or late_signal

            # Restore output settings. On Linux this is a no-op. On Windows this disables
            # VT100 processing and must happen after the final render.
            if terminal is not None:
                terminal.teardown_output()

            # Removal of garbage directories is deferred until after the event loop exits and
            # signal handlers are restored. This way the user can ^C it in case it's slow, as it's
            # not vital that garbage is removed.
            for path in self.deferred_garbage:
                fs.remove_linked_tree(path)

            # A signal, also one received during cleanup, takes precedence over other exceptions
            if stop_signal == signal.SIGINT:
                raise KeyboardInterrupt
            elif stop_signal:
                raise spack.error.TerminatedBySignal(stop_signal)

            # Re-raise the DB exception if any.
            if db_exc is not None:
                raise db_exc

        try:
            self.report_data.finalize(self.reports, build_graph=self.build_graph)
        except Exception as e:
            spack.util.tty.debug(f"[{__name__}]: Failed to finalize reports: {e}")

        # Clean up temp log files of successful builds now that reports have consumed them.
        if not self.keep_stage:
            failed_hashes = {s.dag_hash() for s in failures + push_failures}
            for dag_hash, log_path in self.log_paths.items():
                if dag_hash in failed_hashes:
                    continue
                try:
                    os.unlink(log_path)
                except OSError:
                    pass

        self.ui.on_finished([s.dag_hash() for s in failures + push_failures])

        lines = []
        if failures:
            lines.append("The following packages failed to install:")
            lines.extend(f"{s}: {self.log_paths[s.dag_hash()]}" for s in failures)
        if push_failures:
            lines.append(
                "The following packages were installed, but not pushed to a build cache "
                "(they can be pushed with `spack buildcache push`):"
            )
            lines.extend(f"{s}: {self.log_paths[s.dag_hash()]}" for s in push_failures)
        if lines:
            raise spack.error.InstallError("\n".join(lines))

    def _handle_finished_build(
        self,
        dag_hash: str,
        current_time: float,
        jobserver: JobServerBase,
        selector: selectors.BaseSelector,
        failures: List[spack.spec.Spec],
        database_actions: List[DatabaseAction],
        push_failures: List[spack.spec.Spec],
    ) -> None:
        """Handle a build or push job that has finished. Remove from running_builds; keep or
        remove the prefix; update UI state; defer database insertion if successful; start a push
        job on the capacity and jobserver token of the build, or else release them; possibly
        reschedule if failed with cache miss; register failures."""
        build = self.running_builds.pop(dag_hash)
        self._drain_child_output(build, selector)
        exitcode = self._finish_prefix(build, build.close(selector))

        if build.push:
            self._release_slot(jobserver)
            if exitcode == ExitCode.SUCCESS:
                self.ui.on_state_changed(dag_hash, "finished")
            else:
                # Unlike a build, a push that we terminated is reported: the spec is installed
                push_failures.append(build.spec)
                self.ui.on_state_changed(dag_hash, "failed")
            return

        self.report_data.finish_record(build.spec, exitcode, build.log_path)

        if exitcode == ExitCode.SUCCESS:
            # Schedule successful builds for batched database insertion. Ownership of the prefix
            # write lock moves from the finished child to the pending DB insert; it is downgraded
            # or released only after a successful db write.
            database_actions.append(
                AddSpecAction(build.spec, dag_hash in self.explicit, build.prefix_lock)
            )
            build.prefix_lock = None
            self.build_graph.enqueue_parents(dag_hash, self.pending_builds)
            self.next_database_write = current_time + DATABASE_WRITE_INTERVAL
            if self._is_pushed(build.spec):
                self._start_push(build, jobserver, selector, push_failures)
            else:
                self._release_slot(jobserver)
                self.ui.on_state_changed(dag_hash, "finished")
            return

        self._release_slot(jobserver)

        # When we don't have to do a db write, we can release the lock immediately.
        build.release_prefix_lock()

        is_root = dag_hash in self.build_graph.roots
        user_policy = self.root_policy if is_root else self.dependencies_policy

        if exitcode == ExitCode.STOPPED_AT_PHASE:
            return  # the user requested early stopping; don't treat as failure
        elif exitcode == ExitCode.BUILD_CACHE_MISS and user_policy == "auto":
            # Check if we can reschedule this as a source build after a build cache miss. If so,
            # return early without recording a failure.
            self.build_graph.force_source.add(dag_hash)
            self.ui.on_build_removed(dag_hash)
            if self.build_graph.has_unexpanded_build_deps(dag_hash):
                self.pending_expansions.append(dag_hash)
            else:
                self.pending_builds.append(dag_hash)
        elif not self.stopping:
            # Record a failure, unless the builds are being stopped: it may be a consequence of
            # us terminating the build.
            failures.append(build.spec)
            self.ui.on_state_changed(dag_hash, "failed")

    def _release_slot(self, jobserver: JobServerBase) -> None:
        """Give back the capacity and the jobserver token of a job that has exited."""
        self.capacity += 1
        jobserver.release()
        self.ui.on_jobs_changed(jobserver.num_jobs, jobserver.target_jobs)

    def _is_pushed(self, spec: spack.spec.Spec) -> bool:
        """Whether a spec that was installed successfully is pushed to a build cache."""
        return (
            bool(spack.binary_distribution.autopush_mirrors(spec))
            and not spec.package.installed_from_binary_cache
        )

    def _start_push(
        self,
        build: ChildInfo,
        jobserver: JobServerBase,
        selector: selectors.BaseSelector,
        push_failures: List[spack.spec.Spec],
    ) -> None:
        """Start the push job of a build that has exited, unless the builds are being stopped. It
        takes over the capacity and the jobserver token of the build, and appends to its log."""
        spec = build.spec
        dag_hash = spec.dag_hash()
        push, reason = None, "the builds are being stopped"
        if not self.stopping:
            try:
                # The UI does not know that this is another process
                push = self.launcher(PushRequest(spec, build.log_path, build.echo), jobserver)
            except OSError as e:
                reason = str(e)
        if push is None:
            _append_to_log(build.log_path, f"Cannot start the push of {spec.name}: {reason}")
            self._release_slot(jobserver)
            push_failures.append(spec)
            self.ui.on_state_changed(dag_hash, "failed")
            return
        push.push = True
        push.echo = build.echo
        self.running_builds[dag_hash] = push
        push.register_with_selector(selector, dag_hash)
        self.ui.on_state_changed(dag_hash, "pushing")

    def _finish_prefix(self, build: ChildInfo, exitcode: int) -> int:
        """Called after a build has exited to clean up or defer cleanup of garbage directories.
        That can be the prefix itself on failure, in which case the original prefix is put back,
        or else the temporary dir the original prefix was moved to. Returns the exit code, which
        is ``BUILD_ERROR`` if that fails."""
        if build.pivoter is None:
            return exitcode
        try:
            path = build.pivoter.finish(keep=keeps_prefix(exitcode, self.keep_prefix))
        except OSError as e:
            _append_to_log(build.log_path, f"Cannot clean up {build.pivoter.prefix}: {e}")
            return ExitCode.BUILD_ERROR
        if path is not None:
            self.deferred_garbage.append(path)
        return exitcode

    def _try_expand_build_deps(self) -> None:
        """Try to expand build deps for specs with cache misses. Non-blocking: returns immediately
        if the DB read lock is unavailable."""
        db = self.store.db
        with db.try_read_transaction() as acquired:
            if not acquired:
                return
            dep_policy = (
                "source_only"
                if (self.dependencies_policy == "auto" and not self.has_mirrors)
                else self.dependencies_policy
            )
            newly_added = self.build_graph.expand_build_deps(
                self.pending_expansions, self.pending_builds, db, dep_policy
            )
            for h in newly_added:
                self.binary_cache_for_spec[h] = (
                    spack.binary_distribution.BINARY_INDEX.find_by_hash(h)
                )
            self.ui.on_total_increased(len(newly_added))
            self.pending_expansions.clear()

    def _flush_db_if_due(
        self,
        current_time: float,
        database_actions: List[DatabaseAction],
        retained_read_locks: List[spack.util.lock.Lock],
    ) -> None:
        """Write finished builds to the database if the write interval has passed, or if all
        builds are done. The write is not guaranteed; it fails if another process holds the lock,
        in which case it is retried in a later iteration of the event loop."""
        if (
            database_actions
            and (
                current_time >= self.next_database_write
                or not (self.pending_builds or self.running_builds)
            )
            and self._save_to_db(database_actions, retained_read_locks)
        ):
            self._extend_recorded_specs(database_actions)
            database_actions.clear()

    def _extend_recorded_specs(self, database_actions: List[DatabaseAction]) -> None:
        self.recorded_specs.extend(
            a.spec for a in database_actions if isinstance(a, AddSpecAction)
        )

    def _save_to_db(
        self,
        database_actions: List[DatabaseAction],
        retained_read_locks: List[spack.util.lock.Lock],
    ) -> bool:
        db = self.store.db
        with db.try_write_transaction() as acquired:
            if not acquired:
                return False
            for action in database_actions:
                action.save_to_db(db)

        # DB has been written and flushed; downgrade per-spec prefix write locks to read locks so
        # other processes can see the specs are installed, while preventing concurrent uninstalls.
        for action in database_actions:
            if action.prefix_lock is not None:
                try:
                    action.prefix_lock.downgrade_write_to_read()
                    retained_read_locks.append(action.prefix_lock)
                except Exception:
                    action.prefix_lock.release_write()
                    raise
                finally:
                    action.prefix_lock = None

        return True

    def _schedule_builds(
        self,
        selector: selectors.BaseSelector,
        jobserver: JobServerBase,
        retained_read_locks: List[spack.util.lock.Lock],
        database_actions: List[DatabaseAction],
        failures: List[spack.spec.Spec],
    ) -> bool:
        """Try to schedule as many pending builds as possible.

        Delegates to the module-level schedule_builds() function and then performs the
        side-effects that require the selector and running-build state: updating the UI for
        specs that were found already installed, updating the UI's blocked indicator, and
        launching new builds via _start().

        Preconditions: self.capacity > 0 and self.pending_builds is not empty.

        Returns True if we had capacity to schedule, but were blocked by locks held by other
        processes. In that case we should not monitor the jobserver for new tokens, since we'd end
        up in a busy wait loop until the locks are released.
        """
        result = schedule_builds(
            pending=self.pending_builds,
            build_graph=self.build_graph,
            store=self.store,
            overwrite=self.overwrite,
            overwrite_time=self.overwrite_time,
            capacity=self.capacity,
            needs_jobserver_token=bool(self.running_builds),
            jobserver=jobserver,
            explicit=self.explicit,
        )
        blocked = result.blocked
        database_actions.extend(result.to_mark_explicit)
        # Specs installed by another process.
        for dag_hash, spec, lock in result.newly_installed:
            retained_read_locks.append(lock)
            self.ui.on_build_added(self._build_info(spec, explicit=dag_hash in self.explicit))
            self.ui.on_state_changed(dag_hash, "finished")
        # Externals are not built.
        for action in result.externals:
            database_actions.append(action)
            self.ui.on_build_added(self._build_info(action.spec, explicit=action.explicit))
            self.ui.on_state_changed(action.spec.dag_hash(), "finished")
        # Specs we can start building ourselves.
        for dag_hash, lock in result.to_start:
            self._start(selector, jobserver, dag_hash, lock, failures)
        self.ui.on_blocked_changed(blocked and not self.running_builds)
        return blocked

    def _effective_install_policy(self, dag_hash: str, is_root: bool) -> InstallPolicy:
        """Compute the effective install policy based on the user policy and dynamic factors such
        as build cache availability and whether build dependencies can be skipped."""
        if dag_hash in self.build_graph.force_source:
            return "source_only"
        policy = self.root_policy if is_root else self.dependencies_policy
        if policy == "auto" and not self.has_mirrors:
            return "source_only"
        if policy == "auto" and not self.include_build_deps:
            # In case we don't require build deps and we have a binary cache configured, we install
            # build dependencies only if needed. This works in two steps: force a cache_only
            # install, and if that fails, add to force_source and schedule build deps so that a
            # second attempt uses the source_only policy. Therefore, return cache_only here.
            return "cache_only"
        return policy

    def _start(
        self,
        selector: selectors.BaseSelector,
        jobserver: JobServerBase,
        dag_hash: str,
        prefix_lock: spack.util.lock.Lock,
        failures: List[spack.spec.Spec],
    ) -> None:
        explicit = dag_hash in self.explicit
        spec = self.build_graph.nodes[dag_hash]
        is_develop = spec.is_develop
        tests = self.tests
        run_tests = tests is True or bool(tests and spec.name in tests)
        is_root = dag_hash in self.build_graph.roots
        # Both possible sub-processes (cache install, source build) append to the same log file.
        if dag_hash not in self.log_paths:
            prefix = fs.polite_filename(
                f"spack-stage-{spec.name}-{spec.version}-{spec.dag_hash()}-"
            )
            log_fd, log_path = tempfile.mkstemp(
                prefix=prefix, suffix=".log", dir=spack.stage.stage_root(spack.config.CONFIG)
            )
            os.close(log_fd)
            self.log_paths[dag_hash] = log_path
        log_path = self.log_paths[dag_hash]

        # Ask before the launch: a build does not forward output from before an echo command
        echo = self.ui.on_build_added(self._build_info(spec, explicit, log_path))

        # Move an existing prefix out of the way
        pivoter = PrefixPivoter(spec.prefix)
        try:
            pivoter.start()
        except OSError as e:
            msg = f"Cannot move {spec.prefix} out of the way: {e}"
            self._fail_to_start(dag_hash, prefix_lock, jobserver, failures, msg)
            return

        request = BuildRequest(
            spec=spec,
            explicit=explicit,
            mirrors=self.binary_cache_for_spec[dag_hash],
            unsigned=self.unsigned,
            install_policy=self._effective_install_policy(dag_hash, is_root),
            dirty=self.dirty,
            # keep_stage/restage logic taken from installer.py
            keep_stage=self.keep_stage or is_develop,
            restage=self.restage and not is_develop,
            keep_prefix=self.keep_prefix,
            skip_patch=self.skip_patch,
            fake=self.fake,
            install_source=self.install_source,
            debug_source=self.debug_source,
            debug_symbols=self.debug_symbols,
            run_tests=run_tests,
            log_path=log_path,
            echo=echo,
            stop_before=self.stop_before if is_root else None,
            stop_at=self.stop_at if is_root else None,
        )
        try:
            child_info = self.launcher(request, jobserver)
        except BaseException as e:
            pivoter.finish(keep=False)
            if not isinstance(e, OSError):
                raise
            msg = f"Cannot start the build of {spec.name}: {e}"
            self._fail_to_start(dag_hash, prefix_lock, jobserver, failures, msg)
            return
        self.capacity -= 1
        child_info.prefix_lock = prefix_lock
        child_info.pivoter = pivoter
        child_info.echo = echo
        self.running_builds[dag_hash] = child_info
        child_info.register_with_selector(selector, dag_hash)
        self.report_data.start_record(spec)

    def _fail_to_start(
        self,
        dag_hash: str,
        prefix_lock: spack.util.lock.Lock,
        jobserver: JobServerBase,
        failures: List[spack.spec.Spec],
        message: str,
    ) -> None:
        """Register a build that could not be started as failed, with the reason in its log."""
        spec = self.build_graph.nodes[dag_hash]
        log_path = self.log_paths[dag_hash]
        _append_to_log(log_path, message)
        prefix_lock.release_write()
        jobserver.release()
        self.ui.on_jobs_changed(jobserver.num_jobs, jobserver.target_jobs)
        self.report_data.start_record(spec)
        self.report_data.finish_record(spec, ExitCode.BUILD_ERROR, log_path)
        failures.append(spec)
        self.ui.on_state_changed(dag_hash, "failed")

    def _build_info(
        self, spec: spack.spec.Spec, explicit: bool, log_path: Optional[str] = None
    ) -> BuildInfo:
        """Create the UI payload for a build: plain data extracted from the spec."""
        return BuildInfo(
            spec.dag_hash(),
            name=spec.name,
            version=str(spec.version),
            external=spec.external,
            prefix=spec.prefix,
            explicit=explicit,
            log_path=log_path,
        )

    def _run_ui_commands(self, jobserver: JobServerBase) -> None:
        """Execute the commands produced by the UI."""
        if not self.ui.commands:
            return
        commands, self.ui.commands = self.ui.commands, []
        for cmd in commands:
            if isinstance(cmd, SetEcho):
                self._set_echo(cmd.build_id, cmd.echo)
            else:  # ChangeJobs
                if cmd.delta > 0:
                    jobserver.increase_parallelism()
                else:
                    jobserver.decrease_parallelism()
                self.ui.on_jobs_changed(jobserver.num_jobs, jobserver.target_jobs)

    def _set_echo(self, build_id: str, echo: bool) -> None:
        """Enable or disable log forwarding from a running build to this process."""
        child = self.running_builds.get(build_id)
        if child is None:
            return
        child.echo = echo
        try:
            write_connection(child.control_w_conn, b"1" if echo else b"0")
        except OSError:
            pass

    def _kill_builds(self, builds: Dict[str, ChildInfo]) -> None:
        """Kill builds that did not exit after they were asked to terminate."""
        # First kill the process group: the children of a build could otherwise keep writing to
        # the prefix after its lock is released.
        if sys.platform != "win32":
            _signal_children(builds, signal.SIGKILL)
        for child in builds.values():
            child.proc.kill()

    def _wait_for_exit(self, timeout: float) -> List[str]:
        """Process output and state of the running builds until their state channels reach EOF.
        Returns the ids of builds that are still running after the timeout."""
        deadline = time.monotonic() + timeout
        running = set(self.running_builds)
        with selectors.DefaultSelector() as selector:
            for build_id in running:
                self.running_builds[build_id].register_with_selector(selector, build_id)
            while running:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                for key, _ in selector.select(remaining):
                    data = key.data
                    child = self.running_builds[data.build_id]
                    if data.name == "output":
                        self._handle_child_logs(child, selector)
                    elif not self._handle_child_state(child, selector):
                        running.discard(data.build_id)
        return list(running)

    def _handle_child_logs(self, child_info: ChildInfo, selector: selectors.BaseSelector) -> bool:
        """Handle reading output logs from a child process pipe. Returns False once the channel
        has reached EOF and was unregistered, True while it remains open."""
        conn = child_info.output_r_conn
        try:
            # There might be more data than OUTPUT_BUFFER_SIZE, but we will read that in the next
            # iteration of the event loop to keep things responsive.
            data = read_connection(conn, OUTPUT_BUFFER_SIZE)
        except BlockingIOError:
            return True
        except OSError:
            data = None

        if not data:  # EOF or error
            try:
                selector.unregister(conn)
            except (KeyError, OSError):
                pass
            return False

        self.ui.on_log_output(child_info.spec.dag_hash(), data)
        return True

    def _drain_child_output(self, child_info: ChildInfo, selector: selectors.BaseSelector) -> None:
        """Read and print any remaining output from a finished child's pipe."""
        while self._handle_child_logs(child_info, selector):
            pass

    def _handle_child_state(self, child_info: ChildInfo, selector: selectors.BaseSelector) -> bool:
        """Handle reading state updates from a child process pipe. Returns False once the channel
        has reached EOF and was unregistered, True while it remains open."""
        conn = child_info.state_r_conn
        dag_hash = child_info.spec.dag_hash()
        try:
            # There might be more data than OUTPUT_BUFFER_SIZE, but we will read that in the next
            # iteration of the event loop to keep things responsive.
            data = read_connection(conn, OUTPUT_BUFFER_SIZE)
        except BlockingIOError:
            return True
        except OSError:
            data = None

        if not data:  # EOF or error
            try:
                selector.unregister(conn)
            except (KeyError, OSError):
                pass
            child_info.state_buffer = b""
            return False

        # Accumulate raw bytes and split on the newline byte. We never decode a partial read; only
        # complete lines are handed to json.loads(), which decodes the (UTF-8) bytes itself.
        buffer = child_info.state_buffer + data
        lines = buffer.split(b"\n")
        # The last element of split() will be a partial line or an empty string.
        # We store it back in the buffer for the next read.
        child_info.state_buffer = lines.pop()

        for line in lines:
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "state" in message:
                self.ui.on_state_changed(dag_hash, message["state"])
            elif "progress" in message and "total" in message:
                self.ui.on_progress(dag_hash, message["progress"], message["total"])
            elif "installed_from_binary_cache" in message:
                child_info.spec.package.installed_from_binary_cache = True
            elif "exit" in message:
                child_info.exit_code = message["exit"]

        return True
