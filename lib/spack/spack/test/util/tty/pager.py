# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import io
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from spack.util.tty import color, pager


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize(
    "text,rows", [("", 0), ("\x1b[1m1234\x1b[0m\n\n", 2), ("123界e\u0301\n", 2), ("a\t!\n", 3)]
)
def test_display_rows(text, rows):
    assert pager._display_rows(text, 4) == rows


@pytest.mark.parametrize(
    "spack_pager,term,stdin_is_tty,expected",
    [
        ('"{python}" "spack pager"', "xterm", True, "spack pager"),
        (None, "xterm", True, "standard pager"),
        (" ", "xterm", True, None),
        ("'malformed", "xterm", True, None),
        (None, "dumb", True, None),
        (None, "xterm", False, None),
    ],
)
def test_pager_selection(monkeypatch, spack_pager, term, stdin_is_tty, expected):
    stream = Terminal()
    stdin = Terminal() if stdin_is_tty else io.StringIO()
    monkeypatch.setattr(pager, "sys", SimpleNamespace(stdin=stdin, stdout=stream))
    monkeypatch.setenv("TERM", term)
    monkeypatch.setenv("PAGER", f'"{sys.executable}" "standard pager"')
    if spack_pager is None:
        monkeypatch.delenv("SPACK_PAGER", raising=False)
    else:
        monkeypatch.setenv("SPACK_PAGER", spack_pager.format(python=sys.executable))
    monkeypatch.setattr(pager, "get_terminal_size", lambda: os.terminal_size((80, 2)))
    start = MagicMock()
    monkeypatch.setattr(pager, "Popen", start)

    pager.write_output("short\n")
    start.assert_not_called()
    assert stream.getvalue() == "short\n"

    pager.write_output("long\noutput\n")
    if expected:
        assert start.call_args[0][0][1:] == [expected]
        start.return_value.communicate.assert_called_once_with("long\noutput\n")
        assert stream.getvalue() == "short\n"
    else:
        start.assert_not_called()
        assert stream.getvalue() == "short\nlong\noutput\n"


def test_pager_preserves_terminal_color_and_handles_early_quit(monkeypatch, capsys):
    stream = Terminal()
    monkeypatch.setattr(pager, "sys", SimpleNamespace(stdin=Terminal(), stdout=stream))
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("SPACK_PAGER", f'"{sys.executable}"')
    monkeypatch.setattr(pager, "get_terminal_size", lambda: os.terminal_size((80, 2)))
    monkeypatch.setattr(color, "_force_color", None)
    start = MagicMock()
    start.return_value.communicate.side_effect = BrokenPipeError
    monkeypatch.setattr(pager, "Popen", start)

    with pager.paged_output(enabled=True):
        color.cprint("@r{colored output}\nsecond line")
        print("diagnostic", file=sys.stderr)

    assert "\x1b[" in start.return_value.communicate.call_args[0][0]
    assert stream.getvalue() == ""
    assert capsys.readouterr().err == "diagnostic\n"
