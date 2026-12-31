# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import hashlib
import os
import pathlib
import re

import pytest

import spack.binary_distribution
import spack.cmd.mirror
import spack.concretize
import spack.environment as ev
import spack.mirrors.utils
import spack.package_base
import spack.repo
import spack.spec
import spack.util.crypto
import spack.util.git
import spack.util.tty as tty
import spack.util.url as url_util
import spack.version
from spack.config import Configuration
from spack.main import SpackCommand, SpackCommandError
from spack.mirrors.utils import MirrorStatsForAllSpecs, MirrorStatsForOneSpec

config = SpackCommand("config")
mirror = SpackCommand("mirror")
env = SpackCommand("env")
add = SpackCommand("add")
concretize = SpackCommand("concretize")
install = SpackCommand("install")
buildcache = SpackCommand("buildcache")
uninstall = SpackCommand("uninstall")

pytestmark = pytest.mark.not_on_windows("does not run on windows")


@pytest.mark.disable_clean_stage_check
@pytest.mark.regression("8083")
def test_regression_8083(tmp_path: pathlib.Path, mock_packages, mock_fetch, config):
    output = mirror("create", "-d", str(tmp_path), "externaltool")
    assert "Skipping" in output
    assert "as it is an external spec" in output


# Unit tests should not be affected by the user's managed environments
@pytest.mark.regression("12345")
def test_mirror_from_env(
    mutable_mock_env_path,
    tmp_path: pathlib.Path,
    mock_packages,
    mock_fetch,
    mutable_config: Configuration,
):
    mirror_dir = str(tmp_path / "mirror")
    env_name = "test"

    env("create", env_name)
    with ev.read(env_name):
        add("trivial-install-test-package")
        add("git-test")
        concretize()
        with mutable_config.override("config:checksum", False):
            mirror("create", "-d", mirror_dir, "--all")

    e = ev.read(env_name)
    assert set(os.listdir(mirror_dir)) == set([s.name for s in e.user_specs])
    for spec in e.specs_by_hash.values():
        mirror_res = os.listdir(os.path.join(mirror_dir, spec.name))
        expected = ["%s.tar.gz" % spec.format("{name}-{version}")]
        assert mirror_res == expected


def test_mirror_cli_parallel_args(
    tmp_path,
    mock_packages,
    mock_fetch,
    mutable_mock_env_path,
    monkeypatch,
    mutable_config: Configuration,
):
    """Test the CLI parallel args"""
    mirror_dir = str(tmp_path / "mirror")
    env_name = "test-parallel"

    def mock_create_mirror_for_all_specs(mirror_specs, path, skip_unstable_versions, workers):
        assert path == mirror_dir
        assert workers == 2

    monkeypatch.setattr(
        spack.cmd.mirror, "create_mirror_for_all_specs", mock_create_mirror_for_all_specs
    )

    env("create", env_name)
    with ev.read(env_name):
        add("trivial-install-test-package")
        add("git-test")
        concretize()
        with mutable_config.override("config:checksum", False):
            mirror("create", "-d", mirror_dir, "--all", "-j", "2")


def test_mirror_from_env_parallel(
    tmp_path, mock_packages, mock_fetch, mutable_mock_env_path, mutable_config: Configuration
):
    """Directly test create_mirror_for_all_specs with parallel option"""
    mirror_dir = str(tmp_path / "mirror")
    env_name = "test-parallel"

    env("create", env_name)
    with ev.read(env_name):
        add("trivial-install-test-package")
        add("git-test")
        concretize()

    e = ev.read(env_name)
    specs = list(e.specs_by_hash.values())

    with mutable_config.override("config:checksum", False):
        mirror_stats = spack.cmd.mirror.create_mirror_for_all_specs(
            specs, mirror_dir, False, workers=2
        )

    assert len(mirror_stats.errors) == 0
    assert set(os.listdir(mirror_dir)) == set([s.name for s in e.user_specs])
    for spec in e.specs_by_hash.values():
        mirror_res = os.listdir(os.path.join(mirror_dir, spec.name))
        expected = ["%s.tar.gz" % spec.format("{name}-{version}")]
        assert mirror_res == expected


def test_mirror_stats_merge():
    """Test MirrorStats merge functionality"""
    spec1 = "package@1.0"
    spec2 = "package@2.0"
    spec3 = "package@3.0"

    s1 = MirrorStatsForOneSpec(spec1)
    s1.added("/test/path/1")
    s1.added("/test/path/2")
    s1.finalize()

    s2 = MirrorStatsForOneSpec(spec2)
    s2.already_existed("/test/path/3")
    s2.finalize()

    all_stats = MirrorStatsForAllSpecs()

    # Check before merge, should be empty
    present, mirrored, errors = all_stats.stats()
    assert len(present) == 0
    assert len(mirrored) == 0
    assert len(errors) == 0

    # Merge package 1 and 2
    all_stats.merge(s1)
    all_stats.merge(s2)

    # Check after merge
    present, mirrored, errors = all_stats.stats()
    assert present.count(spec2) == 1
    assert mirrored.count(spec1) == 1
    assert len(present) == 1
    assert len(mirrored) == 1
    assert len(errors) == 0

    # Merge package 3
    s3 = MirrorStatsForOneSpec(spec3)
    s3.already_existed("/test/path/4")
    s3.added("/test/path/5")
    s3.finalize()
    all_stats.merge(s3)

    present, mirrored, errors = all_stats.stats()
    assert present.count(spec3) == 1
    assert mirrored.count(spec3) == 1
    assert len(present) == 2
    assert len(mirrored) == 2
    assert len(errors) == 0


# Test for command line-specified spec in concretized environment
def test_mirror_spec_from_env(
    mutable_mock_env_path,
    tmp_path: pathlib.Path,
    mock_packages,
    mock_fetch,
    mutable_config: Configuration,
):
    mirror_dir = str(tmp_path / "mirror-B")
    env_name = "test"

    env("create", env_name)
    with ev.read(env_name):
        add("simple-standalone-test@0.9")
        concretize()
        with mutable_config.override("config:checksum", False):
            mirror("create", "-d", mirror_dir, "simple-standalone-test")

    e = ev.read(env_name)
    assert set(os.listdir(mirror_dir)) == set([s.name for s in e.user_specs])
    spec = e.concrete_roots()[0]
    mirror_res = os.listdir(os.path.join(mirror_dir, spec.name))
    expected = ["%s.tar.gz" % spec.format("{name}-{version}")]
    assert mirror_res == expected


@pytest.fixture
def source_for_pkg_with_hash(mock_packages, tmp_path: pathlib.Path):
    s = spack.concretize.concretize_one("trivial-pkg-with-valid-hash")
    local_url_basename = os.path.basename(s.package.url)
    local_path = tmp_path / local_url_basename
    local_path.write_text(s.package.hashed_content, encoding="utf-8")
    local_url = url_util.path_to_file_url(str(local_path))
    s.package.versions[spack.version.Version("1.0")]["url"] = local_url


def test_mirror_skip_unstable(
    tmp_path_factory: pytest.TempPathFactory, mock_packages, config, source_for_pkg_with_hash
):
    mirror_dir = str(tmp_path_factory.mktemp("mirror-dir"))

    specs = [
        spack.concretize.concretize_one(x) for x in ["git-test", "trivial-pkg-with-valid-hash"]
    ]
    spack.cmd.mirror.create(mirror_dir, specs, skip_unstable_versions=True)

    assert set(os.listdir(mirror_dir)) - set(["_source-cache"]) == set(
        ["trivial-pkg-with-valid-hash"]
    )


class MockMirrorArgs:
    def __init__(
        self,
        specs=None,
        all=False,
        file=None,
        versions_per_spec=None,
        dependencies=False,
        exclude_file=None,
        exclude_specs=None,
        directory=None,
        private=False,
    ):
        self.specs = specs or []
        self.all = all
        self.file = file
        self.versions_per_spec = versions_per_spec
        self.dependencies = dependencies
        self.exclude_file = exclude_file
        self.exclude_specs = exclude_specs
        self.private = private
        self.directory = directory


def test_exclude_specs(mock_packages, config):
    args = MockMirrorArgs(
        specs=["mpich"], versions_per_spec="all", exclude_specs="mpich@3.0.1:3.0.2 mpich@1.0"
    )

    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    expected_include = {
        spack.concretize.concretize_one(x) for x in ["mpich@3.0.3", "mpich@3.0.4", "mpich@3.0"]
    }
    expected_exclude = {spack.spec.Spec(x) for x in ["mpich@3.0.1", "mpich@3.0.2", "mpich@1.0"]}
    assert expected_include <= set(mirror_specs)
    assert not any(spec.satisfies(y) for spec in mirror_specs for y in expected_exclude)


def test_exclude_specs_public_mirror(mock_packages, config):
    args = MockMirrorArgs(
        specs=["no-redistribute-dependent"],
        versions_per_spec="all",
        dependencies=True,
        private=False,
    )

    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    assert not any(s.name == "no-redistribute" for s in mirror_specs)
    assert any(s.name == "no-redistribute-dependent" for s in mirror_specs)


def test_exclude_file(mock_packages, tmp_path: pathlib.Path, config):
    exclude_path = tmp_path / "test-exclude.txt"
    exclude_path.write_text(
        """\
mpich@3.0.1:3.0.2
mpich@1.0
""",
        encoding="utf-8",
    )

    args = MockMirrorArgs(specs=["mpich"], versions_per_spec="all", exclude_file=str(exclude_path))

    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    expected_include = {
        spack.concretize.concretize_one(x) for x in ["mpich@3.0.3", "mpich@3.0.4", "mpich@3.0"]
    }
    expected_exclude = {spack.spec.Spec(x) for x in ["mpich@3.0.1", "mpich@3.0.2", "mpich@1.0"]}
    assert expected_include <= set(mirror_specs)
    assert not any(spec.satisfies(y) for spec in mirror_specs for y in expected_exclude)


def test_mirror_remove_by_scope(mutable_config, tmp_path: pathlib.Path):
    # add a new mirror to two scopes
    mirror("add", "--scope=site", "mock", str(tmp_path / "mock_mirror"))
    mirror("add", "--scope=system", "mock", str(tmp_path / "mock_mirror"))

    # Confirm that it is not removed when the scope is incorrect
    with pytest.raises(SpackCommandError):
        mirror("remove", "--scope=user", "mock")
    output = mirror("list")
    assert "mock" in output

    # Confirm that when the scope is specified, it is only removed from that scope
    mirror("remove", "--scope=site", "mock")
    site_output = mirror("list", "--scope=site")
    system_output = mirror("list", "--scope=system")
    assert "mock" not in site_output
    assert "mock" in system_output

    # Confirm that when the scope is not specified, it is removed from top scope
    mirror("add", "--scope=site", "mock", str(tmp_path / "mock_mirror"))
    mirror("remove", "mock")
    site_output = mirror("list", "--scope=site")
    system_output = mirror("list", "--scope=system")
    assert "mock" not in site_output
    assert "mock" in system_output

    # Check that the `--all-scopes` option works
    mirror("add", "--scope=site", "mock", str(tmp_path / "mockrepo"))
    mirror("remove", "--all-scopes", "mock")
    output = mirror("list")
    assert "mock" not in output


def test_mirror_crud(mutable_config):
    mirror("add", "mirror", "http://spack.io")

    output = mirror("remove", "mirror")
    assert "Removed mirror" in output

    mirror("add", "mirror", "http://spack.io")

    # no-op
    output = mirror("set-url", "mirror", "http://spack.io")
    assert "No changes made" in output

    output = mirror("set-url", "--push", "mirror", "s3://spack-public")
    assert not output

    # no-op
    output = mirror("set-url", "--push", "mirror", "s3://spack-public")
    assert "No changes made" in output

    output = mirror("remove", "mirror")
    assert "Removed mirror" in output

    # Test S3 connection info token as variable
    mirror("add", "--s3-access-token-variable", "aaaaaazzzzz", "mirror", "s3://spack-public")

    output = mirror("remove", "mirror")
    assert "Removed mirror" in output

    def do_add_set_seturl_access_pair(
        id_arg, secret_arg, mirror_name="mirror", mirror_url="s3://spack-public"
    ):
        # Test connection info id/key
        output = mirror("add", id_arg, "foo", secret_arg, "bar", mirror_name, mirror_url)

        output = config("blame", "mirrors")
        assert all([x in output for x in ("foo", "bar", mirror_name, mirror_url)])

        output = mirror("set", id_arg, "foo_set", secret_arg, "bar_set", mirror_name)
        output = config("blame", "mirrors")
        assert all([x in output for x in ("foo_set", "bar_set", mirror_name, mirror_url)])
        if "variable" not in secret_arg:
            output = mirror(
                "set", id_arg, "foo_set", secret_arg + "-variable", "bar_set_var", mirror_name
            )
            output = config("blame", "mirrors")
            assert all([x in output for x in ("foo_set", "bar_set_var", mirror_name, mirror_url)])

        output = mirror(
            "set-url",
            id_arg,
            "foo_set_url",
            secret_arg,
            "bar_set_url",
            "--push",
            mirror_name,
            mirror_url + "-push",
        )
        output = config("blame", "mirrors")
        assert all(
            [
                x in output
                for x in ("foo_set_url", "bar_set_url", mirror_name, mirror_url + "-push")
            ]
        )

        output = mirror("set", id_arg, "a", mirror_name)
        assert "No changes made to mirror" not in output

        output = mirror("set", secret_arg, "b", mirror_name)
        assert "No changes made to mirror" not in output

        output = mirror("set-url", id_arg, "c", mirror_name, mirror_url)
        assert "No changes made to mirror" not in output

        output = mirror("set-url", secret_arg, "d", mirror_name, mirror_url)
        assert "No changes made to mirror" not in output

        output = mirror("remove", mirror_name)
        assert "Removed mirror" in output

        output = mirror("add", id_arg, "foo", mirror_name, mirror_url)
        assert "Expected both parts of the access pair to be specified. " in output

        output = mirror("set-url", id_arg, "bar", mirror_name, mirror_url)
        assert "Expected both parts of the access pair to be specified. " in output

        output = mirror("set", id_arg, "bar", mirror_name)
        assert "Expected both parts of the access pair to be specified. " in output

        output = mirror("remove", mirror_name)
        assert "Removed mirror" in output

        output = mirror("add", secret_arg, "bar", mirror_name, mirror_url)
        assert "Expected both parts of the access pair to be specified. " in output

        output = mirror("set-url", secret_arg, "bar", mirror_name, mirror_url)
        assert "Expected both parts of the access pair to be specified. " in output

        output = mirror("set", secret_arg, "bar", mirror_name)
        assert "Expected both parts of the access pair to be specified. " in output

        output = mirror("remove", mirror_name)
        assert "Removed mirror" in output

        output = mirror("list")
        assert "No mirrors configured" in output

    do_add_set_seturl_access_pair("--s3-access-key-id", "--s3-access-key-secret-variable")
    do_add_set_seturl_access_pair("--s3-access-key-id-variable", "--s3-access-key-secret-variable")

    # Test OCI connection info user/password
    do_add_set_seturl_access_pair("--oci-username", "--oci-password-variable")
    do_add_set_seturl_access_pair("--oci-username-variable", "--oci-password-variable")

    # Test S3 connection info with endpoint URL
    mirror(
        "add",
        "--s3-access-token-variable",
        "aaaaaazzzzz",
        "--s3-endpoint-url",
        "http://localhost/",
        "mirror",
        "s3://spack-public",
    )

    output = mirror("remove", "mirror")
    assert "Removed mirror" in output

    output = mirror("list")
    assert "No mirrors configured" in output

    # Test GCS Mirror
    mirror("add", "mirror", "gs://spack-test")

    output = mirror("remove", "mirror")
    assert "Removed mirror" in output

    output = mirror("list")
    assert "No mirrors configured" in output


def test_mirror_set_view(mutable_config):
    mirror("add", "mirror", "http://spack.io")
    output = mirror("list")
    assert "http://spack.io" in output
    assert "http://spack.io:someview" not in output

    mirror("set", "--view", "someview", "mirror")

    output = mirror("list")
    assert "http://spack.io:someview" in output


def test_mirror_nonexisting(mutable_config):
    with pytest.raises(SpackCommandError):
        mirror("remove", "not-a-mirror")

    with pytest.raises(SpackCommandError):
        mirror("set-url", "not-a-mirror", "http://spack.io")


def test_mirror_name_collision(mutable_config):
    mirror("add", "first", "1")

    with pytest.raises(SpackCommandError):
        mirror("add", "first", "1")


def test_mirror_add_archive(mock_archive, mutable_config, tmp_path: pathlib.Path):
    """An archive is stored content-addressed in the mirror, whether it is
    passed as a path or as a URL, and re-adding it is a no-op."""
    mirror_dir = str(tmp_path / "mirror")
    sha256 = spack.util.crypto.checksum(hashlib.sha256, mock_archive.archive_file)
    expected = os.path.join(mirror_dir, "_source-cache", "archive", sha256[:2], f"{sha256}.tar.gz")

    # Add by path
    output = mirror("add-archive", "-d", mirror_dir, mock_archive.archive_file)
    assert "Added archive" in output
    assert os.path.isfile(expected)

    # Adding the same archive again (by URL this time) is a no-op
    output = mirror("add-archive", "-d", mirror_dir, mock_archive.url)
    assert "already present" in output


# Unit tests should not be affected by the user's managed environments
def test_mirror_destroy(
    mutable_mock_env_path,
    install_mockery,
    mock_packages,
    mock_fetch,
    mock_archive,
    mutable_config,
    monkeypatch,
    tmp_path: pathlib.Path,
):
    # Create a temp mirror directory for buildcache usage
    mirror_dir = tmp_path / "mirror_dir"
    mirror_url = mirror_dir.as_uri()
    mirror("add", "atest", mirror_url)

    spec_name = "libdwarf"

    # Put a binary package in a buildcache
    install("--fake", "--no-cache", spec_name)
    buildcache("push", "-u", "-f", str(mirror_dir), spec_name)

    blobs_path = spack.binary_distribution.buildcache_relative_blobs_path()

    contents = os.listdir(str(mirror_dir))
    assert blobs_path in contents

    # Destroy mirror by name
    mirror("destroy", "-m", "atest")

    assert not os.path.exists(str(mirror_dir))

    uninstall("-y", spec_name)
    mirror("remove", "atest")


@pytest.mark.usefixtures("mock_packages")
class TestMirrorCreate:
    @pytest.mark.regression("31736", "31985")
    def test_all_specs_with_all_versions_dont_concretize(self):
        args = MockMirrorArgs(all=True, exclude_file=None, exclude_specs=None)
        mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
        assert all(not s.concrete for s in mirror_specs)

    @pytest.mark.parametrize(
        "cli_args,error_str",
        [
            (["create", "--file", "input.txt", "--all"], "cannot specify specs with a file if"),
            (["create", "--file", "input.txt", "hdf5"], "cannot specify specs with a file AND"),
            (["create"], "no packages were specified"),
            (
                ["create", "--all", "--versions-per-spec", "2"],
                "cannot specify '--versions_per-spec'",
            ),
            (["create", "--versions-per-spec", "0", "hdf5"], "must be a positive number"),
        ],
    )
    def test_error_conditions(self, cli_args, error_str):
        output = mirror(*cli_args, fail_on_error=False)
        assert error_str in output
        assert mirror.returncode == 2

    @pytest.mark.parametrize(
        "cli_args,not_expected",
        [
            (
                {
                    "specs": "boost bowtie callpath",
                    "exclude_specs": "bowtie",
                    "dependencies": False,
                },
                ["bowtie"],
            ),
            (
                {
                    "specs": "boost bowtie callpath",
                    "exclude_specs": "bowtie callpath",
                    "dependencies": False,
                },
                ["bowtie", "callpath"],
            ),
            (
                {
                    "specs": "boost bowtie callpath",
                    "exclude_specs": "bowtie",
                    "dependencies": True,
                },
                ["bowtie"],
            ),
        ],
    )
    def test_exclude_specs_from_user(self, cli_args, not_expected, config):
        mirror_specs = spack.cmd.mirror._specs_to_mirror(MockMirrorArgs(**cli_args))
        assert not any(s.satisfies(y) for s in mirror_specs for y in not_expected)

    @pytest.mark.parametrize("abstract_specs", [("bowtie", "callpath")])
    def test_specs_from_cli_are_the_same_as_from_file(
        self, abstract_specs, config, tmp_path: pathlib.Path
    ):
        args = MockMirrorArgs(specs=" ".join(abstract_specs))
        specs_from_cli = spack.cmd.mirror.concrete_specs_from_user(args)

        input_file = tmp_path / "input.txt"
        input_file.write_text("\n".join(abstract_specs))
        args = MockMirrorArgs(file=str(input_file))
        specs_from_file = spack.cmd.mirror.concrete_specs_from_user(args)

        assert specs_from_cli == specs_from_file

    @pytest.mark.parametrize(
        "input_specs,nversions",
        [("callpath", 1), ("mpich", 4), ("callpath mpich", 3), ("callpath mpich", "all")],
    )
    def test_versions_per_spec_produces_concrete_specs(self, input_specs, nversions, config):
        args = MockMirrorArgs(specs=input_specs, versions_per_spec=nversions)
        specs = spack.cmd.mirror.concrete_specs_from_user(args)
        assert all(s.concrete for s in specs)


def test_mirror_type(mutable_config: Configuration):
    """Test the mirror set command"""
    mirror("add", "example", "--type", "binary", "http://example.com")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "source": False,
        "binary": True,
    }

    mirror("set", "example", "--type", "source")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "source": True,
        "binary": False,
    }

    mirror("set", "example", "--type", "binary")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "source": False,
        "binary": True,
    }
    mirror("set", "example", "--type", "binary", "--type", "source")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "source": True,
        "binary": True,
    }


def test_mirror_set_2(mutable_config: Configuration):
    """Test the mirror set command"""
    mirror("add", "example", "http://example.com")
    mirror(
        "set",
        "example",
        "--push",
        "--url",
        "http://example2.com",
        "--s3-access-key-id",
        "username",
        "--s3-access-key-secret-variable",
        "password",
    )

    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "push": {
            "url": "http://example2.com",
            "access_pair": {"id": "username", "secret_variable": "password"},
        },
    }


def test_mirror_add_set_signed(mutable_config: Configuration):
    mirror("add", "--signed", "example", "http://example.com")
    assert mutable_config.get("mirrors:example") == {"url": "http://example.com", "signed": True}
    mirror("set", "--unsigned", "example")
    assert mutable_config.get("mirrors:example") == {"url": "http://example.com", "signed": False}
    mirror("set", "--signed", "example")
    assert mutable_config.get("mirrors:example") == {"url": "http://example.com", "signed": True}


def test_mirror_add_set_autopush(mutable_config: Configuration):
    # Add mirror without autopush
    mirror("add", "example", "http://example.com")
    assert mutable_config.get("mirrors:example") == "http://example.com"
    mirror("set", "--no-autopush", "example")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "autopush": False,
    }
    mirror("set", "--autopush", "example")
    assert mutable_config.get("mirrors:example") == {"url": "http://example.com", "autopush": True}
    mirror("set", "--no-autopush", "example")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "autopush": False,
    }
    mirror("remove", "example")

    # Add mirror with autopush
    mirror("add", "--autopush", "example", "http://example.com")
    assert mutable_config.get("mirrors:example") == {"url": "http://example.com", "autopush": True}
    mirror("set", "--autopush", "example")
    assert mutable_config.get("mirrors:example") == {"url": "http://example.com", "autopush": True}
    mirror("set", "--no-autopush", "example")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "autopush": False,
    }
    mirror("set", "--autopush", "example")
    assert mutable_config.get("mirrors:example") == {"url": "http://example.com", "autopush": True}
    mirror("remove", "example")


def test_mirror_set_autopush_keeps_fail_on_error(mutable_config: Configuration):
    mutable_config.set(
        "mirrors:example",
        {"url": "http://example.com", "autopush": {"enable": True, "fail_on_error": False}},
    )
    mirror("set", "--no-autopush", "example")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "autopush": {"enable": False, "fail_on_error": False},
    }
    mirror("set", "--autopush", "example")
    assert mutable_config.get("mirrors:example") == {
        "url": "http://example.com",
        "autopush": {"enable": True, "fail_on_error": False},
    }


@pytest.mark.require_provenance
@pytest.mark.disable_clean_stage_check
@pytest.mark.parametrize("mirror_knows_commit", (True, False))
def test_git_provenance_url_fails_mirror_resolves_commit(
    git,
    mock_git_repository,
    mock_packages,
    monkeypatch,
    tmp_path: pathlib.Path,
    mutable_config,
    mirror_knows_commit,
):
    """Extract git commit from a source mirror since other methods failed"""
    repo_path = mock_git_repository.path
    monkeypatch.setattr(
        spack.package_base.PackageBase, "git", f"file://{repo_path}", raising=False
    )
    monkeypatch.setattr(spack.util.git, "get_commit_sha", lambda x, y: None, raising=False)

    gold_commit = git("-C", repo_path, "rev-parse", "main", output=str).strip()
    # create a fake mirror
    mirror_path = str(tmp_path / "test-mirror")
    if mirror_knows_commit:
        mirror("create", "-d", mirror_path, f"git-test-commit@main commit={gold_commit}")
    else:
        mirror("create", "-d", mirror_path, "git-test-commit@main")
    mirror("add", "--type", "source", "test-mirror", mirror_path)

    spec = spack.concretize.concretize_one("git-test-commit@main")

    assert spec.package.fetcher.source_id() == gold_commit
    assert "commit" in spec.variants
    assert spec.variants["commit"].value == gold_commit


@pytest.mark.require_provenance
@pytest.mark.disable_clean_stage_check
def test_git_provenance_relative_to_mirror(
    git, mock_git_version_info, mock_packages, monkeypatch, tmp_path: pathlib.Path, mutable_config
):
    """Integration test to evaluate how commit resolution should behave with a mirror

    We want to confirm that the mirror doesn't break users ability to get a more recent commit
    Use `mock_git_version_info` repo because it has function scope and we can mess with the git
    history.
    """
    repo_path, _, _ = mock_git_version_info
    monkeypatch.setattr(
        spack.package_base.PackageBase, "git", f"file://{repo_path}", raising=False
    )

    # create a fake mirror
    mirror_path = str(tmp_path / "test-mirror")
    mirror("create", "-d", mirror_path, "git-test-commit@main")
    mirror("add", "--type", "source", "test-mirror", mirror_path)
    mirror_commit = git("-C", repo_path, "rev-parse", "main", output=str).strip()

    # push the commit past mirror
    git("-C", repo_path, "checkout", "main", output=str)
    git("-C", repo_path, "commit", "--no-gpg-sign", "--allow-empty", "-m", "bump sha")
    head_commit = git("-C", repo_path, "rev-parse", "main", output=str).strip()

    spec_mirror = spack.concretize.concretize_one("git-test-commit@main")
    assert spec_mirror.variants["commit"].value == mirror_commit

    spec_head = spack.concretize.concretize_one(f"git-test-commit@main commit={head_commit}")
    assert spec_head.variants["commit"].value == head_commit


@pytest.mark.usefixtures("mock_packages")
def test_mirror_skip_placeholder_pkg(tmp_path: pathlib.Path):
    """Test a placeholder package which should skip during mirror all"""
    from spack.repo import PATH

    spec = spack.spec.Spec("placeholder@1.5")
    pkg_cls = PATH.get_pkg_class(spec.name)
    pkg_obj = pkg_cls(spec)
    mirror_cache = spack.mirrors.utils.get_mirror_cache(str(tmp_path))
    mirror_stats = spack.mirrors.utils.MirrorStatsForOneSpec(spec)
    result = spack.mirrors.utils.create_mirror_from_package_object(
        pkg_obj, mirror_cache, mirror_stats
    )
    assert result is False
    assert not mirror_stats.errors


@pytest.mark.disable_clean_stage_check
@pytest.mark.parametrize(
    "extra_args,expected",
    [
        ([], {"deprecated-tool-2.0.tar.gz"}),
        (["--deprecated"], {"deprecated-tool-1.0.tar.gz", "deprecated-tool-2.0.tar.gz"}),
    ],
)
def test_mirror_create_skips_disallowed_versions(
    extra_args, expected, tmp_path: pathlib.Path, mock_packages, mock_fetch, mutable_config
):
    """Tests that expanding the versions of a spec skips the versions the deprecation policy does
    not allow, unless --deprecated is passed.
    """
    mirror_dir = tmp_path / "mirror"
    mutable_config.set("config:checksum", False)
    mirror(
        "create",
        "-d",
        str(mirror_dir),
        "--versions-per-spec",
        "all",
        *extra_args,
        "deprecated-tool",
    )
    assert set(os.listdir(mirror_dir / "deprecated-tool")) == expected


def test_versions_per_spec_counts_allowed_versions(mock_packages, mutable_config):
    """Tests that versions skipped by the deprecation policy do not count towards the number of
    versions per spec.
    """
    # Allows deprecated-with-labels@2.0 and @1.0, but not @3.0
    mutable_config.set(
        "packages:deprecated-with-labels:deprecation:allow",
        [{"labels": ["CVE-2026-0002", "GHSA-aaaa-bbbb-cccc"]}, {"reason": ["unspecified"]}],
    )
    args = MockMirrorArgs(specs="deprecated-with-labels", versions_per_spec=2)
    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    assert {str(s.version) for s in mirror_specs} == {"2.0", "1.0"}


def test_mirror_all_skips_disallowed_versions(mock_packages, config):
    """Tests that mirroring every package skips the versions the deprecation policy does not
    allow.
    """
    args = MockMirrorArgs(all=True)
    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    assert {str(s.version) for s in mirror_specs if s.name == "deprecated-tool"} == {"2.0"}


@pytest.mark.parametrize("versions_per_spec", [3, "all"])
def test_versions_per_spec_skips_versions_with_disallowed_dependencies(
    versions_per_spec, mock_packages, config, repo_builder
):
    """Tests that expanding the versions of a spec skips the versions that need a dependency the
    deprecation policy does not allow.
    """
    repo_builder.add_package("pinned", dependencies=[("deprecated-tool@1.0", None, "@1.0")])
    args = MockMirrorArgs(specs="pinned", versions_per_spec=versions_per_spec)
    with spack.repo.use_repositories(repo_builder.root, override=False):
        mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    assert {str(s.version) for s in mirror_specs} == {"3.0", "2.0"}


def test_versions_per_spec_do_not_get_patches_of_other_versions(mock_packages, config):
    """Tests that the additional versions of a spec are concretized with their own patches."""
    args = MockMirrorArgs(specs="patch", versions_per_spec=3)
    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    assert {str(s.version) for s in mirror_specs} == {"2.0", "1.0.2", "1.0.1"}


@pytest.mark.parametrize("versions_per_spec", [3, "all"])
def test_versions_per_spec_follow_the_request(versions_per_spec, mock_packages, config):
    """Tests that the additional versions of a spec match its version range, and have the
    variants it requests.
    """
    args = MockMirrorArgs(specs="variant-values@2: v=foo", versions_per_spec=versions_per_spec)
    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    assert {str(s.version) for s in mirror_specs} == {"3.0", "2.0"}
    assert all(s.satisfies("v=foo") for s in mirror_specs)


def test_mirror_all_reports_skipped_versions_once(mock_packages, config, capsys, monkeypatch):
    """Tests that mirroring every package reports the versions skipped by the deprecation policy
    with a single line, lists them only when verbose, and leaves out the excluded ones.
    """
    args = MockMirrorArgs(all=True, exclude_specs="deprecated-with-labels")

    spack.cmd.mirror._specs_to_mirror(args)
    out = capsys.readouterr().out
    summary = re.findall(r"Skipping (\d+) deprecated versions? not allowed", out)
    assert len(summary) == 1
    assert "deprecated-tool@1.0" not in out

    monkeypatch.setattr(tty, "_verbose", True)
    spack.cmd.mirror._specs_to_mirror(args)
    listed = re.findall(r"Skipping (\S+@\S+): not allowed", capsys.readouterr().out)
    assert "deprecated-tool@1.0" in listed
    assert not any(x.startswith("deprecated-with-labels@") for x in listed)
    assert len(listed) == int(summary[0])


def test_versions_per_spec_skips_versions_with_invalid_variant_values(mock_packages, config):
    """Tests that expanding the versions of a spec skips the versions that do not accept the
    variant values it requests.
    """
    args = MockMirrorArgs(specs="variant-values v=bar", versions_per_spec=3)
    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    assert {str(s.version) for s in mirror_specs} == {"3.0", "2.0"}


def test_mirror_all_keeps_versions_fixed_by_patches(mock_packages, config):
    """Tests that mirroring every package keeps a version whose refused labels a patch of the
    package fixes, and skips the versions with a label no patch fixes.
    """
    args = MockMirrorArgs(all=True)
    mirror_specs = spack.cmd.mirror._specs_to_mirror(args)
    versions = {str(s.version) for s in mirror_specs if s.name == "deprecated-patched"}
    assert versions == {"1.1", "1.0"}
