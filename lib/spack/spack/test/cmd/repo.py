# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import io
import os
import pathlib
import subprocess
import sys
from typing import Dict, Optional, Union

import pytest

import spack.cmd.repo
import spack.config
import spack.environment as ev
import spack.main
import spack.repo
import spack.repo_migrate
import spack.util.filesystem
import spack.util.lock
from spack.config import Configuration
from spack.error import SpackError
from spack.util.executable import Executable
from spack.util.filesystem import symlink, working_dir

repo = spack.main.SpackCommand("repo")
env = spack.main.SpackCommand("env")


def test_help_option():
    # Test 'spack repo --help' to check basic import works
    # and the command exits successfully
    repo("--help")
    assert repo.returncode in (None, 0)


def test_create_add_list_remove(mutable_config, tmp_path: pathlib.Path):
    # Create a new repository and check that the expected
    # files are there
    repo("create", str(tmp_path), "mockrepo")
    assert (tmp_path / "spack_repo" / "mockrepo" / "repo.yaml").exists()

    # Add the new repository and check it appears in the list output
    repo("add", "--scope=site", str(tmp_path / "spack_repo" / "mockrepo"))
    output = repo("list", "--scope=site")
    assert "mockrepo" in output

    # Then remove it and check it's not there
    repo("remove", "--scope=site", str(tmp_path / "spack_repo" / "mockrepo"))
    output = repo("list", "--scope=site")
    assert "mockrepo" not in output


def test_repo_remove_by_scope(mutable_config, tmp_path: pathlib.Path):
    # Create and add a new repo
    repo("create", str(tmp_path), "mockrepo")
    repo("add", "--scope=site", str(tmp_path / "spack_repo" / "mockrepo"))
    repo("add", "--scope=system", str(tmp_path / "spack_repo" / "mockrepo"))

    # Confirm that it is not removed when the scope is incorrect
    with pytest.raises(spack.main.SpackCommandError):
        repo("remove", "--scope=user", "mockrepo")
    output = repo("list")
    assert "mockrepo" in output

    # Confirm that when the scope is specified, it is only removed from that scope
    repo("remove", "--scope=site", "mockrepo")
    site_output = repo("list", "--scope=site")
    system_output = repo("list", "--scope=system")
    assert "mockrepo" not in site_output
    assert "mockrepo" in system_output

    # Confirm that when the scope is not specified, it is removed from top scope with it present
    repo("add", "--scope=site", str(tmp_path / "spack_repo" / "mockrepo"))
    repo("remove", "mockrepo")
    site_output = repo("list", "--scope=site")
    system_output = repo("list", "--scope=system")
    assert "mockrepo" not in site_output
    assert "mockrepo" in system_output

    # Check that the `--all-scopes` option removes from all scopes
    repo("add", "--scope=site", str(tmp_path / "spack_repo" / "mockrepo"))
    repo("remove", "--all-scopes", "mockrepo")
    output = repo("list")
    assert "mockrepo" not in output


def test_env_repo_path_vars_substitution(
    tmp_path: pathlib.Path,
    install_mockery,
    mutable_mock_env_path,
    monkeypatch,
    mutable_config: Configuration,
):
    """Test Spack correctly substitutes repo paths with environment variables when creating an
    environment from a manifest file."""

    monkeypatch.setenv("CUSTOM_REPO_PATH", ".")

    # setup environment from spack.yaml
    envdir = tmp_path / "env"
    envdir.mkdir()
    with working_dir(str(envdir)):
        with open("spack.yaml", "w", encoding="utf-8") as f:
            f.write(
                """\
spack:
  specs: []

  repos:
    current_dir: $CUSTOM_REPO_PATH
"""
            )
        # creating env from manifest file
        env("create", "test", "./spack.yaml")
        # check that repo path was correctly substituted with the environment variable
        current_dir = os.getcwd()
        with ev.read("test") as newenv:
            repos_specs = mutable_config.get("repos", default={}, scope=newenv.scope_name)
            assert current_dir in repos_specs.values()


OLD_7ZIP = b"""\
# some comment

from spack.package import *
from .blt import linker_helpers

class _7zip(Package):
    pass
"""

NEW_7ZIP = b"""\
# some comment

from spack_repo.builtin.build_systems.generic import Package
from spack.package import *
from ..blt.package import linker_helpers

class _7zip(Package):
    pass
"""

# this is written like this to be explicit about line endings and indentation
OLD_NUMPY = (
    b"# some comment\r\n"
    b"\r\n"
    b"import spack.pkg.builtin.foo, spack.pkg.builtin.bar\r\n"
    b"from spack.package import *\r\n"
    b"from something.unrelated import AutotoolsPackage\r\n"
    b"from spack.pkg.builtin.num7zip import _7zip\r\n"
    b"\r\n"
    b"\r\n"
    b"class PyNumpy(CMakePackage, AutotoolsPackage):\r\n"
    b"\tgenerator('ninja')\r\n"
    b"\r\n"
    b"\tdef example(self):\r\n"
    b"\t\t# unchanged comment: spack.pkg.builtin.foo.something\r\n"
    b"\t\treturn spack.pkg.builtin.foo.example(), foo, baz\r\n"
)

NEW_NUMPY = (
    b"# some comment\r\n"
    b"\r\n"
    b"import spack_repo.builtin.packages.foo.package, spack_repo.builtin.packages.bar.package\r\n"
    b"from spack_repo.builtin.build_systems.cmake import CMakePackage, generator\r\n"
    b"from spack.package import *\r\n"
    b"from something.unrelated import AutotoolsPackage\r\n"
    b"from spack_repo.builtin.packages._7zip.package import _7zip\r\n"
    b"\r\n"
    b"\r\n"
    b"class PyNumpy(CMakePackage, AutotoolsPackage):\r\n"
    b"\tgenerator('ninja')\r\n"
    b"\r\n"
    b"\tdef example(self):\r\n"
    b"\t\t# unchanged comment: spack.pkg.builtin.foo.something\r\n"
    b"\t\treturn spack_repo.builtin.packages.foo.package.example(), foo, baz\r\n"
)

OLD_NONTRIVIAL_IMPORT = b"""\
if True:
    from spack.pkg.builtin import (
        foo,
        bar as baz,
        num7zip as my7zip
    )

class NonTrivialImport(Package):
    pass
"""


NEW_NONTRIVIAL_IMPORT = b"""\
from spack_repo.builtin.build_systems.generic import Package


if True:
    import spack_repo.builtin.packages.foo.package as foo
    import spack_repo.builtin.packages.bar.package as baz
    import spack_repo.builtin.packages._7zip.package as my7zip

class NonTrivialImport(Package):
    pass
"""


def test_repo_migrate(tmp_path: pathlib.Path, config):
    old_root, _ = spack.repo.create_repo(str(tmp_path), "org.repo", package_api=(1, 0))
    pkgs_path = pathlib.Path(spack.repo.from_path(old_root).packages_path)
    new_root = pathlib.Path(old_root) / "spack_repo" / "org" / "repo"

    pkg_7zip_old = pkgs_path / "7zip" / "package.py"
    pkg_numpy_old = pkgs_path / "py-numpy" / "package.py"
    pkg_py_7zip_new = new_root / "packages" / "_7zip" / "package.py"
    pkg_py_numpy_new = new_root / "packages" / "py_numpy" / "package.py"

    pkg_7zip_old.parent.mkdir(parents=True)
    pkg_numpy_old.parent.mkdir(parents=True)

    pkg_7zip_old.write_bytes(OLD_7ZIP)
    pkg_numpy_old.write_bytes(OLD_NUMPY)

    repo("migrate", "--fix", old_root)

    # old files are not touched since they are moved
    assert pkg_7zip_old.read_bytes() == OLD_7ZIP
    assert pkg_numpy_old.read_bytes() == OLD_NUMPY

    # new files are created and have updated contents
    assert pkg_py_7zip_new.read_bytes() == NEW_7ZIP
    assert pkg_py_numpy_new.read_bytes() == NEW_NUMPY


def test_repo_migrate_relative_symlink(tmp_path: pathlib.Path, config):
    """Symlinks between files in the repo point to the relocated files after migration"""
    if not spack.util.filesystem.can_symlink():
        pytest.skip("Repos with symlinks cannot be migrated without symlink privileges")
    old_root, _ = spack.repo.create_repo(str(tmp_path), "org.repo", package_api=(1, 0))
    pkgs_path = pathlib.Path(spack.repo.from_path(old_root).packages_path)
    new_pkgs_path = pathlib.Path(old_root) / "spack_repo" / "org" / "repo" / "packages"

    (pkgs_path / "7zip").mkdir(parents=True)
    (pkgs_path / "py-numpy").mkdir(parents=True)
    (pkgs_path / "7zip" / "package.py").write_bytes(OLD_7ZIP)
    (pkgs_path / "py-numpy" / "package.py").write_bytes(OLD_NUMPY)
    (pkgs_path / "7zip" / "fix.patch").write_bytes(b"patch contents")
    symlink(os.path.join("..", "7zip", "fix.patch"), str(pkgs_path / "py-numpy" / "fix.patch"))

    repo("migrate", "--fix", old_root)

    new_link = new_pkgs_path / "py_numpy" / "fix.patch"
    assert new_link.exists()
    assert new_link.read_bytes() == b"patch contents"


@pytest.mark.only_windows("Test is for Windows specific behavior")
def test_repo_migrate_symlinks_without_symlink_support(
    tmp_path: pathlib.Path, config, monkeypatch
):
    """Repos with symlinks are not migrated if symlinks cannot be created, and are left as is"""
    if not spack.util.filesystem.can_symlink():
        pytest.skip("Test requires symlink privileges to create the repo")
    old_root, _ = spack.repo.create_repo(str(tmp_path), "org.repo", package_api=(1, 0))
    pkgs_path = pathlib.Path(spack.repo.from_path(old_root).packages_path)
    (pkgs_path / "7zip").mkdir(parents=True)
    (pkgs_path / "py-numpy").mkdir(parents=True)
    (pkgs_path / "7zip" / "package.py").write_bytes(OLD_7ZIP)
    (pkgs_path / "py-numpy" / "package.py").write_bytes(OLD_NUMPY)
    (pkgs_path / "7zip" / "fix.patch").write_bytes(b"patch contents")
    symlink(os.path.join("..", "7zip", "fix.patch"), str(pkgs_path / "py-numpy" / "fix.patch"))

    monkeypatch.setattr(spack.util.filesystem, "can_symlink", lambda: False)
    err = io.StringIO()
    success, _ = spack.repo_migrate.migrate_v1_to_v2(
        spack.repo.from_path(old_root), patch_file=None, err=err
    )

    assert not success
    assert "cannot create them" in err.getvalue()
    assert not (pathlib.Path(old_root) / "spack_repo").exists()


def test_migrate_diff(git: Executable, tmp_path: pathlib.Path):
    root, _ = spack.repo.create_repo(str(tmp_path), "foo", package_api=(2, 0))
    r = pathlib.Path(root)
    pkg_7zip = r / "packages" / "_7zip" / "package.py"
    pkg_py_numpy = r / "packages" / "py_numpy" / "package.py"
    pkg_broken = r / "packages" / "broken" / "package.py"
    pkg_nontrivial_import = r / "packages" / "non_trivial_import" / "package.py"

    pkg_7zip.parent.mkdir(parents=True)
    pkg_py_numpy.parent.mkdir(parents=True)
    pkg_broken.parent.mkdir(parents=True)
    pkg_nontrivial_import.parent.mkdir(parents=True)

    pkg_7zip.write_bytes(OLD_7ZIP)
    pkg_py_numpy.write_bytes(OLD_NUMPY)
    pkg_broken.write_bytes(b"syntax(error")
    pkg_nontrivial_import.write_bytes(OLD_NONTRIVIAL_IMPORT)

    stderr = io.StringIO()

    with open(tmp_path / "imports.patch", "wb") as patch_file:
        spack.repo_migrate.migrate_v2_imports(
            str(r / "packages"), str(r), patch_file=patch_file, err=stderr
        )

    err_output = stderr.getvalue()

    assert f"Skipping {pkg_broken}" in err_output

    # apply the patch and verify the changes
    with working_dir(str(r)):
        git("apply", str(tmp_path / "imports.patch"))

    # Git may change line endings upon applying the patch, so let Python normalize in TextIOWrapper
    # and compare strings instead of bytes.
    assert (
        pkg_7zip.read_text(encoding="utf-8")
        == io.TextIOWrapper(io.BytesIO(NEW_7ZIP), encoding="utf-8").read()
    )
    assert (
        pkg_py_numpy.read_text(encoding="utf-8")
        == io.TextIOWrapper(io.BytesIO(NEW_NUMPY), encoding="utf-8").read()
    )

    # the multi-line non-trivial import rewrite cannot be done in Python < 3.8 because it doesn't
    # support end_lineno in ast.ImportFrom. So here we check that it's either warned about or
    # modified correctly.
    if sys.version_info >= (3, 8):
        assert (
            pkg_nontrivial_import.read_text(encoding="utf-8")
            == io.TextIOWrapper(io.BytesIO(NEW_NONTRIVIAL_IMPORT), encoding="utf-8").read()
        )
    else:
        assert (
            f"{pkg_nontrivial_import}:2: cannot rewrite spack.pkg.builtin import statement"
            in err_output
        )


class MockRepo(spack.repo.Repo):
    def __init__(self, namespace: str):
        self.namespace = namespace


class MockDescriptor(spack.repo.RepoDescriptor):
    def __init__(self, to_construct: Dict[str, Union[spack.repo.Repo, Exception]]):
        self.to_construct = to_construct
        self.initialized = False

    def initialize(self, fetch=True, git=None) -> None:
        self.initialized = True

    def get_commit(self, git: Optional[Executable] = None):
        pass

    def update(self, git: Optional[Executable] = None, remote: Optional[str] = "origin") -> None:
        pass

    def construct(self, cache, overrides=None):
        assert self.initialized, "MockDescriptor must be initialized before construction"
        return self.to_construct


def make_repo_config(repo_config: Optional[dict] = None) -> spack.config.Configuration:
    """Create a Configuration instance with writable scope and optional repo configuration."""
    scope = spack.config.InternalConfigScope("test", {"repos": repo_config or {}})
    scope.writable = True
    config = spack.config.Configuration()
    config.push_scope(scope)
    return config


def test_add_repo_name_already_exists(tmp_path: pathlib.Path):
    """Test _add_repo raises error when name already exists in config."""
    # Set up existing config with the same name
    config = make_repo_config({"test_name": "/some/path"})

    # Should raise error when name already exists
    with pytest.raises(SpackError, match="A repository with the name 'test_name' already exists"):
        spack.cmd.repo._add_repo(
            str(tmp_path), name="test_name", scope=None, paths=[], destination=None, config=config
        )


def test_add_repo_destination_with_local_path(tmp_path: pathlib.Path):
    """Test _add_repo raises error when args are added that do not apply to local paths."""
    # Should raise error when destination is provided with local path
    with pytest.raises(
        SpackError, match="The 'destination' argument is only valid for git repositories"
    ):
        spack.cmd.repo._add_repo(
            str(tmp_path),
            name="test_name",
            scope=None,
            paths=[],
            destination="/some/destination",
            config=make_repo_config(),
        )
    with pytest.raises(SpackError, match="The --paths flag is only valid for git repositories"):
        spack.cmd.repo._add_repo(
            str(tmp_path),
            name="test_name",
            scope=None,
            paths=["path1", "path2"],
            destination=None,
            config=make_repo_config(),
        )


def test_add_repo_computed_key_already_exists(tmp_path: pathlib.Path, monkeypatch):
    """Test _add_repo raises error when computed key already exists in config."""

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor({str(tmp_path): MockRepo("test_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    # Should raise error when computed key already exists
    with pytest.raises(SpackError, match="A repository with the name 'test_repo' already exists"):
        spack.cmd.repo._add_repo(
            str(tmp_path),
            name=None,  # Will use namespace as key
            scope=None,
            paths=[],
            destination=None,
            config=make_repo_config({"test_repo": "/some/path"}),
        )


def test_add_repo_git_url_with_paths(monkeypatch):
    """Test _add_repo correctly handles git URL with multiple paths."""
    config = make_repo_config({"test_repo": "/some/path"})

    def mock_parse_config_descriptor(name, entry, lock):
        # Verify the entry has the expected git structure
        assert "git" in entry
        assert entry["git"] == "https://example.com/repo.git"
        assert entry["paths"] == ["path1", "path2"]
        return MockDescriptor({"/some/path": MockRepo("git_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    # Should succeed with git URL and multiple paths
    key = spack.cmd.repo._add_repo(
        "https://example.com/repo.git",
        name="git_test",
        scope=None,
        paths=["path1", "path2"],
        destination=None,
        config=config,
    )

    assert key == "git_test"
    repos = config.get("repos", scope=None)
    assert "git_test" in repos
    assert repos["git_test"]["git"] == "https://example.com/repo.git"
    assert repos["git_test"]["paths"] == ["path1", "path2"]


def test_add_repo_git_url_with_destination(monkeypatch):
    """Test _add_repo correctly handles git URL with destination."""
    config = make_repo_config({"test_repo": "/some/path"})

    def mock_parse_config_descriptor(name, entry, lock):
        # Verify the entry has the expected git structure
        assert "git" in entry
        assert entry["git"] == "https://example.com/repo.git"
        assert entry["destination"] == "/custom/destination"
        return MockDescriptor({"/some/path": MockRepo("git_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    # Should succeed with git URL and destination
    key = spack.cmd.repo._add_repo(
        "https://example.com/repo.git",
        name="git_test",
        scope=None,
        paths=[],
        destination="/custom/destination",
        config=config,
    )

    assert key == "git_test"
    repos = config.get("repos", scope=None)
    assert "git_test" in repos
    assert repos["git_test"]["git"] == "https://example.com/repo.git"
    assert repos["git_test"]["destination"] == "/custom/destination"


def test_add_repo_ssh_git_url_detection(monkeypatch):
    """Test _add_repo correctly detects SSH git URLs."""
    config = make_repo_config({"test_repo": "/some/path"})

    def mock_parse_config_descriptor(name, entry, lock):
        # Verify the entry has the expected git structure
        assert "git" in entry
        assert entry["git"] == "git@github.com:user/repo.git"
        return MockDescriptor({"/some/path": MockRepo("git_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    # Should detect SSH URL as git URL (colon not preceded by forward slash)
    key = spack.cmd.repo._add_repo(
        "git@github.com:user/repo.git",
        name="ssh_git_test",
        scope=None,
        paths=[],
        destination=None,
        config=config,
    )

    assert key == "ssh_git_test"
    repos = config.get("repos", scope=None)
    assert "ssh_git_test" in repos
    assert repos["ssh_git_test"]["git"] == "git@github.com:user/repo.git"


def test_add_repo_no_usable_repositories_error(monkeypatch):
    """Test that _add_repo raises SpackError when no usable repositories can be constructed."""
    config = make_repo_config()

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor(
            {"/path1": Exception("Invalid repo"), "/path2": Exception("Another error")}
        )

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    with pytest.raises(
        SpackError, match="No package repository could be constructed from /invalid/path"
    ):
        spack.cmd.repo._add_repo(
            "/invalid/path",
            name="test_repo",
            scope=None,
            paths=[],
            destination=None,
            config=config,
        )


def test_add_repo_multiple_repos_no_name_error(monkeypatch):
    """Test that _add_repo raises SpackError when multiple repositories found without
    specifying --name."""

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor({"/path1": MockRepo("repo1"), "/path2": MockRepo("repo2")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    with pytest.raises(
        SpackError, match="Multiple package repositories found, please specify a name"
    ):
        spack.cmd.repo._add_repo(
            "/path/with/multiple/repos",
            name=None,  # No name specified
            scope=None,
            paths=[],
            destination=None,
            config=make_repo_config(),
        )


def test_add_repo_git_url_basic_success(monkeypatch):
    """Test successful addition of a git repository."""
    config = make_repo_config()

    def mock_parse_config_descriptor(name, entry, lock):
        # Verify git entry structure
        assert isinstance(entry, dict)
        assert entry["git"] == "https://github.com/example/repo.git"
        return MockDescriptor({"/git/path": MockRepo("git_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    key = spack.cmd.repo._add_repo(
        "https://github.com/example/repo.git",
        name="test_git_repo",
        scope=None,
        paths=[],
        destination=None,
        config=config,
    )

    assert key == "test_git_repo"
    repos_config = config.get("repos", scope=None)
    assert "test_git_repo" in repos_config
    assert "git" in repos_config["test_git_repo"]


def test_add_repo_git_url_with_custom_destination(monkeypatch):
    """Test successful addition of a git repository with destination."""
    config = make_repo_config()

    def mock_parse_config_descriptor(name, entry, lock):
        # Verify git entry structure with destination
        assert isinstance(entry, dict)
        assert "git" in entry
        assert "destination" in entry
        assert entry["destination"] == "/custom/destination"
        return MockDescriptor({"/git/path": MockRepo("git_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    key = spack.cmd.repo._add_repo(
        "git@github.com:example/repo.git",
        name="test_git_repo",
        scope=None,
        paths=[],
        destination="/custom/destination",
        config=config,
    )

    assert key == "test_git_repo"


def test_add_repo_git_url_with_single_repo_path_new(monkeypatch):
    """Test successful addition of a git repository with repo_path."""
    config = make_repo_config()

    def mock_parse_config_descriptor(name, entry, lock):
        # Verify git entry structure with repo_path
        assert isinstance(entry, dict)
        assert "git" in entry
        assert "paths" in entry
        assert entry["paths"] == ["subdirectory/repo"]
        return MockDescriptor({"/git/path": MockRepo("git_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    key = spack.cmd.repo._add_repo(
        "https://github.com/example/repo.git",
        name="test_git_repo",
        scope=None,
        paths=["subdirectory/repo"],
        destination=None,
        config=config,
    )

    assert key == "test_git_repo"


def test_add_repo_local_path_success(monkeypatch, tmp_path: pathlib.Path):
    """Test successful addition of a local repository."""
    config = make_repo_config()

    def mock_parse_config_descriptor(name, entry, lock):
        # Verify local path entry
        assert isinstance(entry, str)
        return MockDescriptor({str(tmp_path): MockRepo("test_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    key = spack.cmd.repo._add_repo(
        str(tmp_path),
        name="test_local_repo",
        scope=None,
        paths=[],
        destination=None,
        config=config,
    )

    assert key == "test_local_repo"
    # Verify the local path was added
    repos_config = config.get("repos")
    assert "test_local_repo" in repos_config
    assert repos_config["test_local_repo"] == str(tmp_path)


def test_add_repo_auto_name_from_namespace(monkeypatch, tmp_path: pathlib.Path):
    """Test successful addition of a repository with auto-generated name from namespace."""
    config = make_repo_config()

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor({str(tmp_path): MockRepo("auto_name_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    key = spack.cmd.repo._add_repo(
        str(tmp_path),
        name=None,  # No name specified, should use namespace
        scope=None,
        paths=[],
        destination=None,
        config=config,
    )

    assert key == "auto_name_repo"
    # Verify the repo was added with the namespace as key
    repos_config = config.get("repos", scope=None)
    assert "auto_name_repo" in repos_config
    assert repos_config["auto_name_repo"] == str(tmp_path)


def test_add_repo_partial_repo_construction_warning(monkeypatch, capfd):
    """Test that _add_repo issues warnings for repos that can't be constructed but
    succeeds if at least one can be."""

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor(
            {
                "/good/path": MockRepo("good_repo"),
                "/bad/path": Exception("Failed to construct repo"),
            }
        )

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    key = spack.cmd.repo._add_repo(
        "/mixed/path",
        name="test_mixed_repo",
        scope=None,
        paths=[],
        destination=None,
        config=make_repo_config(),
    )

    assert key == "test_mixed_repo"

    # Check that a warning was issued for the failed repo
    captured = capfd.readouterr()
    assert "Skipping package repository" in captured.err


@pytest.mark.parametrize(
    "test_url,expected_type",
    [
        ("ssh://git@github.com/user/repo.git", "git"),  # ssh URL
        ("git://github.com/user/repo.git", "git"),  # git protocol
        ("user@host:repo.git", "git"),  # SSH short form
        ("file:///local/path", "git"),  # file URL
        ("/local/path", "local"),  # local path
        ("./relative/path", "local"),  # relative path
        ("C:\\Windows\\Path", "local"),  # Windows path
    ],
)
def test_add_repo_git_url_detection_edge_cases(monkeypatch, test_url, expected_type):
    """Test edge cases for git URL detection."""
    config = make_repo_config()

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor({"/path": MockRepo("test_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    spack.cmd.repo._add_repo(
        test_url, name=None, scope=None, paths=[], destination=None, config=config
    )

    entry = config.get("repos").get("test_repo")

    if expected_type == "git":
        assert entry == {"git": test_url}
    else:
        assert isinstance(entry, str)


def test_repo_set_git_config(mutable_config: Configuration):
    """Test that 'spack repo set' properly modifies git repository configurations."""
    # Set up initial git repository config in defaults scope
    git_url = "https://github.com/example/test-repo.git"
    initial_config = {"repos": {"test-repo": {"git": git_url}}}
    mutable_config.set("repos", initial_config["repos"], scope="site")

    # Test setting destination and paths
    repo("set", "--scope=user", "--destination", "/custom/path", "test-repo")
    repo("set", "--scope=user", "--path", "subdir1", "--path", "subdir2", "test-repo")

    # Check that the user config has the updated entry
    user_repos = mutable_config.get("repos", scope="user")
    assert user_repos["test-repo"]["paths"] == ["subdir1", "subdir2"]
    assert user_repos["test-repo"]["destination"] == "/custom/path"

    # Check that site scope is unchanged
    site_repos = mutable_config.get("repos", scope="site")
    assert "destination" not in site_repos["test-repo"]


def test_repo_set_nonexistent_repo(mutable_config):
    with pytest.raises(SpackError, match="No repository with namespace 'nonexistent'"):
        repo("set", "--destination", "/some/path", "nonexistent")


def test_repo_set_does_not_work_on_local_path(mutable_config: Configuration):
    mutable_config.set("repos", {"local-repo": "/local/path"}, scope="site")
    with pytest.raises(SpackError, match="is not a git repository"):
        repo("set", "--destination", "/some/path", "local-repo")


def test_add_repo_prepends_instead_of_appends(monkeypatch, tmp_path: pathlib.Path):
    """Test that newly added repositories are prepended to the configuration,
    giving them higher priority than existing repositories."""
    existing_path = str(tmp_path / "existing_repo")
    new_path = str(tmp_path / "new_repo")

    config = make_repo_config({"existing_repo": existing_path})

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor({new_path: MockRepo("new_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)

    # Add a new repository
    key = spack.cmd.repo._add_repo(
        path_or_repo=new_path,
        name="new_repo",
        scope=None,
        paths=[],
        destination=None,
        config=config,
    )

    assert key == "new_repo"

    # Check that the new repository is first in the configuration
    repos_config = config.get("repos", scope=None)
    repo_names = list(repos_config.keys())

    # The new repository should be first (highest priority)
    assert repo_names == ["new_repo", "existing_repo"]
    assert repos_config["new_repo"] == new_path
    assert repos_config["existing_repo"] == existing_path


def _commit_all(git: Executable, root: pathlib.Path) -> None:
    with working_dir(str(root)):
        git("add", "-f", ".")
        git("-c", "commit.gpgsign=false", "commit", "-m", "update")


@pytest.fixture
def invalid_git_repo(git: Executable, tmp_path: pathlib.Path, monkeypatch):
    """A git repository without a spack-repo-index.yaml, and its default checkout location."""
    package_repos = str(tmp_path / "package_repos")
    monkeypatch.setattr(spack.config, "package_repos_path", lambda: package_repos)

    upstream = tmp_path / "upstream"
    upstream.mkdir()
    (upstream / "README").write_text("not a package repository", encoding="utf-8")
    with working_dir(str(upstream)):
        git("init")
        git("config", "user.email", "testing@spack.io")
        git("config", "user.name", "Spack Testing")
    _commit_all(git, upstream)

    url = upstream.as_uri()
    descriptor = spack.repo.parse_config_descriptor(
        "test", {"git": url}, spack.repo.package_repository_lock(spack.config.CONFIG)
    )
    assert isinstance(descriptor, spack.repo.RemoteRepoDescriptor)
    return upstream, url, pathlib.Path(descriptor.destination)


@pytest.mark.regression("51038")
def test_repo_add_removes_new_checkout_on_failure(
    mutable_config: Configuration, git: Executable, invalid_git_repo
):
    """A failed `repo add` removes the checkout it created, so a retry clones again."""
    upstream, url, checkout = invalid_git_repo
    # Unrelated remote repositories and partial overrides do not prevent cleanup.
    mutable_config.set("repos", {"other": {"git": "https://example.com/other.git"}}, scope="site")
    mutable_config.set("repos", {"other": {"branch": "main"}}, scope="user")

    with pytest.raises(SpackError, match="No package repository could be constructed"):
        repo("add", url)
    assert not checkout.exists()

    root, _ = spack.repo.create_repo(str(upstream), "fixed")
    (pathlib.Path(root) / "packages" / ".keep").touch()
    (upstream / spack.repo.SPACK_REPO_INDEX_FILE_NAME).write_text(
        "repo_index:\n  paths:\n  - spack_repo/fixed\n", encoding="utf-8"
    )
    _commit_all(git, upstream)

    assert "Added repo to config with name 'fixed'" in repo("add", url)
    assert (checkout / ".git").exists()
    assert mutable_config.get("repos")["fixed"]["git"] == url


@pytest.mark.regression("51038")
def test_repo_add_removes_new_checkout_on_invalid_repo_yaml(
    mutable_config: Configuration, git: Executable, invalid_git_repo
):
    """Cleanup also happens when loading the repository exits with an error."""
    upstream, url, checkout = invalid_git_repo
    root, _ = spack.repo.create_repo(str(upstream), "broken")
    (pathlib.Path(root) / "repo.yaml").write_text("invalid: true\n", encoding="utf-8")
    _commit_all(git, upstream)

    output = repo("add", "--path", "spack_repo/broken", url, fail_on_error=False)
    assert "Invalid repo.yaml" in output
    assert not checkout.exists()


@pytest.mark.regression("51038")
def test_repo_add_keeps_existing_checkout_on_failure(
    mutable_config: Configuration, git: Executable, invalid_git_repo
):
    upstream, url, checkout = invalid_git_repo
    git("clone", str(upstream), str(checkout))

    with pytest.raises(SpackError, match="No package repository could be constructed"):
        repo("add", url)
    assert (checkout / "README").exists()


@pytest.mark.regression("51038")
def test_repo_add_keeps_custom_destination_on_failure(
    mutable_config: Configuration, tmp_path: pathlib.Path, invalid_git_repo
):
    _, url, _ = invalid_git_repo
    destination = tmp_path / "custom"

    with pytest.raises(SpackError, match="No package repository could be constructed"):
        repo("add", url, str(destination))
    assert (destination / "README").exists()


@pytest.mark.regression("51038")
@pytest.mark.parametrize("reference", ["git", "destination", "local"])
def test_repo_add_keeps_checkout_used_by_other_scope(
    mutable_config: Configuration, invalid_git_repo, reference: str
):
    """A checkout referenced from another scope is kept, even if that entry is overridden."""
    _, url, checkout = invalid_git_repo
    entries = {
        "git": {"git": url},
        "destination": {"destination": str(checkout)},
        "local": str(checkout / "spack_repo" / "other"),
    }
    mutable_config.set("repos", {"other": entries[reference]}, scope="site")
    mutable_config.set("repos", {"other": "/unrelated/repo"}, scope="user")
    assert mutable_config.get("repos")["other"] == "/unrelated/repo"

    with pytest.raises(SpackError, match="No package repository could be constructed"):
        repo("add", "--scope=user", url)
    assert (checkout / "README").exists()


@pytest.mark.regression("51038")
@pytest.mark.parametrize("failure", ["config", "remove"])
def test_repo_add_cleanup_error_keeps_original_error(
    mutable_config: Configuration, monkeypatch, invalid_git_repo, failure: str
):
    """An error during cleanup is reported as a warning and the original error is raised."""
    _, url, checkout = invalid_git_repo

    if failure == "config":
        repos_yaml = mutable_config.get_config_filename("system", "repos")
        pathlib.Path(repos_yaml).write_text("repos:\n  bad:\n    git: 3\n", encoding="utf-8")
        mutable_config.clear_caches()
    else:

        def fail_remove(path):
            raise OSError("cannot remove")

        monkeypatch.setattr(spack.cmd.repo.fs, "remove_linked_tree", fail_remove)

    output = repo("add", "--scope=user", url, fail_on_error=False)
    assert isinstance(repo.error, SpackError)
    assert "No package repository could be constructed" in str(repo.error)
    assert f"Could not clean up '{checkout}'" in output
    assert (checkout / ".git").exists()


@pytest.mark.regression("51038")
def test_repo_add_keeps_checkout_created_while_waiting_for_lock(
    mutable_config: Configuration, git: Executable, monkeypatch, invalid_git_repo
):
    """A checkout created by another process before the lock is acquired is kept."""
    upstream, url, checkout = invalid_git_repo
    lock_path = spack.repo.package_repository_lock(mutable_config).path
    acquire_write = spack.util.lock.Lock.acquire_write

    def concurrent_acquire_write(self, timeout=None):
        if self.path == lock_path and not checkout.exists():
            git("clone", str(upstream), str(checkout))
        return acquire_write(self, timeout)

    monkeypatch.setattr(spack.util.lock.Lock, "acquire_write", concurrent_acquire_write)

    with pytest.raises(SpackError, match="No package repository could be constructed"):
        repo("add", url)
    assert (checkout / "README").exists()


def _lock_is_held_elsewhere(path: str) -> bool:
    """Return True if another process cannot take a write lock on ``path``."""
    probe = (
        "import fcntl, sys\n"
        "with open(sys.argv[1], 'a') as f:\n"
        "    try:\n"
        "        fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "    except OSError:\n"
        "        sys.exit(1)\n"
    )
    return subprocess.call([sys.executable, "-c", probe, path]) == 1


@pytest.mark.regression("51038")
@pytest.mark.not_on_windows("Spack disables file locks on Windows")
def test_repo_add_holds_lock_until_cleanup(
    mutable_config: Configuration, monkeypatch, invalid_git_repo
):
    """Other processes are locked out from initialization through cleanup."""
    _, url, checkout = invalid_git_repo
    lock_path = spack.repo.package_repository_lock(mutable_config).path
    observed = {}

    def observe(owner, name):
        original = getattr(owner, name)

        def wrapper(*args, **kwargs):
            observed[name] = _lock_is_held_elsewhere(lock_path)
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, wrapper)

    observe(spack.repo.RemoteRepoDescriptor, "initialize")
    observe(spack.repo.RemoteRepoDescriptor, "construct")
    observe(spack.cmd.repo.fs, "remove_linked_tree")

    with pytest.raises(SpackError, match="No package repository could be constructed"):
        repo("add", url)

    assert observed == {"initialize": True, "construct": True, "remove_linked_tree": True}
    assert not checkout.exists()
    assert not _lock_is_held_elsewhere(lock_path)


def test_repo_list_format_flags(
    mutable_config: spack.config.Configuration, tmp_path: pathlib.Path
):
    """Test the --config-names and --namespaces flags for repo list command"""
    # Fake a git monorepo with two package repositories
    (tmp_path / "monorepo" / ".git").mkdir(parents=True)
    repo("create", str(tmp_path / "monorepo"), "repo_one")
    repo("create", str(tmp_path / "monorepo"), "repo_two")

    mutable_config.set(
        "repos",
        {
            # git repo that provides two package repositories
            "monorepo": {
                "git": "https://example.com/monorepo.git",
                "destination": str(tmp_path / "monorepo"),
                "paths": ["spack_repo/repo_one", "spack_repo/repo_two"],
            },
            # git repo that is not yet cloned
            "uninitialized": {
                "git": "https://example.com/uninitialized.git",
                "destination": str(tmp_path / "uninitialized"),
            },
            # invalid local repository
            "misconfigured": str(tmp_path / "misconfigured"),
        },
        scope="site",
    )

    # Test default table format, which shows one line per package repository
    table_output = repo("list")
    assert "[+] repo_one" in table_output
    assert "[+] repo_two" in table_output
    assert " -  uninitialized" in table_output
    assert "[-] misconfigured" in table_output

    # Test --namespaces flag
    namespaces_output = repo("list", "--namespaces")
    assert namespaces_output.strip().split("\n") == ["repo_one", "repo_two"]

    # Test --names flag
    config_names_output = repo("list", "--names")
    config_names_lines = config_names_output.strip().split("\n")
    assert config_names_lines == ["monorepo", "uninitialized", "misconfigured"]


def test_repo_list_json_output(mutable_config: spack.config.Configuration, tmp_path: pathlib.Path):
    """Test the --json flag for repo list command.

    This test verifies that:
    1. The --json flag produces valid JSON output
    2. The output contains the expected repository information
    3. Different repository types (installed, uninitialized, error)
       are correctly represented
    """
    import json

    # Fake a git monorepo with two package repositories
    monorepo_path = tmp_path / "monorepo"
    (monorepo_path / ".git").mkdir(parents=True)
    repo("create", str(monorepo_path), "repo_one")
    repo("create", str(monorepo_path), "repo_two")

    # Configure repositories in Spack
    test_repos = {
        # git repo that provides two package repositories
        "monorepo": {
            "git": "https://example.com/monorepo.git",
            "destination": str(monorepo_path),
            "paths": ["spack_repo/repo_one", "spack_repo/repo_two"],
        },
        # git repo that is not yet cloned
        "uninitialized": {
            "git": "https://example.com/uninitialized.git",
            "destination": str(tmp_path / "uninitialized"),
        },
        # invalid local repository
        "misconfigured": str(tmp_path / "misconfigured"),
    }
    mutable_config.set("repos", test_repos, scope="site")

    # Get and parse JSON output
    json_output = repo("list", "--json")
    repo_data = json.loads(json_output)

    # Verify we got a list of repositories
    assert isinstance(repo_data, list), "Expected JSON output to be a list"

    # Index repositories by namespace for easier validation
    repos_by_namespace = {}
    for item in repo_data:
        # Check all required fields are present
        required_fields = ["name", "namespace", "path", "api_version", "status", "error"]
        for field in required_fields:
            assert field in item, f"Repository missing required field: {field}"

        # Store by namespace for later validation
        repos_by_namespace[item["namespace"]] = item

    # Verify installed repositories (repo_one and repo_two)
    for namespace in ["repo_one", "repo_two"]:
        assert namespace in repos_by_namespace, f"Missing repository: {namespace}"
        repo_info = repos_by_namespace[namespace]
        assert repo_info["name"] == "monorepo", f"Incorrect name for {namespace}"
        assert repo_info["status"] == "installed", f"Incorrect status for {namespace}"
        assert repo_info["error"] is None, f"Unexpected error for {namespace}"
        assert repo_info["api_version"], f"Missing API version for {namespace}"

    # Verify uninitialized repository
    assert "uninitialized" in repos_by_namespace, "Missing uninitialized repository"
    uninit_repo = repos_by_namespace["uninitialized"]
    assert uninit_repo["name"] == "uninitialized", "Incorrect name for uninitialized repo"
    assert uninit_repo["status"] == "uninitialized", "Incorrect status for uninitialized repo"

    # Verify misconfigured repository
    assert "misconfigured" in repos_by_namespace, "Missing misconfigured repository"
    misc_repo = repos_by_namespace["misconfigured"]
    assert misc_repo["name"] == "misconfigured", "Incorrect name for misconfigured repo"
    assert misc_repo["status"] == "error", "Incorrect status for misconfigured repo"
    assert misc_repo["error"] is not None, "Missing error message for misconfigured repo"


@pytest.mark.parametrize(
    "repo_name,flags",
    [
        ("new_repo", []),
        ("new_repo", ["--branch", "develop"]),
        ("new_repo", ["--branch", "develop", "--remote", "upstream"]),
        ("new_repo", ["--tag", "v1.0"]),
        ("new_repo", ["--commit", "abc123"]),
    ],
)
def test_repo_update_successful_flags(
    monkeypatch, mutable_config: Configuration, repo_name, flags
):
    """Test repo update with flags."""

    def mock_parse_config_descriptor(name, entry, lock):
        return MockDescriptor({"/path": MockRepo("new_repo")})

    monkeypatch.setattr(spack.repo, "parse_config_descriptor", mock_parse_config_descriptor)
    monkeypatch.setattr(spack.repo, "RemoteRepoDescriptor", MockDescriptor)

    repos_config = mutable_config.get("repos")
    repos_config[repo_name] = {"git": "https://github.com/example/repo.git"}
    mutable_config.set("repos", repos_config)

    repo("update", repo_name, *flags)

    # check that the branch,tag,commit was updated in the configuration
    repos_config = mutable_config.get("repos")

    if "--branch" in flags:
        assert repos_config[repo_name]["branch"] == "develop"

    if "--tag" in flags:
        assert repos_config[repo_name]["tag"] == "v1.0"

    if "--commit" in flags:
        assert repos_config[repo_name]["commit"] == "abc123"


@pytest.mark.parametrize(
    "flags",
    [
        ["--branch", "develop"],
        ["--branch", "develop", "new_repo_1", "new_repo_2"],
        ["--branch", "develop", "unknown_repo"],
    ],
)
def test_repo_update_invalid_flags(monkeypatch, mutable_config, flags):
    """Test repo update with invalid flags."""

    with pytest.raises(SpackError):
        repo("update", *flags)


def test_repo_show_version_updates_no_changes(mock_git_package_changes):
    """Test that show-version-updates handles empty results gracefully"""
    test_repo, _, commits = mock_git_package_changes

    with spack.repo.use_repositories(test_repo):
        # Use the same commit for both refs - no changes
        output = repo("show-version-updates", test_repo.root, commits[-1], commits[-1])

        # Should have warning message
        assert "No packages were added or changed" in output

        # Should not have any specs
        assert "diff-test@" not in output


def test_repo_show_version_updates_success(mock_git_package_changes):
    """Test that show-version-updates successfully outputs the correct specs"""
    test_repo, _, commits = mock_git_package_changes

    with spack.repo.use_repositories(test_repo):
        # commits are ordered from newest to oldest after reversal
        # commits[-3] = add v2.1.5, commits[-5] = add v2.1.7 and v2.1.8
        # Find versions added between these commits
        # Includes v2.1.6 (git version), v2.1.7, and v2.1.8 (sha256 versions)
        output = repo("show-version-updates", test_repo.root, commits[-3], commits[-5])

        # Verify all three versions are included
        assert "diff-test@" in output
        assert "2.1.6" in output
        assert "2.1.7" in output
        assert "2.1.8" in output

        # Should have three specs
        lines = [
            line.strip()
            for line in output.strip().split("\n")
            if line.strip() and "Warning" not in line
        ]
        assert len(lines) == 3


def test_repo_show_version_updates_excludes_manual_packages(monkeypatch, mock_git_package_changes):
    """Test --no-manual-packages flag excludes packages with manual_download=True"""
    test_repo, _, commits = mock_git_package_changes

    with spack.repo.use_repositories(test_repo):
        # Set manual_download=True on the package
        pkg_class = spack.repo.PATH.get_pkg_class("diff-test")
        monkeypatch.setattr(pkg_class, "manual_download", True)

        # Run show-version-updates with --no-manual-packages flag
        output = repo(
            "show-version-updates",
            "--no-manual-packages",
            test_repo.root,
            commits[-3],
            commits[-5],
        )

        # Package should be excluded
        assert "diff-test@" not in output
        assert "No packages were added or changed" in output


def test_repo_show_version_updates_excludes_non_redistributable(
    monkeypatch, mock_git_package_changes
):
    """Test --only-redistributable flag excludes packages if redistribute_source returns False"""
    test_repo, _, commits = mock_git_package_changes

    with spack.repo.use_repositories(test_repo):
        # Set redistribute_source to return False
        pkg_class = spack.repo.PATH.get_pkg_class("diff-test")
        monkeypatch.setattr(pkg_class, "redistribute_source", classmethod(lambda cls, spec: False))

        # Run show-version-updates with --only-redistributable flag
        output = repo(
            "show-version-updates",
            "--only-redistributable",
            test_repo.root,
            commits[-3],
            commits[-5],
        )

        # Package should be excluded
        assert "diff-test@" not in output
        assert "No new package versions found" in output


def test_repo_show_version_updates_excludes_git_versions(mock_git_package_changes):
    """Test --no-git-versions flag excludes versions from git (tag/commit)"""
    test_repo, _, commits = mock_git_package_changes

    with spack.repo.use_repositories(test_repo):
        # commits[-4] = add v2.1.6 (git version), commits[-5] = add v2.1.7 and v2.1.8 (sha256)
        # Without --no-git-versions, v2.1.6 would be included
        output = repo(
            "show-version-updates", "--no-git-versions", test_repo.root, commits[-4], commits[-5]
        )

        # v2.1.6 (git version) should be excluded
        assert "2.1.6" not in output

        # v2.1.7 and v2.1.8 (sha256 versions) should be included
        assert "diff-test@" in output
        assert "2.1.7" in output
        assert "2.1.8" in output


def test_repo_show_version_updates_excludes_deprecated(monkeypatch, mock_git_package_changes):
    """Test --no-deprecated flag excludes versions marked with deprecated=True"""
    test_repo, _, commits = mock_git_package_changes

    with spack.repo.use_repositories(test_repo):
        # Mark version 2.1.7 as deprecated
        pkg_class = spack.repo.PATH.get_pkg_class("diff-test")
        for v in pkg_class.versions:
            if str(v) == "2.1.7":
                pkg_class.versions[v]["deprecated"] = True
                break

        # Run show-version-updates with --no-deprecated flag
        output = repo(
            "show-version-updates", "--no-deprecated", test_repo.root, commits[-3], commits[-5]
        )

        # v2.1.7 (deprecated) should be excluded
        assert "2.1.7" not in output

        # v2.1.6 and v2.1.8 (not deprecated) should be included
        assert "diff-test@" in output
        assert "2.1.6" in output
        assert "2.1.8" in output
