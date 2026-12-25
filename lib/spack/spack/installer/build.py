# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Build subprocess (child) side of the new installer.

This module holds everything that runs in (or directly manages) a single build's child process:
the :func:`install_job` and :func:`autopush_job` entry points, the install steps, and the loop-side
:class:`ChildInfo` handle the parent uses to talk to the child. See :mod:`spack.installer`
for the overall design."""

import glob
import io
import json
import os
import selectors
import shlex
import shutil
import signal
import sys
import tempfile
import traceback
from gzip import GzipFile
from multiprocessing import Process
from typing import TYPE_CHECKING, List, NamedTuple, Optional, Union

from spack.vendor.typing_extensions import Protocol

import spack.binary_distribution
import spack.build_environment
import spack.builder
import spack.config
import spack.debug_source
import spack.error
import spack.hooks
import spack.mirrors.mirror
import spack.repo
import spack.sandbox
import spack.spec
import spack.store
import spack.url_buildcache
import spack.util.filesystem as fs
import spack.util.lock
import spack.util.timer
import spack.util.tty
from spack.installer.base import (
    ExitCode,
    FdInfo,
    InstallPolicy,
    IpcChannel,
    JobServerBase,
    Makeflags,
)
from spack.subprocess_context import GlobalStateMarshaler
from spack.util.executable import ProcessError

if sys.platform == "win32":
    from spack.installer.windows import WindowsTee as Tee
    from spack.installer.windows import create_build_channels, make_state_stream
else:
    from spack.installer.posix import PosixTee as Tee
    from spack.installer.posix import create_build_channels, make_state_stream

if TYPE_CHECKING:
    import spack.package_base

#: Suffix for temporary backup during overwrite install
OVERWRITE_BACKUP_SUFFIX = ".old"

#: Suffix for temporary cleanup during failed install
OVERWRITE_GARBAGE_SUFFIX = ".garbage"


class ProcessLike(Protocol):
    """The part of the ``multiprocessing.Process`` interface the event loop relies on. Tests
    provide synthetic implementations to exercise the loop without forking."""

    @property
    def pid(self) -> Optional[int]: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def join(self, timeout: Optional[float] = None) -> None: ...


class ChildInfo:
    """Loop-side handle to a running build: the child process and its IPC channels. Owns the
    prefix write lock and the prefix pivot while the build runs; on success ownership of the lock
    transfers to the pending ``AddSpecAction`` DB insert."""

    __slots__ = (
        "proc",
        "spec",
        "output_r_conn",
        "state_r_conn",
        "control_w_conn",
        "log_path",
        "receives_interrupt",
        "prefix_lock",
        "pivoter",
        "push",
        "echo",
        "state_buffer",
        "exit_code",
    )

    def __init__(
        self,
        proc: ProcessLike,
        spec: spack.spec.Spec,
        output_r_conn: IpcChannel,
        state_r_conn: IpcChannel,
        control_w_conn: IpcChannel,
        log_path: str,
        receives_interrupt: bool,
    ) -> None:
        self.proc = proc
        self.spec = spec
        self.output_r_conn = output_r_conn
        self.state_r_conn = state_r_conn
        self.control_w_conn = control_w_conn
        self.log_path = log_path
        #: Whether Ctrl-C in the terminal reaches the build too, so that it stops by itself
        self.receives_interrupt = receives_interrupt
        self.prefix_lock: Optional[spack.util.lock.Lock] = None
        #: Moves and removes the prefix directory; None for a push job
        self.pivoter: Optional[PrefixPivoter] = None
        #: Whether this is a push job
        self.push = False
        #: Whether the job was told to forward its output to this process
        self.echo = False
        # Buffer for partially received state data from this child. Kept as raw bytes and split on
        # b"\n": the newline byte cannot occur inside a multi-byte UTF-8 sequence, so framing is
        # safe without decoding partial reads.
        self.state_buffer = b""
        #: Exit code the build reported as its last state message; an error until it does.
        self.exit_code: int = ExitCode.BUILD_ERROR

    def release_prefix_lock(self) -> None:
        if self.prefix_lock is not None:
            try:
                self.prefix_lock.release_write()
            except Exception:
                pass
        self.prefix_lock = None

    def register_with_selector(self, selector: selectors.BaseSelector, build_id: str) -> None:
        """Register output and state channels with the selector."""
        selector.register(self.output_r_conn, selectors.EVENT_READ, FdInfo(build_id, "output"))
        selector.register(self.state_r_conn, selectors.EVENT_READ, FdInfo(build_id, "state"))

    def close(self, selector: selectors.BaseSelector) -> int:
        """Unregister and close file descriptors, and join the child process. Returns the exit code
        the build reported, or ``BUILD_ERROR`` if it exited without reporting one."""
        try:
            selector.unregister(self.output_r_conn)
        except (KeyError, OSError):
            pass
        try:
            selector.unregister(self.state_r_conn)
        except (KeyError, OSError):
            pass
        self.output_r_conn.close()
        self.state_r_conn.close()
        self.control_w_conn.close()
        self.proc.join()
        if hasattr(self.proc, "close"):  # No known equivalent in Python 3.6
            self.proc.close()
        return self.exit_code


def dump_packages(spec: spack.spec.Spec, path: str) -> None:
    """
    Dump all package information for a spec and its dependencies.

    This creates a package repository within path for every namespace in the
    spec DAG, and fills the repos with package files and patch files for every
    node in the DAG.

    Args:
        spec: the Spack spec whose package information is to be dumped
        path: the path to the build packages directory
    """
    fs.mkdirp(path)

    # Copy in package.py files from any dependencies.
    # Note that we copy them in as they are in the *install* directory
    # NOT as they are in the repository, because we want a snapshot of
    # how *this* particular build was done.
    for node in spec.traverse(deptype="all"):
        assert node.namespace is not None
        if node is not spec:
            # Locate the dependency package in the install tree and find
            # its provenance information.
            source = spack.store.STORE.layout.build_packages_path(node)
            source_repo_root = os.path.join(source, node.namespace)

            # If there's no provenance installed for the package, skip it.
            # If it's external, skip it because it either:
            # 1) it wasn't built with Spack, so it has no Spack metadata
            # 2) it was built by another Spack instance, and we do not
            # (currently) use Spack metadata to associate repos with externals
            # built by other Spack instances.
            # Spack can always get something current from the builtin repo.
            if node.external or not os.path.isdir(source_repo_root):
                continue

            # Create a source repo and get the pkg directory out of it.
            try:
                source_repo = spack.repo.from_path(source_repo_root)
                source_pkg_dir = source_repo.dirname_for_package_name(node.name)
            except spack.repo.RepoError as err:
                spack.util.tty.debug(f"Failed to create source repo for {node.name}: {str(err)}")
                source_pkg_dir = None
                spack.util.tty.warn(f"Warning: Couldn't copy in provenance for {node.name}")

        # Create a destination repository
        pkg_api = spack.repo.PATH.get_repo(node.namespace).package_api
        repo_root = os.path.join(path, node.namespace) if pkg_api < (2, 0) else path
        repo = spack.repo.create_or_construct(
            repo_root, namespace=node.namespace, package_api=pkg_api
        )

        # Get the location of the package in the dest repo.
        dest_pkg_dir = repo.dirname_for_package_name(node.name)
        if node is spec:
            spack.repo.PATH.dump_provenance(node, dest_pkg_dir)
        elif source_pkg_dir:
            fs.install_tree(source_pkg_dir, dest_pkg_dir)


def _do_fake_install(pkg: "spack.package_base.PackageBase") -> None:
    """Make a fake install directory with fake executables, headers, and libraries."""
    command = pkg.name
    header = pkg.name
    library = pkg.name

    # Avoid double 'lib' for packages whose names already start with lib
    if not pkg.name.startswith("lib"):
        library = "lib" + library

    plat_shared = ".dll" if sys.platform == "win32" else ".so"
    plat_static = ".lib" if sys.platform == "win32" else ".a"
    dso_suffix = ".dylib" if sys.platform == "darwin" else plat_shared
    # Windows tells executables apart by extension, so a fake command without one would not
    # be an executable as far as e.g. PackageBase.command is concerned
    exe_suffix = ".exe" if sys.platform == "win32" else ""

    # Install fake command
    fs.mkdirp(pkg.prefix.bin)
    executable = lambda path, flags: os.open(path, flags, 0o700)
    open(os.path.join(pkg.prefix.bin, command + exe_suffix), "wb", opener=executable).close()

    # Install fake header file
    fs.mkdirp(pkg.prefix.include)
    fs.touch(os.path.join(pkg.prefix.include, header + ".h"))

    # Install fake shared and static libraries
    fs.mkdirp(pkg.prefix.lib)
    for suffix in [dso_suffix, plat_static]:
        fs.touch(os.path.join(pkg.prefix.lib, library + suffix))

    # Install fake man page
    fs.mkdirp(pkg.prefix.man.man1)

    packages_dir = spack.store.STORE.layout.build_packages_path(pkg.spec)
    dump_packages(pkg.spec, packages_dir)


def _write_timer_json(
    pkg: "spack.package_base.PackageBase", timer: spack.util.timer.Timer, cache: bool
) -> None:
    extra_attributes = {"name": pkg.name, "cache": cache, "hash": pkg.spec.dag_hash()}
    try:
        with open(pkg.times_log_path, "w", encoding="utf-8") as timelog:
            timer.write_json(timelog, extra_attributes=extra_attributes)
    except Exception as e:
        spack.util.tty.debug(str(e))
        return


def send_state(state: str, state_pipe: io.TextIOWrapper) -> None:
    """Send a state update message."""
    json.dump({"state": state}, state_pipe, separators=(",", ":"))
    state_pipe.write("\n")


def send_progress(current: int, total: int, state_pipe: io.TextIOWrapper) -> None:
    """Send a progress update message."""
    json.dump({"progress": current, "total": total}, state_pipe, separators=(",", ":"))
    state_pipe.write("\n")


def send_installed_from_binary_cache(state_pipe: io.TextIOWrapper) -> None:
    """Send a notification that the package was installed from binary cache."""
    json.dump({"installed_from_binary_cache": True}, state_pipe, separators=(",", ":"))
    state_pipe.write("\n")


def send_exit(exit_code: int, state_pipe: io.TextIOWrapper) -> None:
    """Send the exit code: the last message, sent after the build's last write to its prefix."""
    json.dump({"exit": exit_code}, state_pipe, separators=(",", ":"))
    state_pipe.write("\n")


def install_from_buildcache(
    mirrors: List[spack.url_buildcache.MirrorMetadata],
    spec: spack.spec.Spec,
    unsigned: Optional[bool],
    state_stream: io.TextIOWrapper,
    timer: spack.util.timer.BaseTimer = spack.util.timer.NULL_TIMER,
) -> bool:
    # Skip if no configured mirror accepts this spec (select/exclude filters)
    if not any(
        m.matches_binary(spec, direction="fetch")
        for m in spack.mirrors.mirror.MirrorCollection(binary=True).values()
    ):
        return False

    send_state("fetching from build cache", state_stream)
    try:
        with timer.measure("fetch"):
            tarball_stage = spack.binary_distribution.download_tarball(
                spec.build_spec, unsigned, mirrors
            )
    except spack.binary_distribution.NoConfiguredBinaryMirrors:
        return False

    if tarball_stage is None:
        return False

    send_state("relocating", state_stream)
    with timer.measure("install"):
        spack.binary_distribution.extract_tarball(spec, tarball_stage, force=False, timer=timer)

    if spec.spliced:  # overwrite old metadata with new
        spack.store.STORE.layout.write_spec(spec, spack.store.STORE.layout.spec_file_path(spec))

    # now a block of curious things follow that should be fixed.
    pkg = spec.package
    pkg.installed_from_binary_cache = True

    # inform also the parent that this package was installed from binary cache.
    send_installed_from_binary_cache(state_stream)

    return True


def keeps_prefix(exit_code: int, keep_prefix: bool) -> bool:
    """Return whether the install prefix should be kept."""
    if exit_code == ExitCode.SUCCESS:
        return True
    # A binary cache miss is not a build failure, so keep_prefix does not apply
    return keep_prefix and exit_code != ExitCode.BUILD_CACHE_MISS


class PrefixPivoter:
    """Removes and moves aside the install prefix of a spec, using operations that are not blocking
    the event loop. It does not perform recursive removal, which is done either in the build
    process or as a cleanup after install has finished."""

    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        #: Temporary location for the original prefix
        self.tmp_prefix: Optional[str] = None
        self.parent = os.path.dirname(prefix)

    def start(self) -> None:
        """Move an existing prefix to a temporary location, so that the build starts fresh."""
        if os.path.lexists(self.prefix):
            self.tmp_prefix = self._move_aside(OVERWRITE_BACKUP_SUFFIX)

    def finish(self, keep: bool) -> Optional[str]:
        """Called after the build has exited. If keep is False, a cheap attempt to remove the
        prefix is made, and if that fails the prefix is moved to a temporary location for the
        caller to remove, once the event loop exits. The original prefix is then put back. The
        optional return value is a path to a garbage dir to be removed later."""
        if keep:
            return self.tmp_prefix

        garbage = None
        try:
            os.rmdir(self.prefix)
        except FileNotFoundError:  # build never created the prefix dir
            pass
        except OSError:
            # The build did not get to empty its prefix
            garbage = self._move_aside(OVERWRITE_GARBAGE_SUFFIX)

        if self.tmp_prefix is not None:
            self._rename(self.tmp_prefix, self.prefix)
        return garbage

    def _move_aside(self, suffix: str) -> str:
        """Rename the prefix to a new directory next to it, and return its path."""
        path = tempfile.mkdtemp(dir=self.parent, prefix=".", suffix=suffix)
        self._rename(self.prefix, path)
        return path

    def _rename(self, src: str, dst: str) -> None:
        fs.rename(src, dst)


class BuildRequest(NamedTuple):
    """Plain data describing a single build to be launched: the input of a build launcher."""

    spec: spack.spec.Spec
    explicit: bool
    mirrors: List[spack.url_buildcache.MirrorMetadata]
    unsigned: Optional[bool]
    install_policy: InstallPolicy
    dirty: bool
    keep_stage: bool
    restage: bool
    keep_prefix: bool
    skip_patch: bool
    fake: bool
    install_source: bool
    debug_source: bool
    debug_symbols: bool
    run_tests: bool
    log_path: str
    #: Whether the build forwards its output to the parent process from the start
    echo: bool
    stop_before: Optional[str]
    stop_at: Optional[str]


class PushRequest(NamedTuple):
    """Plain data describing a push of an installed spec to the mirrors with autopush enabled."""

    spec: spack.spec.Spec
    log_path: str
    #: Whether the job forwards its output to the parent process from the start
    echo: bool


#: The input of a job launcher
JobRequest = Union[BuildRequest, PushRequest]


def _enter_job(
    state: IpcChannel,
    parent: IpcChannel,
    tee_control_r: IpcChannel,
    tee_control_w: Optional[IpcChannel],
    log_path: str,
    echo: bool,
    global_state: GlobalStateMarshaler,
) -> Tee:
    """Set up the process of a job: global state, process group, signal handlers, and output that
    goes to the log file and the parent process. Returns the tee, which the job closes when done.

    Args:
        state: Connection to send state updates to
        parent: Connection to send output to
        tee_control_r: Read end of the control pipe; the parent sends echo on/off here
        tee_control_w: Write end of the control pipe; used to stop the tee thread on POSIX
        log_path: Log file that the output is written to
        echo: Whether output is sent to the parent before it sends echo on
        global_state: Global state to restore
    """
    global_state.restore()

    if sys.platform != "win32":
        # Isolate the process group to shield against Ctrl+C and enable safe killpg() cleanup. In
        # contrast to setsid(), this keeps a neat process group hierarchy for utils like pstree.
        os.setpgid(0, 0)

        # Reset SIGTSTP to default in case the parent had a custom handler.
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)

        # Detach from the event loop's wakeup fd and its Ctrl-C handler, which fork inherits
        signal.set_wakeup_fd(-1)
        if signal.getsignal(signal.SIGINT) is not signal.SIG_IGN:
            signal.signal(signal.SIGINT, signal.default_int_handler)

        # Under forkserver/spawn Python drops CLOEXEC. We don't want to expose these fds to the
        # build. Notably the state fd should be closed, since its EOF signals to the parent process
        # that the build has finished, and that should not be delayed by daemons that keep the fd
        # open, such as sccache or bazel, which exit only after a certain period of inactivity.
        for channel in (state, parent, tee_control_r, tee_control_w):
            if channel is not None:
                os.set_inheritable(channel.fileno(), False)

    def raise_after_children_exit(signum, frame):
        # This handler sends the SIGTERM signal to child processes (cmake, make, etc). We wait
        # for all child processes to exit before raising KeyboardInterrupt. This ensures all
        # __exit__ and finally blocks run after the child processes have stopped, meaning that we
        # get to clean up the prefix without risking that the child process writes to it
        # afterwards.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if sys.platform != "win32":
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
            os.killpg(0, signal.SIGTERM)
            try:
                while True:
                    os.waitpid(-1, 0)
            except ChildProcessError:
                pass

        raise KeyboardInterrupt("Installation interrupted")

    signal.signal(signal.SIGTERM, raise_after_children_exit)

    # For SIGHUP we respect SIG_IGN (e.g. nohup). The value SIG_IGN is inherited in all
    # multiprocessing start methods.
    if sys.platform != "win32" and signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:
        signal.signal(signal.SIGHUP, raise_after_children_exit)

    # Save encodings before the Tee redirects fds 1/2 to the pipe. We need them to create the
    # line-buffered wrappers after the Tee starts.
    _stdout_enc = sys.stdout.encoding or "utf-8"
    _stderr_enc = sys.stderr.encoding or "utf-8"

    # Detach stdin from the terminal like `./build < /dev/null`. This would not be necessary if we
    # used os.setsid() instead of os.setpgid(), but that would "break" pstree output.
    sys.stdin = open(os.devnull, "r", encoding=sys.stdin.encoding)
    os.dup2(sys.stdin.fileno(), 0)

    # Start the tee thread to forward output to the log file and parent process.
    tee = Tee(tee_control_r, tee_control_w, parent, log_path, echo)

    # Use closefd=False because of the connection objects. Use line buffering.
    # Replace sys.stdout/stderr AFTER the Tee redirected fds 1/2 so Python creates FileIO
    # (WriteFile) rather than ConsoleIO (WriteConsoleW). On Windows, if fds 1/2 are still console
    # handles when os.fdopen() is called, Python picks ConsoleIO; WriteConsoleW on a pipe handle
    # returns ERROR_INVALID_FUNCTION. Post-redirect the fds are pipe handles, so FileIO is chosen.
    sys.stdout = os.fdopen(
        sys.stdout.fileno(), "w", buffering=1, encoding=_stdout_enc, closefd=False
    )
    sys.stderr = os.fdopen(
        sys.stderr.fileno(), "w", buffering=1, encoding=_stderr_enc, closefd=False
    )
    return tee


def install_job(
    request: BuildRequest,
    state: IpcChannel,
    parent: IpcChannel,
    tee_control_r: IpcChannel,
    tee_control_w: Optional[IpcChannel],
    makeflags: Makeflags,
    global_state: GlobalStateMarshaler,
) -> None:
    """Entry point of the process of an install job. Installs the requested spec, sending state
    updates and build output back to the parent process.

    Args:
        request: Description of the build to perform
        makeflags: Sets MAKEFLAGS in this process, so that the build uses Spack's jobserver

    The other arguments are those of ``_enter_job``.
    """
    spec, log_path = request.spec, request.log_path
    state_stream = make_state_stream(state)
    tee = _enter_job(
        state, parent, tee_control_r, tee_control_w, log_path, request.echo, global_state
    )
    makeflags.apply(os.environ)
    exit_code = ExitCode.SUCCESS

    try:
        _install(request, state_stream, spack.store.STORE)
    except spack.error.StopPhase:
        exit_code = ExitCode.STOPPED_AT_PHASE
    except ProcessError as e:
        print(e, file=sys.stderr)
        exit_code = ExitCode.BUILD_ERROR
    except BinaryCacheMiss:
        exit_code = ExitCode.BUILD_CACHE_MISS
    except BaseException:
        traceback.print_exc(limit=-4)
        exit_code = ExitCode.BUILD_ERROR
    finally:
        tee.close()

    if exit_code == ExitCode.SUCCESS:
        # Try to install the compressed log file
        if not os.path.lexists(spec.package.install_log_path):
            try:
                with open(log_path, "rb") as f, open(spec.package.install_log_path, "wb") as g:
                    # Use GzipFile directly so we can omit filename / mtime in header
                    gzip_file = GzipFile(
                        filename="", mode="wb", compresslevel=6, mtime=0, fileobj=g
                    )
                    shutil.copyfileobj(f, gzip_file)
                    gzip_file.close()
            except Exception:
                pass  # don't fail the build just because log compression failed
    elif not keeps_prefix(exit_code, request.keep_prefix):
        try:
            fs.remove_directory_contents(spec.prefix)
        except OSError:
            pass  # the parent process moves what is left out of the way

    send_exit(exit_code, state_stream)
    sys.exit(exit_code)


def autopush_job(
    request: PushRequest,
    state: IpcChannel,
    parent: IpcChannel,
    tee_control_r: IpcChannel,
    tee_control_w: Optional[IpcChannel],
    global_state: GlobalStateMarshaler,
) -> None:
    """Entry point of the process of a push job. Pushes an installed spec to the mirrors with
    autopush enabled, appending its output to the log of the build. The arguments other than
    ``request`` are those of ``_enter_job``."""
    state_stream = make_state_stream(state)
    tee = _enter_job(
        state, parent, tee_control_r, tee_control_w, request.log_path, request.echo, global_state
    )
    exit_code = ExitCode.SUCCESS

    try:
        spack.binary_distribution.autopush(request.spec)
    except BaseException:
        traceback.print_exc(limit=-4)
        exit_code = ExitCode.BUILD_ERROR
    finally:
        tee.close()

    send_exit(exit_code, state_stream)
    sys.exit(exit_code)


def _archive_build_metadata(pkg: "spack.package_base.PackageBase") -> None:
    """Copy build metadata from stage to install prefix .spack directory.

    Mirrors what the old installer's log() function does in the parent process.
    Only called after a successful source build (not for binary cache installs).
    Errors are suppressed to avoid failing the build over metadata archiving."""

    try:
        if os.path.lexists(pkg.env_path):
            shutil.copy2(pkg.env_path, pkg.install_env_path)
    except OSError as e:
        spack.util.tty.debug(e)
    try:
        if os.path.lexists(pkg.configure_args_path):
            shutil.copy2(pkg.configure_args_path, pkg.install_configure_args_path)
    except OSError as e:
        spack.util.tty.debug(e)

    # Archive install-phase test log if present
    try:
        pkg.archive_install_test_log()
    except Exception as e:
        spack.util.tty.debug(e)

    # Archive package-specific files matched by archive_files glob patterns
    try:
        with fs.working_dir(pkg.stage.path):
            target_dir = os.path.join(
                spack.store.STORE.layout.metadata_path(pkg.spec), "archived-files"
            )
            errors = io.StringIO()
            for glob_expr in spack.builder.create(pkg).archive_files:
                abs_expr = os.path.realpath(glob_expr)
                if os.path.realpath(pkg.stage.path) not in abs_expr:
                    errors.write(f"[OUTSIDE SOURCE PATH]: {glob_expr}\n")
                    continue
                if os.path.isabs(glob_expr):
                    glob_expr = os.path.relpath(glob_expr, pkg.stage.path)
                for f in glob.glob(glob_expr):
                    try:
                        target = os.path.join(target_dir, f)
                        fs.mkdirp(os.path.dirname(target))
                        fs.install(f, target)
                    except Exception as e:
                        spack.util.tty.debug(e)
                        errors.write(f"[FAILED TO ARCHIVE]: {f}")
            if errors.getvalue():
                error_file = os.path.join(target_dir, "errors.txt")
                fs.mkdirp(target_dir)
                with open(error_file, "w", encoding="utf-8") as err:
                    err.write(errors.getvalue())
                spack.util.tty.warn(f"Errors occurred when archiving files.\n\tSee: {error_file}")
    except Exception as e:
        spack.util.tty.debug(e)

    try:
        packages_dir = spack.store.STORE.layout.build_packages_path(pkg.spec)
        dump_packages(pkg.spec, packages_dir)
    except Exception as e:
        spack.util.tty.debug(e)

    try:
        spack.store.STORE.layout.write_host_environment(pkg.spec)
    except Exception as e:
        spack.util.tty.debug(e)


def _enable_sandbox(config: dict, spec: spack.spec.Spec, stage_path: str) -> None:
    enable = config.get("enable", False)
    if not enable:
        return

    try:
        sandbox = spack.sandbox.get_sandbox()
    except spack.sandbox.SandboxError as e:
        if enable == "auto":
            spack.util.tty.msg(f"Building without sandbox: {e}")
            return
        raise spack.error.InstallError(f"Cannot enable build sandbox: {e}") from e

    for dep in spec.traverse(root=False):
        if not dep.external:
            sandbox.allow_read(dep.prefix)

    sandbox.allow_write(stage_path)
    sandbox.allow_write(spec.prefix)

    # POSIX prescribes /tmp and /dev/null are present. In the future we can consider setting
    # TMPPATH to a sibling of the stage path to isolate concurrent builds better.
    sandbox.allow_write(tempfile.gettempdir())
    sandbox.allow_write(os.devnull)

    # Allow read access to sbang, which might be needed to run build scripts.
    sandbox.allow_read(os.path.join(spack.store.STORE.unpadded_root, "bin", "sbang"))
    for upstream_db in spack.store.STORE.upstreams or []:
        sandbox.allow_read(os.path.join(upstream_db.root, "bin", "sbang"))

    # User-configured paths
    for p in config.get("allow_read", []):
        sandbox.allow_read(p)
    for p in config.get("allow_write", []):
        sandbox.allow_write(p)

    block_network = not config.get("allow_network", True)
    if block_network and enable == "auto" and not sandbox.supports_network_blocking:
        spack.util.tty.msg("Building without network sandbox: not supported by the kernel")
        block_network = False

    try:
        sandbox.apply(block_network=block_network)
    except spack.sandbox.SandboxError as e:
        raise spack.error.InstallError(f"Cannot enable build sandbox: {e}") from e


def _rewire_no_db(
    spec: spack.spec.Spec, timer: spack.util.timer.BaseTimer = spack.util.timer.NULL_TIMER
) -> None:
    """Rewire a spliced spec from its build_spec prefix, without writing to the database."""
    tmpdir = tempfile.mkdtemp()
    try:
        with timer.measure("setup"):
            tarball = os.path.join(tmpdir, f"{spec.dag_hash()}.tar.gz")
            spack.binary_distribution.create_tarball(spec.build_spec, tarball)
        with timer.measure("pre-install"):
            spack.hooks.pre_install(spec)
        with timer.measure("extract"):
            spack.binary_distribution.extract_buildcache_tarball(tarball, destination=spec.prefix)
        with timer.measure("relocate"):
            spack.binary_distribution.relocate_package(spec)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _install(
    request: BuildRequest, state_stream: io.TextIOWrapper, store: spack.store.Store
) -> None:
    """Install a spec from build cache or source."""
    spec, explicit, install_policy = request.spec, request.explicit, request.install_policy

    # Create the stage and log file before starting the tee thread.
    pkg = spec.package
    pkg.run_tests = request.run_tests

    # timer for install phases, dumped to install_times.json on success
    timer = spack.util.timer.Timer()

    if request.fake:
        store.layout.create_install_directory(spec)
        _do_fake_install(pkg)
        _post_install(pkg, spec, explicit, timer, cache=False)
        return

    # Try to install from buildcache, unless user asked for source only
    if install_policy != "source_only":
        if install_from_buildcache(request.mirrors, spec, request.unsigned, state_stream, timer):
            _post_install(pkg, spec, explicit, timer, cache=True)
            return
        elif install_policy == "cache_only":
            send_state("no binary available", state_stream)
            raise BinaryCacheMiss(f"No binary available for {spec}")

    # Spliced spec: rewire from build_spec prefix, or trigger build_spec installation.
    if spec.build_spec is not spec:
        if install_policy == "source_only":
            send_state("rewiring", state_stream)
            _rewire_no_db(spec, timer)
            _post_install(pkg, spec, explicit, timer, cache=False)
            return
        # Binary cache was the only option; signal miss for force_source expansion.
        send_state("no binary available", state_stream)
        raise BinaryCacheMiss(f"No binary available for {spec}")

    unmodified_env = os.environ.copy()
    env_mods = spack.build_environment.setup_package(pkg, dirty=request.dirty)
    store.layout.create_install_directory(spec)

    stage = pkg.stage
    stage.keep = request.keep_stage

    # Then try a source build.
    with stage:
        if request.restage:
            stage.destroy()
        stage.create()

        with open(pkg.env_path, "w", encoding="utf-8") as f:
            f.write(env_mods.shell_modifications(explicit=True, env=unmodified_env))

        # Try to snapshot configure/cmake args before phases run
        for attr in ("configure_args", "cmake_args"):
            try:
                args = getattr(pkg, attr)()
                with open(pkg.configure_args_path, "w", encoding="utf-8") as f:
                    f.write(" ".join(shlex.quote(a) for a in args))
                break
            except Exception:
                pass

        # For develop packages or non-develop packages with --keep-stage there may be a
        # pre-existing symlink at pkg.log_path which would cause the new symlink to fail.
        # Try removing it if it exists.
        try:
            os.unlink(pkg.log_path)
        except OSError:
            pass
        fs.symlink(request.log_path, pkg.log_path)

        send_state("staging", state_stream)

        with timer.measure("stage"):
            if not request.skip_patch:
                pkg.do_patch()
            else:
                pkg.do_stage()

        os.chdir(stage.source_path)

        if request.install_source and os.path.isdir(stage.source_path):
            src_target = os.path.join(spec.prefix, "share", spec.name, "src")
            fs.install_tree(stage.source_path, src_target)

        spack.hooks.pre_install(spec)

        builder = spack.builder.create(pkg)
        stop_before, stop_at = request.stop_before, request.stop_at
        if stop_before is not None and stop_before not in builder.phases:
            raise spack.error.InstallError(f"'{stop_before}' is not a valid phase for {pkg.name}")
        if stop_at is not None and stop_at not in builder.phases:
            raise spack.error.InstallError(f"'{stop_at}' is not a valid phase for {pkg.name}")

        _enable_sandbox(spack.config.CONFIG.get("config:sandbox", {}), spec, stage.path)

        for phase in builder:
            if stop_before is not None and phase.name == stop_before:
                send_state(f"stopped before {stop_before}", state_stream)
                raise spack.error.StopPhase(f"Stopping before '{stop_before}'")
            send_state(phase.name, state_stream)
            spack.util.tty.msg(f"{pkg.name}: Executing phase: '{phase.name}'")
            # Run the install phase with debug output enabled.
            old_debug = spack.util.tty.debug_level()
            spack.util.tty.set_debug(1)
            try:
                with timer.measure(phase.name):
                    phase.execute()
            finally:
                spack.util.tty.set_debug(old_debug)
            if stop_at is not None and phase.name == stop_at:
                send_state(f"stopped after {stop_at}", state_stream)
                raise spack.error.StopPhase(f"Stopping at '{stop_at}'")

        if request.debug_source:
            spack.debug_source.install_debug_artifacts(pkg)

        split_debug_files = None
        bytes_saved = None
        if request.debug_symbols:
            split_debug_files, bytes_saved = spack.debug_source.split_debug_symbols(pkg)

        if request.debug_source or request.debug_symbols:
            spack.debug_source.write_gdbinit(
                spec,
                spack.debug_source.debug_source_dir(spec),
                split_debug_files,
                bytes_saved
            )

        _archive_build_metadata(pkg)
        _post_install(pkg, spec, explicit, timer, cache=False)


def _post_install(
    pkg: "spack.package_base.PackageBase",
    spec: spack.spec.Spec,
    explicit: bool,
    timer: spack.util.timer.Timer,
    cache: bool = False,
) -> None:
    # Do post install (and potentially post binary install) hooks
    with timer.measure("post-install"):
        if cache:
            if hasattr(pkg, "_post_buildcache_install_hook"):
                pkg._post_buildcache_install_hook()
        spack.hooks.post_install(spec, explicit)

    timer.stop()
    _write_timer_json(pkg, timer, cache)


def start_job(request: JobRequest, jobserver: JobServerBase) -> ChildInfo:
    """Start a new install or push job in a child process."""
    spec = request.spec
    channels = create_build_channels()
    job_channels = (
        channels.state_w,
        channels.output_w,
        channels.control_r,
        channels.tee_control_w,
    )

    # As a performance optimization, we do not serialize the environment which
    # is slow to serialize and not needed in the job
    global_state = GlobalStateMarshaler(serialize_env=False)

    if isinstance(request, PushRequest):
        proc = Process(target=autopush_job, args=(request, *job_channels, global_state))
    else:
        # Obtain the MAKEFLAGS to be set in the child process, in a style the package's gmake
        # accepts.
        gmake = next(iter(spec.dependencies("gmake")), None)
        makeflags = jobserver.makeflags(gmake)
        proc = Process(target=install_job, args=(request, *job_channels, makeflags, global_state))
    proc.start()

    # The parent process does not need the write ends of the main pipes or the read end of control.
    channels.close_child_ends()

    return ChildInfo(
        proc,
        spec,
        channels.output_r,
        channels.state_r,
        channels.control_w,
        request.log_path,
        # Windows has no process groups to shield the build from Ctrl-C in the console
        receives_interrupt=sys.platform == "win32",
    )


class BinaryCacheMiss(spack.error.SpackError):
    pass
