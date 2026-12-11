# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import contextlib
import os
import pathlib
import re
import subprocess

import pytest

import spack.caches
import spack.config
import spack.environment as ev
import spack.repo
from spack.main import SpackCommand

develop = SpackCommand("develop")
env = SpackCommand("env")
extract_patch = SpackCommand("extract-patch")


@contextlib.contextmanager
def working_directory(path):
    """Context manager to temporarily change working directory."""
    old_cwd = os.getcwd()
    try:
        os.chdir(str(path))
        yield
    finally:
        os.chdir(old_cwd)


@pytest.fixture
def git_repo_with_versions(tmp_path):
    """Create a git repository with tagged versions for testing.

    Returns a dict with:
        - path: Path to the git repo
        - commits: Dict mapping version strings to commit SHAs
        - tags: List of tag names created
    """
    git_repo_path = tmp_path / "upstream-git-repo"
    git_repo_path.mkdir()

    subprocess.run(
        ["git", "init"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    commits = {}

    # Create v1.0
    src_file = git_repo_path / "main.c"
    src_file.write_text('#include <stdio.h>\nint main() { printf("version 1.0\\n"); return 0; }\n')
    subprocess.run(
        ["git", "add", "."],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    subprocess.run(
        ["git", "commit", "-m", "v1.0"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    commits["1.0"] = result.stdout.strip()
    subprocess.run(
        ["git", "tag", "v1.0"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    # Create v1.1
    src_file.write_text('#include <stdio.h>\nint main() { printf("version 1.1\\n"); return 0; }\n')
    subprocess.run(
        ["git", "add", "."],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    subprocess.run(
        ["git", "commit", "-m", "v1.1"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
    )
    commits["1.1"] = result.stdout.strip()
    subprocess.run(
        ["git", "tag", "v1.1"],
        cwd=git_repo_path,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    return {"path": git_repo_path, "commits": commits, "tags": ["v1.0", "v1.1"]}


@contextlib.contextmanager
def custom_spack_repo(tmp_path, namespace, pkg_name, pkg_class, git_url, commits):
    """Context manager to create and register a custom Spack repository.

    Creates repo in tmp_path (cleaned up by pytest), registers it with spack.repo.PATH,
    and ensures it's removed from PATH in finally block.

    Args:
        tmp_path: pytest tmp_path fixture
        namespace: Repository namespace
        pkg_name: Package name
        pkg_class: Package class name (CamelCase)
        git_url: Git URL for git packages, None for URL packages
        commits: Dict of version->commit for git packages, or dict of version->None for URL
            packages

    Yields:
        Dict with:
            - repo: Registered Repo object
            - package_dir: Path to the package directory (for checking patch files, etc.)
            - work_dir: Path to a clean working directory for environment operations
    """
    setup_dir = tmp_path / "setup"
    setup_dir.mkdir()
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    # Create repo structure
    repo_root = setup_dir / f"repo-{namespace}"
    repo_path = repo_root / "spack_repo" / namespace
    packages_path = repo_path / "packages"
    package_dir = packages_path / pkg_name
    package_dir.mkdir(parents=True)

    # Create repo.yaml
    repo_yaml = repo_path / "repo.yaml"
    repo_yaml.write_text(f"repo:\n  namespace: {namespace}\n  api: v2.1\n")

    # Create package.py
    package_py = package_dir / "package.py"
    if git_url:
        # Git-based package
        versions_lines = "\n".join(
            [f'    version("{ver}", commit="{commit}")' for ver, commit in commits.items()]
        )
        # Escape backslashes in git_url for Windows paths
        escaped_git_url = git_url.replace("\\", "\\\\")
        content = f"""from spack.package import *

class {pkg_class}(Package):
    git = "{escaped_git_url}"

{versions_lines}

    def install(self, spec, prefix):
        import shutil
        shutil.copy("main.c", prefix)
"""
        package_py.write_text(content)
    else:
        # URL-based package
        versions_lines = "\n".join(
            [f'    version("{ver}", sha256="{"0" * 64}")' for ver in commits.keys()]
        )
        content = f"""from spack.package import *

class {pkg_class}(Package):
    url = "http://www.example.com/{pkg_name}-1.0.tar.gz"

{versions_lines}

    def install(self, spec, prefix):
        pass
"""
        package_py.write_text(content)

    # Register the repository
    test_repo = spack.repo.Repo(str(repo_path), cache=spack.caches.MISC_CACHE)
    spack.repo.PATH.put_first(test_repo)

    try:
        yield {"repo": test_repo, "package_dir": package_dir, "work_dir": work_dir}
    finally:
        # Ensure repo is removed from PATH (tmpdir will clean up files)
        spack.repo.PATH.remove(test_repo)


@pytest.mark.usefixtures("mutable_mock_env_path", "mock_packages", "mutable_config")
class TestExtractPatch:
    def test_extract_patch_requires_environment(self):
        """Test that extract-patch requires an active environment"""
        from spack.main import SpackCommandError

        with pytest.raises(SpackCommandError):
            extract_patch("mpich")

    def test_extract_patch_requires_develop_spec(self):
        """Test that extract-patch requires the package to be developed"""
        env("create", "test")
        with ev.read("test"):
            with pytest.raises(Exception) as exc_info:
                extract_patch("mpich")
            assert "not in the environment's develop specs" in str(exc_info.value)

    def test_extract_patch_no_changes(self, tmp_path):
        """Test extract-patch when there are no uncommitted changes"""
        env("create", "test")
        with ev.read("test") as e:
            # Create a git repo in tmp_path
            repo_path = tmp_path / "mpich-repo"
            repo_path.mkdir()
            subprocess.run(["git", "init"], cwd=repo_path, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@test.com"], cwd=repo_path, check=True
            )
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_path, check=True)

            # Create a file and commit it
            test_file = repo_path / "test.txt"
            test_file.write_text("initial content\n")
            subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
            subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo_path, check=True)

            # Add and concretize
            e.add("mpich@1.0")
            e.concretize()
            e.write()

            # Develop the package
            develop("--no-clone", "-p", str(repo_path), "mpich@1.0")

            # Try to extract patch (should warn about no changes)
            output = extract_patch("mpich")
            # Verify warning about no uncommitted changes
            assert "No uncommitted changes found" in output

    def test_not_git_based(self, tmp_path):
        """Non-git-based package; the user initializes a git repository
        and adds the source so that changes can be tracked. In this case
        spack should be able to generate a patch file."""
        env("create", "test")
        with ev.read("test") as e:
            # Create a git repo in tmp_path
            repo_path = tmp_path / "mpich-repo"
            repo_path.mkdir()
            subprocess.run(["git", "init"], cwd=repo_path, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@test.com"], cwd=repo_path, check=True
            )
            subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_path, check=True)

            # Create a file and commit it
            test_file = repo_path / "test.txt"
            test_file.write_text("initial content\n")
            subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
            subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo_path, check=True)

            # Add and concretize the package
            e.add("mpich@1.0")
            e.concretize()
            e.write()

            # Develop the package
            develop("--no-clone", "-p", str(repo_path), "mpich@1.0")

            # Make a change
            test_file.write_text("modified content\n")

            # Extract patch (with --no-update-package to avoid modifying mock package)
            extract_patch("--no-update-package", "mpich")

            # Check that a patch file was created
            # The patch should be in the package directory
            import spack.repo

            pkg_cls = spack.repo.PATH.get_pkg_class("mpich")
            package_dir = os.path.dirname(pkg_cls.module.__file__)

            # Find the generated patch file
            patch_files = [
                f
                for f in os.listdir(package_dir)
                if f.startswith("mpich-") and f.endswith(".patch")
            ]
            assert len(patch_files) > 0, "No patch file was created"

            # Verify the patch content
            patch_path = os.path.join(package_dir, patch_files[0])
            with open(patch_path, "r", encoding="utf-8") as f:
                patch_content = f.read()

            assert "modified content" in patch_content
            assert "initial content" in patch_content

            # Clean up
            os.remove(patch_path)

    # TODO: question: what if we set `-A=.next` (or any `-A`)? should
    # this fail? that would be awkward because generally a user would
    # be ok with overwriting.
    def test_git_based_same_commit(self, tmp_path, mutable_mock_repo, git_repo_with_versions):
        """Test extract-patch with a git-based package at same commit
        (i.e. the user did not check out a different commit, they just
        started editing the one that was checked out for the version)."""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_git_extract", "gitpkg", "Gitpkg", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            with working_directory(work_dir):
                env("create", "test_git")
                with ev.read("test_git") as e:
                    e.add("gitpkg@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg"), default_wd=e.path
                    )

                    # Make a modification to the source
                    modified_src = pathlib.Path(dev_path) / "main.c"
                    modified_src.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("version 1.1 PATCHED!\\n"); return 0; }\n'
                    )

                    # Extract patch with package.py update
                    extract_patch("gitpkg")

                    # Verify package.py was updated with a patch directive for version 1.1
                    # (since we're still at the v1.1 commit, no increment)
                    updated_package_py = package_py.read_text()
                    patch_pattern = r'patch\([^)]*\.patch[^)]*when="@1\.1"[^)]*\)'
                    assert re.search(patch_pattern, updated_package_py), (
                        "package.py missing patch directive with when='@1.1'"
                    )

                    # Verify patch file was created
                    patch_files = [f for f in os.listdir(package_dir) if f.endswith(".patch")]
                    assert len(patch_files) == 1, (
                        f"Expected 1 patch file, found {len(patch_files)}"
                    )

                    patch_file = package_dir / patch_files[0]
                    patch_content = patch_file.read_text()

                    # Verify patch contains the change
                    assert "PATCHED!" in patch_content, "Patch missing the modification"
                    assert "version 1.1" in patch_content, "Patch missing original content"

                    # Test applying the patch to a fresh checkout
                    fresh_checkout = tmp_path / "fresh-checkout"
                    subprocess.run(
                        ["git", "clone", git_url, str(fresh_checkout)],
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    subprocess.run(
                        ["git", "checkout", commits["1.1"]],
                        cwd=fresh_checkout,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )

                    # Apply the patch
                    result = subprocess.run(
                        ["patch", "-p1", "-i", str(patch_file)],
                        cwd=fresh_checkout,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        universal_newlines=True,
                    )

                    assert result.returncode == 0, f"Patch failed to apply: {result.stderr}"

                    # Verify patched content
                    patched_file = fresh_checkout / "main.c"
                    patched_content = patched_file.read_text()
                    assert "PATCHED!" in patched_content, (
                        "Applied patch doesn't contain modification"
                    )

    def test_extract_patch_git_moved_commit_with_next(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test extract-patch with -A=.next when developed version has moved to a new commit"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_git_moved", "gitpkg2", "Gitpkg2", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            with working_directory(work_dir):
                env("create", "test_moved")
                with ev.read("test_moved") as e:
                    e.add("gitpkg2@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg2@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg2"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg2"), default_wd=e.path
                    )

                    # Move to a new commit (beyond v1.1)
                    src_file = pathlib.Path(dev_path) / "main.c"
                    src_file.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("version 1.1 PLUS FIX\\n"); return 0; }\n'
                    )
                    subprocess.run(
                        ["git", "add", "."],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    subprocess.run(
                        ["git", "commit", "-m", "fix after v1.1"],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )

                    # Now make an uncommitted change for the patch
                    src_file.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("version 1.1 PLUS FIX AND PATCH\\n"); return 0; }\n'
                    )

                    # Extract patch with -A=.next to get incremented version
                    extract_patch("-A", ".next", "gitpkg2")

                    # Verify package.py was updated with patch for 1.1.0.1 (incremented from 1.1)
                    updated_package_py = package_py.read_text()
                    patch_pattern = r'patch\([^)]*\.patch[^)]*when="@1\.1\.0\.1"[^)]*\)'
                    assert re.search(patch_pattern, updated_package_py), (
                        "package.py missing patch directive with when='@1.1.0.1'"
                    )

    def test_extract_patch_apply_for_version_flag(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test extract-patch with -A flag to override version inference"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_apply_version", "gitpkg3", "Gitpkg3", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            with working_directory(work_dir):
                env("create", "test_override")
                with ev.read("test_override") as e:
                    e.add("gitpkg3@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg3@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg3"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg3"), default_wd=e.path
                    )

                    # Make a modification to the source
                    modified_src = pathlib.Path(dev_path) / "main.c"
                    modified_src.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("version with override!\\n"); return 0; }\n'
                    )

                    # Extract patch with explicit version override using -A
                    # Even though we're at v1.1, force it to apply to "develop"
                    extract_patch("-A", "develop", "gitpkg3")

                    # Verify package.py was updated with patch for "develop" (not 1.1)
                    updated_package_py = package_py.read_text()
                    patch_pattern = r'patch\([^)]*\.patch[^)]*when="@develop"[^)]*\)'
                    assert re.search(patch_pattern, updated_package_py), (
                        'package.py missing patch directive with when="@develop"'
                    )

                    # Verify patch file was created
                    patch_files = [f for f in os.listdir(package_dir) if f.endswith(".patch")]
                    assert len(patch_files) == 1, (
                        f"Expected 1 patch file, found {len(patch_files)}"
                    )

    def test_extract_patch_implicit_overwrite(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test that extract-patch automatically overwrites existing patches"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_overwrite", "gitpkg4", "Gitpkg4", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            # Manually add an existing patch directive to the package
            original_content = package_py.read_text()
            # Insert a patch directive for @1.1
            existing_patch_name = "gitpkg4-existing.patch"
            patch_line = f'\n    patch("{existing_patch_name}", when="@1.1")\n'
            # Find the install method and insert before it
            updated_content = original_content.replace(
                "    def install(", f"{patch_line}\n    def install("
            )
            package_py.write_text(updated_content)

            # Create a dummy existing patch file
            existing_patch_path = package_dir / existing_patch_name
            existing_patch_path.write_text("dummy patch content\n")

            with working_directory(work_dir):
                env("create", "test_overwrite")
                with ev.read("test_overwrite") as e:
                    e.add("gitpkg4@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg4@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg4"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg4"), default_wd=e.path
                    )

                    # Make a modification to the source
                    modified_src = pathlib.Path(dev_path) / "main.c"
                    modified_src.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("overwrite test!\\n"); return 0; }\n'
                    )

                    # Extract patch WITHOUT explicit --overwrite flag (implicit overwrite)
                    extract_patch("gitpkg4")

                    # Verify the existing patch file was overwritten
                    updated_patch_content = existing_patch_path.read_text()
                    assert "overwrite test" in updated_patch_content, (
                        "Patch file was not overwritten with new content"
                    )
                    assert updated_patch_content != "dummy patch content\n", (
                        "Patch file still has old content"
                    )

                    # Verify package.py was NOT modified (patch directive already existed)
                    final_package_content = package_py.read_text()
                    assert final_package_content == updated_content, (
                        "package.py should not be modified when patch directive exists"
                    )

                    # Verify there's still only one patch directive for @1.1
                    patch_count = final_package_content.count('when="@1.1"')
                    assert patch_count == 1, f"Expected 1 patch directive, found {patch_count}"

    def test_extract_patch_requires_git(self, tmp_path, mutable_mock_repo):
        """Test that extract-patch requires git-based source directory"""
        # URL-based package (None for git_url, versions dict for URL packages)
        commits = {"1.0": None, "1.1": None}  # URL packages don't have commits

        with custom_spack_repo(
            tmp_path, "test_url_extract", "urlpkg", "Urlpkg", None, commits
        ) as repo_info:
            work_dir = repo_info["work_dir"]

            # Create a NON-git source directory
            src_path = tmp_path / "setup" / "urlpkg-dev"
            src_path.mkdir()

            src_file = src_path / "code.c"
            src_file.write_text("// version 1.0\n")

            with working_directory(work_dir):
                # Create environment and develop
                env("create", "test_url")
                with ev.read("test_url") as e:
                    e.add("urlpkg@1.0")
                    e.concretize()
                    e.write()

                    develop("--no-clone", "-p", str(src_path), "urlpkg@1.0")

                    # Make a change
                    src_file.write_text("// version 1.0 with fix\n")

                    # Try to extract patch - should error because source is not git
                    with pytest.raises(Exception) as exc_info:
                        extract_patch("urlpkg")
                    assert "not a git repository" in str(exc_info.value)

    def test_extract_patch_next_on_existing_commit(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test that -A=.next with current commit matching existing version uses that version"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_next_existing", "gitpkg", "Gitpkg", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            with working_directory(work_dir):
                env("create", "test_next_existing")
                with ev.read("test_next_existing") as e:
                    e.add("gitpkg@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg"), default_wd=e.path
                    )

                    # We're on v1.1 commit, make uncommitted changes
                    modified_src = pathlib.Path(dev_path) / "main.c"
                    modified_src.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("modified on existing commit\\n"); return 0; }\n'
                    )

                    # Use -A=.next but we're on existing commit, should use @1.1
                    output = extract_patch("-A", ".next", "gitpkg")

                    # Should warn about using existing version
                    assert "matches existing version @1.1" in output
                    assert "Modifying patch" in output

                    # Verify package.py was updated for @1.1, NOT @1.1.0.1
                    updated_package_py = package_py.read_text()
                    patch_pattern = r'patch\([^)]*\.patch[^)]*when="@1\.1"[^)]*\)'
                    assert re.search(patch_pattern, updated_package_py), (
                        "package.py should have patch for @1.1"
                    )
                    # Make sure it didn't create 1.1.0.1
                    assert "1.1.0.1" not in updated_package_py

    def test_extract_patch_next_with_force_on_existing(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test that -A=.next --force errors when on existing version's commit"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_force", "gitpkg", "Gitpkg", git_url, commits
        ) as repo_info:
            work_dir = repo_info["work_dir"]

            with working_directory(work_dir):
                env("create", "test_force")
                with ev.read("test_force") as e:
                    e.add("gitpkg@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg"), default_wd=e.path
                    )

                    # We're on v1.1 commit, make uncommitted changes
                    modified_src = pathlib.Path(dev_path) / "main.c"
                    modified_src.write_text(
                        '#include <stdio.h>\nint main() { printf("test\\n"); return 0; }\n'
                    )

                    # Use -A=.next --force on existing commit, should error
                    with pytest.raises(Exception) as exc_info:
                        extract_patch("-A", ".next", "--force", "gitpkg")
                    assert "matches existing version" in str(exc_info.value)
                    assert "Cannot use --force" in str(exc_info.value)

    def test_extract_patch_next_autodetects_calver(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test that -A=.next auto-detects CalVer when latest version is CalVer format"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"

        # Create a package with CalVer versions
        import datetime

        today = datetime.date.today()
        calver_str = f"{today.year}.{today.month:02d}.{today.day:02d}"

        commits = {
            calver_str: git_repo_with_versions["commits"]["1.1"],  # Latest is calver
            "2026.01.15": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_calver_auto", "gitpkg", "Gitpkg", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            with working_directory(work_dir):
                env("create", "test_calver_auto")
                with ev.read("test_calver_auto") as e:
                    e.add(f"gitpkg@{calver_str}")
                    e.concretize()
                    e.write()

                    develop(f"gitpkg@{calver_str}")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg"), default_wd=e.path
                    )

                    # Move to a new commit
                    src_file = pathlib.Path(dev_path) / "main.c"
                    src_file.write_text(
                        '#include <stdio.h>\nint main() { printf("calver test\\n"); return 0; }\n'
                    )
                    subprocess.run(
                        ["git", "add", "."],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    subprocess.run(
                        ["git", "commit", "-m", "new commit"],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )

                    # Make uncommitted changes
                    src_file.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("calver test with patch\\n"); return 0; }\n'
                    )

                    # Use -A=.next, should auto-detect CalVer and generate a new calver
                    output = extract_patch("-A", ".next", "gitpkg")

                    # Should mention auto-detection
                    assert "Auto-detected CalVer" in output or "Generated" in output

                    # Verify it generated a CalVer-format version
                    updated_package_py = package_py.read_text()
                    # Should have YYYY.MM.DD format
                    import re

                    # Look for a version that looks like YYYY.MM.DD
                    assert re.search(r"202\d\.\d{2}\.\d{2}", updated_package_py)

    def test_extract_patch_removes_patch_on_empty_diff(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test that extract-patch removes patch directive when diff is empty and patch exists"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_remove_patch", "gitpkg5", "Gitpkg5", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            # Manually add an existing patch directive to the package
            original_content = package_py.read_text()
            existing_patch_name = "gitpkg5-existing.patch"
            patch_line = f'\n    patch("{existing_patch_name}", when="@1.1")\n'
            # Find the install method and insert before it
            updated_content = original_content.replace(
                "    def install(", f"{patch_line}\n    def install("
            )
            package_py.write_text(updated_content)

            # Create an existing patch file
            existing_patch_path = package_dir / existing_patch_name
            existing_patch_path.write_text("--- a/main.c\n+++ b/main.c\n@@ -1 +1 @@\n")

            with working_directory(work_dir):
                env("create", "test_remove_patch")
                with ev.read("test_remove_patch") as e:
                    e.add("gitpkg5@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg5@1.1")

                    # We're on v1.1 commit with NO uncommitted changes
                    # Extract patch should remove the patch directive
                    output = extract_patch("gitpkg5")

                    # Should report removing the patch
                    assert "No uncommitted changes" in output
                    assert "Removed patch" in output

                    # Verify package.py no longer has the patch directive
                    final_package_py = package_py.read_text()
                    assert existing_patch_name not in final_package_py, (
                        "Patch directive should have been removed"
                    )

                    # Verify patch file was deleted
                    assert not existing_patch_path.exists(), "Patch file should have been deleted"

    def test_extract_patch_warns_on_wrong_commit(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test that extract-patch warns when on different commit than expected for version"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_wrong_commit", "gitpkg6", "Gitpkg6", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            with working_directory(work_dir):
                env("create", "test_wrong_commit")
                with ev.read("test_wrong_commit") as e:
                    e.add("gitpkg6@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg6@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg6"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg6"), default_wd=e.path
                    )

                    # Move to a NEW commit (not in package.py)
                    src_file = pathlib.Path(dev_path) / "main.c"
                    src_file.write_text(
                        '#include <stdio.h>\nint main() { printf("moved commit\\n"); return 0; }\n'
                    )
                    subprocess.run(
                        ["git", "add", "."],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    subprocess.run(
                        ["git", "commit", "-m", "move to new commit"],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )

                    # Make uncommitted changes
                    src_file.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("moved commit with patch\\n"); return 0; }\n'
                    )

                    # Extract patch WITHOUT -A flag (uses concretized version)
                    output = extract_patch("gitpkg6")

                    # Should warn about being on different commit
                    assert "different commit than expected" in output
                    assert "Consider using -A=.next" in output

                    # Should still create patch for @1.1 (the concretized version)
                    updated_package_py = package_py.read_text()
                    patch_pattern = r'patch\([^)]*\.patch[^)]*when="@1\.1"[^)]*\)'
                    assert re.search(patch_pattern, updated_package_py), (
                        "package.py should have patch for @1.1"
                    )

    def test_extract_patch_explicit_new_version_git(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test -A with non-existent version on git-based package creates version directive"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_explicit_new", "gitpkg7", "Gitpkg7", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            with working_directory(work_dir):
                env("create", "test_explicit_new")
                with ev.read("test_explicit_new") as e:
                    e.add("gitpkg7@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg7@1.1")

                    # Get the developed source path
                    dev_entry = e.dev_specs["gitpkg7"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg7"), default_wd=e.path
                    )

                    # Move to a new commit
                    src_file = pathlib.Path(dev_path) / "main.c"
                    src_file.write_text(
                        '#include <stdio.h>\nint main() { printf("new version\\n"); return 0; }\n'
                    )
                    subprocess.run(
                        ["git", "add", "."],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    subprocess.run(
                        ["git", "commit", "-m", "new commit"],
                        cwd=dev_path,
                        check=True,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )

                    # Make uncommitted changes
                    src_file.write_text(
                        "#include <stdio.h>\n"
                        'int main() { printf("new version patched\\n"); return 0; }\n'
                    )

                    # Use -A with version that doesn't exist (2.0.0)
                    output = extract_patch("-A", "2.0.0", "gitpkg7")

                    # Should report creating new version
                    assert "does not exist" in output
                    assert 'version("2.0.0"' in output

                    # Should create patch for @2.0.0
                    updated_package_py = package_py.read_text()
                    patch_pattern = r'patch\([^)]*\.patch[^)]*when="@2\.0\.0"[^)]*\)'
                    assert re.search(patch_pattern, updated_package_py), (
                        "package.py should have patch for @2.0.0"
                    )

    def test_extract_patch_explicit_new_version_non_git(self, tmp_path, mutable_mock_repo):
        """Test -A with non-existent version on non-git package errors"""
        # URL-based package (None for git_url)
        commits = {"1.0": None, "1.1": None}

        with custom_spack_repo(
            tmp_path, "test_explicit_non_git", "urlpkg2", "Urlpkg2", None, commits
        ) as repo_info:
            work_dir = repo_info["work_dir"]

            # Create a git source directory (user initialized it manually)
            src_path = tmp_path / "setup" / "urlpkg2-dev"
            src_path.mkdir()

            subprocess.run(
                ["git", "init"],
                cwd=src_path,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            subprocess.run(
                ["git", "config", "user.email", "test@test.com"],
                cwd=src_path,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=src_path,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            src_file = src_path / "code.c"
            src_file.write_text("// version 1.0\n")
            subprocess.run(
                ["git", "add", "."],
                cwd=src_path,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            subprocess.run(
                ["git", "commit", "-m", "initial"],
                cwd=src_path,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            # Make a change
            src_file.write_text("// version 1.0 with fix\n")

            with working_directory(work_dir):
                env("create", "test_explicit_non_git")
                with ev.read("test_explicit_non_git") as e:
                    e.add("urlpkg2@1.0")
                    e.concretize()
                    e.write()

                    develop("--no-clone", "-p", str(src_path), "urlpkg2@1.0")

                    # Try to use -A with non-existent version - should error
                    with pytest.raises(Exception) as exc_info:
                        extract_patch("-A", "2.0.0", "urlpkg2")
                    assert "does not exist" in str(exc_info.value)
                    assert "non-git-based" in str(exc_info.value)

    def test_extract_patch_output_flag_new_filename(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test -o with new filename creates new patch directive"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "test_output_new", "gitpkg8", "Gitpkg8", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            # Manually add an existing patch
            original_content = package_py.read_text()
            existing_patch = "gitpkg8-existing.patch"
            patch_line = f'\n    patch("{existing_patch}", when="@1.1")\n'
            updated_content = original_content.replace(
                "    def install(", f"{patch_line}\n    def install("
            )
            package_py.write_text(updated_content)

            # Create existing patch file
            (package_dir / existing_patch).write_text("old patch\n")

            with working_directory(work_dir):
                env("create", "test_output_new")
                with ev.read("test_output_new") as e:
                    e.add("gitpkg8@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg8@1.1")

                    dev_entry = e.dev_specs["gitpkg8"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg8"), default_wd=e.path
                    )

                    # Make changes
                    src_file = pathlib.Path(dev_path) / "main.c"
                    src_file.write_text(
                        '#include <stdio.h>\nint main() { printf("new patch\\n"); return 0; }\n'
                    )

                    # Use -o with DIFFERENT filename
                    extract_patch("-o", "my-custom-fix.patch", "gitpkg8")

                    # Should create NEW patch directive (not update existing one)
                    final_content = package_py.read_text()
                    assert 'patch("my-custom-fix.patch"' in final_content
                    assert 'patch("gitpkg8-existing.patch"' in final_content

                    # Should have TWO patch directives for @1.1
                    assert final_content.count('when="@1.1"') == 2

                    # Both files should exist
                    assert (package_dir / "my-custom-fix.patch").exists()
                    assert (package_dir / existing_patch).exists()

    def test_extract_patch_output_flag_with_A_errors(
        self, tmp_path, mutable_mock_repo, git_repo_with_versions
    ):
        """Test -o with existing filename + -A flag errors"""
        git_repo_path = git_repo_with_versions["path"]
        git_url = f"file://{git_repo_path}"
        commits = {
            "1.1": git_repo_with_versions["commits"]["1.1"],
            "1.0": git_repo_with_versions["commits"]["1.0"],
        }

        with custom_spack_repo(
            tmp_path, "testoutputa", "gitpkg9", "Gitpkg9", git_url, commits
        ) as repo_info:
            package_dir = repo_info["package_dir"]
            work_dir = repo_info["work_dir"]
            package_py = package_dir / "package.py"

            # Add existing patch
            original_content = package_py.read_text()
            existing_patch = "gitpkg9-existing.patch"
            patch_line = f'\n    patch("{existing_patch}", when="@1.0")\n'
            updated_content = original_content.replace(
                "    def install(", f"{patch_line}\n    def install("
            )
            package_py.write_text(updated_content)
            (package_dir / existing_patch).write_text("old\n")

            with working_directory(work_dir):
                env("create", "testoutputa")
                with ev.read("testoutputa") as e:
                    e.add("gitpkg9@1.1")
                    e.concretize()
                    e.write()

                    develop("gitpkg9@1.1")

                    dev_entry = e.dev_specs["gitpkg9"]
                    dev_path = spack.config.canonicalize_path(
                        dev_entry.get("path", "gitpkg9"), default_wd=e.path
                    )

                    # Make changes
                    src_file = pathlib.Path(dev_path) / "main.c"
                    src_file.write_text(
                        '#include <stdio.h>\nint main() { printf("test\\n"); return 0; }\n'
                    )

                    # Try -o with existing filename + -A flag - should error
                    with pytest.raises(Exception) as exc_info:
                        extract_patch("-o", existing_patch, "-A", "1.1", "gitpkg9")

                    assert "already exists" in str(exc_info.value)
                    assert "Cannot use -o with -A" in str(exc_info.value)
