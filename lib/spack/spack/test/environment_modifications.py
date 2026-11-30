# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import os
import pathlib
import sys

import pytest

from spack.paths import spack_root
from spack.util import environment
from spack.util.environment import (
    AppendPath,
    EnvironmentModifications,
    PrependPath,
    RemovePath,
    SetEnv,
    UnsetEnv,
    filter_system_paths,
    is_system_path,
)

datadir = os.path.join(spack_root, "lib", "spack", "spack", "test", "data")

shell_extension = ".bat" if sys.platform == "win32" else ".sh"

# Returns a list of paths, including system ones
miscellaneous_unix_sys_paths = [
    "/usr/include",
    "/usr/local/lib",
    "/usr/local",
    "/usr/local/include",
    "/usr/local/lib64",
    "/usr/local/../bin",
    "/lib",
    "/",
    "/usr",
    "/usr/",
    "/usr/bin",
    "/bin64",
    "/lib64",
    "/include",
    "/include/",
]

miscellaneous_win_sys_paths = [
    "C:\\Users",
    "C:\\",
    "C:\\Program Files",
    "C:\\Program Files (x86)",
    "C:\\ProgramData",
]

miscellaneous_win_paths = ["C:\\dev\\spack_window"]

miscellaneous_unix_paths = [
    "/usr/local/Cellar/gcc/5.3.0/lib",
    "/usr/local/opt/some-package/lib",
    "/usr/opt/lib",
    "/opt/some-package/include",
    "/opt/some-package/local/..",
]


def test_inspect_path(tmp_path: pathlib.Path):
    inspections = {
        "bin": ["PATH"],
        "man": ["MANPATH"],
        "share/man": ["MANPATH"],
        "share/aclocal": ["ACLOCAL_PATH"],
        "lib": ["LIBRARY_PATH", "LD_LIBRARY_PATH"],
        "lib64": ["LIBRARY_PATH", "LD_LIBRARY_PATH"],
        "include": ["CPATH"],
        "lib/pkgconfig": ["PKG_CONFIG_PATH"],
        "lib64/pkgconfig": ["PKG_CONFIG_PATH"],
        "share/pkgconfig": ["PKG_CONFIG_PATH"],
        "": ["CMAKE_PREFIX_PATH"],
    }

    (tmp_path / "bin").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "include").mkdir()

    env = environment.inspect_path(str(tmp_path), inspections)
    names = [item.name for item in env]
    assert "PATH" in names
    assert "LIBRARY_PATH" in names
    assert "LD_LIBRARY_PATH" in names
    assert "CPATH" in names


def test_exclude_paths_from_inspection():
    inspections = {
        "lib": ["LIBRARY_PATH", "LD_LIBRARY_PATH"],
        "lib64": ["LIBRARY_PATH", "LD_LIBRARY_PATH"],
        "include": ["CPATH"],
    }

    env = environment.inspect_path("/usr", inspections, exclude=is_system_path)

    assert len(env) == 0


def make_path(*path):
    """Joins given components a,b,c... to form a valid absolute
    path for the current host OS being tested.
    Created path does not necessarily exist on system.
    """
    abs_path_prefix = "C:\\" if sys.platform == "win32" else "/"
    return os.path.join(abs_path_prefix, *path)


def make_pathlist(paths):
    """Makes a fake list of platform specific paths"""
    return os.pathsep.join(
        [make_path(*path) if isinstance(path, list) else make_path(path) for path in paths]
    )


@pytest.fixture
def system_paths_for_os():
    return miscellaneous_win_sys_paths if sys.platform == "win32" else miscellaneous_unix_sys_paths


@pytest.fixture
def non_system_paths_for_os():
    return miscellaneous_win_paths if sys.platform == "win32" else miscellaneous_unix_paths


@pytest.fixture()
def prepare_environment_for_tests(working_env, system_paths_for_os):
    """Sets a few dummy variables in the current environment, that will be
    useful for the tests below.
    """
    os.environ["UNSET_ME"] = "foo"
    os.environ["EMPTY_PATH_LIST"] = ""
    os.environ["PATH_LIST"] = make_pathlist([["path", "second"], ["path", "third"]])
    os.environ["REMOVE_PATH_LIST"] = make_pathlist(
        [
            ["a", "b"],
            ["duplicate"],
            ["a", "c"],
            ["remove", "this"],
            ["a", "d"],
            ["duplicate"],
            ["f", "g"],
        ]
    )
    # grab arbitrary system path
    sys_path = system_paths_for_os[0] + os.pathsep
    os.environ["PATH_LIST_WITH_SYSTEM_PATHS"] = sys_path + os.environ["REMOVE_PATH_LIST"]
    os.environ["PATH_LIST_WITH_DUPLICATES"] = os.environ["REMOVE_PATH_LIST"]


@pytest.fixture
def env(prepare_environment_for_tests):
    """Returns an empty EnvironmentModifications object."""
    return EnvironmentModifications()


@pytest.fixture
def files_to_be_sourced():
    """Returns a list of files to be sourced"""
    return [
        os.path.join(datadir, "sourceme_first" + shell_extension),
        os.path.join(datadir, "sourceme_second" + shell_extension),
        os.path.join(datadir, "sourceme_parameters" + shell_extension),
        os.path.join(datadir, "sourceme_unicode" + shell_extension),
    ]


def test_set(env):
    """Tests setting values in the environment."""

    # Here we are storing the commands to set a couple of variables
    env.set("A", "dummy value")
    env.set("B", 3)

    # ...and then we are executing them
    env.apply_modifications()

    assert "dummy value" == os.environ["A"]
    assert str(3) == os.environ["B"]


def test_append_flags(env):
    """Tests appending to a value in the environment."""

    # Store a couple of commands
    env.append_flags("APPEND_TO_ME", "flag1")
    env.append_flags("APPEND_TO_ME", "flag2")

    # ... execute the commands
    env.apply_modifications()

    assert "flag1 flag2" == os.environ["APPEND_TO_ME"]


def test_unset(env):
    """Tests unsetting values in the environment."""

    # Assert that the target variable is there and unset it
    assert "foo" == os.environ["UNSET_ME"]
    env.unset("UNSET_ME")
    env.apply_modifications()

    # Trying to retrieve is after deletion should cause a KeyError
    with pytest.raises(KeyError):
        os.environ["UNSET_ME"]


def test_filter_system_paths(system_paths_for_os, non_system_paths_for_os):
    """Tests that the filtering of system paths works as expected."""
    filtered = filter_system_paths(system_paths_for_os + non_system_paths_for_os)
    assert filtered == non_system_paths_for_os


def test_set_path(env):
    """Tests setting paths in an environment variable."""
    name = "A"
    elements = ["foo", "bar", "baz"]
    # Check setting paths with a specific separator
    env.set_path(name, elements, separator=os.pathsep)
    env.apply_modifications()

    expected = os.pathsep.join(elements)
    assert expected == os.environ[name]


def test_path_manipulation(env):
    """Tests manipulating list of paths in the environment."""
    env.prepend_path("PATH_LIST", make_path("path", "first"))
    env.append_path("PATH_LIST", make_path("path", "fourth"))
    env.append_path("PATH_LIST", make_path("path", "last"))

    env.remove_path("REMOVE_PATH_LIST", make_path("remove", "this"))
    env.remove_path("REMOVE_PATH_LIST", make_path("duplicate") + os.sep)

    env.prune_duplicate_paths("PATH_LIST_WITH_DUPLICATES")

    env.apply_modifications()

    assert os.environ["PATH_LIST"] == make_pathlist(
        [
            ["path", "first"],
            ["path", "second"],
            ["path", "third"],
            ["path", "fourth"],
            ["path", "last"],
        ]
    )
    assert os.environ["REMOVE_PATH_LIST"] == make_pathlist(
        [["a", "b"], ["a", "c"], ["a", "d"], ["f", "g"]]
    )

    assert os.environ["PATH_LIST_WITH_DUPLICATES"].count(make_path("duplicate")) == 1


def test_extend(env):
    """Tests that we can construct a list of environment modifications
    starting from another list.
    """
    env.set("A", "dummy value")
    env.set("B", 3)
    copy_construct = EnvironmentModifications(env)

    assert len(copy_construct) == 2

    for x, y in zip(env, copy_construct):
        assert x is y


@pytest.mark.usefixtures("prepare_environment_for_tests")
def test_source_files(files_to_be_sourced):
    """Tests the construction of a list of environment modifications that are
    the result of sourcing a file.
    """
    env = EnvironmentModifications()
    for filename in files_to_be_sourced:
        if filename.endswith("sourceme_parameters" + shell_extension):
            env.extend(EnvironmentModifications.from_sourcing_file(filename, "intel64"))
        else:
            env.extend(EnvironmentModifications.from_sourcing_file(filename))

    modifications = env.group_by_name()

    # This is sensitive to the user's environment; can include
    # spurious entries for things like PS1
    #
    # TODO: figure out how to make a bit more robust.
    assert len(modifications) >= 5

    # Set new variables
    assert len(modifications["NEW_VAR"]) == 1
    assert isinstance(modifications["NEW_VAR"][0], SetEnv)
    assert modifications["NEW_VAR"][0].value == "new"

    assert len(modifications["FOO"]) == 1
    assert isinstance(modifications["FOO"][0], SetEnv)
    assert modifications["FOO"][0].value == "intel64"

    # Unset variables
    assert len(modifications["EMPTY_PATH_LIST"]) == 1
    assert isinstance(modifications["EMPTY_PATH_LIST"][0], UnsetEnv)

    # Modified variables
    assert len(modifications["UNSET_ME"]) == 1
    assert isinstance(modifications["UNSET_ME"][0], SetEnv)
    assert modifications["UNSET_ME"][0].value == "overridden"

    assert len(modifications["PATH_LIST"]) == 3
    assert isinstance(modifications["PATH_LIST"][0], RemovePath)
    assert modifications["PATH_LIST"][0].value == make_path("path", "third")
    assert isinstance(modifications["PATH_LIST"][1], AppendPath)
    assert modifications["PATH_LIST"][1].value == make_path("path", "fourth")
    assert isinstance(modifications["PATH_LIST"][2], PrependPath)
    assert modifications["PATH_LIST"][2].value == make_path("path", "first")


@pytest.mark.regression("8345")
def test_preserve_environment(prepare_environment_for_tests):
    # UNSET_ME is defined, and will be unset in the context manager,
    # NOT_SET is not in the environment and will be set within the
    # context manager, PATH_LIST is set and will be changed.
    with environment.preserve_environment("UNSET_ME", "NOT_SET", "PATH_LIST"):
        os.environ["NOT_SET"] = "a"
        assert os.environ["NOT_SET"] == "a"

        del os.environ["UNSET_ME"]
        assert "UNSET_ME" not in os.environ

        os.environ["PATH_LIST"] = "changed"

    assert "NOT_SET" not in os.environ
    assert os.environ["UNSET_ME"] == "foo"
    assert os.environ["PATH_LIST"] == make_pathlist([["path", "second"], ["path", "third"]])


@pytest.mark.parametrize(
    "files,expected,deleted",
    [
        # Sets two variables
        (
            (os.path.join(datadir, "sourceme_first" + shell_extension),),
            {"NEW_VAR": "new", "UNSET_ME": "overridden"},
            [],
        ),
        # Check if we can set a variable to different values depending
        # on command line parameters
        (
            (os.path.join(datadir, "sourceme_parameters" + shell_extension),),
            {"FOO": "default"},
            [],
        ),
        (
            ([os.path.join(datadir, "sourceme_parameters" + shell_extension), "intel64"],),
            {"FOO": "intel64"},
            [],
        ),
        # Check unsetting variables
        (
            (os.path.join(datadir, "sourceme_second" + shell_extension),),
            {
                "PATH_LIST": make_pathlist(
                    [["path", "first"], ["path", "second"], ["path", "fourth"]]
                )
            },
            ["EMPTY_PATH_LIST"],
        ),
        # Check that order of sourcing matters
        (
            (
                os.path.join(datadir, "sourceme_unset" + shell_extension),
                os.path.join(datadir, "sourceme_first" + shell_extension),
            ),
            {"NEW_VAR": "new", "UNSET_ME": "overridden"},
            [],
        ),
        (
            (
                os.path.join(datadir, "sourceme_first" + shell_extension),
                os.path.join(datadir, "sourceme_unset" + shell_extension),
            ),
            {"NEW_VAR": "new"},
            ["UNSET_ME"],
        ),
    ],
)
@pytest.mark.usefixtures("prepare_environment_for_tests")
def test_environment_from_sourcing_files(files, expected, deleted):
    env = environment.environment_after_sourcing_files(*files)

    # Test that variables that have been modified are still there and contain
    # the expected output
    for name, value in expected.items():
        assert name in env
        assert value in env[name]

    # Test that variables that have been unset are not there
    for name in deleted:
        assert name not in env


def test_clear(env):
    env.set("A", "dummy value")
    assert len(env) > 0
    env.clear()
    assert len(env) == 0


@pytest.mark.parametrize(
    "env,exclude,include",
    [
        # Check we can exclude a literal
        ({"SHLVL": "1"}, ["SHLVL"], []),
        # Check include takes precedence
        ({"SHLVL": "1"}, ["SHLVL"], ["SHLVL"]),
    ],
)
def test_sanitize_literals(env, exclude, include):
    after = environment.sanitize(env, exclude, include)

    # Check that all the included variables are there
    assert all(x in after for x in include)

    # Check that the excluded variables that are not
    # included are there
    exclude = list(set(exclude) - set(include))
    assert all(x not in after for x in exclude)


@pytest.mark.parametrize(
    "env,exclude,include,expected,deleted",
    [
        # Check we can exclude using a regex
        ({"SHLVL": "1"}, ["SH.*"], [], [], ["SHLVL"]),
        # Check we can include using a regex
        ({"SHLVL": "1"}, ["SH.*"], ["SH.*"], ["SHLVL"], []),
        # Check regex to exclude Environment Modules related vars
        (
            {"MODULES_LMALTNAME": "1", "MODULES_LMCONFLICT": "2"},
            ["MODULES_(.*)"],
            [],
            [],
            ["MODULES_LMALTNAME", "MODULES_LMCONFLICT"],
        ),
        (
            {"A_modquar": "1", "b_modquar": "2", "C_modshare": "3"},
            [r"(\w*)_mod(quar|share)"],
            [],
            [],
            ["A_modquar", "b_modquar", "C_modshare"],
        ),
        (
            {"__MODULES_LMTAG": "1", "__MODULES_LMPREREQ": "2"},
            ["__MODULES_(.*)"],
            [],
            [],
            ["__MODULES_LMTAG", "__MODULES_LMPREREQ"],
        ),
    ],
)
def test_sanitize_regex(env, exclude, include, expected, deleted):
    after = environment.sanitize(env, exclude, include)

    assert all(x in after for x in expected)
    assert all(x not in after for x in deleted)


@pytest.mark.regression("12085")
@pytest.mark.parametrize(
    "before,after,search_list",
    [
        # Set environment variables
        ({}, {"FOO": "foo"}, [environment.SetEnv("FOO", "foo")]),
        # Unset environment variables
        ({"FOO": "foo"}, {}, [environment.UnsetEnv("FOO")]),
        # Append paths to an environment variable
        (
            {"FOO_PATH": make_pathlist([["a", "path"]])},
            {"FOO_PATH": make_pathlist([["a", "path"], ["b", "path"]])},
            [environment.AppendPath("FOO_PATH", make_pathlist([["b", "path"]]))],
        ),
        (
            {},
            {"FOO_PATH": make_pathlist([["a", "path"], ["b", "path"]])},
            [environment.AppendPath("FOO_PATH", make_pathlist([["a", "path"], ["b", "path"]]))],
        ),
        (
            {"FOO_PATH": make_pathlist([["a", "path"], ["b", "path"]])},
            {"FOO_PATH": make_pathlist([["b", "path"]])},
            [environment.RemovePath("FOO_PATH", make_pathlist([["a", "path"]]))],
        ),
        (
            {"FOO_PATH": make_pathlist([["a", "path"], ["b", "path"]])},
            {"FOO_PATH": make_pathlist([["a", "path"], ["c", "path"]])},
            [
                environment.RemovePath("FOO_PATH", make_pathlist([["b", "path"]])),
                environment.AppendPath("FOO_PATH", make_pathlist([["c", "path"]])),
            ],
        ),
        (
            {"FOO_PATH": make_pathlist([["a", "path"], ["b", "path"]])},
            {"FOO_PATH": make_pathlist([["c", "path"], ["a", "path"]])},
            [
                environment.RemovePath("FOO_PATH", make_pathlist([["b", "path"]])),
                environment.PrependPath("FOO_PATH", make_pathlist([["c", "path"]])),
            ],
        ),
        # Modify two variables in the same environment
        (
            {"FOO": "foo", "BAR": "bar"},
            {"FOO": "baz", "BAR": "baz"},
            [environment.SetEnv("FOO", "baz"), environment.SetEnv("BAR", "baz")],
        ),
    ],
)
def test_from_environment_diff(before, after, search_list):
    mod = environment.EnvironmentModifications.from_environment_diff(before, after)

    for item in search_list:
        assert item in mod


@pytest.mark.not_on_windows("Lmod not supported on Windows")
@pytest.mark.regression("15775")
def test_exclude_lmod_variables():
    # Construct the list of environment modifications
    file = os.path.join(datadir, "sourceme_lmod.sh")
    env = EnvironmentModifications.from_sourcing_file(file)

    # Check that variables related to lmod are not in there
    modifications = env.group_by_name()
    assert not any(x.startswith("LMOD_") for x in modifications)


@pytest.mark.regression("13504")
def test_exclude_modules_variables():
    # Construct the list of environment modifications
    file = os.path.join(datadir, "sourceme_modules" + shell_extension)
    env = EnvironmentModifications.from_sourcing_file(file)

    # Check that variables related to modules are not in there
    modifications = env.group_by_name()
    assert not any(x.startswith("MODULES_") for x in modifications)
    assert not any(x.startswith("__MODULES_") for x in modifications)
    assert not any(x.startswith("BASH_FUNC_ml") for x in modifications)
    assert not any(x.startswith("BASH_FUNC_module") for x in modifications)
    assert not any(x.startswith("BASH_FUNC__module_raw") for x in modifications)


@pytest.mark.not_on_windows("Test relies on POSIX shell quoting rules")
@pytest.mark.regression("14261")
def test_sourcing_file_with_spaces(tmp_path):
    """Sourcing a file works when its path, and the arguments passed to it, contain spaces."""
    directory = tmp_path / "dir with space"
    directory.mkdir()
    script = directory / "sourceme.sh"
    script.write_text('export FROM_SPACED_PATH=yes\nexport FROM_SPACED_ARG="$1"\n')

    env = environment.environment_after_sourcing_files((str(script), "arg with space"))

    assert env["FROM_SPACED_PATH"] == "yes"
    assert env["FROM_SPACED_ARG"] == "arg with space"


@pytest.mark.parametrize(
    "shell, set_cmd, unset_cmd",
    [
        ("sh", "export {0}={1};", "unset {0};"),
        ("csh", "setenv {0} {1}", "unsetenv {0}"),
        ("fish", "set -gx {0} {1}", "set -e {0}"),
        ("bat", 'set "{0}={1}"', 'set "{0}="'),
        ("pwsh", "$Env:{0}='{1}'", "Set-Item -Path Env:{0}"),
    ],
)
def test_explicit_modifications_recorded_independent_of_base_env(shell, set_cmd, unset_cmd):
    """Test that explicit modifications are always recorded, even if they match the base env."""

    mods = EnvironmentModifications()
    mods.set("CC", "/usr/bin/gcc")
    mods.set("CXX", "/usr/bin/g++")
    mods.unset("CFLAGS")
    mods.unset("CXXFLAGS")
    mods.unset("LDFLAGS")

    base_env = {"CC": "/usr/bin/clang", "CFLAGS": "-O2"}

    # Generate shell modifications with explicit=True
    shell_code = mods.shell_modifications(shell=shell, explicit=True, env=base_env)

    assert set_cmd.format("CC", "/usr/bin/gcc") in shell_code
    assert set_cmd.format("CXX", "/usr/bin/g++") in shell_code

    assert unset_cmd.format("CFLAGS") in shell_code
    assert unset_cmd.format("CXXFLAGS") in shell_code
    assert unset_cmd.format("LDFLAGS") in shell_code


@pytest.mark.parametrize(
    "before,after",
    [
        # The script prepends an entry that is already there
        (["vendor", "a", "b"], ["vendor", "vendor", "a", "b"]),
        # The script moves an entry to the front
        (["a", "vendor", "b"], ["vendor", "a", "b"]),
        # The script inserts an entry between two existing ones
        (["a", "b"], ["a", "vendor", "b"]),
        # The script replaces the whole value
        (["a", "b"], ["vendor", "x"]),
        # The script removes an entry written with a trailing separator
        (["a", "b" + os.sep], ["a"]),
    ],
)
def test_from_environment_diff_reproduces_script(before, after):
    """Tests that the modifications computed from sourcing a vendor script, applied to the value
    before sourcing, give the value the script produced.
    """
    expected = make_pathlist(after)
    env = {"PATH_LIST": make_pathlist(before)}
    EnvironmentModifications.from_environment_diff(
        env, {"PATH_LIST": expected}
    ).apply_modifications(env)
    assert env["PATH_LIST"] == expected


@pytest.mark.not_on_windows("Backslash is a path separator on Windows")
@pytest.mark.parametrize(
    "before,after",
    [
        # The script prepends a directory with a backslash in its name
        (["/opt/c"], ["/opt/x\\y", "/opt/c"]),
        # The script removes a directory whose name differs from a kept one only by a backslash
        (["/opt/a\\b", "/opt/a/b"], ["/opt/a\\b"]),
    ],
)
def test_from_environment_diff_keeps_backslashes(before, after):
    """Tests that a backslash in an entry of a path variable is kept as part of the name on
    POSIX systems, where it is a valid file name character.
    """
    expected = ":".join(after)
    env = {"PATH_LIST": ":".join(before)}
    EnvironmentModifications.from_environment_diff(
        env, {"PATH_LIST": expected}
    ).apply_modifications(env)
    assert env["PATH_LIST"] == expected
