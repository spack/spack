# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os
import shutil
import sys

import pytest

import spack.environment as ev
import spack.environment.generate_env_scripts as env_script
import spack.util.spack_yaml as syaml
from spack.main import SpackCommand

env = SpackCommand("env")


def _get_shell_cmd_invocation(shell, cmd, var, value=""):
    if shell == "bat":
        if value:
            return f'%{cmd}% "{var}" "{value}"'
        return f'%{cmd}% "{var}"'
    if value:
        return f"{cmd} {var} {value}"
    return f"{cmd} {var}"


def test_paths_to_env_scripts(
    install_mockery, mock_fetch, mock_archive, mock_packages, mutable_mock_env_path
):
    """Test that activate & deactivate shell scripts are written to the right location."""
    env("create", "test_path_scripts")
    test_env = ev.read("test_path_scripts")

    shells_avail = ["sh"]  # csh and fish have the same scripts as sh

    if sys.platform == "win32":
        shells_avail = ["bat", "pwsh"]

    for shell in shells_avail:
        extensions = ""
        if shell == "bat":
            extensions = ".bat"
        elif shell == "pwsh":
            extensions = ".ps1"

        expected_activate_path = os.path.join(
            test_env.path, ".spack-env", f"default_activate{extensions}"
        )
        actual_activate_path = env_script.path_to_env_script(
            test_env, shell, script_type="activate", view="default"
        )
        assert actual_activate_path == expected_activate_path

        expected_deactivate_path = os.path.join(
            test_env.path, ".spack-env", f"default_deactivate{extensions}"
        )
        actual_deactivate_path = env_script.path_to_env_script(
            test_env, shell, script_type="deactivate", view="default"
        )
        assert actual_deactivate_path == expected_deactivate_path


@pytest.mark.parametrize(
    "shell", (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"])
)
def test_write_env_activate_script(
    shell, install_mockery, mock_fetch, mock_archive, mock_packages, mutable_mock_env_path
):
    """Test that write_env_activate_script creates a script."""
    env_name = f"test_write_activate_{shell}"
    env("create", env_name)
    test_env = ev.read(env_name)

    env_script.write_env_activate_script(test_env)

    script_path = env_script.path_to_env_script(
        test_env, shell, script_type="activate", view="default"
    )

    test_env_path = test_env.path
    assert os.path.exists(script_path)

    with open(script_path, "r", encoding="utf-8") as f:
        activation_content = f.read()

    cmd_name = "_spack_env_set"
    var_name = "SPACK_ENV"
    assert (
        _get_shell_cmd_invocation(shell, cmd_name, var_name, test_env_path) in activation_content
    )


@pytest.mark.parametrize(
    "shell", (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"])
)
def test_write_env_deactivate_script(
    shell, install_mockery, mock_fetch, mock_archive, mock_packages, mutable_mock_env_path
):
    """Test that write_env_deactivate_script creates a script."""
    env_name = f"test_write_deactivate_{shell}"
    env("create", env_name)
    test_env = ev.read(env_name)

    env_script.write_env_deactivate_script(test_env, view="default")

    script_path = env_script.path_to_env_script(
        test_env, shell, script_type="deactivate", view="default"
    )

    assert os.path.exists(script_path)

    with open(script_path, "r", encoding="utf-8") as f:
        deactivation_content = f.read()

    assert (
        _get_shell_cmd_invocation(shell, "_spack_env_unset", "SPACK_ENV") in deactivation_content
    )


@pytest.mark.parametrize(
    "shell", (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"])
)
def test_create_individual_env_scripts(
    shell, install_mockery, mock_fetch, mock_archive, mock_packages, mutable_mock_env_path
):
    """Ensure that each environment's activation/deactivation scripts contain only
    their own environment modifications and aren't mixed when multiple environments
    are created individually."""
    env_name_1 = f"test_env_1_{shell}"
    env_name_2 = f"test_env_2_{shell}"

    env("create", env_name_1)
    env("create", env_name_2)

    env_1 = ev.read(env_name_1)
    env_2 = ev.read(env_name_2)

    env_script.write_env_activate_script(env_1, view="default")
    env_script.write_env_deactivate_script(env_1, view="default")
    env_script.write_env_activate_script(env_2, view="default")
    env_script.write_env_deactivate_script(env_2, view="default")

    activate_path_1 = env_script.path_to_env_script(
        env_1, shell, script_type="activate", view="default"
    )
    activate_path_2 = env_script.path_to_env_script(
        env_2, shell, script_type="activate", view="default"
    )

    env1_path = env_1.path
    env2_path = env_2.path

    set_var_name = _get_shell_cmd_invocation(shell, "_spack_env_set", "SPACK_ENV")
    unset_var_name = _get_shell_cmd_invocation(shell, "_spack_env_unset", "SPACK_ENV")

    with open(activate_path_1, "r", encoding="utf-8") as f:
        activate_content_1 = f.read()
    with open(activate_path_2, "r", encoding="utf-8") as f:
        activate_content_2 = f.read()

    assert f"{set_var_name} {env1_path}" in activate_content_1
    assert f"{set_var_name} {env2_path}" in activate_content_2

    assert env_2.path not in activate_content_1
    assert env_1.path not in activate_content_2

    deactivate_path_1 = env_script.path_to_env_script(
        env_1, shell, script_type="deactivate", view="default"
    )
    deactivate_path_2 = env_script.path_to_env_script(
        env_2, shell, script_type="deactivate", view="default"
    )

    with open(deactivate_path_1, "r", encoding="utf-8") as f:
        deactivate_content_1 = f.read()
    with open(deactivate_path_2, "r", encoding="utf-8") as f:
        deactivate_content_2 = f.read()

    assert f"{unset_var_name}" in deactivate_content_1
    assert f"{unset_var_name}" in deactivate_content_2

    # Environment names shouldn't appear in the other's scripts
    assert env_name_2 not in activate_content_1
    assert env_name_1 not in activate_content_2
    assert env_name_2 not in deactivate_content_1
    assert env_name_1 not in deactivate_content_2


@pytest.mark.parametrize(
    "shell", (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"])
)
def test_copied_env_uses_correct_path(
    shell,
    install_mockery,
    mock_fetch,
    mock_archive,
    mock_packages,
    mutable_mock_env_path,
    tmp_path,
):
    """Test that when an environment is copied and the copy is activated,
    the environment commands use the copied environment's path, not the original."""

    env_name = f"test_original_{shell}"
    env("create", env_name)
    original_env = ev.read(env_name)

    copy_name = f"test_copy_{shell}"
    managed_env_dir = os.path.dirname(original_env.path)
    shutil.copytree(original_env.path, os.path.join(managed_env_dir, copy_name))

    copied_env = ev.read(copy_name)

    env("activate", f"--{shell}", copy_name)

    activate_path = env_script.path_to_env_script(
        copied_env, shell, script_type="activate", view="default"
    )
    with open(activate_path, "r", encoding="utf-8") as f:
        activate_content = f.read()

    set_cmd_name = "_spack_env_set"
    var_name = "SPACK_ENV"

    assert (
        _get_shell_cmd_invocation(shell, set_cmd_name, var_name, copied_env.path)
        in activate_content
    )
    assert original_env.path not in activate_content

    deactivate_output = env("deactivate", f"--{shell}")
    assert original_env.path not in deactivate_output


@pytest.mark.parametrize(
    "shell", (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"])
)
def test_custom_env_vars_in_activation_script(
    shell, install_mockery, mock_fetch, mock_archive, mock_packages, mutable_mock_env_path
):
    """Test that custom environment variables defined in spack.yaml env_vars section
    are applied when generating environment activation scripts.
    """
    env_name = f"test_env_vars_{shell}"
    env("create", env_name)
    test_env = ev.read(env_name)

    spack_yaml_path = os.path.join(test_env.path, "spack.yaml")

    with open(spack_yaml_path, "r", encoding="utf-8") as f:
        yaml_content = syaml.load(f)

    yaml_content["spack"]["env_vars"] = {}
    yaml_content["spack"]["env_vars"]["set"] = {}
    yaml_content["spack"]["env_vars"]["set"]["MY_SETTING"] = "on"
    yaml_content["spack"]["env_vars"]["set"]["MY_OTHER_VAR"] = "test_value"

    with open(spack_yaml_path, "w", encoding="utf-8") as f:
        syaml.dump(yaml_content, f, default_flow_style=False)

    activate_output = env("activate", f"--{shell}", env_name)

    test_env = ev.read(env_name)

    # Custom env_vars should appear in the activate output (not in cached scripts)
    # They are prefix modifications and use plain shell commands, not cached functions
    if shell == "sh":
        assert "export MY_SETTING=on" in activate_output or "export MY_SETTING='on'" in activate_output
        assert "export MY_OTHER_VAR=test_value" in activate_output or "export MY_OTHER_VAR='test_value'" in activate_output
    elif shell == "csh":
        assert "setenv MY_SETTING on" in activate_output or "setenv MY_SETTING 'on'" in activate_output
        assert "setenv MY_OTHER_VAR test_value" in activate_output or "setenv MY_OTHER_VAR 'test_value'" in activate_output
    elif shell == "fish":
        assert "set -gx MY_SETTING on" in activate_output or "set -gx MY_SETTING 'on'" in activate_output
        assert "set -gx MY_OTHER_VAR test_value" in activate_output or "set -gx MY_OTHER_VAR 'test_value'" in activate_output
    elif shell == "bat":
        assert 'SET "MY_SETTING=on"' in activate_output
        assert 'SET "MY_OTHER_VAR=test_value"' in activate_output
    elif shell == "pwsh":
        assert "$Env:MY_SETTING = 'on'" in activate_output
        assert "$Env:MY_OTHER_VAR = 'test_value'" in activate_output


@pytest.mark.parametrize(
    "shell", (["bat", "pwsh"] if sys.platform == "win32" else ["sh", "csh", "fish"])
)
def test_moved_env_uses_correct_path(
    shell, install_mockery, mock_fetch, mock_archive, mock_packages, mutable_mock_env_path
):
    """Test that when an environment is moved and then activated, the environment commands
    use the new moved path, not the original
    """

    original_env_name = f"test_env_{shell}_original"
    env("create", original_env_name)
    original_env = ev.read(original_env_name)

    original_script_path = env_script.path_to_env_script(
        original_env, shell, script_type="activate", view="default"
    )

    moved_env_name = f"test_env_{shell}"
    env("create", moved_env_name)
    moved_env = ev.read(moved_env_name)

    moved_script_path = env_script.path_to_env_script(
        moved_env, shell, script_type="activate", view="default"
    )

    shutil.copy2(original_script_path, moved_script_path)

    env("activate", f"--{shell}", moved_env_name)

    with open(moved_script_path, "r", encoding="utf-8") as f:
        script_content = f.read()

    assert f"_spack_env_set SPACK_ENV {moved_env.path}\n" in script_content, script_content
    assert f"_spack_env_set SPACK_ENV {original_env.path}\n" not in script_content
