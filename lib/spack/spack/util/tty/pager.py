# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Page long, interactive output while preserving terminal formatting."""

import io
import os
import sys
import unicodedata
from contextlib import contextmanager, redirect_stdout
from shutil import get_terminal_size
from subprocess import PIPE, Popen
from typing import Iterator, Optional, TextIO

from spack.util.executable import find_exe_from_env_var
from spack.util.tty.color import csub


def _pager_variable(stream: TextIO) -> Optional[str]:
    variable = "SPACK_PAGER" if "SPACK_PAGER" in os.environ else "PAGER"
    if (
        os.environ.get(variable, "").strip()
        and os.environ.get("TERM") != "dumb"
        and stream.isatty()
        and sys.stdin.isatty()
    ):
        return variable
    return None


def _display_rows(text: str, columns: int) -> int:
    """Count terminal rows including wraps, tab stops and wide characters."""
    columns = max(1, columns)
    rows = 0
    for line in csub(text).splitlines():
        rows += 1
        column = 0
        for char in line:
            if char == "\t":
                column += 8 - column % 8
                wrapped, column = divmod(column - 1, columns)
                rows += wrapped
                column += 1
            elif unicodedata.category(char) not in ("Mn", "Me", "Cf"):
                wide = unicodedata.east_asian_width(char) in ("W", "F")
                width = 2 if wide and columns > 1 else 1
                if column + width > columns:
                    rows += 1
                    column = 0
                column += width
    return rows


def write_output(text: str) -> None:
    """Write preformatted stdout, using the pager if it exceeds the terminal height."""
    _write_output(text, sys.stdout, _pager_variable(sys.stdout))


def _write_output(text: str, stream: TextIO, variable: Optional[str]) -> None:
    if variable is None:
        stream.write(text)
        return

    columns, lines = get_terminal_size()
    if _display_rows(text, columns) <= max(1, lines - 1):
        stream.write(text)
        return

    process = None
    try:
        _, argv = find_exe_from_env_var(variable)
        if argv:
            stream.flush()
            process = Popen(
                argv,
                stdin=PIPE,
                stdout=stream,
                encoding=stream.encoding or "utf-8",
                errors="replace",
            )
    except (OSError, ValueError):
        pass
    if process is None:
        stream.write(text)
        return

    with process:
        try:
            process.communicate(text)
        except BrokenPipeError:
            # Quitting the pager early is normal.
            pass


class _TerminalBuffer(io.StringIO):
    encoding = "utf-8"

    def __init__(self, terminal: TextIO) -> None:
        super().__init__()
        self.terminal = terminal
        self.encoding = terminal.encoding or "utf-8"

    def isatty(self) -> bool:
        return self.terminal.isatty()

    def fileno(self) -> int:
        return self.terminal.fileno()


@contextmanager
def paged_output(enabled: bool) -> Iterator[None]:
    """Collect stdout from a report while keeping terminal detection working."""
    stream = sys.stdout
    variable = _pager_variable(stream) if enabled else None
    if variable is None:
        yield
        return

    with _TerminalBuffer(stream) as output:
        try:
            with redirect_stdout(output):
                yield
        except BaseException:
            stream.write(output.getvalue())
            raise
        else:
            _write_output(output.getvalue(), stream, variable)
