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
from spack.active_environment import active_environment
from spack.cmd.common import arguments

description = "add package to the user environment"
section = "user environment"
level = "short"


def setup_parser(subparser: argparse.ArgumentParser) -> None:
    """Parser is only constructed so that this prints a nice help
    message with -h."""
    arguments.add_common_arguments(subparser, ["constraint"])

    shells = subparser.add_mutually_exclusive_group()
    shells.add_argument(
        "--sh",
        action="store_const",
        dest="shell",
        const="sh",
        help="print sh commands to load the package",
    )
    shells.add_argument(
        "--csh",
        action="store_const",
        dest="shell",
        const="csh",
        help="print csh commands to load the package",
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
        "--first",
        action="store_true",
        default=False,
        dest="load_first",
        help="load the first match if multiple packages match the spec",
    )

    subparser.add_argument(
        "--list",
        action="store_true",
        default=False,
        help="show loaded packages: same as ``spack find --loaded``",
    )

    subparser.add_argument(
        "--fresh",
        action="store_true",
        default=False,
        help="bypass the cached script and repo and generate environment modifications",
    )


def load(parser, args):
    if args.list:
        results = spack.cmd.filter_loaded_specs(args.specs())
        if sys.stdout.isatty():
            spack.cmd.print_how_many_pkgs(results, "loaded")
        spack.cmd.display_specs(results)
        return

    constraint_specs = spack.cmd.parse_specs(args.constraint)
    specs = [
        spack.cmd.disambiguate_spec(spec, active_environment(), first=args.load_first)
        for spec in constraint_specs
    ]

    shell = args.shell

    if not shell:
        specs_str = " ".join(str(s) for s in constraint_specs) or "SPECS"
        spack.cmd.common.shell_init_instructions(
            "spack load", f"    eval `spack load {{sh_arg}} {specs_str}`"
        )
        return 1

    for spec in specs:
        commands = ""

        if args.fresh or spec.external:
            commands, _ = spec_script.get_environment_modifications(spec, shell, use_cache=False)
        else:
            load_script_path = spec_script.path_to_load_shell_script(spec, shell)

            if not os.path.exists(load_script_path):
                spack_dir = spack.store.STORE.layout.metadata_path(spec)

                try:
                    # Try to get cached repo if it exists
                    cached_repo = spec_script.make_repo_path(spack_dir)
                    load_mods, _ = spec_script.get_environment_modifications(
                        spec, shell, cached_repo, use_cache=True
                    )
                except Exception as err:
                    tty.die(f"Error generating environment modifications for {spec}:\n{err}")

                try:
                    # Will only write the load script if it doesn't exist
                    spec_script.write_script(load_script_path, load_mods, shell)
                    commands = spec_script.source_script(load_script_path, shell)
                except Exception as err:
                    tty.debug(f"Could not write load script, using fallback \n{err}")
                    commands = load_mods
            else:
                commands = spec_script.source_script(load_script_path, shell)

        sys.stdout.write(commands)

    all_prefix_mods = uenv.prefix_inspections_environment_modifications(specs)
    prefix_commands = (
        all_prefix_mods.shell_modifications(shell, cache=False) if all_prefix_mods else ""
    )
    sys.stdout.write(prefix_commands)
