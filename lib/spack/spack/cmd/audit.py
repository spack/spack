# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import argparse
import warnings

import spack.audit
import spack.caches
import spack.config
import spack.llnl.util.tty as tty
import spack.llnl.util.tty.colify
import spack.llnl.util.tty.color as cl
import spack.repo

description = "audit configuration files, packages, etc."
section = "packaging"
level = "short"


def setup_parser(subparser: argparse.ArgumentParser) -> None:
    # Top level flags, valid for every audit class
    sp = subparser.add_subparsers(metavar="SUBCOMMAND", dest="subcommand")

    # Audit configuration files
    configs_parser = sp.add_parser("configs", help="audit configuration files")

    # Audit package recipes
    external_parser = sp.add_parser("externals", help="check external detection in packages")
    external_parser.add_argument(
        "--list",
        action="store_true",
        dest="list_externals",
        help="if passed, list which packages have detection tests",
    )

    # Https and other linting
    https_parser = sp.add_parser("packages-https", help="check https in packages")
    https_parser.add_argument(
        "--all", action="store_true", default=False, dest="check_all", help="audit all packages"
    )

    # Audit package recipes
    pkg_parser = sp.add_parser("packages", help="audit package recipes")

    for group in [pkg_parser, https_parser, external_parser]:
        group.add_argument(
            "name",
            metavar="PKG",
            nargs="*",
            help="package to be analyzed (if none all packages will be processed)",
        )

    for group_name, group_parser in (("configs", configs_parser), ("packages", pkg_parser)):
        group_parser.add_argument(
            "--skip",
            action="append",
            default=[],
            choices=spack.audit.check_ids(group_name),
            metavar="ID",
            help="do not run the check with this ID, as shown by ``spack audit list`` "
            "(can be repeated)",
        )

    # List all checks
    sp.add_parser("list", help="list available checks and exits")


def configs(parser, args):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        reports = spack.audit.run_group(args.subcommand, skip=args.skip)
        _process_reports(reports)


def _ensure_repos_are_valid() -> None:
    """Exit with an error if any configured package repository cannot be constructed."""
    descriptors = spack.repo.RepoDescriptors.from_config(
        spack.repo.package_repository_lock(), spack.config.CONFIG
    )
    _, errors = descriptors.construct(cache=spack.caches.MISC_CACHE)
    if errors:
        details = "\n".join(f"  {path}: {error}" for path, error in errors.items())
        tty.die(f"cannot audit packages, some repositories could not be constructed:\n{details}")


def packages(parser, args):
    pkgs = args.name or spack.repo.PATH.all_package_names()
    reports = spack.audit.run_group(args.subcommand, skip=args.skip, pkgs=pkgs)
    _process_reports(reports)


def packages_https(parser, args):
    # Since packages takes a long time, --all is required without name
    if not args.check_all and not args.name:
        args.subparser.error("please specify one or more packages to audit, or --all")

    pkgs = args.name or spack.repo.PATH.all_package_names()
    reports = spack.audit.run_group(args.subcommand, pkgs=pkgs)
    _process_reports(reports)


def externals(parser, args):
    if args.list_externals:
        msg = "@*{The following packages have detection tests:}"
        tty.msg(cl.colorize(msg))
        spack.llnl.util.tty.colify.colify(spack.audit.packages_with_detection_tests(), indent=2)
        return

    pkgs = args.name or spack.repo.PATH.all_package_names()
    reports = spack.audit.run_group(args.subcommand, pkgs=pkgs, debug_log=tty.debug)
    _process_reports(reports)


def list(parser, args):
    for subcommand, check_tags in spack.audit.GROUPS.items():
        print(cl.colorize("@*b{" + subcommand + "}:"))
        for tag in check_tags:
            audit_obj = spack.audit.CALLBACKS[tag]
            print("  " + audit_obj.description)
            for check in audit_obj.callbacks:
                details = f": {check.function.__doc__}" if args.verbose else ""
                print(f"    {check.id}{details}")
            if args.verbose:
                print()
        print()


def audit(parser, args):
    subcommands = {
        "configs": configs,
        "externals": externals,
        "packages": packages,
        "packages-https": packages_https,
        "list": list,
    }
    if args.subcommand not in ("configs", "list"):
        _ensure_repos_are_valid()
    subcommands[args.subcommand](parser, args)


def _process_reports(reports) -> None:
    for tag, errors, skipped in reports:
        suffix = f" (skipped: {', '.join(skipped)})" if skipped else ""
        if errors:
            status = f"{len(errors)} issue{'' if len(errors) == 1 else 's'} found"
            print(cl.colorize(f"{tag}: @*r{{{status}}}{suffix}"))
            numdigits = len(str(len(errors)))
            for idx, error in enumerate(errors):
                print(f"{idx + 1:>{numdigits}}. {error}")
        elif len(skipped) == len(spack.audit.CALLBACKS[tag]):
            print(cl.colorize(f"{tag}: @*y{{skipped}}"))
        else:
            print(cl.colorize(f"{tag}: @*g{{passed}}{suffix}"))

    if any(errors for _, errors, _ in reports):
        raise SystemExit(1)
