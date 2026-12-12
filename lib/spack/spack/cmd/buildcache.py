# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import argparse
import contextlib
import enum
import glob
import json
import os
import sys
import tempfile
import warnings
from typing import List, Mapping, Optional, Set, Tuple

import spack.binary_distribution
import spack.cmd
import spack.concretize
import spack.config
import spack.deptypes as dt
import spack.environment as ev
import spack.error
import spack.mirrors.mirror
import spack.modules
import spack.oci.image
import spack.oci.oci
import spack.spec
import spack.stage
import spack.store
import spack.util.parallel
import spack.util.timer as timer_mod
import spack.util.web as web_util
from spack import traverse
from spack.active_environment import active_environment
from spack.cmd import display_specs
from spack.cmd.common import arguments
from spack.spec import Spec, save_dependency_specfiles
from spack.util import tty
from spack.util.environment import EnvironmentModifications
from spack.util.lang import elide_list, stable_partition
from spack.util.string import plural
from spack.util.tty import colify

from ..buildcache_migrate import migrate
from ..buildcache_prune import prune_buildcache
from ..enums import InstallRecordStatus
from ..url_buildcache import (
    SPEC_HASH_RE,
    BuildcacheComponent,
    BuildcacheEntryError,
    MirrorMetadata,
    URLBuildcacheEntry,
    check_mirror_for_layout,
    get_entries_from_cache,
    get_url_buildcache_class,
)

description = "create, download and install binary packages"
section = "packaging"
level = "long"


class ViewUpdateMode(enum.Enum):
    CREATE = enum.auto()
    OVERWRITE = enum.auto()
    APPEND = enum.auto()


def setup_parser(subparser: argparse.ArgumentParser):
    setattr(setup_parser, "parser", subparser)
    subparsers = subparser.add_subparsers(help="buildcache sub-commands")

    push = subparsers.add_parser("push", aliases=["create"], help=push_fn.__doc__)
    push.add_argument("-f", "--force", action="store_true", help="overwrite tarball if it exists")
    push_sign = push.add_mutually_exclusive_group(required=False)
    push_sign.add_argument(
        "--unsigned",
        "-u",
        action="store_false",
        dest="signed",
        default=None,
        help="push unsigned buildcache tarballs",
    )
    push_sign.add_argument(
        "--signed",
        action="store_true",
        dest="signed",
        default=None,
        help="push signed buildcache tarballs",
    )
    push_sign.add_argument(
        "--key", "-k", metavar="key", type=str, default=None, help="key for signing"
    )
    push.add_argument(
        "mirror", type=arguments.mirror_name_or_url, help="mirror name, path, or URL"
    )
    push.add_argument(
        "--update-index",
        "--rebuild-index",
        action="store_true",
        default=False,
        help="regenerate buildcache index after building package(s)",
    )
    push.add_argument(
        "--only",
        default="package,dependencies",
        dest="things_to_install",
        choices=["package", "dependencies"],
        help="select the buildcache mode. "
        "The default is to build a cache for the package along with all its dependencies. "
        "Alternatively, one can decide to build a cache for only the package or only the "
        "dependencies",
    )
    with_or_without_build_deps = push.add_mutually_exclusive_group()
    with_or_without_build_deps.add_argument(
        "--with-build-dependencies",
        action="store_true",
        help="include build dependencies in the buildcache",
    )
    with_or_without_build_deps.add_argument(
        "--without-build-dependencies",
        action="store_true",
        help="exclude build dependencies from the buildcache",
    )
    push.add_argument(
        "--fail-fast",
        action="store_true",
        help="stop pushing on first failure (default is best effort)",
    )
    push.add_argument(
        "--allow-missing",
        action="store_true",
        help="allow not installed specs to continue without failure (default fails on missing "
        "specs)",
    )
    push.add_argument(
        "--base-image", default=None, help="specify the base image for the buildcache"
    )
    push.add_argument(
        "--tag",
        "-t",
        default=None,
        help="when pushing to an OCI registry, tag an image containing all root specs and their "
        "runtime dependencies",
    )
    push.add_argument(
        "--env-view",
        action="store_true",
        help="with --tag, add the default view of the active environment as a layer on top of "
        "the image, and set the image's environment variables from it (this is the environment "
        "view, not a build cache index view)",
    )
    push.add_argument(
        "--private",
        action="store_true",
        help="for a private mirror, include non-redistributable packages",
    )
    push.add_argument(
        "--group",
        action="append",
        default=None,
        dest="groups",
        metavar="GROUP",
        help="push only specs from the given environment group "
        "(can be specified multiple times, requires an active environment)",
    )
    arguments.add_common_arguments(push, ["specs", "jobs"])
    push.set_defaults(func=push_fn, subparser=push)

    install = subparsers.add_parser("install", help=install_fn.__doc__)
    install.add_argument(
        "-f", "--force", action="store_true", help="overwrite install directory if it exists"
    )
    install.add_argument(
        "-m", "--multiple", action="store_true", help="allow all matching packages"
    )
    install.add_argument(
        "-u",
        "--unsigned",
        action="store_true",
        help="install unsigned buildcache tarballs for testing",
    )
    install.add_argument(
        "-o",
        "--otherarch",
        action="store_true",
        help="install specs from other architectures instead of default platform and OS",
    )

    arguments.add_common_arguments(install, ["specs"])
    install.set_defaults(func=install_fn, subparser=install)

    listcache = subparsers.add_parser("list", help=list_fn.__doc__)
    arguments.add_common_arguments(listcache, ["long", "very_long", "namespaces"])
    listcache.add_argument(
        "-v",
        "--variants",
        action="store_true",
        dest="variants",
        help="show variants in output (can be long)",
    )
    listcache.add_argument(
        "-a",
        "--allarch",
        action="store_true",
        help="list specs for all available architectures instead of default platform and OS",
    )
    arguments.add_common_arguments(listcache, ["specs"])
    listcache.set_defaults(func=list_fn, subparser=listcache)

    keys = subparsers.add_parser("keys", help=keys_fn.__doc__)
    keys.add_argument(
        "-i", "--install", action="store_true", help="install Keys pulled from mirror"
    )
    keys.add_argument("-t", "--trust", action="store_true", help="trust all downloaded keys")
    keys.add_argument("-f", "--force", action="store_true", help="force new download of keys")
    arguments.add_common_arguments(keys, ["yes_to_all"])
    keys.add_argument(
        "mirrors",
        nargs=argparse.REMAINDER,
        type=arguments.mirror_name_or_url,
        help="mirror name, path, or URL",
    )
    keys.set_defaults(func=keys_fn, subparser=keys)

    # Check if binaries need to be rebuilt on remote mirror
    check = subparsers.add_parser("check", help=check_fn.__doc__)
    check.add_argument(
        "-m",
        "--mirror-url",
        default=None,
        help="override any configured mirrors with this mirror URL",
    )

    check.add_argument(
        "-o", "--output-file", default=None, help="file where rebuild info should be written"
    )

    # used to construct scope arguments below
    check.add_argument(
        "--scope",
        action=arguments.ConfigScope,
        type=arguments.config_scope_readable_validator,
        default=lambda: spack.config.CONFIG.default_modify_scope(),
        help="configuration scope containing mirrors to check",
    )

    arguments.add_common_arguments(check, ["specs"])

    check.set_defaults(func=check_fn, subparser=check)

    # Download tarball and specfile
    download = subparsers.add_parser("download", help=download_fn.__doc__)
    download.add_argument("-s", "--spec", help="download built tarball for spec from mirror")
    download.add_argument(
        "-p",
        "--path",
        required=True,
        default=None,
        help="path to directory where tarball should be downloaded",
    )
    download.set_defaults(func=download_fn, subparser=download)

    prune = subparsers.add_parser("prune", help=prune_fn.__doc__)
    prune.add_argument(
        "mirror", type=arguments.mirror_name_or_url, help="mirror name, path, or URL"
    )
    prune.add_argument(
        "-k",
        "--keeplist",
        default=None,
        help="file containing newline-delimited list of package hashes to keep (optional)",
    )
    prune.add_argument(
        "--dry-run",
        action="store_true",
        help="do not actually delete anything from the buildcache, but log what would be deleted",
    )
    prune.set_defaults(func=prune_fn, subparser=prune)

    # Given the root spec, save the yaml of the dependent spec to a file
    savespecfile = subparsers.add_parser("save-specfile", help=save_specfile_fn.__doc__)
    savespecfile_spec_or_specfile = savespecfile.add_mutually_exclusive_group(required=True)
    savespecfile_spec_or_specfile.add_argument("--root-spec", help="root spec of dependent spec")
    savespecfile.add_argument(
        "-s",
        "--specs",
        required=True,
        help="list of dependent specs for which saved yaml is desired",
    )
    savespecfile.add_argument(
        "--specfile-dir", required=True, help="path to directory where spec yamls should be saved"
    )
    savespecfile.set_defaults(func=save_specfile_fn, subparser=savespecfile)

    # Sync buildcache entries from one mirror to another
    sync = subparsers.add_parser("sync", help=sync_fn.__doc__)

    sync_manifest_source = sync.add_argument_group(
        "Manifest Source",
        "Specify a list of build cache objects to sync using manifest file(s)."
        'This option takes the place of the "source mirror" for synchronization'
        'and optionally takes a "destination mirror" ',
    )
    sync_manifest_source.add_argument(
        "--manifest-glob", help="a quoted glob pattern identifying CI rebuild manifest files"
    )
    sync_source_mirror = sync.add_argument_group(
        "Named Source",
        "Specify a single registered source mirror to synchronize from. This option requires"
        "the specification of a destination mirror.",
    )
    sync_source_mirror.add_argument(
        "src_mirror",
        metavar="source mirror",
        nargs="?",
        type=arguments.mirror_name_or_url,
        help="source mirror name, path, or URL",
    )

    sync.add_argument(
        "dest_mirror",
        metavar="destination mirror",
        nargs="?",
        type=arguments.mirror_name_or_url,
        help="destination mirror name, path, or URL",
    )

    sync.set_defaults(func=sync_fn, subparser=sync)

    # Check the validity of a buildcache
    check_index = subparsers.add_parser("check-index", help=check_index_fn.__doc__)
    check_index.add_argument(
        "--verify",
        nargs="+",
        choices=["exists", "manifests", "blobs", "all"],
        default=["exists"],
        help="List of items to verify along along with the index.",
    )
    check_index.add_argument(
        "--name", "-n", action="store", help="Name of the view index to check"
    )
    check_index.add_argument(
        "--output", "-o", action="store", help="File to write check details to"
    )
    check_index.add_argument(
        "mirror", type=arguments.mirror_name_or_url, help="mirror name, path, or URL"
    )
    check_index.set_defaults(func=check_index_fn, subparser=check_index)

    # Update buildcache index without copying any additional packages
    update_index = subparsers.add_parser(
        "update-index", aliases=["rebuild-index"], help=update_index_fn.__doc__
    )
    update_index.add_argument(
        "mirror", type=arguments.mirror_name_or_url, help="destination mirror name, path, or URL"
    )
    update_index_view_args = update_index.add_argument_group("view arguments")
    update_index_view_args.add_argument(
        "sources", nargs="*", help="List of environments names or paths"
    )
    update_index_view_args.add_argument(
        "--name", "-n", action="store", help="Name of the view index to update"
    )
    update_index_view_args.add_argument(
        "--hashes-file",
        metavar="FILE",
        help="read the view's spec hashes, dependencies included, from FILE, one per line, "
        "instead of from environments (cannot be combined with them)",
    )
    update_index_view_mode_args = update_index_view_args.add_mutually_exclusive_group(
        required=False
    )
    update_index_view_mode_args.add_argument(
        "--append",
        "-a",
        action="store_true",
        help="Append the listed specs to the current view index if it already exists. "
        "This operation does not guarantee atomic write and should be run with care.",
    )
    update_index_view_mode_args.add_argument(
        "--force",
        "-f",
        action="store_true",
        help="If a view index already exists, overwrite it and "
        "suppress warnings (this is the default for non-view indices)",
    )
    update_index.add_argument(
        "-k",
        "--keys",
        default=False,
        action="store_true",
        help="if provided, key index will be updated as well as package index",
    )
    arguments.add_common_arguments(update_index, ["yes_to_all"])
    update_index.set_defaults(func=update_index_fn, subparser=update_index)

    # Migrate a buildcache from layout_version 2 to version 3
    migrate = subparsers.add_parser("migrate", help=migrate_fn.__doc__)
    migrate.add_argument("mirror", type=arguments.mirror_name, help="name of a configured mirror")
    migrate.add_argument(
        "-u",
        "--unsigned",
        default=False,
        action="store_true",
        help="Ignore signatures and do not resign, default is False",
    )
    migrate.add_argument(
        "-d",
        "--delete-existing",
        default=False,
        action="store_true",
        help="Delete the previous layout, the default is to keep it.",
    )
    arguments.add_common_arguments(migrate, ["yes_to_all"])
    # TODO: add -y argument to prompt if user really means to delete existing
    migrate.set_defaults(func=migrate_fn, subparser=migrate)


def _matching_specs(specs: List[Spec]) -> List[Spec]:
    """Disambiguate specs and return a list of matching specs"""
    return [
        spack.cmd.disambiguate_spec(s, active_environment(), installed=InstallRecordStatus.ANY)
        for s in specs
    ]


def _format_spec(spec: Spec) -> str:
    return spec.cformat("{name}{@version}{/hash:7}")


def _skip_no_redistribute_for_public(specs: List[Spec]) -> List[Spec]:
    remaining_specs: List[Spec] = []
    removed_specs: List[Spec] = []
    for spec in specs:
        if spec.package.redistribute_binary:
            remaining_specs.append(spec)
        else:
            removed_specs.append(spec)
    if removed_specs:
        colified_output = colify.colified([s.name for s in removed_specs], indent=4)
        tty.warn(
            "The following specs will not be added to the binary cache"
            " because they cannot be redistributed:\n"
            f"{colified_output}\n"
            "You can use `--private` to include them."
        )
    return remaining_specs


def _filter_specs_for_push(specs: List[Spec], mirror: spack.mirrors.mirror.Mirror) -> List[Spec]:
    """Filter specs based on mirror include/exclude buildcache patterns."""
    remaining_specs: List[Spec] = []
    removed_specs: List[Spec] = []

    for spec in specs:
        if mirror.matches_binary(spec, direction="push"):
            remaining_specs.append(spec)
        else:
            removed_specs.append(spec)

    if removed_specs:
        colified_output = colify.colified([s.name for s in removed_specs], indent=4)
        tty.debug(
            "The following specs will not be pushed to the binary cache"
            " because they do not match the mirror's include/exclude filters:\n"
            f"{colified_output}"
        )
    return remaining_specs


class PackagesAreNotInstalledError(spack.error.SpackError):
    """Raised when a list of specs is not installed but picked to be packaged."""

    def __init__(self, specs: List[Spec]):
        super().__init__(
            "Cannot push non-installed packages",
            ", ".join(elide_list([_format_spec(s) for s in specs], 5)),
        )


class PackageNotInstalledError(spack.error.SpackError):
    """Raised when a spec is not installed but picked to be packaged."""


def _specs_to_be_packaged(
    requested: List[Spec], things_to_install: str, build_deps: bool
) -> List[Spec]:
    """Collect all non-external with or without roots and dependencies"""
    if "dependencies" not in things_to_install:
        deptype = dt.NONE
    elif build_deps:
        deptype = dt.ALL
    else:
        deptype = dt.RUN | dt.LINK | dt.TEST
    if "package" not in things_to_install:
        # `--only dependencies` means that the requested specs are the root's direct dependencies
        requested = [d for s in requested for d in s.dependencies(deptype=deptype)]
    specs = [
        s
        for s in traverse.traverse_nodes(
            requested, deptype=deptype, order="breadth", key=traverse.by_dag_hash
        )
        if not s.external
    ]
    specs.reverse()
    return specs


def push_fn(args):
    """create a binary package and push it to a mirror"""
    if args.specs and args.groups:
        args.subparser.error("--group and explicit specs are mutually exclusive")

    if args.env_view:
        if not args.tag:
            args.subparser.error("--env-view requires --tag")
        if args.specs or args.groups:
            args.subparser.error("--env-view cannot be combined with --group or explicit specs")
        if not spack.cmd.require_active_env(args.subparser).has_view(ev.default_view_name):
            tty.die("--env-view requires an environment with a default view")

    if args.groups:
        env = spack.cmd.require_active_env(args.subparser)
        available_groups = env.manifest.groups()
        if any(g not in available_groups for g in args.groups):
            tty.die(
                f"Some of the groups do not exist in the environment. "
                f"Available groups are: {', '.join(sorted(available_groups))}"
            )

        installable = {s.dag_hash() for s in env.installable_roots()}
        roots = [
            c
            for g in args.groups
            for _, c in env.concretized_specs_by(group=g)
            if c.dag_hash() in installable
        ]
    elif args.specs:
        roots = _matching_specs(spack.cmd.parse_specs(args.specs))
    else:
        roots = spack.cmd.require_active_env(args.subparser).installable_roots()

    mirror = args.mirror
    assert isinstance(mirror, spack.mirrors.mirror.Mirror)

    push_url = mirror.push_url

    # When neither --signed, --unsigned nor --key are specified, use the mirror's default.
    if args.signed is None and not args.key:
        unsigned = not mirror.signed
    else:
        unsigned = not (args.key or args.signed)

    # For OCI images, we require dependencies to be pushed for now.
    if spack.oci.image.is_oci_url(mirror.push_url) and not unsigned:
        tty.warn(
            "Code signing is currently not supported for OCI images. "
            "Use --unsigned to silence this warning."
        )
        unsigned = True

    # Select a signing key, or None if unsigned.
    signing_key = (
        None if unsigned else (args.key or spack.binary_distribution.select_signing_key())
    )

    specs = _specs_to_be_packaged(
        roots,
        things_to_install=args.things_to_install,
        build_deps=args.with_build_dependencies or not args.without_build_dependencies,
    )

    if not args.private:
        specs = _skip_no_redistribute_for_public(specs)

    specs = _filter_specs_for_push(specs, mirror)

    if len(specs) > 1:
        tty.info(f"Selected {len(specs)} specs to push to {push_url}")

    # Pushing not installed specs is an error. Either fail fast or populate the error list and
    # push installed package in best effort mode.
    failed: List[Tuple[Spec, BaseException]] = []
    with spack.store.STORE.db.read_transaction():
        if any(not spack.store.STORE.db.installed(s) for s in specs):
            specs, not_installed = stable_partition(
                specs, lambda s: spack.store.STORE.db.installed(s)
            )
            if args.fail_fast and not args.allow_missing:
                raise PackagesAreNotInstalledError(not_installed)
            elif args.allow_missing:
                tty.warn(
                    f"The following {len(not_installed)} specs are not installed and will be "
                    "skipped: \n"
                    + "\n".join(elide_list([f"    {_format_spec(s)}" for s in not_installed], 5))
                )
            else:
                failed.extend(
                    (s, PackageNotInstalledError("package not installed")) for s in not_installed
                )

    # Warn about possible old binary mirror layout
    if not spack.oci.image.is_oci_url(mirror.push_url):
        check_mirror_for_layout(mirror)

    # Bring the view up to date before uploading anything, so that problems with it show up early.
    env_view_root, env_modifications = None, None
    if args.env_view:
        env = spack.cmd.require_active_env(args.subparser)
        view = env.default_view
        view.regenerate(env)
        env_view_root = view.root
        env_modifications = env.add_view_to_env(EnvironmentModifications(), ev.default_view_name)

    with spack.binary_distribution.make_uploader(
        mirror=mirror,
        force=args.force,
        update_index=args.update_index,
        signing_key=signing_key,
        base_image=args.base_image,
    ) as uploader:
        skipped, upload_errors = uploader.push(specs=specs, config=spack.config.CONFIG)
        failed.extend(upload_errors)

        if skipped:
            if len(specs) == 1:
                tty.info("The spec is already in the buildcache. Use --force to overwrite it.")
            elif len(skipped) == len(specs):
                tty.info("All specs are already in the buildcache. Use --force to overwrite them.")
            else:
                tty.info(
                    "The following {} specs were skipped as they already exist in the "
                    "buildcache:\n"
                    "    {}\n"
                    "    Use --force to overwrite them.".format(
                        len(skipped), ", ".join(elide_list([_format_spec(s) for s in skipped], 5))
                    )
                )

        if failed:
            if len(failed) == 1:
                raise failed[0][1]

            raise spack.error.SpackError(
                f"The following {len(failed)} errors occurred while pushing specs to the "
                "buildcache",
                "\n".join(
                    elide_list(
                        [
                            f"    {_format_spec(spec)}: {e.__class__.__name__}: {e}"
                            for spec, e in failed
                        ],
                        5,
                    )
                ),
            )

        # Finally tag all roots as a single image if requested.
        if args.tag:
            uploader.tag(
                args.tag, roots, env_view_root=env_view_root, env_modifications=env_modifications
            )


def install_fn(args):
    """install from a binary package"""
    if not args.specs:
        args.subparser.error("a spec argument is required to install from a buildcache")

    query = spack.binary_distribution.BinaryCacheQuery(
        all_architectures=args.otherarch, config=spack.config.CONFIG
    )
    matches = spack.store.find(args.specs, multiple=args.multiple, query_fn=query)
    if matches:
        # Fail before extracting anything if the database cannot be modified.
        spack.store.STORE.db.ensure_latest_db_version()
    installed: List[Spec] = []
    try:
        for match in matches:
            for node in match.traverse(root=True, order="post", deptype=("link", "run")):
                if spack.binary_distribution.install_root_node(
                    node, unsigned=args.unsigned, force=args.force
                ):
                    installed.append(node)
    finally:
        spack.modules.write_module_files(installed)


def list_fn(args):
    """list binary packages available from mirrors"""
    try:
        specs = spack.binary_distribution.update_cache_and_get_specs(config=spack.config.CONFIG)
    except spack.binary_distribution.FetchCacheError as e:
        tty.die(e)

    if not args.allarch:
        arch = spack.spec.Spec.default_arch()
        specs = [s for s in specs if s.intersects(arch)]

    if args.specs:
        constraints = set(args.specs)
        specs = [s for s in specs if any(s.intersects(c) for c in constraints)]
    if sys.stdout.isatty():
        builds = len(specs)
        tty.msg("%s." % plural(builds, "cached build"))
        if not builds and not args.allarch:
            tty.msg(
                "You can query all available architectures with:",
                "spack buildcache list --allarch",
            )
    display_specs(specs, args, all_headers=True)


def keys_fn(args):
    """get public keys available on mirrors"""
    mirror_map: Optional[Mapping[str, spack.mirrors.mirror.Mirror]] = None
    if args.mirrors:
        mirror_map = dict([(m.name, m) for m in args.mirrors])

    spack.binary_distribution.trust_keys(
        args.yes_to_all, args.install, args.trust, args.force, mirrors=mirror_map
    )


def check_fn(args: argparse.Namespace):
    """check specs against remote binary mirror(s) to see if any need to be rebuilt

    this command uses the process exit code to indicate its result, specifically, if the
    exit code is non-zero, then at least one of the indicated specs needs to be rebuilt
    """
    specs_arg = args.specs

    if specs_arg:
        specs = _matching_specs(spack.cmd.parse_specs(specs_arg))
    else:
        specs = spack.cmd.require_active_env(args.subparser).all_specs()

    if not specs:
        tty.msg("No specs provided, exiting.")
        return

    specs = [spack.concretize.concretize_one(s) for s in specs]

    # Next see if there are any configured binary mirrors
    configured_mirrors = spack.config.CONFIG.get("mirrors", scope=args.scope)

    if args.mirror_url:
        configured_mirrors = {"additionalMirrorUrl": args.mirror_url}

    if not configured_mirrors:
        tty.msg("No mirrors provided, exiting.")
        return

    if (
        spack.binary_distribution.check_specs_against_mirrors(
            configured_mirrors, specs, args.output_file
        )
        == 1
    ):
        sys.exit(1)


def download_fn(args):
    """download buildcache entry from a remote mirror to local folder

    this command uses the process exit code to indicate its result, specifically, a non-zero exit
    code indicates that the command failed to download at least one of the required buildcache
    components
    """
    specs = _matching_specs(spack.cmd.parse_specs(args.spec))

    if len(specs) != 1:
        args.subparser.error("requires a single spec argument")

    spack.binary_distribution.download_single_spec(specs[0], args.path)


def save_specfile_fn(args):
    """get full spec for dependencies and write them to files in the specified output directory

    uses exit code to signal success or failure. an exit code of zero means the command was likely
    successful. if any errors or exceptions are encountered, or if expected command-line arguments
    are not provided, then the exit code will be non-zero
    """
    specs = spack.cmd.parse_specs(args.root_spec)

    if len(specs) != 1:
        args.subparser.error("requires a single spec argument")

    root = specs[0]

    if not root.concrete:
        root = spack.concretize.concretize_one(root)

    save_dependency_specfiles(
        root, args.specfile_dir, dependencies=spack.cmd.parse_specs(args.specs)
    )


def copy_buildcache_entry(cache_entry: URLBuildcacheEntry, destination_url: str):
    """Download buildcache entry and copy it to the destination_url"""
    try:
        spec_dict = cache_entry.fetch_metadata()
        cache_entry.fetch_archive()
    except spack.binary_distribution.BuildcacheEntryError as e:
        tty.warn(f"Failed to retrieve buildcache for copying due to {e}")
        cache_entry.destroy()
        return

    spec_blob_record = cache_entry.get_blob_record(BuildcacheComponent.SPEC)
    local_spec_path = cache_entry.get_local_spec_path()
    tarball_blob_record = cache_entry.get_blob_record(BuildcacheComponent.TARBALL)
    local_tarball_path = cache_entry.get_local_archive_path()

    target_spec = spack.spec.Spec.from_dict(spec_dict)
    spec_label = f"{target_spec.name}/{target_spec.dag_hash()[:7]}"

    if not tarball_blob_record:
        cache_entry.destroy()
        raise BuildcacheEntryError(f"No source tarball blob record, failed to sync {spec_label}")

    # Try to push the tarball
    tarball_dest_url = cache_entry.get_blob_url(destination_url, tarball_blob_record)

    try:
        web_util.push_to_url(local_tarball_path, tarball_dest_url, keep_original=True)
    except Exception as e:
        tty.warn(f"Failed to push {local_tarball_path} to {tarball_dest_url} due to {e}")
        cache_entry.destroy()
        return

    if not spec_blob_record:
        cache_entry.destroy()
        raise BuildcacheEntryError(f"No source spec blob record, failed to sync {spec_label}")

    # Try to push the spec file
    spec_dest_url = cache_entry.get_blob_url(destination_url, spec_blob_record)

    try:
        web_util.push_to_url(local_spec_path, spec_dest_url, keep_original=True)
    except Exception as e:
        tty.warn(f"Failed to push {local_spec_path} to {spec_dest_url} due to {e}")
        cache_entry.destroy()
        return

    # Stage the manifest locally, since if it's signed, we don't want to try to
    # to reproduce that here. Instead just push the locally staged manifest to
    # the expected path at the destination url.
    manifest_src_url = cache_entry.remote_manifest_url
    manifest_dest_url = cache_entry.get_manifest_url(target_spec, destination_url)

    manifest_stage = spack.stage.stage_from_config(manifest_src_url, config=spack.config.CONFIG)

    try:
        manifest_stage.create()
        manifest_stage.fetch()
    except Exception as e:
        tty.warn(f"Failed to fetch manifest from {manifest_src_url} due to {e}")
        manifest_stage.destroy()
        cache_entry.destroy()
        return

    local_manifest_path = manifest_stage.save_filename

    try:
        web_util.push_to_url(local_manifest_path, manifest_dest_url, keep_original=True)
    except Exception as e:
        tty.warn(f"Failed to push manifest to {manifest_dest_url} due to {e}")

    manifest_stage.destroy()
    cache_entry.destroy()


def sync_fn(args):
    """sync binaries (and associated metadata) from one mirror to another

    requires an active environment in order to know which specs to sync
    """
    if args.manifest_glob:
        # Passing the args.src_mirror here because it is not possible to
        # have the destination be required when specifying a named source
        # mirror and optional for the --manifest-glob argument. In the case
        # of manifest glob sync, the source mirror positional argument is the
        # destination mirror if it is specified. If there are two mirrors
        # specified, the second is ignored and the first is the override
        # destination.
        if args.dest_mirror:
            tty.warn(f"Ignoring unused argument: {args.dest_mirror.name}")

        manifest_copy(glob.glob(args.manifest_glob), args.src_mirror)
        return 0

    if args.src_mirror is None or args.dest_mirror is None:
        args.subparser.error("provide mirrors to sync from and to")

    src_mirror = args.src_mirror
    dest_mirror = args.dest_mirror

    src_mirror_url = src_mirror.fetch_url
    dest_mirror_url = dest_mirror.push_url

    # Get the active environment
    env = spack.cmd.require_active_env(args.subparser)

    tty.msg(
        "Syncing environment buildcache files from {0} to {1}".format(
            src_mirror_url, dest_mirror_url
        )
    )

    tty.debug("Syncing the following specs:")
    specs_to_sync = [s for s in env.all_specs() if not s.external]
    for s in specs_to_sync:
        tty.debug("  {0}{1}: {2}".format("* " if s in env.roots() else "  ", s.name, s.dag_hash()))
        cache_class = get_url_buildcache_class(
            layout_version=spack.binary_distribution.CURRENT_BUILD_CACHE_LAYOUT_VERSION
        )
        src_cache_entry = cache_class(src_mirror_url, s, allow_unsigned=True)
        src_cache_entry.read_manifest()
        copy_buildcache_entry(src_cache_entry, dest_mirror_url)


def manifest_copy(
    manifest_file_list: List[str], dest_mirror: Optional[spack.mirrors.mirror.Mirror] = None
):
    """Read manifest files containing information about specific specs to copy
    from source to destination, remove duplicates since any binary package for
    a given hash should be the same as any other, and copy all files specified
    in the manifest files."""
    deduped_manifest = {}

    for manifest_path in manifest_file_list:
        with open(manifest_path, encoding="utf-8") as fd:
            manifest = json.loads(fd.read())
            for spec_hash, copy_obj in manifest.items():
                # Last duplicate hash wins
                deduped_manifest[spec_hash] = copy_obj

    for spec_hash, copy_obj in deduped_manifest.items():
        cache_class = get_url_buildcache_class(
            layout_version=spack.binary_distribution.CURRENT_BUILD_CACHE_LAYOUT_VERSION
        )
        src_cache_entry = cache_class(
            cache_class.get_base_url(copy_obj["src"]), allow_unsigned=True
        )
        src_cache_entry.read_manifest(manifest_url=copy_obj["src"])
        if dest_mirror:
            destination_url = dest_mirror.push_url
        else:
            destination_url = cache_class.get_base_url(copy_obj["dest"])
        tty.debug("copying {0} to {1}".format(copy_obj["src"], destination_url))
        copy_buildcache_entry(src_cache_entry, destination_url)


def update_index(
    mirror: spack.mirrors.mirror.Mirror, update_keys=False, timer=timer_mod.NULL_TIMER
):
    timer.start()
    # Special case OCI images for now.
    try:
        image_ref = spack.oci.oci.image_from_mirror(mirror)
    except ValueError:
        image_ref = None

    if image_ref:
        with tempfile.TemporaryDirectory(
            dir=spack.stage.stage_root(spack.config.CONFIG)
        ) as tmpdir, spack.util.parallel.make_concurrent_executor() as executor:
            spack.binary_distribution._oci_update_index(image_ref, tmpdir, executor, timer=timer)
        return

    # Otherwise, assume a normal mirror.
    url = mirror.push_url

    with tempfile.TemporaryDirectory(dir=spack.stage.stage_root(spack.config.CONFIG)) as tmpdir:
        spack.binary_distribution._url_update_index(
            MirrorMetadata(url), tmpdir, timer=timer, config=spack.config.CONFIG
        )

    if update_keys:
        mirror_update_keys(mirror)


def mirror_update_keys(mirror: spack.mirrors.mirror.Mirror):
    url = mirror.push_url
    try:
        with tempfile.TemporaryDirectory(
            dir=spack.stage.stage_root(spack.config.CONFIG)
        ) as tmpdir:
            spack.binary_distribution.generate_key_index(url, tmpdir)
    except spack.binary_distribution.CannotListKeys as e:
        # Do not error out if listing keys went wrong. This usually means that the _gpg path
        # does not exist. TODO: distinguish between this and other errors.
        tty.warn(f"did not update the key index: {e}")


#: Below this many hashes, fetching specs one by one beats downloading the root index
HASHES_FILE_PREFETCH_MIN = 100


def _read_hashes_file(path: str) -> Set[str]:
    """Read spec hashes, one per line, ignoring blank lines"""
    hashes = set()
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            spec_hash = line.strip()
            if not spec_hash:
                continue
            if not SPEC_HASH_RE.match(spec_hash):
                raise spack.error.SpackError(
                    f"{path}:{lineno}: expected a spec hash, found '{spec_hash}'"
                )
            hashes.add(spec_hash)
    return hashes


def update_view(
    mirror: spack.mirrors.mirror.Mirror,
    update_mode: ViewUpdateMode,
    *sources: str,
    name: Optional[str] = None,
    hashes_file: Optional[str] = None,
    update_keys: bool = False,
    yes_to_all: bool = False,
    parser,
):
    """update a buildcache view index"""
    if hashes_file and sources:
        raise spack.error.SpackError("Pass either environments or --hashes-file, not both")

    hashes: Set[str] = _read_hashes_file(hashes_file) if hashes_file else set()

    # OCI images do not support views.
    try:
        spack.oci.oci.image_from_mirror(mirror)
        raise spack.error.SpackError("OCI build caches do not support index views")
    except ValueError:
        pass

    if update_mode == ViewUpdateMode.APPEND and not yes_to_all:
        tty.warn(
            "Appending to a view index does not guarantee idempotent write when contending "
            "with multiple writers. This feature is meant to be used by a single process."
        )
        if not tty.get_yes_or_no("Do you want to proceed?", default=False):
            tty.die("Aborted.")

    # Otherwise, assume a normal mirror.
    url = mirror.push_url

    if (name and mirror.push_view) and not name == mirror.push_view:
        warnings.warn(
            (
                f"Updating index view with name ({name}), which is different than "
                f"the configured name ({mirror.push_view}) for the mirror {mirror.name}"
            )
        )

    name = name or mirror.push_view
    if not name:
        tty.die(
            "Attempting to update a view but could not determine the view name.\n"
            "    Either pass --name <view name> or configure the view name in mirrors.yaml"
        )

    mirror_metadata = spack.binary_distribution.MirrorMetadata(
        url, spack.binary_distribution.CURRENT_BUILD_CACHE_LAYOUT_VERSION, name
    )

    # Check if the index already exists, if it does make sure there is a copy in the
    # local cache.
    index_exists = True
    try:
        spack.binary_distribution.BINARY_INDEX._fetch_and_cache_index(mirror_metadata)
    except spack.binary_distribution.BuildcacheIndexNotExists:
        index_exists = False

    if index_exists and update_mode == ViewUpdateMode.CREATE:
        raise spack.error.SpackError(
            "Index already exists. To overwrite or update pass --force or --append respectively"
        )

    envs = []
    if not hashes_file:
        if sources:
            envs = [ev.environment_from_name_or_dir(x) for x in sources]
        else:
            envs = [spack.cmd.require_active_env(parser)]
        hashes = {h for e in envs for h in e.all_hashes()}
    elif len(hashes) >= HASHES_FILE_PREFETCH_MIN:
        # No envs to look specs up in, so cache the root index to avoid per-spec fetches.
        try:
            spack.binary_distribution.BINARY_INDEX.update(
                mirror_metadata.strip_view(), config=spack.config.CONFIG
            )
        except spack.binary_distribution.FetchCacheError:
            pass

    found: Set[str] = set()

    def filter_fn(spec_hash: str) -> bool:
        if spec_hash in hashes:
            found.add(spec_hash)
            return True
        return False

    def _spec_by_hash(spec_hash: str) -> Optional[Spec]:
        for e in envs:
            with contextlib.suppress(Exception):
                return e.get_one_by_hash(spec_hash)
        return None

    # If in append mode and there is nothing to
    # append, skip updating the index, otherwise create
    # an index regardless of hashes.
    if hashes or update_mode != ViewUpdateMode.APPEND:
        if not hashes:
            # This has to be a tty.warn or else the output is lost for tests
            tty.warn("No specs found for view, creating an empty index")

        with tempfile.TemporaryDirectory(
            dir=spack.stage.stage_root(spack.config.CONFIG)
        ) as tmpdir:
            spack.binary_distribution._url_update_index(
                mirror_metadata,
                tmpdir,
                update_mode == ViewUpdateMode.APPEND,
                filter_fn=filter_fn,
                spec_by_hash=_spec_by_hash,
                config=spack.config.CONFIG,
            )

        missing = hashes - found
        if hashes_file and missing:
            more = f" and {len(missing) - 10} more" if len(missing) > 10 else ""
            tty.warn(
                f"{len(missing)} hash(es) in {hashes_file} not found in the mirror: "
                + ", ".join(sorted(missing)[:10])
                + more
            )

    if update_keys:
        mirror_update_keys(mirror)


def check_index_fn(args):
    """Check if a build cache index, manifests, and blobs are consistent"""
    mirror = args.mirror
    verify = set(args.verify)

    checking_view_index = (args.name or mirror.fetch_view) is not None

    if "all" in verify:
        verify.update(["exists", "manifests", "blobs"])

    try:
        spack.oci.oci.image_from_mirror(mirror)
        raise spack.error.SpackError("OCI build caches do not support index views")
    except ValueError:
        pass

    # Check if the index exists, and cache it locally for next operations
    mirror_metadata = spack.binary_distribution.MirrorMetadata(
        mirror.fetch_url,
        spack.binary_distribution.CURRENT_BUILD_CACHE_LAYOUT_VERSION,
        args.name or mirror.fetch_view,
    )
    binary_index = spack.binary_distribution.BINARY_INDEX
    index_exists = True
    missing_index_blob = False
    try:
        binary_index._fetch_and_cache_index(mirror_metadata, force=True)
    except spack.binary_distribution.BuildcacheIndexNotExists:
        index_exists = False
    except spack.binary_distribution.FetchIndexError:
        # Here the index manifest exists, but the index blob did not
        # We can still run some of the other validations here, so let's try
        index_exists = False
        missing_index_blob = True

    missing_specs = []
    unindexed_specs = []
    missing_blobs = {}
    cache_hash_list = []
    index_hash_list = []
    # List the manifests and verify
    with tempfile.TemporaryDirectory(dir=spack.stage.stage_root(spack.config.CONFIG)) as tmpdir:
        # Get listing of spec manifests in mirror
        manifest_files = []
        if "manifests" in verify or "blobs" in verify:
            manifest_files, read_fn = get_entries_from_cache(
                mirror.fetch_url, BuildcacheComponent.SPEC
            )
        if "manifests" in verify and index_exists:
            # Read the index file
            db = spack.binary_distribution.BuildCacheDatabase(tmpdir)
            cache_entry = binary_index._local_index_cache[str(mirror_metadata)]
            cache_key = cache_entry["index_path"]
            with binary_index._index_file_cache.read_transaction(cache_key) as f:
                if f is not None:
                    db._read_from_stream(f)

            index_hash_list = set(
                [
                    s.dag_hash()
                    for s in db.query_local(installed=InstallRecordStatus.ANY)
                    if db._data[s.dag_hash()].in_buildcache
                ]
            )

        for spec_manifest in manifest_files:
            # Spec manifests have a naming format
            # <name>-<version>-<hash>.spec.manifest.json
            spec_hash = URLBuildcacheEntry.hash_from_manifest_name(spec_manifest)
            if checking_view_index and spec_hash not in index_hash_list:
                continue

            cache_hash_list.append(spec_hash)
            if spec_hash not in index_hash_list:
                unindexed_specs.append(spec_hash)

            if "blobs" in verify:
                entry = read_fn(spec_manifest)
                entry.read_manifest()
                for record in entry.manifest.data:
                    if not entry.check_blob_exists(record):
                        blobs = missing_blobs.get(spec_hash, [])
                        blobs.append(record)
                        missing_blobs[spec_hash] = blobs

    for h in index_hash_list:
        if h not in cache_hash_list:
            missing_specs.append(h)

    # Print summary
    summary_msg = "Build cache check:\n\t"
    if "exists" in verify:
        if index_exists:
            summary_msg = f"Index exists in mirror: {mirror.name}"
        else:
            summary_msg = f"Index does not exist in mirror: {mirror.name}"
        if mirror.fetch_view:
            summary_msg += f"@{mirror.fetch_view}"
        summary_msg += "\n"
        if missing_index_blob:
            tty.warn("The index blob is missing")

    if "manifests" in verify:
        if checking_view_index:
            count = "n/a"
        else:
            count = len(unindexed_specs)
        summary_msg += f"\tUnindexed specs: {count}\n"

    if "manifests" in verify:
        summary_msg += f"\tMissing specs: {len(missing_specs)}\n"

    if "blobs" in verify:
        summary_msg += f"\tMissing blobs: {len(missing_blobs)}\n"

    if args.output:
        os.makedirs(os.path.dirname(args.output), exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as fd:
            json.dump(
                {
                    "exists": index_exists,
                    "manifests": {"missing": missing_specs, "unindexed": unindexed_specs},
                    "blobs": {"missing": missing_blobs},
                },
                fd,
            )

    tty.info(summary_msg)


def update_index_fn(args):
    """update a buildcache index or index view if extra arguments are provided."""

    t = timer_mod.Timer() if tty.is_verbose() else timer_mod.NullTimer()

    update_view_index = (
        args.append
        or args.force
        or args.name
        or args.sources
        or args.hashes_file
        or args.mirror.push_view
    )

    if update_view_index:
        update_mode = ViewUpdateMode.CREATE
        if args.force:
            update_mode = ViewUpdateMode.OVERWRITE
        elif args.append:
            update_mode = ViewUpdateMode.APPEND

        return update_view(
            args.mirror,
            update_mode,
            *args.sources,
            name=args.name,
            hashes_file=args.hashes_file,
            update_keys=args.keys,
            yes_to_all=args.yes_to_all,
            parser=args.subparser,
        )
    else:
        update_index(args.mirror, update_keys=args.keys, timer=t)

    if tty.is_verbose():
        tty.msg("Timing summary:")
        t.stop()
        t.write_tty()


def migrate_fn(args):
    """perform in-place binary mirror migration (2 to 3)

    A mirror can contain both layout version 2 and version 3 simultaneously without
    interference. This command performs in-place migration of a binary mirror laid
    out according to version 2, to a binary mirror laid out according to layout
    version 3.  Only indexed specs will be migrated, so consider updating the mirror
    index before running this command.  Re-run the command to migrate any missing
    items.

    The default mode of operation is to perform a signed migration, that is, spack
    will attempt to verify the signatures on specs, and then re-sign them before
    migration, using whatever keys are already installed in your key ring.  You can
    migrate a mirror of unsigned binaries (or convert a mirror of signed binaries
    to unsigned) by providing the ``--unsigned`` argument.

    By default spack will leave the original mirror contents (in the old layout) in
    place after migration. You can have spack remove the old contents by providing
    the ``--delete-existing`` argument.  Because migrating a mostly-already-migrated
    mirror should be fast, consider a workflow where you perform a default migration,
    (i.e. preserve the existing layout rather than deleting it) then evaluate the
    state of the migrated mirror by attempting to install from it, and finally
    running the migration again with ``--delete-existing``."""
    target_mirror = args.mirror
    unsigned = args.unsigned
    assert isinstance(target_mirror, spack.mirrors.mirror.Mirror)
    delete_existing = args.delete_existing

    proceed = True
    if delete_existing and not args.yes_to_all:
        msg = (
            "Using --delete-existing will delete the entire contents \n"
            "    of the old layout within the mirror. Because migrating a mirror \n"
            "    that has already been migrated should be fast, consider a workflow \n"
            "    where you perform a default migration (i.e. preserve the existing \n"
            "    layout rather than deleting it), then evaluate the state of the \n"
            "    migrated mirror by attempting to install from it, and finally, \n"
            "    run the migration again with --delete-existing."
        )
        tty.warn(msg)
        proceed = tty.get_yes_or_no("Do you want to proceed?", default=False)

    if not proceed:
        tty.die("Migration aborted.")

    migrate(target_mirror, unsigned=unsigned, delete_existing=delete_existing)


def prune_fn(args):
    """prune buildcache entries from the mirror

    If a keeplist file is provided, performs direct pruning (deletes packages not in keeplist)
    followed by orphan pruning. If no keeplist is provided, only performs orphan pruning.
    """
    mirror: spack.mirrors.mirror.Mirror = args.mirror
    keeplist: Optional[str] = args.keeplist
    dry_run: bool = args.dry_run
    assert isinstance(mirror, spack.mirrors.mirror.Mirror)

    prune_buildcache(mirror=mirror, keeplist=keeplist, dry_run=dry_run)


def buildcache(parser, args):
    return args.func(args)
