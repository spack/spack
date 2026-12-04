# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import contextlib
import os
import pathlib
import re
import subprocess
import textwrap
from typing import Dict

import pytest

import spack.caches
import spack.config
import spack.environment as ev
import spack.repo
import spack.util.filesystem as fs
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

    subprocess.run(["git", "init"], cwd=git_repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=git_repo_path,
        check=True,
        capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=git_repo_path,
        check=True,
        capture_output=True
    )

    commits = {}

    # Create v1.0
    src_file = git_repo_path / "main.c"
    src_file.write_text("#include <stdio.h>\nint main() { printf(\"version 1.0\\n\"); return 0; }\n")
    subprocess.run(["git", "add", "."], cwd=git_repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "v1.0"],
        cwd=git_repo_path,
        check=True,
        capture_output=True
    )
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=git_repo_path,
        check=True,
        capture_output=True,
        text=True
    )
    commits["1.0"] = result.stdout.strip()
    subprocess.run(["git", "tag", "v1.0"], cwd=git_repo_path, check=True, capture_output=True)

    # Create v1.1
    src_file.write_text("#include <stdio.h>\nint main() { printf(\"version 1.1\\n\"); return 0; }\n")
    subprocess.run(["git", "add", "."], cwd=git_repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "v1.1"],
        cwd=git_repo_path,
        check=True,
        capture_output=True
    )
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=git_repo_path,
        check=True,
        capture_output=True,
        text=True
    )
    commits["1.1"] = result.stdout.strip()
    subprocess.run(["git", "tag", "v1.1"], cwd=git_repo_path, check=True, capture_output=True)

    return {
        "path": git_repo_path,
        "commits": commits,
        "tags": ["v1.0", "v1.1"]
    }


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
        with ev.read("test") as e:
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
                ["git", "config", "user.email", "test@test.com"],
                cwd=repo_path,
                check=True
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=repo_path,
                check=True
            )

            # Create a file and commit it
            test_file = repo_path / "test.txt"
            test_file.write_text("initial content\n")
            subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
            subprocess.run(
                ["git", "commit", "-m", "initial commit"],
                cwd=repo_path,
                check=True
            )

            # Develop the package
            develop("--no-clone", "-p", str(repo_path), "mpich@1.0")

            # Try to extract patch (should warn about no changes)
            output = extract_patch("mpich")
            # Verify warning about no uncommitted changes
            assert "No uncommitted changes found" in output

    def test_extract_patch_with_changes(self, tmp_path):
        """Test extract-patch with uncommitted changes"""
        env("create", "test")
        with ev.read("test") as e:
            # Create a git repo in tmp_path
            repo_path = tmp_path / "mpich-repo"
            repo_path.mkdir()
            subprocess.run(["git", "init"], cwd=repo_path, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@test.com"],
                cwd=repo_path,
                check=True
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=repo_path,
                check=True
            )

            # Create a file and commit it
            test_file = repo_path / "test.txt"
            test_file.write_text("initial content\n")
            subprocess.run(["git", "add", "."], cwd=repo_path, check=True)
            subprocess.run(
                ["git", "commit", "-m", "initial commit"],
                cwd=repo_path,
                check=True
            )

            # Add and concretize the package
            e.add("mpich@1.0")
            e.concretize()
            e.write()

            # Develop the package
            develop("--no-clone", "-p", str(repo_path), "mpich@1.0")

            # Make a change
            test_file.write_text("modified content\n")

            # Extract patch (with --no-update-package to avoid modifying mock package)
            output = extract_patch("--no-update-package", "mpich")

            # Check that a patch file was created
            # The patch should be in the package directory
            import spack.repo
            pkg_cls = spack.repo.PATH.get_pkg_class("mpich")
            package_dir = os.path.dirname(pkg_cls.module.__file__)

            # Find the generated patch file
            patch_files = [f for f in os.listdir(package_dir) if f.startswith("mpich-") and f.endswith(".patch")]
            assert len(patch_files) > 0, "No patch file was created"

            # Verify the patch content
            patch_path = os.path.join(package_dir, patch_files[0])
            with open(patch_path, "r") as f:
                patch_content = f.read()

            assert "modified content" in patch_content
            assert "initial content" in patch_content

            # Clean up
            os.remove(patch_path)

    def test_extract_patch_git_based_package_simple(self, tmp_path, mutable_mock_repo, git_repo_with_versions):
        """Test extract-patch with a git-based package at same commit"""
        import textwrap
        import spack.repo

        # Organize test directories cleanly
        setup_dir = tmp_path / "setup"
        work_dir = tmp_path / "work"
        setup_dir.mkdir()
        work_dir.mkdir()

        git_repo_path = git_repo_with_versions["path"]
        v1_0_commit = git_repo_with_versions["commits"]["1.0"]
        v1_1_commit = git_repo_with_versions["commits"]["1.1"]

        # Create a custom package repository under spack_repo/ so it gets a python_path
        # (required for API v2.x repos) - also in setup area
        repo_root = setup_dir / "custom-package-repo"
        repo_path = repo_root / "spack_repo" / "test_git_extract"
        packages_path = repo_path / "packages"
        test_pkg_path = packages_path / "gitpkg"
        test_pkg_path.mkdir(parents=True)

        # TODO: I think the package definitions can be factored into the fixture to avoid
        # repetition
        # Write package.py with git-based versions
        package_py = test_pkg_path / "package.py"
        git_url = f"file://{git_repo_path}"
        package_py.write_text(textwrap.dedent(f"""
            from spack.package import *

            class Gitpkg(Package):
                homepage = "http://www.example.com"
                git = "{git_url}"

                version("1.1", commit="{v1_1_commit}")
                version("1.0", commit="{v1_0_commit}")

                def install(self, spec, prefix):
                    import shutil
                    shutil.copy("main.c", prefix)
        """))

        # Create repo.yaml with api v2.1 (required for python_path)
        repo_yaml = repo_path / "repo.yaml"
        repo_yaml.write_text("repo:\n  namespace: test_git_extract\n  api: v2.1\n")

        # Create and register our custom repository
        test_repo = spack.repo.Repo(str(repo_path), cache=spack.caches.MISC_CACHE)
        spack.repo.PATH.put_first(test_repo)

        try:
            # Create environment (goes in work_dir by using SPACK_ENV config)
            # Use a named environment to keep it simple
            import os
            old_cwd = os.getcwd()
            os.chdir(str(work_dir))

            env("create", "test_git")
            with ev.read("test_git") as e:
                e.add("gitpkg@1.1")
                e.concretize()
                e.write()

                develop("gitpkg@1.1")

                # Get the developed source path
                dev_entry = e.dev_specs["gitpkg"]
                dev_path = spack.config.canonicalize_path(
                    dev_entry.get("path", "gitpkg"),
                    default_wd=e.path
                )

                # Make a modification to the source
                import pathlib
                import re
                modified_src = pathlib.Path(dev_path) / "main.c"
                modified_src.write_text(
                    "#include <stdio.h>\nint main() { printf(\"version 1.1 PATCHED!\\n\"); return 0; }\n"
                )

                # Extract patch with package.py update
                extract_patch("gitpkg")

                # Verify package.py was updated with a patch directive for version 1.1
                # (since we're still at the v1.1 commit, no increment)
                updated_package_py = package_py.read_text()
                patch_pattern = r'patch\([^)]*\.patch[^)]*when="@1\.1"[^)]*\)'
                assert re.search(patch_pattern, updated_package_py), \
                    f"package.py missing patch directive with when='@1.1'"

                # Verify patch file was created
                patch_files = [f for f in os.listdir(test_pkg_path) if f.endswith(".patch")]
                assert len(patch_files) == 1, f"Expected 1 patch file, found {len(patch_files)}"

                patch_file = test_pkg_path / patch_files[0]
                patch_content = patch_file.read_text()

                # Verify patch contains the change
                assert "PATCHED!" in patch_content, "Patch missing the modification"
                assert "version 1.1" in patch_content, "Patch missing original content"

                # Test applying the patch to a fresh checkout
                fresh_checkout = tmp_path / "fresh-checkout"
                subprocess.run(
                    ["git", "clone", git_url, str(fresh_checkout)],
                    check=True,
                    capture_output=True
                )
                subprocess.run(
                    ["git", "checkout", v1_1_commit],
                    cwd=fresh_checkout,
                    check=True,
                    capture_output=True
                )

                # Apply the patch
                result = subprocess.run(
                    ["patch", "-p1", "-i", str(patch_file)],
                    cwd=fresh_checkout,
                    capture_output=True,
                    text=True
                )

                assert result.returncode == 0, f"Patch failed to apply: {result.stderr}"

                # Verify patched content
                patched_file = fresh_checkout / "main.c"
                patched_content = patched_file.read_text()
                assert "PATCHED!" in patched_content, "Applied patch doesn't contain modification"

                # Clean up
                patch_file.unlink()

        finally:
            # Restore working directory
            os.chdir(old_cwd)
            # Remove the temporary repo
            spack.repo.PATH.remove(test_repo)

    def test_extract_patch_git_moved_commit(self, tmp_path, mutable_mock_repo, git_repo_with_versions):
        """Test extract-patch when developed version has moved to a new commit"""
        import textwrap
        import spack.repo

        # Organize test directories
        setup_dir = tmp_path / "setup"
        work_dir = tmp_path / "work"
        setup_dir.mkdir()
        work_dir.mkdir()

        git_repo_path = git_repo_with_versions["path"]
        v1_0_commit = git_repo_with_versions["commits"]["1.0"]
        v1_1_commit = git_repo_with_versions["commits"]["1.1"]

        # Create a custom package repository
        repo_root = setup_dir / "custom-package-repo"
        repo_path = repo_root / "spack_repo" / "test_git_moved"
        packages_path = repo_path / "packages"
        test_pkg_path = packages_path / "gitpkg2"
        test_pkg_path.mkdir(parents=True)

        # Write package.py with git-based versions
        package_py = test_pkg_path / "package.py"
        git_url = f"file://{git_repo_path}"
        package_py.write_text(textwrap.dedent(f"""
            from spack.package import *

            class Gitpkg2(Package):
                homepage = "http://www.example.com"
                git = "{git_url}"

                version("1.1", commit="{v1_1_commit}")
                version("1.0", commit="{v1_0_commit}")

                def install(self, spec, prefix):
                    import shutil
                    shutil.copy("main.c", prefix)
        """))

        # Create repo.yaml
        repo_yaml = repo_path / "repo.yaml"
        repo_yaml.write_text("repo:\n  namespace: test_git_moved\n  api: v2.1\n")

        # Register the repository
        test_repo = spack.repo.Repo(str(repo_path), cache=spack.caches.MISC_CACHE)
        spack.repo.PATH.put_first(test_repo)

        try:
            # TODO: all imports at top please
            import os
            # TODO: use working dir context manager if this is still needed after delegating cleanup to fixture
            old_cwd = os.getcwd()
            os.chdir(str(work_dir))

            env("create", "test_moved")
            with ev.read("test_moved") as e:
                e.add("gitpkg2@1.1")
                e.concretize()
                e.write()

                develop("gitpkg2@1.1")

                # Get the developed source path
                dev_entry = e.dev_specs["gitpkg2"]
                dev_path = spack.config.canonicalize_path(
                    dev_entry.get("path", "gitpkg2"),
                    default_wd=e.path
                )

                # Move to a new commit (beyond v1.1)
                import pathlib
                src_file = pathlib.Path(dev_path) / "main.c"
                src_file.write_text(
                    "#include <stdio.h>\nint main() { printf(\"version 1.1 PLUS FIX\\n\"); return 0; }\n"
                )
                subprocess.run(["git", "add", "."], cwd=dev_path, check=True, capture_output=True)
                subprocess.run(
                    ["git", "commit", "-m", "fix after v1.1"],
                    cwd=dev_path,
                    check=True,
                    capture_output=True
                )

                # Now make an uncommitted change for the patch
                src_file.write_text(
                    "#include <stdio.h>\nint main() { printf(\"version 1.1 PLUS FIX AND PATCH\\n\"); return 0; }\n"
                )

                # Extract patch
                extract_patch("gitpkg2")

                # Verify package.py was updated with patch for 1.1.0.1 (incremented from 1.1)
                import re
                updated_package_py = package_py.read_text()
                patch_pattern = r'patch\([^)]*\.patch[^)]*when="@1\.1\.0\.1"[^)]*\)'
                assert re.search(patch_pattern, updated_package_py), \
                    f"package.py missing patch directive with when='@1.1.0.1'"

                # TODO: not clear why this is needed, I thought the repo fixture should handle cleaning this
                # Clean up
                patch_files = [f for f in os.listdir(test_pkg_path) if f.endswith(".patch")]
                for pf in patch_files:
                    (test_pkg_path / pf).unlink()

        finally:
            # TODO: shouldn't the fixture do this cleanup?
            os.chdir(old_cwd)
            spack.repo.PATH.remove(test_repo)

    # TODO: Add test for --apply-for-version/-A flag when implemented
    # The flag should let users specify the version: e.g., "-A develop" -> when="@develop"
    # Test would need: git repo with develop branch + extra commit beyond v1.1

    def test_extract_patch_fallback_non_git(self, tmp_path, mutable_mock_repo):
        """Test extract-patch fallback logic for non-git/tarball-based packages"""
        import textwrap
        import spack.repo
        import re

        # Organize test directories
        setup_dir = tmp_path / "setup"
        work_dir = tmp_path / "work"
        setup_dir.mkdir()
        work_dir.mkdir()

        # Create a package repository under spack_repo/ (API v2.x requirement)
        repo_root = setup_dir / "custom-package-repo"
        repo_path = repo_root / "spack_repo" / "test_url_extract"
        packages_path = repo_path / "packages"
        test_pkg_path = packages_path / "urlpkg"
        test_pkg_path.mkdir(parents=True)

        # Write package.py with URL-based versions (non-git)
        package_py = test_pkg_path / "package.py"
        package_py.write_text(textwrap.dedent("""
            from spack.package import *

            class Urlpkg(Package):
                homepage = "http://www.example.com"
                url = "http://www.example.com/urlpkg-1.0.tar.gz"

                version("1.0", sha256="0" * 64)
                version("1.1", sha256="1" * 64)

                def install(self, spec, prefix):
                    pass
        """))

        # Create repo.yaml with API v2.1
        repo_yaml = repo_path / "repo.yaml"
        repo_yaml.write_text("repo:\n  namespace: test_url_extract\n  api: v2.1\n")

        # Register the repository
        test_repo = spack.repo.Repo(str(repo_path), cache=spack.caches.MISC_CACHE)
        spack.repo.PATH.put_first(test_repo)

        try:
            # Set up working directory
            import os
            old_cwd = os.getcwd()
            os.chdir(str(work_dir))

            # Create a git source directory (even though package is URL-based,
            # user might still use git for local development)
            src_path = setup_dir / "urlpkg-dev"
            src_path.mkdir()
            subprocess.run(["git", "init"], cwd=src_path, check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@test.com"],
                cwd=src_path,
                check=True,
                capture_output=True
            )
            subprocess.run(
                ["git", "config", "user.name", "Test User"],
                cwd=src_path,
                check=True,
                capture_output=True
            )

            src_file = src_path / "code.c"
            src_file.write_text("// version 1.0\n")
            subprocess.run(["git", "add", "."], cwd=src_path, check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "initial"],
                cwd=src_path,
                check=True,
                capture_output=True
            )

            # Create environment and develop
            env("create", "test_url")
            with ev.read("test_url") as e:
                e.add("urlpkg@1.0")
                e.concretize()
                e.write()

                develop("--no-clone", "-p", str(src_path), "urlpkg@1.0")

                # Make a change
                src_file.write_text("// version 1.0 with fix\n")

                # Extract patch
                extract_patch("urlpkg")

                # Verify package.py was updated with patch for 1.0 (URL-based, no increment)
                import re
                updated_package_py = package_py.read_text()
                patch_pattern = r'patch\([^)]*\.patch[^)]*when="@1\.0"[^)]*\)'
                assert re.search(patch_pattern, updated_package_py), \
                    f"package.py missing patch directive with when='@1.0'"

                # Clean up
                patch_files = [f for f in os.listdir(test_pkg_path) if f.endswith(".patch")]
                for pf in patch_files:
                    (test_pkg_path / pf).unlink()

        finally:
            os.chdir(old_cwd)
            spack.repo.PATH.remove(test_repo)
