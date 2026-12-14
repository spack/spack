# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Test Spack's environment utility functions."""

import os
import pathlib
import sys

import pytest

import spack.util.environment as envutil


@pytest.fixture()
def prepare_environment_for_tests():
    if "TEST_ENV_VAR" in os.environ:
        del os.environ["TEST_ENV_VAR"]
    yield
    del os.environ["TEST_ENV_VAR"]


def test_is_system_path():
    sys_path = "C:\\Users" if sys.platform == "win32" else "/usr/bin"
    assert envutil.is_system_path(sys_path)
    assert not envutil.is_system_path("/nonsense_path/bin")
    assert not envutil.is_system_path("")
    assert not envutil.is_system_path(None)


if sys.platform == "win32":
    test_paths = [
        "C:\\Users",
        "C:\\",
        "C:\\ProgramData",
        "C:\\nonsense_path",
        "C:\\Program Files",
        "C:\\nonsense_path\\extra\\bin",
    ]
else:
    test_paths = [
        "/usr/bin",
        "/nonsense_path/lib",
        "/usr/local/lib",
        "/bin",
        "/nonsense_path/extra/bin",
        "/usr/lib64",
    ]


def test_filter_system_paths():
    nonsense_prefix = "C:\\nonsense_path" if sys.platform == "win32" else "/nonsense_path"
    expected = [p for p in test_paths if p.startswith(nonsense_prefix)]
    filtered = envutil.filter_system_paths(test_paths)
    assert expected == filtered


def test_prune_duplicate_paths():
    test_paths = ["/a/b", "/a/c", "/a/b", "/a/a", "/a/c", "/a/a/.."]
    expected = ["/a/b", "/a/c", "/a/a", "/a/a/.."]
    assert expected == envutil.prune_duplicate_paths(test_paths)


def test_get_path(prepare_environment_for_tests):
    os.environ["TEST_ENV_VAR"] = os.pathsep.join(["/a", "/b", "/c/d"])
    expected = ["/a", "/b", "/c/d"]
    assert envutil.get_path("TEST_ENV_VAR") == expected


def test_env_flag(prepare_environment_for_tests):
    assert not envutil.env_flag("TEST_NO_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "1"
    assert envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "TRUE"
    assert envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "True"
    assert envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "TRue"
    assert envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "true"
    assert envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "27"
    assert not envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "-2.3"
    assert not envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "0"
    assert not envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "False"
    assert not envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "false"
    assert not envutil.env_flag("TEST_ENV_VAR")
    os.environ["TEST_ENV_VAR"] = "garbage"
    assert not envutil.env_flag("TEST_ENV_VAR")


def test_path_set(prepare_environment_for_tests):
    envutil.path_set("TEST_ENV_VAR", ["/a", "/a/b", "/a/a"])
    assert os.environ["TEST_ENV_VAR"] == "/a" + os.pathsep + "/a/b" + os.pathsep + "/a/a"


def test_path_put_first(prepare_environment_for_tests):
    envutil.path_set("TEST_ENV_VAR", test_paths)
    expected = ["/usr/bin", "/new_nonsense_path/a/b"]
    expected.extend([p for p in test_paths if p != "/usr/bin"])
    envutil.path_put_first("TEST_ENV_VAR", expected)
    assert envutil.get_path("TEST_ENV_VAR") == expected


@pytest.mark.parametrize("shell", ["pwsh", "bat"] if sys.platform == "win32" else ["bash"])
def test_dump_environment(prepare_environment_for_tests, shell_as, shell, tmp_path: pathlib.Path):
    test_paths = "/a:/b/x:/b/c"
    os.environ["TEST_ENV_VAR"] = test_paths
    dumpfile_path = str(tmp_path / "envdump.txt")
    envutil.dump_environment(dumpfile_path)
    with open(dumpfile_path, "r", encoding="utf-8") as dumpfile:
        if shell == "pwsh":
            assert "$Env:TEST_ENV_VAR={}\n".format(test_paths) in list(dumpfile)
        elif shell == "bat":
            assert 'set "TEST_ENV_VAR={}"\n'.format(test_paths) in list(dumpfile)
        else:
            assert "TEST_ENV_VAR={0}; export TEST_ENV_VAR\n".format(test_paths) in list(dumpfile)


def test_reverse_environment_modifications(working_env):
    prepend_val = os.sep + os.path.join("new", "path", "prepended")
    append_val = os.sep + os.path.join("new", "path", "appended")

    start_env = {
        "PREPEND_PATH": prepend_val + os.pathsep + os.path.join("path", "to", "prepend", "to"),
        "APPEND_PATH": os.path.sep
        + os.path.join("path", "to", "append", "to" + os.pathsep + append_val),
        "UNSET": "var_to_unset",
        "APPEND_FLAGS": "flags to append to",
    }

    to_reverse = envutil.EnvironmentModifications()

    to_reverse.prepend_path("PREPEND_PATH", prepend_val)
    to_reverse.append_path("APPEND_PATH", append_val)
    to_reverse.set_path("SET_PATH", ["/one/set/path", "/two/set/path"])
    to_reverse.set("SET", "a var")
    to_reverse.unset("UNSET")
    to_reverse.append_flags("APPEND_FLAGS", "more_flags")

    reversal = to_reverse.reversed()

    os.environ.clear()
    os.environ.update(start_env)

    to_reverse.apply_modifications()
    reversal.apply_modifications()

    start_env.pop("UNSET")
    assert os.environ == start_env


@pytest.mark.parametrize(
    "shell", (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"])
)
def test_shell_modifications_are_properly_escaped(shell):
    """Test that variable values are properly escaped so that they can safely be eval'd."""
    changes = envutil.EnvironmentModifications()

    # Use Windows syntax for bat, Unix syntax for other shells
    if shell == "bat":
        changes.set("VAR", "%PATH%")
        changes.append_path("VAR", "%ANOTHER_PATH%")
        changes.set("RM_RF", "$(rm -rf /)")
    else:
        changes.set("VAR", "$PATH")
        changes.append_path("VAR", "$ANOTHER_PATH")
        changes.set("RM_RF", "$(rm -rf /)")

    shell_mods = changes.shell_modifications(shell, cache=True)

    append_cmd = "_spack_env_append"
    set_cmd = "_spack_env_set"
    separator = os.pathsep

    if shell == "bat":
        append_cmd = f"%{append_cmd}%"
        set_cmd = f"%{set_cmd}%"
        separator = f'"{os.pathsep}"'
        # bat uses double quotes for quoting and %% to escape % signs
        assert f'{set_cmd} "VAR" "%%PATH%%"' in shell_mods
        assert f'{append_cmd} "VAR" "%%ANOTHER_PATH%%" {separator}' in shell_mods
        assert f'{set_cmd} "RM_RF" "$(rm -rf /)"' in shell_mods
    elif shell == "pwsh":
        separator = f"'{os.pathsep}'"
        assert f"{set_cmd} VAR '$PATH'" in shell_mods
        assert f"{append_cmd} VAR '$ANOTHER_PATH' {separator}" in shell_mods
        assert f"{set_cmd} RM_RF '$(rm -rf /)'" in shell_mods
    else:
        assert f"{set_cmd} VAR '$PATH'" in shell_mods
        assert f"{append_cmd} VAR '$ANOTHER_PATH' {separator}" in shell_mods
        assert f"{set_cmd} RM_RF '$(rm -rf /)'" in shell_mods


@pytest.mark.parametrize(
    "shell, append_expected",
    [
        ("sh", "_spack_env_append FOO path/to/bar :\n"),
        ("csh", "_spack_env_append FOO path/to/bar :;\n"),
        ("fish", "_spack_env_append FOO path/to/bar :\n"),
        ("pwsh", "_spack_env_append FOO path/to/bar ';'\n"),
        ("bat", '%_spack_env_append% "FOO" "path/to/bar" ";"\n'),
    ],
)
def test_append_shell_cmd_string(shell, append_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_append("FOO", "path/to/bar") == append_expected


@pytest.mark.parametrize(
    "shell, prepend_expected",
    [
        ("sh", "_spack_env_prepend FOO path/to/bar :\n"),
        ("csh", "_spack_env_prepend FOO path/to/bar :;\n"),
        ("fish", "_spack_env_prepend FOO path/to/bar :\n"),
        ("pwsh", "_spack_env_prepend FOO path/to/bar ';'\n"),
        ("bat", '%_spack_env_prepend% "FOO" "path/to/bar" ";"\n'),
    ],
)
def test_prepend_shell_cmd_string(shell, prepend_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_prepend("FOO", "path/to/bar") == prepend_expected


@pytest.mark.parametrize(
    "shell, prune_dups_expected",
    [
        ("sh", "_spack_env_prune_duplicates FOO :\n"),
        ("csh", "_spack_env_prune_duplicates FOO :;\n"),
        ("fish", "_spack_env_prune_duplicates FOO :\n"),
        ("pwsh", "_spack_env_prune_duplicates FOO ';'\n"),
        ("bat", '%_spack_env_prune_duplicates% "FOO" ";"\n'),
    ],
)
def test_prune_dups_shell_cmd_string(shell, prune_dups_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_prune_duplicates("FOO") == prune_dups_expected


@pytest.mark.parametrize(
    "shell, remove_expected",
    [
        ("sh", "_spack_env_remove_first FOO path/to/bar :\n"),
        ("csh", "_spack_env_remove_first FOO path/to/bar :;\n"),
        ("fish", "_spack_env_remove_first FOO path/to/bar :\n"),
        ("pwsh", "_spack_env_remove_first FOO path/to/bar ';'\n"),
        ("bat", '%_spack_env_remove_first% "FOO" "path/to/bar" ";"\n'),
    ],
)
def test_remove_first_shell_cmd_string(shell, remove_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_remove_first("FOO", "path/to/bar") == remove_expected


@pytest.mark.parametrize(
    "shell, remove_expected",
    [
        ("sh", "_spack_env_remove_last FOO path/to/bar :\n"),
        ("csh", "_spack_env_remove_last FOO path/to/bar :;\n"),
        ("fish", "_spack_env_remove_last FOO path/to/bar :\n"),
        ("pwsh", "_spack_env_remove_last FOO path/to/bar ';'\n"),
        ("bat", '%_spack_env_remove_last% "FOO" "path/to/bar" ";"\n'),
    ],
)
def test_remove_last_shell_cmd_string(shell, remove_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_remove_last("FOO", "path/to/bar") == remove_expected


@pytest.mark.parametrize(
    "shell, remove_expected",
    [
        ("sh", "_spack_env_remove_value FOO path/to/bar :\n"),
        ("csh", "_spack_env_remove_value FOO path/to/bar :;\n"),
        ("fish", "_spack_env_remove_value FOO path/to/bar :\n"),
        ("pwsh", "_spack_env_remove_value FOO path/to/bar ';'\n"),
        ("bat", '%_spack_env_remove_value% "FOO" "path/to/bar" ";"\n'),
    ],
)
def test_remove_value_shell_cmd_string(shell, remove_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_remove_value("FOO", "path/to/bar") == remove_expected


@pytest.mark.parametrize(
    "shell, set_expected",
    [
        ("sh", "export FOO=path/to/bar;\n"),
        ("csh", "setenv FOO path/to/bar;\n"),
        ("fish", "set -gx FOO path/to/bar;\n"),
        ("pwsh", "$Env:FOO='path/to/bar'\n"),
        ("bat", 'set "FOO=path/to/bar"\n'),
    ],
)
def test_set_shell_cmd_string(shell, set_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.set("FOO", "path/to/bar") == set_expected


@pytest.mark.parametrize(
    "shell, unset_expected",
    [
        ("sh", "unset FOO;\n"),
        ("csh", "unsetenv FOO;\n"),
        ("fish", "set -e FOO;\n"),
        ("pwsh", "Set-Item -Path Env:FOO\n"),
        ("bat", 'set "FOO="\n'),
    ],
)
def test_unset_shell_cmd_string(shell, unset_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.unset("FOO") == unset_expected


@pytest.mark.parametrize(
    "shell, set_expected",
    [
        ("sh", "_spack_env_set FOO path/to/bar\n"),
        ("csh", "_spack_env_set FOO path/to/bar;\n"),
        ("fish", "_spack_env_set FOO path/to/bar\n"),
        ("pwsh", "_spack_env_set FOO path/to/bar\n"),
        ("bat", '%_spack_env_set% "FOO" "path/to/bar"\n'),
    ],
)
def test_spack_set_shell_cmd_string(shell, set_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_set("FOO", "path/to/bar") == set_expected


@pytest.mark.parametrize(
    "shell, unset_expected",
    [
        ("sh", "_spack_env_unset FOO\n"),
        ("csh", "_spack_env_unset FOO;\n"),
        ("fish", "_spack_env_unset FOO\n"),
        ("pwsh", "_spack_env_unset FOO\n"),
        ("bat", '%_spack_env_unset% "FOO"\n'),
    ],
)
def test_spack_unset_shell_cmd_string(shell, unset_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_unset("FOO") == unset_expected


@pytest.mark.parametrize(
    "shell,alias",
    [
        ("sh", "alias foo='spack bar'\n"),
        ("csh", 'alias foo "spack bar"\n'),
        ("fish", "function foo\nspack bar\nend\n"),
    ],
)
def test_alias_shell_cmd_string(shell, alias):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.alias("foo", "spack bar") == alias


@pytest.mark.parametrize(
    "shell, dollarsign_expected, spacing_expected",
    [
        (
            "sh",
            "_spack_env_append FOO 'path/with/$dollarsign' :\n",
            "_spack_env_append FOO 'path/with/ space' :\n",
        ),
        (
            "csh",
            "_spack_env_append FOO 'path/with/$dollarsign' :;\n",
            "_spack_env_append FOO 'path/with/ space' :;\n",
        ),
        (
            "fish",
            "_spack_env_append FOO 'path/with/$dollarsign' :\n",
            "_spack_env_append FOO 'path/with/ space' :\n",
        ),
        (
            "pwsh",
            "_spack_env_append FOO 'path/with/$dollarsign' ';'\n",
            "_spack_env_append FOO 'path/with/ space' ';'\n",
        ),
        (
            "bat",
            '%_spack_env_append% "FOO" "path/with/$dollarsign" ";"\n',
            '%_spack_env_append% "FOO" "path/with/ space" ";"\n',
        ),
    ],
)
def test_quoting_shell_cmd_string(shell, dollarsign_expected, spacing_expected):
    shell_cmd = envutil.ShellCmdString(shell)
    assert shell_cmd.spack_append("FOO", "path/with/$dollarsign") == dollarsign_expected
    assert shell_cmd.spack_append("FOO", "path/with/ space") == spacing_expected


def test_empty_string_not_normalized_to_dot(working_env):
    """Test that appending/prepending an empty string does NOT get normalized to '.'
    but DOES append/prepend an empty path element (trailing/leading separator).
    """
    if sys.platform == "win32":
        os.environ["TEST_PATH"] = "C:\\usr\\bin"
        expected_after_append = "C:\\usr\\bin;"
        expected_after_prepend = "C:;\\usr\\bin;;"
    else:
        os.environ["TEST_PATH"] = "/usr/bin"
        expected_after_append = "/usr/bin:"
        expected_after_prepend = ":/usr/bin::"

    env = envutil.EnvironmentModifications()

    env.append_path("TEST_PATH", "")
    env.apply_modifications()

    result = os.environ["TEST_PATH"]
    assert expected_after_append == result
    assert "." not in result

    env.prepend_path("TEST_PATH", "")
    env.apply_modifications()

    result = os.environ["TEST_PATH"]
    assert expected_after_prepend == result
    assert "." not in result

    env.set_path("TEST_PATH", "")
    env.apply_modifications()

    result = os.environ["TEST_PATH"]
    assert result != "."
    assert result == ""


@pytest.mark.parametrize(
    "shell",
    (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"]),
)
def test_empty_string_vs_unset_in_shell_modifications(shell):
    """When shell_modifications is called when writing file, variables set to empty
    strings should be exported as empty, not unset.
    """

    base_env = {
        "VAR_TO_UNSET": "will_be_removed",
        "VAR_TO_EMPTY": "will_be_emptied",
    }

    mods = envutil.EnvironmentModifications()
    mods.set("NEW_EMPTY_VAR", "")
    mods.set("VAR_TO_EMPTY", "")

    shell_code = mods.shell_modifications(shell=shell, explicit=True, env=base_env)

    if shell == "sh":
        assert "export NEW_EMPTY_VAR='';" in shell_code
        assert "export VAR_TO_EMPTY='';" in shell_code
    elif shell == "csh":
        assert "setenv NEW_EMPTY_VAR '';" in shell_code
        assert "setenv VAR_TO_EMPTY '';" in shell_code
    elif shell == "fish":
        assert (
            "set -gx NEW_EMPTY_VAR '';" in shell_code
        )
        assert "set -gx VAR_TO_EMPTY '';" in shell_code
    elif shell == "bat":
        assert 'set "NEW_EMPTY_VAR="' in shell_code
        assert 'set "VAR_TO_EMPTY="' in shell_code
    elif shell == "pwsh":
        assert "$Env:NEW_EMPTY_VAR=''" in shell_code
        assert "$Env:VAR_TO_EMPTY=''" in shell_code

    assert "VAR_TO_UNSET" not in shell_code
    if shell in ("sh", "fish"):
        assert "unset NEW_EMPTY_VAR" not in shell_code
        assert "unset VAR_TO_EMPTY" not in shell_code
    elif shell == "csh":
        assert "unsetenv NEW_EMPTY_VAR" not in shell_code
        assert "unsetenv VAR_TO_EMPTY" not in shell_code
