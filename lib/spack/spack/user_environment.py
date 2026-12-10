# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os
import re
import shlex
import sys
from typing import List, Optional

import spack.build_environment
import spack.config
import spack.spec
from spack import traverse
from spack.enums import Context
from spack.util import environment

#: Environment variable name Spack uses to track individually loaded packages
spack_loaded_hashes_var = "SPACK_LOADED_HASHES"


def prefix_inspections(platform: str) -> dict:
    """Get list of prefix inspections for platform

    Arguments:
        platform: the name of the platform to consider. The platform determines what environment
            variables Spack will use for some inspections.

    Returns:
        A dictionary mapping subdirectory names to lists of environment variables to modify with
        that directory if it exists.
    """
    inspections = spack.config.CONFIG.get("modules:prefix_inspections")
    if isinstance(inspections, dict):
        return inspections

    inspections = {
        "bin": ["PATH"],
        "man": ["MANPATH"],
        "share/man": ["MANPATH"],
        "share/aclocal": ["ACLOCAL_PATH"],
        "lib/pkgconfig": ["PKG_CONFIG_PATH"],
        "lib64/pkgconfig": ["PKG_CONFIG_PATH"],
        "share/pkgconfig": ["PKG_CONFIG_PATH"],
        "": ["CMAKE_PREFIX_PATH"],
    }

    if platform == "darwin":
        inspections["lib"] = ["DYLD_FALLBACK_LIBRARY_PATH"]
        inspections["lib64"] = ["DYLD_FALLBACK_LIBRARY_PATH"]

    return inspections


def unconditional_environment_modifications(view):
    """List of environment (shell) modifications to be processed for view.

    This list does not depend on the specs in this environment"""
    env = environment.EnvironmentModifications()

    for subdir, vars in prefix_inspections(sys.platform).items():
        full_subdir = os.path.join(view.root, subdir)
        full_subdir = spack.config.canonicalize_path(full_subdir)
        for var in vars:
            env.prepend_path(var, full_subdir)

    return env


def project_env_mods(
    *specs: spack.spec.Spec, view, env: environment.EnvironmentModifications
) -> None:
    """Given a list of environment modifications, project paths changes to the view."""
    prefix_to_prefix = {
        str(s.prefix): view.get_projection_for_spec(s) for s in specs if not s.external
    }
    # Avoid empty regex if all external
    if not prefix_to_prefix:
        return
    prefix_regex = re.compile("|".join(re.escape(p) for p in prefix_to_prefix.keys()))
    for mod in env.env_modifications:
        if isinstance(mod, environment.NameValueModifier):
            mod.value = prefix_regex.sub(lambda m: prefix_to_prefix[m.group(0)], mod.value)


def prefix_inspections_environment_modifications(
    specs: List[spack.spec.Spec], topo_ordered: Optional[List] = None
):
    """Generate environment modifications based on prefix inspections.

    Args:
        specs: List of specs to generate modifications for
        topo_ordered: Optional pre-computed topologically ordered list of specs.
            If not provided, will be computed from specs.

    Returns:
        EnvironmentModifications object containing all prefix inspection modifications
    """
    env = environment.EnvironmentModifications()

    spec_list = (
        topo_ordered
        if topo_ordered
        else list(traverse.traverse_nodes(specs, root=True, deptype=("run", "link"), order="topo"))
    )

    # Static environment changes (prefix inspections)
    for s in reversed(spec_list):
        static = environment.inspect_path(
            s.prefix, prefix_inspections(s.platform), exclude=environment.is_system_path
        )
        env.extend(static)
    return env


def spec_environment_modifications(
    specs: List[spack.spec.Spec],
    view=None,
    set_package_py_globals: bool = True,
    repo=None,
    topo_ordered: Optional[List] = None,
):
    """Generate environment modifications from specs' package.py setup methods.

    Args:
        specs: List of specs to generate modifications for
        view: Optional view to apply projections from
        set_package_py_globals: Whether to set package.py global variables
        repo: Optional cached repository to use
        topo_ordered: Optional pre-computed topologically ordered list of specs.
            If not provided, will be computed from specs.

    Returns:
        EnvironmentModifications object containing all spec modifications
    """
    env_mods = environment.EnvironmentModifications()

    topo_ordered = (
        topo_ordered
        if topo_ordered
        else list(traverse.traverse_nodes(specs, root=True, deptype=("run", "link"), order="topo"))
    )

    # Dynamic environment changes (setup_run_environment etc)
    setup_context = spack.build_environment.SetupContext(*specs, context=Context.RUN)
    if set_package_py_globals:
        setup_context.set_all_package_py_globals()
    env_mods.extend(setup_context.get_env_modifications(cached_repo=repo))

    # Apply view projections if any.
    if view:
        project_env_mods(*topo_ordered, view=view, env=env_mods)

    return env_mods


def environment_modifications_for_specs(
    *specs: spack.spec.Spec, view=None, set_package_py_globals: bool = True, repo=None
):
    """List of environment (shell) modifications to be processed for spec.

    This list is specific to the location of the spec or its projection in
    the view.

    Args:
        specs: spec(s) for which to list the environment modifications
        view: view associated with the spec passed as first argument
        set_package_py_globals: whether or not to set the global variables in the
            package.py files (this may be problematic when using buildcaches that have
            been built on a different but compatible OS)
        repo: optional repo to use when spec is not in builtin repo
    """
    topo_ordered = list(
        traverse.traverse_nodes(specs, root=True, deptype=("run", "link"), order="topo")
    )
    env = prefix_inspections_environment_modifications(
        specs=list(specs), topo_ordered=topo_ordered
    )

    env_mods = spec_environment_modifications(
        list(specs),
        view=view,
        set_package_py_globals=set_package_py_globals,
        repo=repo,
        topo_ordered=topo_ordered,
    )
    env.extend(env_mods)

    return env


def write_shell_script(shell_script_path: str, mods: str, shell: str):
    """Write a shell script with proper header and modifications.

    Args:
        shell_script_path: Path to the shell script
        mods: Shell modifications to write to the script
        shell: Shell type (used to determine comment character)
    """
    from datetime import datetime

    import spack.paths
    import spack.util.filesystem as fs
    import spack.util.tty as tty

    comments = "::" if shell == "bat" else "###"

    try:
        # Ensure directory exists for the script
        os.makedirs(os.path.dirname(shell_script_path), exist_ok=True)

        header = (
            f"{comments} This file is auto-generated by Spack. Do not edit this file directly.\n"
            f"{comments} Generated on: {datetime.now().strftime('%Y-%m-%d')}\n\n"
        )

        # Source helper functions so the script works in environments without Spack setup
        preamble = ""
        if "_spack_env_" in mods:
            if shell == "sh":
                env_mods_path = os.path.join(
                    spack.paths.share_path, "spack", "environment-mods.sh"
                )
                preamble = f". {shlex.quote(env_mods_path)}\n\n"
            elif shell == "csh":
                # Define aliases that call the environment-mods.csh script
                env_mods_path = os.path.join(
                    spack.paths.share_path, "spack", "environment-mods.csh"
                )
                quoted_path = shlex.quote(env_mods_path)
                preamble = (
                    f"alias _spack_env_set 'source {quoted_path} _spack_env_set';\n"
                    f"alias _spack_env_unset 'source {quoted_path} _spack_env_unset';\n"
                    f"alias _spack_env_prepend "
                    f"'source {quoted_path} _spack_env_prepend';\n"
                    f"alias _spack_env_append "
                    f"'source {quoted_path} _spack_env_append';\n"
                    f"alias _spack_env_remove_value "
                    f"'source {quoted_path} _spack_env_remove_value';\n"
                    f"alias _spack_env_remove_first "
                    f"'source {quoted_path} _spack_env_remove_first';\n"
                    f"alias _spack_env_remove_last "
                    f"'source {quoted_path} _spack_env_remove_last';\n"
                    f"alias _spack_env_prune_duplicates "
                    f"'source {quoted_path} _spack_env_prune_duplicates';\n\n"
                )
            elif shell == "fish":
                env_mods_path = os.path.join(
                    spack.paths.share_path, "spack", "environment-mods.fish"
                )
                preamble = f"source {shlex.quote(env_mods_path)}\n\n"
            elif shell == "bat":
                env_mods_path = os.path.join(
                    spack.paths.share_path, "spack", "environment-mods.bat"
                )
                preamble = f"call {shlex.quote(env_mods_path)}\n\n"
            elif shell == "pwsh":
                env_mods_path = os.path.join(
                    spack.paths.share_path, "spack", "environment-mods.ps1"
                )
                preamble = f". {shlex.quote(env_mods_path)}\n\n"

        with fs.write_tmp_and_move(shell_script_path, encoding="utf-8") as f:
            f.write(header)
            f.write(preamble)
            f.write(mods)
    except Exception as e:
        tty.debug(f"Could not write {shell_script_path}: {e}")
        raise
