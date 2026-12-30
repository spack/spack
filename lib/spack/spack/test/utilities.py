# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Non-fixture utilities for test code. Must be imported."""

from typing import Dict, Hashable, List, Optional, Sequence, Tuple

from spack.concretize_ui import ConcretizationPhase, ConcretizerUI, SolveKind
from spack.main import make_argument_parser
from spack.solver.result import Result
from spack.spec import Spec
from spack.util.timer import BaseTimer


class SpackCommandArgs:
    """Use this to get an Args object like what is passed into
    a command.

    Useful for emulating args in unit tests that want to check
    helper functions in Spack commands. Ensures that you get all
    the default arg values established by the parser.

    Example usage::

        install_args = SpackCommandArgs("install")("-v", "mpich")
    """

    def __init__(self, command_name):
        self.parser = make_argument_parser()
        self.command_name = command_name

    def __call__(self, *argv, **kwargs):
        self.parser.add_command(self.command_name)
        args, unknown = self.parser.parse_known_args([self.command_name] + list(argv))
        return args


class RecordingUI(ConcretizerUI):
    """Concretizer frontend that records the events it receives, instead of rendering them.

    Each list holds the arguments of the corresponding callback, in the order they were received.

    Example usage::

        ui = RecordingUI()
        spack.concretize.concretize_spec_pairs([(Spec("pkg-a"), None)], ui=ui)
        assert ui.groups == [("default", SolveKind.TOGETHER, 1, 1)]
    """

    reports_solves = True
    reports_asp_program = True

    def __init__(self) -> None:
        #: how many concretizations started, and how many of them reported their end
        self.started = 0
        self.ended = 0
        #: (group, kind, total, processes) for each group that started
        self.groups: List[Tuple[str, SolveKind, int, int]] = []
        #: how many groups reported their end
        self.groups_ended = 0
        #: (abstract, concrete, count, duration) for each spec that was concretized
        self.concretized: List[Tuple[Spec, Spec, int, float]] = []
        #: the task of each spec that was concretized, None outside of a task
        self.concretized_tasks: List[Optional[int]] = []
        #: the specs of each solve that started
        self.solves: List[List[Spec]] = []
        #: each phase the solver entered, outside of a task
        self.phases: List[ConcretizationPhase] = []
        #: (task, spec, phase) for each phase a task entered
        self.task_phases: List[Tuple[int, Optional[Spec], ConcretizationPhase]] = []
        #: the ASP program of each solve that was set up
        self.programs: List[List[str]] = []
        #: (result, timer, statistics, cached) for each solve that finished
        self.finished: List[Tuple[Optional[Result], BaseTimer, Optional[Dict], bool]] = []
        #: (elapsed, models, best_cost) for each progress tick of a running solve
        self.progress: List[Tuple[float, int, Optional[List[int]]]] = []
        #: (message, key) for each warning
        self.warnings: List[Tuple[str, Optional[Hashable]]] = []

    def solved_specs(self) -> List[List[str]]:
        """The specs of each solve that started, as strings."""
        return [[str(x) for x in specs] for specs in self.solves]

    def on_concretization_started(self) -> None:
        self.started += 1

    def on_concretization_finished(self) -> None:
        self.ended += 1

    def on_group_started(self, *, group: str, kind: SolveKind, total: int, processes: int) -> None:
        self.groups.append((group, kind, total, processes))

    def on_group_finished(self) -> None:
        self.groups_ended += 1

    def on_spec_concretized(
        self,
        abstract: Spec,
        *,
        concrete: Spec,
        count: int,
        duration: float,
        task: Optional[int] = None,
    ) -> None:
        self.concretized.append((abstract, concrete, count, duration))
        self.concretized_tasks.append(task)

    def on_solve_started(self, specs: Sequence[Spec]) -> None:
        self.solves.append(list(specs))

    def on_phase(
        self,
        phase: ConcretizationPhase,
        *,
        task: Optional[int] = None,
        spec: Optional[Spec] = None,
    ) -> None:
        if task is None:
            self.phases.append(phase)
        else:
            self.task_phases.append((task, spec, phase))

    def on_asp_program_generated(self, program: List[str]) -> None:
        self.programs.append(program)

    def on_solve_progress(
        self, *, elapsed: float, models: int, best_cost: Optional[List[int]]
    ) -> None:
        self.progress.append((elapsed, models, best_cost))

    def on_solve_finished(
        self,
        result: Optional[Result],
        *,
        timer: BaseTimer,
        statistics: Optional[Dict],
        cached: bool,
    ) -> None:
        self.finished.append((result, timer, statistics, cached))

    def on_warning(self, message: str, *, key: Optional[Hashable] = None) -> None:
        self.warnings.append((message, key))


class UnusableGlobal:
    """Stands in for a process global that the code under test must not reach for."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, item):
        # pickle looks up optional dunder methods, and on load it does so before _name is set
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(item)
        raise AssertionError(
            f"{self._name} was read instead of the injected context (attribute {item!r})"
        )
