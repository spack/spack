# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os
import textwrap
from typing import Optional, Tuple

import spack.config
import spack.repo
import spack.schema.environment
import spack.store
from spack.util import tty
from spack.util.environment import EnvironmentModifications, ShellCmdString
from spack.util.tty.color import colorize


def _make_spack_prompt(shell: str, prompt: str, use_cache: bool) -> str:
    shell_cmd = ShellCmdString(shell)
    cmds = ""
    if shell == "csh":
        # TODO: figure out how to make color work for csh
        cmds += "if (! $?SPACK_OLD_PROMPT ) "
        if use_cache:
            cmds += shell_cmd.spack_set("SPACK_OLD_PROMPT", prompt)
            cmds += shell_cmd.spack_set("prompt", f"{prompt} $prompt")
        else:
            cmds += shell_cmd.set("SPACK_OLD_PROMPT", prompt)
            cmds += shell_cmd.set("prompt", f"{prompt} $prompt")
    elif shell == "fish":
        # NOTE: We're not changing the fish_prompt function (which is fish's
        # solution to the PS1 variable) here. This is a bit fiddly, and easy to
        # screw up => spend time reasearching a solution. Feedback welcome.
        return ""
    elif shell == "bat":
        # TODO: Color
        old_prompt = os.environ.get("SPACK_OLD_PROMPT")
        if not old_prompt:
            old_prompt = os.environ.get("PROMPT")
        if use_cache:
            cmds += shell_cmd.spack_set("SPACK_OLD_PROMPT", str(old_prompt))
            cmds += shell_cmd.spack_set("PROMPT", f"{prompt} $P$G")
        else:
            cmds += shell_cmd.set("SPACK_OLD_PROMPT", str(old_prompt))
            cmds += shell_cmd.set("PROMPT", f"{prompt} $P$G")
    elif shell == "pwsh":
        cmds += (
            "function global:prompt { $pth = $(Convert-Path $(Get-Location))"
            ' | Split-Path -leaf; if(!"$Env:SPACK_OLD_PROMPT") '
            '{$Env:SPACK_OLD_PROMPT="[spack] PS $pth>"}; '
            f'"{prompt} PS $pth>"}}\n'
        )
    else:
        bash_color_prompt = colorize(f"@G{{{prompt}}}", color=True, enclose=True)
        zsh_color_prompt = colorize(f"@G{{{prompt}}}", color=True, enclose=False, zsh=True)
        cmds += textwrap.dedent(
            rf"""
                if [ -z ${{SPACK_OLD_PS1+x}} ]; then
                    if [ -z ${{PS1+x}} ]; then
                        PS1='$$$$';
                    fi;
                    export SPACK_OLD_PS1="${{PS1}}";
                fi;
                if [ -n "${{TERM:-}}" ] && [ "${{TERM#*color}}" != "${{TERM}}" ] && \
                    [ -n "${{BASH:-}}" ];
                then
                    export PS1="{bash_color_prompt} ${{PS1}}";
                elif [ -n "${{TERM:-}}" ] && [ "${{TERM#*color}}" != "${{TERM}}" ] && \
                        [ -n "${{ZSH_NAME:-}}" ];
                then
                    export PS1="{zsh_color_prompt} ${{PS1}}";
                else
                    export PS1="{prompt} ${{PS1}}";
                fi
                """
        ).strip("\n")
    return cmds


def activate_commands(env, shell, use_cache: bool, view: Optional[str] = None):
    # Construct the commands to run
    shell_cmd = ShellCmdString(shell)
    if use_cache:
        cmds = shell_cmd.spack_set("SPACK_ENV", env.path)
    else:
        cmds = shell_cmd.set("SPACK_ENV", env.path)

    if view:
        if use_cache:
            cmds += shell_cmd.spack_set("SPACK_ENV_VIEW", view)
        else:
            cmds += shell_cmd.set("SPACK_ENV_VIEW", view)
    return cmds


def activate_prompt_cmds(env, shell, prompt, use_cache: bool):
    short_name = env.name
    if short_name == env.path:
        short_name = os.path.basename(short_name)

    shell_cmd = ShellCmdString(shell)
    if use_cache:
        cmds = shell_cmd.spack_set("VIRTUAL_ENV_PROMPT", short_name)
    else:
        cmds = shell_cmd.set("VIRTUAL_ENV_PROMPT", short_name)

    if prompt:
        cmds += _make_spack_prompt(shell, f"[{short_name}]", use_cache=use_cache)
    return cmds


def deactivate_commands(shell, use_cache: bool):
    shell_cmd = ShellCmdString(shell)
    if use_cache:
        cmds = shell_cmd.spack_unset("SPACK_ENV")
        cmds += shell_cmd.spack_unset("SPACK_ENV_VIEW")
        cmds += shell_cmd.spack_unset("VIRTUAL_ENV_PROMPT")
    else:
        cmds = shell_cmd.unset("SPACK_ENV")
        cmds += shell_cmd.unset("SPACK_ENV_VIEW")
        cmds += shell_cmd.unset("VIRTUAL_ENV_PROMPT")

    return cmds


def deactivate_prompt_cmds(shell, use_cache: bool):
    shell_cmd = ShellCmdString(shell)
    cmds = ""
    if shell == "csh":
        cmds += (
            "if ( $?SPACK_OLD_PROMPT ) \n"
            '    eval \'set prompt="$SPACK_OLD_PROMPT" &&\n'
            "          unsetenv SPACK_OLD_PROMPT'\n"
        )
    elif shell == "fish":
        #
        # NOTE: Not changing fish_prompt (above) => no need to restore it here.
        #
        return ""
    elif shell == "bat":
        # TODO: despacktivate
        old_prompt = os.environ.get("SPACK_OLD_PROMPT")
        if old_prompt:
            if use_cache:
                cmds += shell_cmd.spack_set("PROMPT", old_prompt)
                cmds += shell_cmd.spack_unset("SPACK_OLD_PROMPT")
            else:
                cmds += shell_cmd.set("PROMPT", old_prompt)
                cmds += shell_cmd.unset("SPACK_OLD_PROMPT")
    elif shell == "pwsh":
        cmds += (
            "function global:prompt { $pth = $(Convert-Path $(Get-Location))"
            ' | Split-Path -leaf; $spack_prompt = "[spack] $pth >"; '
            'if("$Env:SPACK_OLD_PROMPT") {$spack_prompt=$Env:SPACK_OLD_PROMPT};'
            " $spack_prompt}"
        )
    else:
        cmds += (
            textwrap.dedent(
                """
                if [ ! -z ${SPACK_OLD_PS1+x} ]; then
                    if [ "$SPACK_OLD_PS1" = '$$$$' ]; then
                        unset PS1;
                    else
                        export PS1="$SPACK_OLD_PS1";
                    fi;
                    unset SPACK_OLD_PS1;
                fi
            """
            ).strip()
            + "\n"
        )

    return cmds


def unalias_despacktivate_cmds(shell):
    shell_cmd = ShellCmdString(shell)
    return shell_cmd.unalias("despacktivate")


def alias_despacktivate_cmds(shell):
    shell_cmd = ShellCmdString(shell)
    return shell_cmd.alias("despacktivate", "spack env deactivate")


def activate(
    env, view: Optional[str] = "default"
) -> Tuple[EnvironmentModifications, EnvironmentModifications]:
    """Compute environment modifications for activating an environment.

    Arguments:
        env: the environment to activate
        view: generate commands to add runtime environment variables for named view

    Returns:
        spack.util.environment.EnvironmentModifications: Environment variables
        modifications to activate environment."""

    env_mods = EnvironmentModifications()
    env_vars = EnvironmentModifications()
    prefix_mods = EnvironmentModifications()

    #
    # NOTE in the fish-shell: Path variables are a special kind of variable
    # used to support colon-delimited path lists including PATH, CDPATH,
    # MANPATH, PYTHONPATH, etc. All variables that end in PATH (case-sensitive)
    # become PATH variables.
    #

    env_vars_yaml = spack.config.CONFIG.get("env_vars", None)
    if env_vars_yaml:
        env_vars.extend(spack.schema.environment.parse(env_vars_yaml))

    try:
        if view and env.has_view(view):
            with spack.store.STORE.db.read_transaction():
                prefix_mods, spec_mods = env.add_view_to_env(env_mods, view)
                env_mods.extend(spec_mods)
    except (spack.repo.UnknownPackageError, spack.repo.UnknownNamespaceError) as e:
        tty.error(e)
        tty.die(
            "Environment view is broken due to a missing package or repo.\n",
            "  To activate without views enabled, activate with:\n",
            "    spack env activate -V {0}\n".format(env.name),
            "  To remove it and resolve the issue, force concretize with the command:\n",
            "    spack -e {0} concretize --force".format(env.name),
        )

    prefix_mods.extend(env_vars)
    return prefix_mods, env_mods


def validate_view(env, view: Optional[str] = "default") -> None:
    """Validate that an environment's view is accessible.

    This checks if the view can be loaded and prints warnings if packages
    or repos are missing/broken. This is useful when using cached activation
    scripts to ensure the repo context hasn't changed.

    Arguments:
        env: the environment to validate
        view: the view name to validate
    """
    # Call activate() and discard the result to trigger validation and error handling
    _, _ = activate(env, view)


def deactivate(active_env, view) -> Tuple[EnvironmentModifications, EnvironmentModifications]:
    """Deactivate an environment and collect corresponding environment modifications.

    Note: unloads the environment in its current state, not in the state it was
        loaded in, meaning that specs that were removed from the spack environment
        after activation are not unloaded.

    Arguments:
        active_env: the current active environment to deactivate
        view: the name of the view to deactivate

    Returns:
        Environment variables modifications to activate environment.
    """
    env_mods = EnvironmentModifications()
    prefix_mods = EnvironmentModifications()

    if active_env is None:
        return prefix_mods, env_mods

    with active_env.manifest.use_config():
        env_vars_yaml = spack.config.CONFIG.get("env_vars", None)
    if env_vars_yaml:
        prefix_mods.extend(spack.schema.environment.parse(env_vars_yaml).reversed())

    if view:
        try:
            with spack.store.STORE.db.read_transaction():
                prefix_mods, spec_mods = active_env.rm_view_from_env(env_mods, view)
                env_mods.extend(spec_mods)
        except (spack.repo.UnknownPackageError, spack.repo.UnknownNamespaceError) as e:
            tty.warn(e)
            tty.warn(
                "Could not fully deactivate view due to missing package "
                "or repo, shell environment may be corrupt."
            )

    return prefix_mods, env_mods
