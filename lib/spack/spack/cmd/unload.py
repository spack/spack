# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import argparse
import os
import sys

import spack.cmd
import spack.cmd.common
import spack.hooks.generate_spec_scripts as spec_script
import spack.store
import spack.user_environment as uenv
import spack.util.tty as tty
from spack.cmd.common import arguments

description = "remove package from the user environment"
section = "user environment"
level = "short"


def setup_parser(subparser: argparse.ArgumentParser) -> None:
    """Parser is only constructed so that this prints a nice help
    message with -h."""
    arguments.add_common_arguments(subparser, ["installed_specs"])

    shells = subparser.add_mutually_exclusive_group()
    shells.add_argument(
        "--sh",
        action="store_const",
        dest="shell",
        const="sh",
        help="print sh commands to activate the environment",
    )
    shells.add_argument(
        "--csh",
        action="store_const",
        dest="shell",
        const="csh",
        help="print csh commands to activate the environment",
    )
    shells.add_argument(
        "--fish",
        action="store_const",
        dest="shell",
        const="fish",
        help="print fish commands to load the package",
    )
    shells.add_argument(
        "--bat",
        action="store_const",
        dest="shell",
        const="bat",
        help="print bat commands to load the package",
    )
    shells.add_argument(
        "--pwsh",
        action="store_const",
        dest="shell",
        const="pwsh",
        help="print pwsh commands to load the package",
    )

    subparser.add_argument(
        "-a", "--all", action="store_true", help="unload all loaded Spack packages"
    )

    subparser.add_argument(
        "--fresh",
        action="store_true",
        default=False,
        help="bypass the cached script and repo and generate environment modifications",
    )


def unload(parser, args):
    """unload spack packages from the user environment"""
    if args.specs and args.all:
        args.subparser.error(
            "cannot specify specs on command line when unloading all specs with '--all'"
        )

    hashes = os.environ.get(uenv.spack_loaded_hashes_var, "").split(os.pathsep)
    if args.specs:
        specs = [
            spack.cmd.disambiguate_spec_from_hashes(spec, hashes)
            for spec in spack.cmd.parse_specs(args.specs)
        ]
    else:
        specs = spack.store.STORE.db.query(hashes=hashes)

    shell = args.shell if args.shell else os.environ.get("SPACK_SHELL")

    if not shell:
        specs_str = " ".join(args.specs) or "SPECS"

        spack.cmd.common.shell_init_instructions(
            "spack unload", "    eval `spack unload {sh_arg}` %s" % specs_str
        )
        return 1

    for spec in specs:
        commands = ""

        if args.fresh or spec.external:
            _, commands = spec_script.get_environment_modifications(spec, shell, use_cache=False)
        else:
            unload_script_path = spec_script.path_to_unload_shell_script(spec, shell)

            if not os.path.exists(unload_script_path):
                spack_dir = spack.store.STORE.layout.metadata_path(spec)

                try:
                    # Try to get cached repo if it exists
                    cached_repo = spec_script.make_repo_path(spack_dir)
                    _, unload_mods = spec_script.get_environment_modifications(
                        spec, shell, cached_repo, use_cache=True
                    )
                except Exception as err:
                    tty.die(f"Error generating environment modifications for {spec}:\n{err}")

                try:
                    # Will only write the load script if it doesn't exist
                    spec_script.write_script(unload_script_path, unload_mods, shell)
                    commands = spec_script.source_script(unload_script_path, shell)
                except Exception as err:
                    tty.debug(f"Could not write load script, using fallback \n{err}")
                    commands = unload_mods
            else:
                commands = spec_script.source_script(unload_script_path, shell)

        sys.stdout.write(commands)

    all_prefix_mods = uenv.prefix_inspections_environment_modifications(specs).reversed()
    prefix_commands = (
        all_prefix_mods.shell_modifications(shell, cache=False) if all_prefix_mods else ""
    )
    sys.stdout.write(prefix_commands)
