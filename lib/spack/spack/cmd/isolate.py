# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os
import shutil
import sys
from argparse import ArgumentParser
from typing import Dict, List, Optional, Tuple

import spack.config
import spack.error
import spack.migrate
import spack.paths
import spack.util.path
import spack.util.spack_yaml as syaml
from spack.util import filesystem, tty
from spack.util.tty.colify import colify_table

description = "isolate the current spack instance from the home directory"
section = "config"
level = "long"


def _spack_relative(path: str) -> str:
    """Use ``$spack`` for paths in the Spack prefix, so isolation still works if it moves."""
    return spack.util.path.replace_prefix(path, spack.paths.prefix, "$spack")


def _isolate_include_config(new_user_path):
    """Write include.yaml with include:: override to redirect user scope.

    Scopes are listed highest precedence first. The migration's layout scope
    (``$spack/etc/spack/layout``) is included last so that paths to retained old
    resources (e.g. existing installs) remain in effect after isolation, and so that
    ``spack migrate undo`` / ``use-new-layout`` keep applying to an isolated instance.
    """
    include_list = [
        {
            "name": "user",
            "path": _spack_relative(new_user_path),
            "optional": True,
            "prefer_modify": True,
        },
        {
            "name": "isolate_layout",
            "path": _spack_relative(os.path.join(spack.paths.isolate_scope_path, "layout")),
            "optional": True,
        },
        {
            "name": "layout",
            "path": _spack_relative(spack.paths.layout_scope_path),
            "optional": True,
        },
    ]

    include_key = syaml.syaml_str("include")
    # The override replaces the standard_scopes include list.
    include_key.override = True  # type: ignore[attr-defined]
    include_data = syaml.syaml_dict([(include_key, include_list)])

    include_yaml_path = os.path.join(spack.paths.isolate_scope_path, "include.yaml")
    spack.config.write_config_file(include_yaml_path, include_data)


def _isolate_locations_config(isolate_target: str) -> Dict[str, List[str]]:
    """Return location settings for data created by an isolated Spack."""
    return {"data": [isolate_target], "state": [isolate_target], "cache": [isolate_target]}


def _setup_isolate_scope(new_user_path, overwrite: bool, reuse_old: bool) -> str:
    """Set up the isolate scope directories and include.yaml.

    Returns:
        final_user_path - the user redirect path
    """
    # Check if this is --self (isolate scope IS the user path)
    is_self = os.path.exists(spack.paths.isolate_scope_path) and os.path.samefile(
        new_user_path, spack.paths.isolate_scope_path
    )

    # Bypass overwriting/pre-existing when using --self
    if os.path.exists(spack.paths.isolate_scope_path):
        if is_self:
            pass
        elif overwrite:
            shutil.rmtree(spack.paths.isolate_scope_path)
            filesystem.mkdirp(spack.paths.isolate_scope_path, default_perms="parents")
        elif not reuse_old:
            tty.die(
                "An isolation already exists for this Spack instance:"
                " see --help for --overwrite/--reuse-old options"
            )
    else:
        filesystem.mkdirp(spack.paths.isolate_scope_path, default_perms="parents")

    # For --self, the isolate scope is also the target, so user config additions go to
    # its `user` subdirectory rather than the scope directory itself.
    if is_self:
        user_redirect_path = os.path.join(spack.paths.isolate_scope_path, "user")
        filesystem.mkdirp(user_redirect_path, default_perms="parents")
        final_user_path = user_redirect_path
    else:
        final_user_path = new_user_path

    # Write include.yaml with include:: override to redirect user scope
    # For --self, this points to isolate/user/
    # For --path, this points to the external path
    _isolate_include_config(final_user_path)

    return final_user_path


def _ensure_destination_setup(destination: str, overwrite: bool):
    if os.path.exists(destination):
        if overwrite:
            shutil.rmtree(destination)
        else:
            tty.die(f"Isolation destination: {destination} already exists")
    filesystem.mkdirp(destination, default_perms="parents")
    return os.path.abspath(destination)


def setup_parser(subparser: ArgumentParser):
    isolate_group = subparser.add_mutually_exclusive_group(required=True)
    isolate_group.add_argument(
        "--path", dest="path", type=str, help="path to data isolation directory"
    )
    isolate_group.add_argument(
        "--self",
        dest="use_self",
        action="store_true",
        help="store isolation directory in Spack's prefix",
    )
    isolate_group.add_argument(
        "--undo", action="store_true", help="undo the result of calling isolate"
    )
    existing_group = subparser.add_mutually_exclusive_group()
    existing_group.add_argument(
        "--overwrite",
        action="store_true",
        help="overwrite (delete and replace) existing isolation",
    )
    existing_group.add_argument(
        "--reuse-old",
        action="store_true",
        help=(
            "reuse an existing isolation target without overwriting its configuration"
            " (this is generally for Spack instances that used `spack isolate` before"
            " 1.3 and then upgraded to 1.3)"
        ),
    )


def _do_isolate(args):
    # Validate that path is (or can be) a directory
    if os.path.exists(args.path) and not os.path.isdir(args.path):
        tty.die(f"Isolation path {args.path} exists but is not a directory")

    # Check write permissions if directory exists
    if os.path.exists(args.path):
        test_file = os.path.join(args.path, ".spack-write-test")
        try:
            with open(test_file, "w", encoding="utf-8"):
                pass
            os.remove(test_file)
        except (OSError, PermissionError) as e:
            tty.die(f"Isolation path {args.path} is not writable: {e}")
    else:
        # Verify we have permissions to create the directory by checking parent
        parent = os.path.dirname(args.path) or "."
        if not os.access(parent, os.W_OK):
            tty.die(f"Cannot create isolation path {args.path}: parent directory is not writable")

    target_config_existed = os.path.isfile(os.path.join(args.path, "config.yaml"))
    if os.path.exists(args.path):
        if args.overwrite:
            destination = _ensure_destination_setup(args.path, overwrite=True)
        elif args.reuse_old:
            destination = os.path.abspath(args.path)
        else:
            tty.die(
                f"Isolation destination: {args.path} already exists:"
                " see --help for --overwrite/--reuse-old options"
            )
    else:
        destination = _ensure_destination_setup(args.path, overwrite=False)

    cfg_destination = destination
    if args.use_self:
        data_destination = spack.paths.self_isolation_prefix
    else:
        data_destination = destination
    data_destination = _spack_relative(data_destination)

    cfg_destination = _setup_isolate_scope(cfg_destination, args.overwrite, args.reuse_old)

    # Build config with isolation locations
    scope_config = {
        "config": {
            "build_stage:": [
                "$tempdir/$user/spack-stage",
                os.path.join(data_destination, "stage"),
            ],
            "test_stage:": os.path.join(data_destination, "test-stage"),
            "locations": _isolate_locations_config(data_destination),
        }
    }

    # If a migration decision has been made, the paths to any retained old resources are
    # already recorded in the layout scope, which the isolate include.yaml pulls in. Only an
    # instance that has not yet decided needs them derived here.
    old_resources = {}
    if not spack.migrate.migration_done():
        old_resources = spack.migrate.detect_old_resources()

    if any(old_resources.values()):
        spack.migrate.generate_old_layout_config(old_resources, scope_config)
        config_path = os.path.join(spack.paths.isolate_scope_path, "layout", "config.yaml")
    elif target_config_existed:
        config_path = os.path.join(spack.paths.isolate_scope_path, "layout", "config.yaml")
    else:
        config_path = os.path.join(cfg_destination, "config.yaml")

    rows = [("isolate scope", spack.paths.isolate_scope_path), ("user config", cfg_destination)]
    # --reuse-old keeps whatever configuration is already in place: a layout file generated
    # by an earlier --reuse-old (possibly edited since), or for --self the user scope itself.
    if args.reuse_old and os.path.exists(config_path):
        rows.append(("kept config", config_path))
    else:
        spack.config.write_config_file(config_path, scope_config)
        rows.append(("data", spack.config.canonicalize_path(data_destination)))
        rows.extend((f"{name} (in place)", path) for name, path in _kept_in_place(scope_config))

    tty.msg("Isolated this Spack instance from the home directory")
    colify_table(rows, indent=2)


def _kept_in_place(scope_config) -> List[Tuple[str, str]]:
    """Get ``(name, path)`` for each resource the layout config keeps in the Spack prefix."""
    config = scope_config["config"]
    paths = {
        "installs": config.get("install_tree", {}).get("root"),
        "environments": config.get("environments_root"),
        "licenses": config.get("license_dir"),
        "GPG keyring": config.get("gpg_path"),
        "GPG keys": config.get("gpg_keys_path"),
    }
    return [(name, spack.config.canonicalize_path(p)) for name, p in paths.items() if p]


def _undo_isolate():
    """Remove the isolate scope. Nothing else is touched: if the instance holds resources in
    the legacy layout and no migration decision has been recorded, the next command asks."""
    if not os.path.exists(spack.paths.isolate_scope_path):
        tty.die("Cannot find isolation to undo")

    kept = [path for path in (_isolated_user_path(), spack.paths.self_isolation_prefix) if path]
    shutil.rmtree(spack.paths.isolate_scope_path)
    tty.msg("Undid the isolation of this Spack instance")
    colify_table(
        [("removed", spack.paths.isolate_scope_path)]
        + [("kept", path) for path in kept if os.path.isdir(path)],
        indent=2,
    )


def _isolated_user_path() -> Optional[str]:
    """Get the isolated user scope path, if it's outside the isolate scope (i.e., ``--path``)."""
    try:
        include = spack.config.read_config_file(
            os.path.join(spack.paths.isolate_scope_path, "include.yaml")
        )
        path = next(e["path"] for e in (include or {})["include"] if e.get("name") == "user")
    except (spack.error.ConfigError, KeyError, TypeError, StopIteration):
        return None
    path = spack.config.canonicalize_path(path)
    scope = os.path.realpath(spack.paths.isolate_scope_path)
    if filesystem.path_contains_subdirectory(os.path.realpath(path), scope):
        return None
    return path


def isolate(parser, args):
    if args.undo:
        _undo_isolate()
        sys.exit(0)
    elif args.use_self:
        args.path = spack.paths.isolate_scope_path
    _do_isolate(args)
