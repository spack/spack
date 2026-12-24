# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import argparse
import datetime
import os
import re
import subprocess
from typing import Optional, Tuple

import spack.cmd
import spack.config
import spack.repo
import spack.spec
import spack.version
from spack.error import SpackError
from spack.util import tty

description = "extract a patch from a developed package"
section = "environments"
level = "long"


def setup_parser(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument("package", help="name of the developed package to extract patch from")
    subparser.add_argument(
        "-o", "--output", help="output patch filename (default: <package>-<sha>.patch)"
    )
    subparser.add_argument(
        "-A",
        "--apply-for-version",
        metavar="VERSION",
        help='version to apply patch to: explicit version ("develop", "1.2.3") '
        'or ".next" (auto-detect CalVer vs semantic versioning)',
    )
    subparser.add_argument(
        "--no-update-package",
        action="store_true",
        help="don't update package.py with patch directive",
    )
    subparser.add_argument(
        "--force",
        action="store_true",
        help="with -A=.next, error if current commit matches existing version",
    )


def _get_git_info(src_path: str) -> Tuple[Optional[str], Optional[str], bool]:
    """
    Get git information from the source directory.

    Returns:
        Tuple of (current_commit_sha, uncommitted_changes_sha, has_uncommitted)
    """
    if not os.path.exists(os.path.join(src_path, ".git")):
        return None, None, False

    try:
        # Get current commit SHA
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=src_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )
        current_sha = result.stdout.strip()[:8]  # Short SHA

        # Check if there are uncommitted changes
        result = subprocess.run(
            ["git", "diff", "HEAD"],
            cwd=src_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )
        has_uncommitted = bool(result.stdout.strip())

        # Get SHA of uncommitted changes if any
        uncommitted_sha = None
        if has_uncommitted:
            # Create a hash of the diff for naming
            import hashlib

            uncommitted_sha = hashlib.sha256(result.stdout.encode()).hexdigest()[:8]

        return current_sha, uncommitted_sha, has_uncommitted
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None, None, False


def _generate_patch(src_path: str, output_path: str) -> bool:
    """
    Generate a patch file from git diff.

    Returns:
        True if patch was generated, False if no changes to patch
    """
    if not os.path.exists(os.path.join(src_path, ".git")):
        raise SpackError(
            f"Source directory {src_path} is not a git repository. "
            "extract-patch currently only works with git-based packages."
        )

    try:
        # Get the git diff
        result = subprocess.run(
            ["git", "diff", "HEAD"],
            cwd=src_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )

        diff_content = result.stdout
        if not diff_content.strip():
            return False

        # Write the patch file
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(diff_content)

        return True
    except subprocess.CalledProcessError as e:
        raise SpackError(f"Failed to generate patch: {e}")


def _infer_version_for_patch(
    pkg_cls, src_path: str, concretized_spec: Optional[spack.spec.Spec]
) -> Tuple[str, str, Optional[str]]:
    """
    Infer which version(s) this patch should apply to.

    Returns:
        Tuple of (version_string, when_clause, new_commit_sha)
        e.g., ("1.2.3.1", "@1.2.3.1", "abc123...") or ("develop", "@develop", None)
        new_commit_sha is only set when we need to create a new version entry
    """
    # Check if the PACKAGE is git-based (not just if source dir has .git)
    is_git_package = hasattr(pkg_cls, "git") and pkg_cls.git

    if not is_git_package:
        # URL-based package: use concretized version directly (no increment)
        if concretized_spec and concretized_spec.version:
            version = str(concretized_spec.version)
            return version, f"@{version}", None
        raise SpackError("Cannot infer version for non-git package without concretized spec")

    # Git-based package: proceed with git logic
    if not os.path.exists(os.path.join(src_path, ".git")):
        # Git package but source isn't a git repo - fall back to concretized version
        if concretized_spec and concretized_spec.version:
            version = str(concretized_spec.version)
            return version, f"@{version}", None
        raise SpackError("Cannot infer version for git package without git repository")

    try:
        # Get current commit
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=src_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )
        current_commit = result.stdout.strip()

        # Get the concretized version we're developing
        if not concretized_spec or not concretized_spec.version:
            raise SpackError("Cannot infer version without concretized spec")

        dev_version = concretized_spec.version
        dev_version_str = str(dev_version)

        # Check if developing a branch version (develop, main, etc.)
        if dev_version_str in ["develop", "main"] or dev_version.isdevelop():
            return dev_version_str, f"@{dev_version_str}", None

        # Get the version data for the version we're developing
        versions = pkg_cls.versions
        if dev_version not in versions:
            # Version not in package.py, just use it as-is
            return dev_version_str, f"@{dev_version_str}", None

        version_data = versions[dev_version]
        if not hasattr(version_data, "get"):
            # Not a dict-like version data, use as-is
            return dev_version_str, f"@{dev_version_str}", None

        expected_commit = version_data.get("commit")
        expected_tag = version_data.get("tag")

        # Determine if we're still at the same commit as the developed version
        at_expected_commit = False

        if expected_commit and expected_commit.startswith(current_commit[:7]):
            at_expected_commit = True
        elif expected_tag:
            try:
                result = subprocess.run(
                    ["git", "rev-parse", expected_tag],
                    cwd=src_path,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True,
                    check=True,
                )
                tag_commit = result.stdout.strip()
                if tag_commit == current_commit:
                    at_expected_commit = True
            except subprocess.CalledProcessError:
                pass

        if at_expected_commit:
            # Still at the same commit, patch applies to this version
            return dev_version_str, f"@{dev_version_str}", None
        else:
            # Moved to a new commit, create incremented version
            parts = dev_version_str.split(".")

            if len(parts) == 2:
                # x.y -> x.y.0.1
                new_version = f"{dev_version_str}.0.1"
            elif len(parts) == 3:
                # x.y.z -> x.y.z.1
                new_version = f"{dev_version_str}.1"
            elif len(parts) == 4:
                # x.y.z.t -> x.y.z.{t+1}
                base = ".".join(parts[:3])
                patch_num = int(parts[3]) + 1
                new_version = f"{base}.{patch_num}"
            else:
                # Fallback: append .1
                new_version = f"{dev_version_str}.1"

            return new_version, f"@{new_version}", current_commit

    except subprocess.CalledProcessError as e:
        raise SpackError(f"Failed to query git repository: {e}")


def _is_calver_format(version_str: str) -> bool:
    """
    Check if version string looks like CalVer format (YYYY.MM.DD or YYYY.MM or YYYY.M.D).

    Rules:
    - First component: 1900 <= YYYY <= 2100
    - Second component (if present): 1 <= MM <= 12
    - Third component (if present): 1 <= DD <= 31
    - Accepts both zero-padded (01) and non-padded (1)

    Args:
        version_str: Version string to check

    Returns:
        True if it looks like CalVer, False otherwise
    """
    parts = version_str.split(".")
    if len(parts) < 2:
        return False

    try:
        # Check year (first component)
        year = int(parts[0])
        if not (1900 <= year <= 2100):
            return False

        # Check month (second component)
        month = int(parts[1])
        if not (1 <= month <= 12):
            return False

        # Check day (third component, if present)
        if len(parts) >= 3:
            day = int(parts[2])
            if not (1 <= day <= 31):
                return False

        return True
    except ValueError:
        return False


def _should_use_calver(pkg_cls) -> bool:
    """
    Determine if the package uses CalVer based on existing versions.

    Returns True if:
    - Latest numeric version is CalVer format, OR
    - Only branch versions exist (no numeric versions)

    Args:
        pkg_cls: Package class

    Returns:
        True if CalVer should be used, False otherwise
    """
    versions = pkg_cls.versions

    # Find all numeric versions (not branch names like 'develop', 'main')
    numeric_versions = []
    for ver_str in versions.keys():
        # Try to parse as version - if it has dots and starts with digit, it's numeric
        ver_str_stripped = str(ver_str).strip()
        if ver_str_stripped and ver_str_stripped[0].isdigit():
            numeric_versions.append(ver_str_stripped)

    # If no numeric versions, use CalVer
    if not numeric_versions:
        return True

    # Check if the latest (first) version is CalVer
    # Spack's versions are usually ordered newest first
    if numeric_versions and _is_calver_format(numeric_versions[0]):
        return True

    return False


def _find_version_for_commit(pkg_cls, commit: str) -> Optional[str]:
    """
    Find if the given commit matches any version in the package.

    Args:
        pkg_cls: Package class
        commit: Full commit SHA or prefix

    Returns:
        Version string if found, None otherwise
    """
    versions = pkg_cls.versions
    for ver_str, ver_data in versions.items():
        if hasattr(ver_data, "get"):
            ver_commit = ver_data.get("commit")
            if ver_commit:
                # Check if commits match (handle prefix matching)
                if ver_commit.startswith(commit[:7]) or commit.startswith(ver_commit[:7]):
                    return str(ver_str)
    return None


def _update_package_py(pkg_cls, patch_filename: str, when_clause: str) -> None:
    """
    Add a patch directive to the package.py file.
    """
    package_py_path = pkg_cls.module.__file__

    with open(package_py_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Find a good place to insert the patch directive
    # Look for existing patch() calls or the class definition

    patch_line = f'    patch("{patch_filename}", when="{when_clause}")\n'

    # Try to find existing patch directives
    patch_match = re.search(r"^(\s+)patch\(", content, re.MULTILINE)
    if patch_match:
        # Insert after the last patch directive
        last_patch_pos = 0
        for match in re.finditer(r"^(\s+)patch\([^\)]+\)\n", content, re.MULTILINE):
            last_patch_pos = match.end()

        if last_patch_pos > 0:
            new_content = content[:last_patch_pos] + patch_line + content[last_patch_pos:]
        else:
            # Fallback to appending after class definition
            new_content = _insert_after_class_def(content, patch_line)
    else:
        # No existing patches, insert after class definition or version/depends_on
        new_content = _insert_after_class_def(content, patch_line)

    with open(package_py_path, "w", encoding="utf-8") as f:
        f.write(new_content)

    tty.msg(f"Updated {package_py_path} with patch directive")


def _generate_calver(src_path: str, pkg_cls, current_commit: str) -> str:
    """
    Generate a calendar version based on the current commit date.

    If the generated calver already exists with a different commit,
    generates an incremented version (calver.1, calver.2, etc.)

    Returns:
        Calendar version in format YYYY.MM.DD[.N]
    """
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%ci"],
            cwd=src_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )
        commit_date_str = result.stdout.strip()
        # Parse: "2024-12-04 10:30:45 -0800"
        commit_date = datetime.datetime.strptime(commit_date_str.split()[0], "%Y-%m-%d")
        base_calver = f"{commit_date.year}.{commit_date.month:02d}.{commit_date.day:02d}"

        # Check if this calver exists as a version with a different commit
        versions = pkg_cls.versions

        # Try base calver first
        if base_calver in versions:
            version_data = versions[base_calver]
            if hasattr(version_data, "get"):
                existing_commit = version_data.get("commit")
                if existing_commit and not existing_commit.startswith(current_commit[:7]):
                    # Different commit - need to increment
                    # Find highest .N suffix for this calver
                    max_suffix = 0
                    for v in versions.keys():
                        v_str = str(v)
                        if v_str.startswith(base_calver + "."):
                            try:
                                suffix = int(v_str.split(".")[-1])
                                max_suffix = max(max_suffix, suffix)
                            except ValueError:
                                pass
                    return f"{base_calver}.{max_suffix + 1}"

        return base_calver

    except subprocess.CalledProcessError as e:
        raise SpackError(f"Failed to get commit date: {e}")


def _generate_next_version(
    pkg_cls, concretized_spec: Optional[spack.spec.Spec], src_path: str, current_commit: str
) -> str:
    """
    Generate the next version using auto-detection of CalVer vs semantic versioning.

    Auto-detects CalVer if:
    - Latest numeric version is CalVer format, OR
    - Only branch versions exist

    Args:
        pkg_cls: Package class
        concretized_spec: Concretized spec
        src_path: Path to source directory
        current_commit: Current git commit SHA

    Returns:
        Next version string (e.g., "2026.12.04" or "1.2.3.1")
    """
    # Auto-detect whether to use CalVer or semantic versioning
    if _should_use_calver(pkg_cls):
        return _generate_calver(src_path, pkg_cls, current_commit)
    else:
        return _generate_next_semantic_version(pkg_cls, concretized_spec)


def _generate_next_semantic_version(pkg_cls, concretized_spec: Optional[spack.spec.Spec]) -> str:
    """
    Generate the next semantic version using x.y.z.t logic.

    Returns:
        Next version string (e.g., "1.2.3.1" or "1.2.0.1")
    """
    if not concretized_spec or not concretized_spec.version:
        raise SpackError("Cannot generate next version without concretized spec")

    dev_version = concretized_spec.version
    dev_version_str = str(dev_version)

    # If developing a branch version, find the latest numbered version
    if dev_version_str in ["develop", "main"] or dev_version.isdevelop():
        versions = pkg_cls.versions
        numbered_versions = [
            v
            for v in versions.keys()
            if not str(v).startswith("develop") and not str(v).startswith("main")
        ]

        if not numbered_versions:
            raise SpackError("Cannot generate next version: no numbered versions in package")

        latest = max(numbered_versions)
        dev_version_str = str(latest)

    # Apply x.y.z.t inference
    parts = dev_version_str.split(".")

    if len(parts) == 2:
        # x.y -> x.y.0.1
        return f"{dev_version_str}.0.1"
    elif len(parts) == 3:
        # x.y.z -> x.y.z.1
        return f"{dev_version_str}.1"
    elif len(parts) == 4:
        # x.y.z.t -> x.y.z.{t+1}
        base = ".".join(parts[:3])
        patch_num = int(parts[3]) + 1
        return f"{base}.{patch_num}"
    else:
        # Fallback: append .1
        return f"{dev_version_str}.1"


def _get_git_remote_url(src_path: str) -> Optional[str]:
    """Get the git remote URL from the source directory."""
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=src_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        return None


def _remove_patch_directive(pkg_cls, when_clause: str) -> None:
    """
    Remove a patch directive from package.py for the given when clause.
    """
    package_py_path = pkg_cls.module.__file__

    with open(package_py_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Pattern to match patch() directive with this when clause
    # Match the entire line including indentation and newline
    pattern = r'^\s*patch\([^)]*when="' + re.escape(when_clause) + r'"[^)]*\)\s*\n'

    new_content = re.sub(pattern, "", content, flags=re.MULTILINE)

    with open(package_py_path, "w", encoding="utf-8") as f:
        f.write(new_content)

    tty.msg(f"Removed patch directive for {when_clause} from package.py")


def _add_git_attribute(pkg_cls, git_url: str) -> None:
    """
    Add git= attribute to package.py if it doesn't exist.
    """
    package_py_path = pkg_cls.module.__file__

    with open(package_py_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Check if git attribute already exists
    if re.search(r"^\s*git\s*=", content, re.MULTILINE):
        return

    # Find the homepage line and insert after it
    # Pattern: find "homepage = ..." and insert git= after it
    pattern = r"(^\s*homepage\s*=\s*[^\n]+\n)"
    replacement = r'\1    git = "' + git_url + '"\n'

    new_content = re.sub(pattern, replacement, content, flags=re.MULTILINE, count=1)

    if new_content != content:
        with open(package_py_path, "w", encoding="utf-8") as f:
            f.write(new_content)
        tty.msg(f"Added git attribute to package.py: {git_url}")
    else:
        tty.warn("Could not automatically add git attribute to package.py")


def _find_existing_patch_for_version(pkg_cls, version: str) -> Optional[str]:
    """
    Find an existing patch file that applies to the given version.

    Returns:
        The patch filename if found, None otherwise
    """
    package_py_path = pkg_cls.module.__file__
    with open(package_py_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Look for patch() directives that apply to this version
    # Pattern: patch("filename.patch", when="@version")
    # We need to match various formats and extract the filename
    when_pattern = f'when="@{re.escape(version)}"'

    # Find all patch directives with this when clause
    # Match: patch("filename", when="@version") or patch('filename', when='@version')
    patch_pattern = r'patch\(["\']([^"\']+\.patch)["\'][^)]*' + when_pattern + r"[^)]*\)"

    matches = re.findall(patch_pattern, content)

    if matches:
        # Return the first match
        return matches[0]

    return None


def _patch_filename_exists_in_package(pkg_cls, filename: str) -> bool:
    """
    Check if a patch filename exists in ANY patch directive in package.py.

    Returns:
        True if the filename is used in any patch() directive, False otherwise
    """
    package_py_path = pkg_cls.module.__file__
    with open(package_py_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Look for patch() directives with this filename
    # Match: patch("filename", ...) or patch('filename', ...)
    patch_pattern = r'patch\(["\']' + re.escape(filename) + r'["\']'

    return bool(re.search(patch_pattern, content))


def _insert_after_class_def(content: str, patch_line: str) -> str:
    """
    Insert patch line after class definition, ideally after version/depends_on directives.
    """
    # Look for version() or depends_on() directives
    version_match = None
    for match in re.finditer(r"^(\s+)(version|depends_on)\([^\)]+\)\n", content, re.MULTILINE):
        version_match = match

    if version_match:
        insert_pos = version_match.end()
        # Add a blank line before patch if the previous line isn't blank
        if (
            not content[insert_pos - 2 : insert_pos - 1].isspace()
            or content[insert_pos - 2 : insert_pos - 1] == "\n"
        ):
            patch_line = "\n" + patch_line
    else:
        # Find class definition
        class_match = re.search(r"^class\s+\w+.*?:\s*\n", content, re.MULTILINE)
        if class_match:
            insert_pos = class_match.end()
            # Find first non-docstring, non-comment line after class
            remaining = content[insert_pos:]
            for line_match in re.finditer(r"^.*?\n", remaining, re.MULTILINE):
                line = line_match.group()
                if not line.strip().startswith('"""') and not line.strip().startswith("#"):
                    insert_pos += line_match.start()
                    break
            patch_line = "\n" + patch_line
        else:
            raise SpackError(
                "Cannot find suitable location in package.py to insert patch directive"
            )

    return content[:insert_pos] + patch_line + content[insert_pos:]


def extract_patch(parser, args):
    """Main function for extract-patch command."""
    env = spack.cmd.require_active_env(args.subparser)

    package_name = args.package

    # Check if package is in develop specs
    if package_name not in env.dev_specs:
        raise SpackError(
            f"Package '{package_name}' is not in the environment's develop specs. "
            f"Use 'spack develop {package_name}' first."
        )

    # Get develop spec info
    dev_entry = env.dev_specs[package_name]
    path = dev_entry.get("path", package_name)
    src_path = spack.config.canonicalize_path(path, default_wd=env.path)

    if not os.path.exists(src_path):
        raise SpackError(f"Source path {src_path} does not exist")

    # Check if source is git-based (REQUIRED)
    if not os.path.exists(os.path.join(src_path, ".git")):
        raise SpackError(
            f"Source directory {src_path} is not a git repository. "
            "extract-patch requires git-based package source."
        )

    tty.msg(f"Extracting patch from {src_path}")

    # Get package class
    pkg_cls = spack.repo.PATH.get_pkg_class(package_name)

    # Get concretized spec
    concretized_spec = None
    matching_specs = env.all_matching_specs(spack.spec.Spec(package_name))
    if matching_specs:
        concretized_spec = matching_specs[0]

    # Get git info
    current_sha, uncommitted_sha, has_uncommitted = _get_git_info(src_path)
    if not current_sha:
        raise SpackError("Failed to get git commit information")

    # Get current commit (full)
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=src_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=True,
    )
    current_commit = result.stdout.strip()

    # Determine version
    new_commit = None
    if args.apply_for_version:
        if args.apply_for_version == ".next":
            # Check if current commit matches an existing version
            existing_version = _find_version_for_commit(pkg_cls, current_commit)

            if existing_version:
                # We're on a commit that matches an existing version
                if args.force:
                    raise SpackError(
                        f"Current commit matches existing version @{existing_version}. "
                        f"Cannot use --force with -A=.next in this case. "
                        f"Remove --force to modify the patch for @{existing_version}."
                    )
                else:
                    # Use the existing version
                    version = existing_version
                    tty.warn(
                        f"Current commit matches existing version @{existing_version}. "
                        f"Modifying patch for this version instead of creating new version."
                    )
                    new_commit = None
            else:
                # Generate new version with auto-detection
                version = _generate_next_version(
                    pkg_cls, concretized_spec, src_path, current_commit
                )
                # Determine if it's calver or semantic based on the result
                if _is_calver_format(version):
                    tty.msg(f"Auto-detected CalVer: generated {version}")
                else:
                    tty.msg(f"Generated next version: {version}")
                new_commit = current_commit
        else:
            # Explicit version string
            version = args.apply_for_version
            tty.msg(f"Using user-specified version: {version}")

            # Check if version exists in package.py
            version_obj = spack.version.Version(version)
            versions = pkg_cls.versions

            if version_obj not in versions:
                # Version doesn't exist - need to handle differently based on package type
                if hasattr(pkg_cls, "git") and pkg_cls.git:
                    # Git-based package: auto-add version with current commit
                    existing_version = _find_version_for_commit(pkg_cls, current_commit)

                    if existing_version:
                        # Warn that another version already has this commit
                        tty.warn(
                            f"Version @{version} does not exist in package.py. "
                            f"Creating it with commit {current_commit[:7]}, but note that "
                            f"@{existing_version} already references this commit."
                        )
                    else:
                        tty.msg(
                            f"Version @{version} does not exist in package.py. "
                            f'Will add: version("{version}", commit="{current_commit}")'
                        )

                    new_commit = current_commit
                else:
                    # Non-git package: error
                    raise SpackError(
                        f"Version @{version} does not exist in package.py. "
                        f"For non-git-based packages, you must add the version directive manually "
                        f"before using -A with a non-existent version."
                    )
    else:
        # Default: use concretized version
        if not concretized_spec or not concretized_spec.version:
            raise SpackError("Cannot infer version without concretized spec")

        version = str(concretized_spec.version)
        tty.msg(f"Using concretized version: {version}")

        # Check if we're on the wrong commit for this version
        versions = pkg_cls.versions
        # Convert string version to Version object for lookup
        version_obj = spack.version.Version(version)
        if version_obj in versions:
            version_data = versions[version_obj]
            if hasattr(version_data, "get"):
                expected_commit = version_data.get("commit")
                if expected_commit and not expected_commit.startswith(current_commit[:7]):
                    tty.warn(
                        f"You are developing @{version} but on a different commit than expected."
                    )
                    tty.warn(f"Expected commit: {expected_commit}")
                    tty.warn(f"Current commit: {current_commit}")
                    tty.warn("Consider using -A=.next to create a new version")
            elif version_data and os.path.exists(os.path.join(src_path, ".git")):
                # Version exists but has no commit info, and we're in a git repo
                tty.warn(f"Version @{version} has no associated commit")
                tty.warn("Consider using -A=.next to create a new version")

    when_clause = f"@{version}"

    # Check for existing patch
    existing_patch = _find_existing_patch_for_version(pkg_cls, version)

    # Generate patch content
    if has_uncommitted:
        tty.msg("Generating patch from uncommitted changes")
        patch_content = subprocess.run(
            ["git", "diff", "HEAD"],
            cwd=src_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        ).stdout
    else:
        patch_content = ""

    # Handle no diff case
    if not patch_content.strip():
        if existing_patch:
            # Remove existing patch directive
            tty.msg(f"No uncommitted changes found and patch exists for {when_clause}")
            _remove_patch_directive(pkg_cls, when_clause)
            # Optionally remove the patch file
            package_dir = os.path.dirname(pkg_cls.module.__file__)
            patch_path = os.path.join(package_dir, existing_patch)
            if os.path.exists(patch_path):
                os.remove(patch_path)
                tty.msg(f"Removed patch file: {existing_patch}")
            return
        else:
            tty.warn("No uncommitted changes found")
            return

    # Determine patch filename
    if args.output:
        # User specified -o: always use that filename
        patch_filename = args.output

        # Check if this filename already exists in package.py
        if _patch_filename_exists_in_package(pkg_cls, patch_filename):
            # Filename exists - check if we're using -A
            if args.apply_for_version:
                raise SpackError(
                    f"Patch file '{patch_filename}' already exists in package.py. "
                    f"Cannot use -o with -A when the filename matches an existing patch. "
                    f"Either use a different filename with -o, or omit -o to update the "
                    f"existing patch for this version."
                )
            # No -A flag: overwriting existing patch with explicit -o is allowed
            tty.msg(f"Overwriting existing patch file: {patch_filename}")
            is_new_patch = False
        else:
            # New filename
            is_new_patch = True
    elif existing_patch:
        # No -o flag, but patch exists for this version
        patch_filename = existing_patch
        tty.msg(f"Overwriting existing patch: {patch_filename}")
        is_new_patch = False
    else:
        # Auto-generate filename
        sha_to_use = uncommitted_sha or current_sha or "unknown"
        patch_filename = f"{package_name}-{sha_to_use}.patch"
        is_new_patch = True

    # Write patch file
    package_dir = os.path.dirname(pkg_cls.module.__file__)
    output_path = os.path.join(package_dir, patch_filename)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(patch_content)

    tty.msg(f"Patch file {'created' if is_new_patch else 'updated'}: {output_path}")

    # Handle git attribute for git-based source without git= attribute
    is_git_package = hasattr(pkg_cls, "git") and pkg_cls.git
    if not is_git_package and args.apply_for_version:
        # Need to add git attribute
        git_url = _get_git_remote_url(src_path)
        if git_url:
            _add_git_attribute(pkg_cls, git_url)

    # Update package.py
    if not args.no_update_package:
        if is_new_patch:
            _update_package_py(pkg_cls, patch_filename, when_clause)
            tty.msg(f"Added patch directive to package.py for {when_clause}")
        else:
            tty.msg(f"Patch directive for {when_clause} already exists (not modified)")

        if new_commit:
            tty.warn("You need to manually add the version entry:")
            tty.msg(f'    version("{version}", commit="{new_commit}")')
    else:
        if new_commit:
            tty.msg(f'Add to package.py: version("{version}", commit="{new_commit}")')
        tty.msg(f'Add to package.py: patch("{patch_filename}", when="{when_clause}")')

    tty.msg("\nDone! Next steps:")
    tty.msg("  1. Review the patch file")
    if new_commit:
        tty.msg("  2. Add the version entry to package.py")
        tty.msg("  3. Test the patch by installing the package")
        tty.msg("  4. Commit the patch and package.py changes")
    else:
        tty.msg("  2. Test the patch by installing the package")
        tty.msg("  3. Commit the patch and package.py changes")
