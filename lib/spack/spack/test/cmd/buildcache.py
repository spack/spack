# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import errno
import json
import os
import pathlib
import shutil
import urllib.parse
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import pytest

import spack.binary_distribution
import spack.buildcache_migrate as migrate
import spack.buildcache_prune
import spack.cmd.buildcache
import spack.concretize
import spack.config
import spack.environment as ev
import spack.error
import spack.main
import spack.mirrors.mirror
import spack.spec
import spack.store
import spack.util.url as url_util
import spack.util.web as web_util
from spack.active_environment import active_environment
from spack.old_installer import PackageInstaller
from spack.paths import test_path
from spack.test.installer.conftest import create_dag
from spack.url_buildcache import (
    BuildcacheComponent,
    URLBuildcacheEntry,
    URLBuildcacheEntryV2,
    check_mirror_for_layout,
    get_entries_from_cache,
    get_url_buildcache_class,
)
from spack.util.filesystem import copy_tree, find, getuid
from spack.util.lang import nullcontext

buildcache = spack.main.SpackCommand("buildcache")
install = spack.main.SpackCommand("install")
env = spack.main.SpackCommand("env")
add = spack.main.SpackCommand("add")
gpg = spack.main.SpackCommand("gpg")
mirror = spack.main.SpackCommand("mirror")
uninstall = spack.main.SpackCommand("uninstall")

pytestmark = pytest.mark.not_on_windows("does not run on windows")


@pytest.fixture()
def mock_get_specs(database, monkeypatch):
    specs = database.query_local()
    monkeypatch.setattr(
        spack.binary_distribution, "update_cache_and_get_specs", lambda *args, **kwargs: specs
    )


@pytest.fixture()
def mock_get_specs_multiarch(database, monkeypatch):
    specs = [spec.copy() for spec in database.query_local()]

    # make one spec that is NOT the test architecture
    for spec in specs:
        if spec.name == "mpileaks":
            spec.architecture = spack.spec.ArchSpec("linux-rhel7-x86_64")
            break

    monkeypatch.setattr(
        spack.binary_distribution, "update_cache_and_get_specs", lambda *args, **kwargs: specs
    )


@pytest.mark.db
@pytest.mark.regression("13757")
def test_buildcache_list_duplicates(mock_get_specs):
    output = buildcache("list", "mpileaks", "@2.3")

    assert output.count("mpileaks") == 3


@pytest.mark.db
@pytest.mark.regression("17827")
def test_buildcache_list_allarch(database, mock_get_specs_multiarch):
    output = buildcache("list", "--allarch")
    assert output.count("mpileaks") == 3

    output = buildcache("list")
    assert output.count("mpileaks") == 2


def tests_buildcache_create_env(
    install_mockery, mock_fetch, tmp_path: pathlib.Path, mutable_mock_env_path
):
    """ "Ensure that buildcache create creates output files from env"""
    pkg = "trivial-install-test-package"

    env("create", "--without-view", "test")
    with ev.read("test"):
        add(pkg)
        install()

        buildcache("push", "--unsigned", str(tmp_path))

    spec = spack.concretize.concretize_one(pkg)

    mirror_url = tmp_path.as_uri()

    cache_class = get_url_buildcache_class(
        layout_version=spack.binary_distribution.CURRENT_BUILD_CACHE_LAYOUT_VERSION
    )
    cache_entry = cache_class(mirror_url, spec, allow_unsigned=True)
    assert cache_entry.exists([BuildcacheComponent.SPEC, BuildcacheComponent.TARBALL])
    cache_entry.destroy()


def test_buildcache_create_fails_on_noargs(tmp_path: pathlib.Path):
    """Ensure that buildcache create fails when given no args or
    environment."""
    with pytest.raises(spack.main.SpackCommandError):
        buildcache("push", "--unsigned", str(tmp_path))


@pytest.mark.skipif(getuid() == 0, reason="user is root")
def test_buildcache_create_fail_on_perm_denied(
    install_mockery, mock_fetch, tmp_path: pathlib.Path
):
    """Ensure that buildcache create fails on permission denied error."""
    install("trivial-install-test-package")

    tmp_path.chmod(0)
    with pytest.raises(OSError) as error:
        buildcache("push", "--unsigned", str(tmp_path), "trivial-install-test-package")
    assert error.value.errno == errno.EACCES
    tmp_path.chmod(0o700)


def test_update_key_index(
    tmp_path: pathlib.Path,
    mutable_mock_env_path,
    install_mockery,
    mock_packages,
    mock_fetch,
    mock_stage,
    mock_gnupghome,
):
    """Test the update-index command with the --keys option"""
    working_dir = tmp_path / "working_dir"
    working_dir.mkdir()

    mirror_dir = working_dir / "mirror"
    mirror_url = mirror_dir.as_uri()

    mirror("add", "test-mirror", mirror_url)

    gpg("create", "Test Signing Key", "nobody@nowhere.com")

    s = spack.concretize.concretize_one("libdwarf")

    # Install a package
    install("--fake", s.name)

    # Put installed package in the buildcache, which, because we're signing
    # it, should result in the public key getting pushed to the buildcache
    # as well.
    buildcache("push", str(mirror_dir), s.name)

    # Now make sure that when we pass the "--keys" argument to update-index
    # it causes the index to get update.
    buildcache("update-index", "--keys", str(mirror_dir))

    key_dir_list = os.listdir(
        os.path.join(str(mirror_dir), spack.binary_distribution.buildcache_relative_keys_path())
    )

    uninstall("-y", s.name)
    mirror("rm", "test-mirror")

    assert "keys.manifest.json" in key_dir_list


def test_buildcache_autopush(tmp_path: pathlib.Path, install_mockery, mock_fetch):
    """Test buildcache with autopush"""
    mirror_dir = tmp_path / "mirror"
    mirror_autopush_dir = tmp_path / "mirror_autopush"

    mirror("add", "--unsigned", "mirror", mirror_dir.as_uri())
    mirror("add", "--autopush", "--unsigned", "mirror-autopush", mirror_autopush_dir.as_uri())

    s = spack.concretize.concretize_one("libdwarf")

    # Install and generate build cache index
    PackageInstaller([s.package], fake=True, explicit=True).install()

    manifest_file = URLBuildcacheEntry.get_manifest_filename(s)
    specs_dirs = os.path.join(
        *URLBuildcacheEntry.get_relative_path_components(BuildcacheComponent.SPEC), s.name
    )

    assert not (mirror_dir / specs_dirs / manifest_file).exists()
    assert (mirror_autopush_dir / specs_dirs / manifest_file).exists()


@pytest.fixture(
    params=[
        # A regular file where the mirror directory should be makes the upload fail
        ("not_a_dir", [], spack.binary_distribution.PushToBuildCacheError),
        # An unset access token variable makes resolving the credentials fail
        (
            "mirror",
            ["--s3-access-token-variable", "SPACK_TEST_UNSET_TOKEN"],
            spack.error.MirrorError,
        ),
    ],
    ids=["upload", "credentials"],
)
def failing_autopush_mirror(request, tmp_path: pathlib.Path, monkeypatch, install_mockery):
    """Add an autopush mirror that fails to push, and return the expected push error"""
    mirror_name, extra_args, push_error = request.param
    (tmp_path / "not_a_dir").write_text("not a directory")
    monkeypatch.delenv("SPACK_TEST_UNSET_TOKEN", raising=False)
    mirror(
        "add",
        "--autopush",
        "--unsigned",
        *extra_args,
        "mirror-autopush",
        (tmp_path / mirror_name).as_uri(),
    )
    return push_error


@pytest.mark.disable_clean_stage_check
def test_buildcache_autopush_failure_is_fatal(
    failing_autopush_mirror, install_mockery, mock_fetch, installer_variant
):
    """Test that autopush failures fail the install with autopush:fail_on_error:true"""
    push_error = failing_autopush_mirror
    spack.config.CONFIG.set(
        "mirrors:mirror-autopush:autopush", {"enable": True, "fail_on_error": True}
    )
    s = spack.concretize.concretize_one("trivial-install-test-package")

    # The old installer propagates the push error, the new one reports a failed build
    with pytest.raises((push_error, spack.error.InstallError)):
        install("--fake", "trivial-install-test-package")
    assert f"{push_error.__name__}: " in install.output
    assert not s.installed


@pytest.mark.disable_clean_stage_check
def test_buildcache_autopush_failure_is_not_fatal(
    failing_autopush_mirror, install_mockery, mock_fetch, installer_variant
):
    """Test that autopush failures only warn with autopush:fail_on_error:false"""
    spack.config.CONFIG.set(
        "mirrors:mirror-autopush:autopush", {"enable": True, "fail_on_error": False}
    )
    s = spack.concretize.concretize_one("trivial-install-test-package")

    # The new installer only shows build output on stdout with --verbose
    out = install("--verbose", "--fake", "trivial-install-test-package")
    assert s.installed
    assert "Failed to push to build cache 'mirror-autopush'" in out


def test_buildcache_sync(
    mutable_mock_env_path,
    install_mockery,
    mock_packages,
    mock_fetch,
    mock_stage,
    tmp_path: pathlib.Path,
):
    """
    Make sure buildcache sync works in an environment-aware manner, ignoring
    any specs that may be in the mirror but not in the environment.
    """
    working_dir = tmp_path / "working_dir"
    working_dir.mkdir()

    src_mirror_dir = working_dir / "src_mirror"
    src_mirror_url = src_mirror_dir.as_uri()

    dest_mirror_dir = working_dir / "dest_mirror"
    dest_mirror_url = dest_mirror_dir.as_uri()

    in_env_pkg = "trivial-install-test-package"
    out_env_pkg = "libdwarf"

    def verify_mirror_contents():
        dest_list = os.listdir(
            os.path.join(
                str(dest_mirror_dir), spack.binary_distribution.buildcache_relative_specs_path()
            )
        )

        found_pkg = False

        for p in dest_list:
            assert out_env_pkg not in p
            if in_env_pkg in p:
                found_pkg = True

        assert found_pkg, f"Expected to find {in_env_pkg} in {dest_mirror_dir}"

    # Install a package and put it in the buildcache
    s = spack.concretize.concretize_one(out_env_pkg)
    install("--fake", s.name)
    buildcache("push", "-u", "-f", src_mirror_url, s.name)

    env("create", "--without-view", "test")
    with ev.read("test"):
        add(in_env_pkg)
        install()
        buildcache("push", "-u", "-f", src_mirror_url, in_env_pkg)

        # Now run the spack buildcache sync command with all the various options
        # for specifying mirrors

        # Use urls to specify mirrors
        buildcache("sync", src_mirror_url, dest_mirror_url)

        verify_mirror_contents()
        shutil.rmtree(str(dest_mirror_dir))

        # Use local directory paths to specify fs locations
        buildcache("sync", str(src_mirror_dir), str(dest_mirror_dir))

        verify_mirror_contents()
        shutil.rmtree(str(dest_mirror_dir))

        # Use mirror names to specify mirrors
        mirror("add", "src", src_mirror_url)
        mirror("add", "dest", dest_mirror_url)
        mirror("add", "ignored", "file:///dummy/io")

        buildcache("sync", "src", "dest")

        verify_mirror_contents()
        shutil.rmtree(str(dest_mirror_dir))

        cache_class = get_url_buildcache_class(
            layout_version=spack.binary_distribution.CURRENT_BUILD_CACHE_LAYOUT_VERSION
        )

        def manifest_insert(manifest, spec, dest_url):
            manifest[spec.dag_hash()] = {
                "src": cache_class.get_manifest_url(spec, src_mirror_url),
                "dest": cache_class.get_manifest_url(spec, dest_url),
            }

        manifest_file = str(tmp_path / "manifest_dest.json")
        with open(manifest_file, "w", encoding="utf-8") as fd:
            test_env = active_environment()
            assert test_env is not None

            manifest: Dict[str, Dict[str, str]] = {}
            for spec in test_env.specs_by_hash.values():
                manifest_insert(manifest, spec, dest_mirror_url)
            json.dump(manifest, fd)

        buildcache("sync", "--manifest-glob", manifest_file)

        verify_mirror_contents()
        shutil.rmtree(str(dest_mirror_dir))

        manifest_file = str(tmp_path / "manifest_bad_dest.json")
        with open(manifest_file, "w", encoding="utf-8") as fd:
            manifest_2: Dict[str, Dict[str, str]] = {}
            for spec in test_env.specs_by_hash.values():
                manifest_insert(manifest_2, spec, url_util.join(dest_mirror_url, "invalid_path"))
            json.dump(manifest_2, fd)

        # Trigger the warning
        output = buildcache("sync", "--manifest-glob", manifest_file, "dest", "ignored")

        assert "Ignoring unused argument: ignored" in output

        verify_mirror_contents()
        shutil.rmtree(str(dest_mirror_dir))


def test_buildcache_create_install(
    mutable_mock_env_path,
    install_mockery,
    mock_packages,
    mock_fetch,
    mock_stage,
    tmp_path: pathlib.Path,
):
    """ "Ensure that buildcache create creates output files"""
    pkg = "trivial-install-test-package"
    install(pkg)

    buildcache("push", "--unsigned", str(tmp_path), pkg)

    mirror_url = tmp_path.as_uri()

    spec = spack.concretize.concretize_one(pkg)
    cache_class = get_url_buildcache_class(
        layout_version=spack.binary_distribution.CURRENT_BUILD_CACHE_LAYOUT_VERSION
    )
    cache_entry = cache_class(mirror_url, spec, allow_unsigned=True)
    manifest_path = os.path.join(
        str(tmp_path),
        *cache_class.get_relative_path_components(BuildcacheComponent.SPEC),
        spec.name,
        cache_class.get_manifest_filename(spec),
    )

    assert os.path.exists(manifest_path)
    cache_entry.read_manifest()
    spec_blob_record = cache_entry.get_blob_record(BuildcacheComponent.SPEC)
    tarball_blob_record = cache_entry.get_blob_record(BuildcacheComponent.TARBALL)

    spec_blob_path = os.path.join(
        str(tmp_path), *cache_class.get_blob_path_components(spec_blob_record)
    )
    assert os.path.exists(spec_blob_path)

    tarball_blob_path = os.path.join(
        str(tmp_path), *cache_class.get_blob_path_components(tarball_blob_record)
    )
    assert os.path.exists(tarball_blob_path)

    cache_entry.destroy()


def _mock_uploader(tmp_path: pathlib.Path):
    class DontUpload(spack.binary_distribution.Uploader):
        def __init__(self):
            super().__init__(
                spack.mirrors.mirror.Mirror.from_local_path(str(tmp_path)), False, False
            )
            self.pushed = []

        def push(self, specs: List[spack.spec.Spec], *, config):
            self.pushed.extend(s.name for s in specs)
            return [], []

    return DontUpload()


@pytest.mark.parametrize(
    "things_to_install,expected",
    [
        (
            "",
            [
                "dttop",
                "dtbuild1",
                "dtbuild2",
                "dtlink2",
                "dtrun2",
                "dtlink1",
                "dtlink3",
                "dtlink4",
                "dtrun1",
                "dtlink5",
                "dtrun3",
                "dtbuild3",
            ],
        ),
        (
            "dependencies",
            [
                "dtbuild1",
                "dtbuild2",
                "dtlink2",
                "dtrun2",
                "dtlink1",
                "dtlink3",
                "dtlink4",
                "dtrun1",
                "dtlink5",
                "dtrun3",
                "dtbuild3",
            ],
        ),
        ("package", ["dttop"]),
    ],
)
def test_correct_specs_are_pushed(
    things_to_install,
    expected,
    tmp_path: pathlib.Path,
    monkeypatch,
    config,
    mock_packages,
    temporary_store,
):
    spec = spack.concretize.concretize_one("dttop")
    PackageInstaller([spec.package], explicit=True, fake=True).install()
    slash_hash = f"/{spec.dag_hash()}"

    uploader = _mock_uploader(tmp_path)

    monkeypatch.setattr(
        spack.binary_distribution, "make_uploader", lambda *args, **kwargs: uploader
    )

    buildcache_create_args = ["create", "--unsigned"]

    if things_to_install != "":
        buildcache_create_args.extend(["--only", things_to_install])

    buildcache_create_args.extend([str(tmp_path), slash_hash])

    buildcache(*buildcache_create_args)

    # Order is not guaranteed, so we can't just compare lists
    assert set(uploader.pushed) == set(expected)

    # Ensure no duplicates
    assert len(set(uploader.pushed)) == len(uploader.pushed)


@pytest.mark.parametrize("build_deps,expected", [(True, {"b", "c"}), (False, {"c"})])
def test_specs_to_be_packaged_only_dependencies_keeps_requested_dependencies(build_deps, expected):
    """a --build--> b, a --link--> c, where a and b are requested. b is a dependency of a, so it is
    packaged with --only dependencies, as long as build dependencies are."""
    specs = create_dag(nodes=["a", "b", "c"], edges=[("a", "b", "build"), ("a", "c", "link")])
    packaged = spack.cmd.buildcache._specs_to_be_packaged(
        [specs["a"], specs["b"]], "dependencies", build_deps
    )
    assert {s.name for s in packaged} == expected


@pytest.mark.parametrize("signed", [True, False])
def test_push_and_install_with_mirror_marked_unsigned_does_not_require_extra_flags(
    tmp_path: pathlib.Path, mutable_database, mock_gnupghome, signed
):
    """Tests whether marking a mirror as unsigned makes it possible to push and install to/from
    it without requiring extra flags on the command line (and no signing keys configured)."""

    # Create a named mirror with signed set to True or False
    add_flag = "--signed" if signed else "--unsigned"
    mirror("add", add_flag, "my-mirror", str(tmp_path))
    spec = mutable_database.query_local("libelf", installed=True)[0]

    # Push
    if signed:
        # Need to pass "--unsigned" to override the mirror's default
        args = ["push", "--update-index", "--unsigned", "my-mirror", f"/{spec.dag_hash()}"]
    else:
        # No need to pass "--unsigned" if the mirror is unsigned
        args = ["push", "--update-index", "my-mirror", f"/{spec.dag_hash()}"]

    buildcache(*args)

    spec.package.do_uninstall(force=True)
    PackageInstaller(
        [spec.package],
        explicit=True,
        root_policy="cache_only",
        dependencies_policy="cache_only",
        unsigned=True if signed else None,
    ).install()


def test_skip_no_redistribute(mock_packages, config, capfd):
    specs = list(spack.concretize.concretize_one("no-redistribute-dependent").traverse())
    filtered = spack.cmd.buildcache._skip_no_redistribute_for_public(specs)
    # the user must be told without --debug that specs were skipped
    assert "cannot be redistributed" in capfd.readouterr().err
    assert not any(s.name == "no-redistribute" for s in filtered)
    assert any(s.name == "no-redistribute-dependent" for s in filtered)


def test_filter_specs_for_push_with_exclude(mock_packages, mutable_config):
    """Test that _filter_specs_for_push excludes specs matching the mirror's exclude patterns."""
    specs = [
        spack.concretize.concretize_one("brillig"),
        spack.concretize.concretize_one("canfail"),
    ]
    mirror = spack.mirrors.mirror.Mirror(
        {"url": "https://example.com", "exclude_binary": ["brillig"]}
    )
    filtered = spack.cmd.buildcache._filter_specs_for_push(specs, mirror)
    assert not any(s.name == "brillig" for s in filtered)
    assert any(s.name == "canfail" for s in filtered)


def test_filter_specs_for_push_with_include(mock_packages, mutable_config):
    """Test that _filter_specs_for_push only includes specs matching the mirror's include
    patterns."""
    specs = [
        spack.concretize.concretize_one("brillig"),
        spack.concretize.concretize_one("canfail"),
    ]
    mirror = spack.mirrors.mirror.Mirror(
        {"url": "https://example.com", "include_binary": ["canfail"]}
    )
    filtered = spack.cmd.buildcache._filter_specs_for_push(specs, mirror)
    assert not any(s.name == "brillig" for s in filtered)
    assert any(s.name == "canfail" for s in filtered)


def test_best_effort_vs_fail_fast_when_dep_not_installed(tmp_path: pathlib.Path, mutable_database):
    """When --fail-fast is passed, the push command should fail if it immediately finds an
    uninstalled dependency. Otherwise, failure to push one dependency shouldn't prevent the
    others from being pushed."""

    mirror("add", "--unsigned", "my-mirror", str(tmp_path))

    # Uninstall mpich so that its dependent mpileaks can't be pushed
    for s in mutable_database.query_local("mpich"):
        s.package.do_uninstall(force=True)

    with pytest.raises(spack.cmd.buildcache.PackagesAreNotInstalledError, match="mpich"):
        buildcache("push", "--update-index", "--fail-fast", "my-mirror", "mpileaks^mpich")

    # nothing should be pushed due to --fail-fast.
    assert not os.listdir(tmp_path)
    assert not spack.binary_distribution.update_cache_and_get_specs(config=spack.config.CONFIG)

    with pytest.raises(spack.cmd.buildcache.PackageNotInstalledError):
        buildcache("push", "--update-index", "my-mirror", "mpileaks^mpich")

    specs = spack.binary_distribution.update_cache_and_get_specs(config=spack.config.CONFIG)

    # everything but mpich should be pushed
    mpileaks = mutable_database.query_local("mpileaks^mpich")[0]
    assert set(specs) == {s for s in mpileaks.traverse() if s.name != "mpich"}


def test_allow_missing_when_dep_not_installed(tmp_path: pathlib.Path, mutable_database):
    """When --allow-missing is passed, the push command should push installed specs and skip specs
    that are not installed without raising an error."""

    mirror("add", "--unsigned", "my-mirror", str(tmp_path))

    # Uninstall mpich so that its dependent mpileaks can't be pushed
    for s in mutable_database.query_local("mpich"):
        s.package.do_uninstall(force=True)

    # There should be warnings but no errors
    buildcache("push", "--update-index", "--allow-missing", "my-mirror", "mpileaks^mpich")

    specs = spack.binary_distribution.update_cache_and_get_specs(config=spack.config.CONFIG)

    # Everything but mpich should be pushed
    mpileaks = mutable_database.query_local("mpileaks^mpich")[0]
    assert set(specs) == {s for s in mpileaks.traverse() if s.name != "mpich"}


def test_push_without_build_deps(
    tmp_path: pathlib.Path, temporary_store, mock_packages, mutable_config
):
    """Spack should not error when build deps are uninstalled and --without-build-dependenies is
    passed."""

    mirror("add", "--unsigned", "my-mirror", str(tmp_path))

    s = spack.concretize.concretize_one("dtrun3")
    PackageInstaller([s.package], explicit=True, fake=True).install()
    s["dtbuild3"].package.do_uninstall()

    # fails when build deps are required
    with pytest.raises(spack.error.SpackError, match="package not installed"):
        buildcache(
            "push", "--update-index", "--with-build-dependencies", "my-mirror", f"/{s.dag_hash()}"
        )

    # succeeds when build deps are not required
    buildcache(
        "push", "--update-index", "--without-build-dependencies", "my-mirror", f"/{s.dag_hash()}"
    )
    assert spack.binary_distribution.update_cache_and_get_specs(config=spack.config.CONFIG) == [s]


@pytest.fixture(scope="function")
def v2_buildcache_layout(tmp_path: pathlib.Path):
    def _layout(signedness: str = "signed"):
        source_path = str(pathlib.Path(test_path) / "data" / "mirrors" / "v2_layout" / signedness)
        test_mirror_path = tmp_path / "mirror"
        copy_tree(source_path, test_mirror_path)
        return test_mirror_path

    return _layout


def test_check_mirror_for_layout(v2_buildcache_layout, mutable_config, capfd):
    """Check printed warning in the presence of v2 layout binary mirrors"""
    test_mirror_path = v2_buildcache_layout("unsigned")

    check_mirror_for_layout(spack.mirrors.mirror.Mirror.from_local_path(str(test_mirror_path)))
    err = str(capfd.readouterr()[1])
    assert all([word in err for word in ["Warning", "missing", "layout"]])


def test_url_buildcache_entry_v2_exists(
    v2_buildcache_layout, mock_packages, mutable_config, do_not_check_runtimes_on_reuse
):
    """Test existence check for v2 buildcache entries"""
    test_mirror_path = v2_buildcache_layout("unsigned")
    mirror_url = pathlib.Path(test_mirror_path).as_uri()
    mirror("add", "v2mirror", mirror_url)

    output = buildcache("list", "-a", "-l")

    assert "Fetching an index from a v2 binary mirror layout" in output
    assert "deprecated" in output

    v2_cache_class = URLBuildcacheEntryV2

    # If you don't give it a spec, it returns False
    build_cache = v2_cache_class(mirror_url)
    assert not build_cache.exists([BuildcacheComponent.SPEC, BuildcacheComponent.TARBALL])

    spec = spack.concretize.concretize_one("libdwarf")

    # In v2 we have to ask for both, because we need to have the spec to have the tarball
    build_cache = v2_cache_class(mirror_url, spec, allow_unsigned=True)
    assert not build_cache.exists([BuildcacheComponent.TARBALL])
    assert not build_cache.exists([BuildcacheComponent.SPEC])
    # But if we do ask for both, they should be there in this case
    assert build_cache.exists([BuildcacheComponent.SPEC, BuildcacheComponent.TARBALL])

    spec_path = build_cache._get_spec_url(spec, mirror_url, ext=".spec.json")[7:]
    tarball_path = build_cache._get_tarball_url(spec, mirror_url)[7:]

    os.remove(tarball_path)
    build_cache = v2_cache_class(mirror_url, spec, allow_unsigned=True)
    assert not build_cache.exists([BuildcacheComponent.SPEC, BuildcacheComponent.TARBALL])

    os.remove(spec_path)
    build_cache = v2_cache_class(mirror_url, spec, allow_unsigned=True)
    assert not build_cache.exists([BuildcacheComponent.SPEC, BuildcacheComponent.TARBALL])


@pytest.mark.parametrize("signing", ["unsigned", "signed"])
def test_install_v2_layout(
    signing,
    v2_buildcache_layout,
    mock_packages,
    mutable_config,
    mutable_mock_env_path,
    install_mockery,
    mock_gnupghome,
    do_not_check_runtimes_on_reuse,
):
    """Ensure we can still install from signed and unsigned v2 buildcache"""
    test_mirror_path = v2_buildcache_layout(signing)
    mirror("add", "my-mirror", str(test_mirror_path))

    # Trust original signing key (no-op if this is the unsigned pass)
    buildcache("keys", "-y", "--install", "--trust")

    output = install("--fake", "--no-check-signature", "libdwarf")

    assert "Extracting libelf" in output
    assert "libelf: Successfully installed" in output
    assert "Extracting libdwarf" in output
    assert "libdwarf: Successfully installed" in output
    assert "Installing a spec from a v2 binary mirror layout" in output
    assert "Fetching an index from a v2 binary mirror layout" in output
    assert "deprecated" in output


def test_basic_migrate_unsigned(v2_buildcache_layout, mutable_config, mock_packages):
    """Make sure first unsigned migration results in usable buildcache,
    leaving the previous layout in place. Also test that a subsequent one
    doesn't need to migrate anything, and that using --delete-existing
    removes the previous layout"""

    test_mirror_path = v2_buildcache_layout("unsigned")
    mirror("add", "my-mirror", str(test_mirror_path))

    output = buildcache("migrate", "--unsigned", "my-mirror")

    # The output indicates both specs were migrated
    assert output.count("Successfully migrated") == 6

    build_cache_path = str(test_mirror_path / "build_cache")

    # Without "--delete-existing" and "--yes-to-all", migration leaves the
    # previous layout in place
    assert os.path.exists(build_cache_path)
    assert os.path.isdir(build_cache_path)

    # Now list the specs available under the new layout
    output = buildcache("list", "--allarch")

    assert "libdwarf" in output and "libelf" in output

    # Migrated spec files are not labeled as the current format
    manifests = list(test_mirror_path.glob("v3/manifests/spec/**/*.manifest.json"))
    assert manifests
    for manifest in manifests:
        media_types = {b["mediaType"] for b in json.loads(manifest.read_text())["data"]}
        assert "application/vnd.spack.spec.v5+json" in media_types

    output = buildcache("migrate", "--unsigned", "--delete-existing", "--yes-to-all", "my-mirror")

    # A second migration of the same mirror indicates neither spec
    # needs to be migrated
    assert output.count("No need to migrate") == 6

    # When we provide "--delete-existing" and "--yes-to-all", migration
    # removes the old layout
    assert not os.path.exists(build_cache_path)


def test_basic_migrate_signed(v2_buildcache_layout, mock_gnupghome, mutable_config, mock_packages):
    """Test a signed migration requires a signing key, requires the public
    key originally used to sign the pkgs, fails and prints reasonable messages
    if those requirements are unmet, and eventually succeeds when they are met."""
    test_mirror_path = v2_buildcache_layout("signed")
    mirror("add", "my-mirror", str(test_mirror_path))

    with pytest.raises(migrate.MigrationException) as error:
        buildcache("migrate", "my-mirror")

    # Without a signing key spack fails and explains why
    assert error.value.message == "Signed migration requires exactly one secret key in keychain"

    # Create a signing key and trust the key used to sign the pkgs originally
    gpg("create", "New Test Signing Key", "noone@nowhere.org")

    output = buildcache("migrate", "my-mirror")

    # Without trusting the original signing key, spack fails with an explanation
    assert "Failed to verify signature of libelf" in output
    assert "Failed to verify signature of libdwarf" in output
    assert "did you mean to perform an unsigned migration" in output

    # Trust original signing key (since it's in the original layout location,
    # this is where the monkeypatched attribute is used)
    output = buildcache("keys", "-y", "--install", "--trust")

    output = buildcache("migrate", "my-mirror")

    # Once we have the proper keys, migration should succeed
    assert "Successfully migrated libelf" in output
    assert "Successfully migrated libelf" in output

    # Now list the specs available under the new layout
    output = buildcache("list", "--allarch")

    assert "libdwarf" in output and "libelf" in output


def test_unsigned_migrate_of_signed_mirror(v2_buildcache_layout, mutable_config, mock_packages):
    """Test spack can do an unsigned migration of a signed buildcache by
    ignoring signatures and skipping re-signing."""

    test_mirror_path = v2_buildcache_layout("signed")
    mirror("add", "my-mirror", str(test_mirror_path))

    output = buildcache("migrate", "--unsigned", "--delete-existing", "--yes-to-all", "my-mirror")

    # Now list the specs available under the new layout
    output = buildcache("list", "--allarch")

    assert "libdwarf" in output and "libelf" in output

    # We should find two spec manifest files, one for each spec
    file_list = find(test_mirror_path, "*.spec.manifest.json")
    assert len(file_list) == 6
    assert any(["libdwarf" in file for file in file_list])
    assert any(["libelf" in file for file in file_list])

    # The two spec manifest files should be unsigned
    for file_path in file_list:
        with open(file_path, "r", encoding="utf-8") as fd:
            assert json.load(fd)


def test_migrate_requires_index(v2_buildcache_layout, mutable_config):
    """Test spack fails with a reasonable error message when mirror does
    not have an index"""

    test_mirror_path = v2_buildcache_layout("unsigned")
    v2_index_path = test_mirror_path / "build_cache" / "index.json"
    v2_index_hash_path = test_mirror_path / "build_cache" / "index.json.hash"
    os.remove(str(v2_index_path))
    os.remove(str(v2_index_hash_path))

    mirror("add", "my-mirror", str(test_mirror_path))

    with pytest.raises(migrate.MigrationException) as error:
        buildcache("migrate", "--unsigned", "my-mirror")

    # If the buildcache has no index, spack fails and explains why
    assert error.value.message == "Buildcache migration requires a buildcache index"


@pytest.mark.parametrize("dry_run", [False, True])
def test_buildcache_prune_no_orphans(tmp_path, mutable_database, mock_gnupghome, dry_run):
    mirror("add", "--unsigned", "my-mirror", str(tmp_path))
    spec = mutable_database.query_local("libelf", installed=True)[0]
    buildcache("push", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    cmd_args = ["prune", "my-mirror"]
    if dry_run:
        cmd_args.append("--dry-run")
    output = buildcache(*cmd_args)

    assert "0 orphaned objects from mirror:" in output


@pytest.mark.parametrize("dry_run", [False, True])
def test_buildcache_prune_orphaned_blobs(tmp_path, mutable_database, mock_gnupghome, dry_run):
    # Create a mirror and push a package to it
    mirror_directory = str(tmp_path)

    mirror("add", "--unsigned", "my-mirror", mirror_directory)
    spec = mutable_database.query_local("libelf", installed=True)[0]
    buildcache("push", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    cache_entry = URLBuildcacheEntry(
        mirror_url=f"file://{mirror_directory}", spec=spec, allow_unsigned=True
    )

    blob_urls = [
        URLBuildcacheEntry.get_blob_url(mirror_url=f"file://{mirror_directory}", record=blob)
        for blob in cache_entry.read_manifest().data
    ]

    # Remove the manifest from the cache, orphaning the blobs
    manifest_url = URLBuildcacheEntry.get_manifest_url(
        spec, mirror_url=f"file://{mirror_directory}"
    )
    web_util.remove_url(manifest_url)

    # Ensure the blobs are still there before pruning
    assert all(web_util.url_exists(blob_url) for blob_url in blob_urls)

    cmd_args = ["prune", "my-mirror"]
    if dry_run:
        cmd_args.append("--dry-run")
    output = buildcache(*cmd_args)

    # Ensure the blobs are gone after pruning (or not if dry_run is True)
    assert all(web_util.url_exists(blob_url) == dry_run for blob_url in blob_urls)

    assert "Found 2 blob(s) with no manifest" in output

    cache_entry.destroy()


@pytest.mark.parametrize("dry_run", [False, True])
def test_buildcache_prune_orphaned_manifest(tmp_path, mutable_database, mock_gnupghome, dry_run):
    # Create a mirror and push a package to it
    mirror_directory = str(tmp_path)

    mirror("add", "--unsigned", "my-mirror", mirror_directory)
    spec = mutable_database.query_local("libelf", installed=True)[0]
    buildcache("push", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    # Create a cache entry and read the manifest, which should succeed
    # as we haven't pruned anything yet
    cache_entry = URLBuildcacheEntry(
        mirror_url=f"file://{mirror_directory}", spec=spec, allow_unsigned=True
    )
    manifest = cache_entry.read_manifest()

    manifest_url = f"file://{cache_entry.get_manifest_url(spec=spec, mirror_url=mirror_directory)}"

    # Remove the blobs from the cache, orphaning the manifest
    for blob_file in manifest.data:
        blob_url = cache_entry.get_blob_url(mirror_url=mirror_directory, record=blob_file)
        web_util.remove_url(url=f"file://{blob_url}")

    cmd_args = ["prune", "my-mirror"]
    if dry_run:
        cmd_args.append("--dry-run")
    output = buildcache(*cmd_args)

    # Ensure the manifest is gone after pruning (or not if dry_run is True)
    assert web_util.url_exists(manifest_url) == dry_run

    assert "Found 1 manifest(s) that are missing blobs" in output

    cache_entry.destroy()


def test_buildcache_prune_unreadable_manifest_aborts(tmp_path, mutable_database, mock_gnupghome):
    """If a manifest cannot be read, orphan pruning must not delete the blobs it references."""
    mirror_url = f"file://{tmp_path}"
    mirror("add", "--unsigned", "my-mirror", str(tmp_path))
    spec = mutable_database.query_local("libelf", installed=True)[0]
    buildcache("push", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    cache_entry = URLBuildcacheEntry(mirror_url=mirror_url, spec=spec, allow_unsigned=True)
    blob_urls = [
        URLBuildcacheEntry.get_blob_url(mirror_url=mirror_url, record=blob)
        for blob in cache_entry.read_manifest().data
    ]
    cache_entry.destroy()

    # Truncate the spec manifest in the mirror. It is still listed, but reading it fails,
    # so the prune cannot tell which blobs it references.
    manifest_url = URLBuildcacheEntry.get_manifest_url(spec, mirror_url=mirror_url)
    pathlib.Path(url_util.local_file_path(manifest_url)).write_text("", encoding="utf-8")

    with pytest.raises(spack.buildcache_prune.BuildcachePruningException) as error:
        buildcache("prune", "my-mirror")

    assert manifest_url.split("/")[-1] in str(error.value)
    assert all(web_util.url_exists(blob_url) for blob_url in blob_urls)


@pytest.mark.skipif(getuid() == 0, reason="user is root")
def test_buildcache_prune_unreadable_manifest_reports_cause(
    tmp_path, mutable_database, mock_gnupghome
):
    """The abort error shows why the manifest could not be read."""
    mirror_url = f"file://{tmp_path}"
    mirror("add", "--unsigned", "my-mirror", str(tmp_path))
    spec = mutable_database.query_local("libelf", installed=True)[0]
    buildcache("push", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    manifest_path = pathlib.Path(
        url_util.local_file_path(URLBuildcacheEntry.get_manifest_url(spec, mirror_url=mirror_url))
    )
    manifest_path.chmod(0)
    try:
        with pytest.raises(spack.buildcache_prune.BuildcachePruningException) as error:
            buildcache("prune", "my-mirror", "--dry-run")
    finally:
        manifest_path.chmod(0o644)

    assert "SpackWebError:" in str(error.value)
    assert "Permission denied" in str(error.value)


def test_buildcache_prune_no_blobs_listed_aborts(tmp_path, mutable_database, mock_gnupghome):
    """If no blobs are listed, orphan pruning must not delete every manifest."""
    mirror_url = f"file://{tmp_path}"
    mirror("add", "--unsigned", "my-mirror", str(tmp_path))
    spec = mutable_database.query_local("libelf", installed=True)[0]
    buildcache("push", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    shutil.rmtree(tmp_path / spack.binary_distribution.buildcache_relative_blobs_path())

    with pytest.raises(spack.buildcache_prune.BuildcachePruningException, match="No blobs"):
        buildcache("prune", "my-mirror")

    assert web_util.url_exists(URLBuildcacheEntry.get_manifest_url(spec, mirror_url=mirror_url))


def test_buildcache_prune_skips_manifest_deleted_after_listing(
    tmp_path, mutable_database, mock_gnupghome
):
    """A manifest deleted after it was listed is skipped, and its blobs are pruned as orphans."""
    mirror_url = f"file://{tmp_path}"
    mirror("add", "--unsigned", "my-mirror", str(tmp_path))
    spec = mutable_database.query_local("libelf", installed=True)[0]
    buildcache("push", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    cache_entry = URLBuildcacheEntry(mirror_url=mirror_url, spec=spec, allow_unsigned=True)
    blob_urls = [
        URLBuildcacheEntry.get_blob_url(mirror_url=mirror_url, record=blob)
        for blob in cache_entry.read_manifest().data
    ]
    cache_entry.destroy()

    test_mirror = spack.mirrors.mirror.Mirror.from_local_path(str(tmp_path))
    manifests, read_fn, blobs = spack.buildcache_prune._fetch_manifests(test_mirror)

    # Delete the spec manifest after it was listed
    web_util.remove_url(URLBuildcacheEntry.get_manifest_url(spec, mirror_url=mirror_url))

    spack.buildcache_prune.prune_orphan(
        test_mirror, manifests, read_fn, blobs, pruning_started_at=float("inf"), dry_run=False
    )

    assert not any(web_util.url_exists(blob_url) for blob_url in blob_urls)


@pytest.mark.parametrize("dry_run", [False, True])
def test_buildcache_prune_direct_with_keeplist(
    tmp_path: pathlib.Path, mutable_database, mock_gnupghome, dry_run
):
    """Test direct pruning functionality with a keeplist file"""
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Install and push multiple packages
    specs = mutable_database.query_local("libelf", installed=True)
    spec1 = specs[0]

    cache_entry = URLBuildcacheEntry(
        mirror_url=f"file://{mirror_directory}", spec=spec1, allow_unsigned=True
    )
    manifest_url = cache_entry.get_manifest_url(spec1, f"file://{mirror_directory}")

    # Push the first spec (package only, no dependencies)
    buildcache("push", "--only", "package", "--update-index", "my-mirror", f"/{spec1.dag_hash()}")

    # Create a keeplist file that includes only spec1
    keeplist_file = tmp_path / "keeplist.txt"
    keeplist_file.write_text(f"{spec1.dag_hash()}\n")

    # Run direct pruning
    cmd_args = ["prune", "my-mirror", "--keeplist", str(keeplist_file)]
    if dry_run:
        cmd_args.append("--dry-run")
    output = buildcache(*cmd_args)

    # Since all packages are in the keeplist, nothing should be pruned
    assert web_util.url_exists(manifest_url)
    assert "No specs to prune - all specs are in the keeplist" in output


@pytest.mark.parametrize("dry_run", [False, True])
def test_buildcache_prune_direct_removes_unlisted(
    tmp_path: pathlib.Path, mutable_database, mock_gnupghome, dry_run
):
    """Test that direct pruning removes specs not in the keeplist"""
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Install and push a package (package only, no dependencies)
    specs = mutable_database.query_local("libelf", installed=True)
    spec1 = specs[0]
    buildcache("push", "--only", "package", "--update-index", "my-mirror", f"/{spec1.dag_hash()}")

    # Create a keeplist file that excludes the pushed package
    keeplist_file = tmp_path / "keeplist.txt"
    keeplist_file.write_text("0" * 32)

    cache_entry = URLBuildcacheEntry(
        mirror_url=f"file://{mirror_directory}", spec=spec1, allow_unsigned=True
    )
    manifest_url = cache_entry.get_manifest_url(spec1, f"file://{mirror_directory}")

    assert web_util.url_exists(manifest_url)

    # Run direct pruning
    cmd_args = ["prune", "my-mirror", "--keeplist", str(keeplist_file)]
    if dry_run:
        cmd_args.append("--dry-run")
    buildcache(*cmd_args)

    assert web_util.url_exists(manifest_url) == dry_run


def test_buildcache_prune_direct_empty_keeplist_fails(
    tmp_path: pathlib.Path, mutable_database, mock_gnupghome
):
    """Test that direct pruning fails with an empty keeplist file"""
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Create empty keeplist file
    keeplist_file = tmp_path / "empty_keeplist.txt"
    keeplist_file.write_text("")

    # Should fail with empty keeplist
    with pytest.raises(spack.buildcache_prune.BuildcachePruningException):
        buildcache("prune", "my-mirror", "--keeplist", str(keeplist_file))


@pytest.mark.parametrize("dry_run", [False, True])
def test_buildcache_prune_with_invalid_keep_hash(
    tmp_path: pathlib.Path, mutable_database, mock_gnupghome, dry_run: bool
):
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Create a keeplist file that includes an invalid hash
    keeplist_file = tmp_path / "keeplist.txt"
    keeplist_file.write_text("this_is_an_invalid_hash")

    cmd_args = ["prune", "my-mirror", "--keeplist", str(keeplist_file)]
    if dry_run:
        cmd_args.append("--dry-run")

    with pytest.raises(spack.buildcache_prune.BuildcachePruningException):
        buildcache(*cmd_args)


def test_buildcache_prune_new_specs_race_condition(
    tmp_path: pathlib.Path, mutable_database, mock_gnupghome, monkeypatch: pytest.MonkeyPatch
):
    """Test that specs uploaded after pruning begins are protected"""
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    spec = mutable_database.query_local("libelf", installed=True)[0]

    buildcache("push", "--only", "package", "--update-index", "my-mirror", f"/{spec.dag_hash()}")

    cache_entry = URLBuildcacheEntry(
        mirror_url=f"file://{mirror_directory}", spec=spec, allow_unsigned=True
    )
    manifest_url = cache_entry.get_manifest_url(spec, f"file://{mirror_directory}")

    def mock_stat_url(url: str):
        """
        Mock the stat_url function for testing.

        For the specific spec created in this test, fake its mtime so that it appears to
        have been created after the pruning started.
        """
        if url == manifest_url:
            return 1, datetime.now().timestamp() + timedelta(minutes=10).total_seconds()
        parsed_url = urllib.parse.urlparse(url)
        stat_result = pathlib.Path(parsed_url.path).stat()
        return stat_result.st_size, stat_result.st_mtime

    monkeypatch.setattr(web_util, "stat_url", mock_stat_url)

    keeplist_file = tmp_path / "keeplist.txt"
    keeplist_file.write_text("0" * 32)

    # Run end-to-end buildcache prune - this should not delete `libelf`, despite it
    # not being in the keeplist, because its mtime is after the pruning started
    assert web_util.url_exists(manifest_url)
    buildcache("prune", "my-mirror", "--keeplist", str(keeplist_file))
    assert web_util.url_exists(manifest_url)


def create_env_from_concrete_spec(spec: Optional[spack.spec.Spec]):
    """Build cache index view source is current active environment"""
    # Create a unique environment for this spec only
    env_name = f"specenv-{spec.dag_hash()}" if spec else "nospec-env"
    if not ev.exists(env_name):
        env("create", "--without-view", env_name)

    e = ev.environment_from_name_or_dir(env_name)
    if spec:
        with e:
            add(f"{spec.name}/{spec.dag_hash()}")
            # This should handle updating the environment to mark all packages as installed
            install()
    return e


def args_for_active_env(spec: Optional[spack.spec.Spec]):
    """Build cache index view source is an active environment"""
    env = create_env_from_concrete_spec(spec)
    return [env, []]


def args_for_env_by_path(spec: Optional[spack.spec.Spec]):
    """Build cache index view source is an environment path"""
    env = create_env_from_concrete_spec(spec)
    return [nullcontext(), [env.path]]


def args_for_env_by_name(spec: Optional[spack.spec.Spec]):
    """Build cache index view source is a managed environment name"""
    env = create_env_from_concrete_spec(spec)
    return [nullcontext(), [env.name]]


def args_for_hashes_file(spec: Optional[spack.spec.Spec]):
    """Build cache index view source is a file of spec hashes"""
    env = create_env_from_concrete_spec(spec)
    hashes_file = pathlib.Path(env.path) / "hashes.txt"
    hashes_file.write_text("".join(f"{h}\n" for h in env.all_hashes()), encoding="utf-8")
    return [nullcontext(), ["--hashes-file", str(hashes_file)]]


def read_specs_in_index(mirror_directory, view):
    """Read specs hashes from a build cache index (ie. a database file)

    This assumes the layout of the database holds the spec hashes under:
        database -> installs -> hashes...
    """
    mirror_metadata = spack.binary_distribution.MirrorMetadata(
        f"file://{mirror_directory}", spack.mirrors.mirror.SUPPORTED_URL_LAYOUT_VERSIONS[0], view
    )
    fetcher = spack.binary_distribution.DefaultIndexHandler(mirror_metadata, None)
    result = fetcher.conditional_fetch()
    db_dict = json.loads(result.data)
    return set([h for h in db_dict["database"]["installs"]])


def test_buildcache_create_view_failure(tmp_path, mutable_config, mutable_mock_env_path):
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # No spec sources should raise an exception
    with pytest.raises(spack.main.SpackCommandError):
        command_args = ["update-index", "--name", "test_view", "my-mirror"]
        buildcache(*command_args)

    # spec sources should raise an exception
    expect = "no such environment 'DEADBEEF'"
    with pytest.raises(spack.error.SpackError, match=expect):
        command_args = ["update-index", "--name", "test_view", "my-mirror", "DEADBEEF"]
        buildcache(*command_args)


def test_buildcache_create_view_hashes_file_errors(tmp_path, mutable_config):
    mirror_directory = tmp_path / "mirror"
    mirror("add", "--unsigned", "my-mirror", str(mirror_directory))
    hashes_file = tmp_path / "hashes.txt"
    hashes_file.write_text(f"{'a' * 32}\n/{'a' * 32}\n", encoding="utf-8")
    view_args = ["update-index", "--name", "test_view", "--hashes-file", str(hashes_file)]

    # A bad line is reported with its location, before the --append prompt
    with pytest.raises(spack.error.SpackError, match=r"hashes.txt:2: expected a spec hash"):
        buildcache(*view_args, "--append", "my-mirror")

    # Environments and a hashes file can't be combined
    with pytest.raises(spack.error.SpackError, match="not both"):
        buildcache(*view_args, "my-mirror", "some-env")

    # Neither attempt wrote the view
    with pytest.raises(spack.binary_distribution.FetchIndexError):
        read_specs_in_index(mirror_directory, "test_view")


def test_buildcache_create_view_hashes_file_prefetch(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path
):
    mirror_directory = tmp_path / "mirror"
    mirror("add", "--unsigned", "my-mirror", str(mirror_directory))
    spec = mutable_database.query_local("mpileaks")[0]
    buildcache("push", "--only", "package", "my-mirror", spec.format("{/hash}"))
    buildcache("update-index", "my-mirror")
    known_specs = lambda: spack.binary_distribution.BINARY_INDEX.known_specs
    assert spec.dag_hash() not in known_specs()

    # A short file doesn't pull in the root index
    hashes_file = tmp_path / "hashes.txt"
    hashes_file.write_text(f"{spec.dag_hash()}\n", encoding="utf-8")
    buildcache("update-index", "--name", "small", "--hashes-file", str(hashes_file), "my-mirror")
    assert spec.dag_hash() not in known_specs()

    # A long file does. Its padding hashes aren't in the mirror, so they're
    # left out of the view and reported in a capped warning.
    padding = [f"{i:032d}" for i in range(spack.cmd.buildcache.HASHES_FILE_PREFETCH_MIN)]
    hashes_file.write_text("\n".join([spec.dag_hash(), *padding]) + "\n", encoding="utf-8")
    out = buildcache(
        "update-index", "--name", "large", "--hashes-file", str(hashes_file), "my-mirror"
    )
    assert spec.dag_hash() in known_specs()
    assert f"{len(padding)} hash(es)" in out and f"and {len(padding) - 10} more" in out
    assert padding[0] in out and padding[-1] not in out and spec.dag_hash() not in out
    in_view = read_specs_in_index(mirror_directory, "large")
    assert spec.dag_hash() in in_view and padding[0] not in in_view


def test_buildcache_create_view_empty(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path
):
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Push a spec to the cache
    mpileaks_specs = mutable_database.query_local("mpileaks")
    buildcache("push", "my-mirror", mpileaks_specs[0].format("{/hash}"))

    # Make sure the view doesn't exist yet
    with pytest.raises(spack.binary_distribution.FetchIndexError):
        hashes_in_view = read_specs_in_index(mirror_directory, "test_view")

    # Write a minimal lockfile (this is not validated/read by an environment)
    empty_manifest = tmp_path / "emptylock" / "spack.yaml"
    empty_manifest.parent.mkdir(exist_ok=False)
    empty_manifest.write_text("spack: {}", encoding="utf-8")
    empty_lockfile = tmp_path / "emptylock" / "spack.lock"
    empty_lockfile.write_text(
        '{"_meta": {"lockfile-version": 1}, "roots": [], "concrete_specs": {}}', encoding="utf-8"
    )
    # Create a view with no specs
    command_args = [
        "update-index",
        "--force",
        "--name",
        "test_view",
        "my-mirror",
        str(empty_lockfile.parent),
    ]
    out = buildcache(*command_args)
    assert "No specs found for view, creating an empty index" in out
    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert there are no hashes in the view
    assert not hashes_in_view


def test_get_entries_from_cache_lists_root_and_view_indices(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path
):
    """Listing INDEX manifests must find both the root index and view indices"""
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    spec = mutable_database.query_local("mpileaks")[0]
    buildcache("push", "--update-index", "my-mirror", spec.format("{/hash}"))
    _, env_args = args_for_env_by_path(spec)
    buildcache("update-index", "--name", "test_view", "my-mirror", *env_args)

    mirror_url = url_util.path_to_file_url(mirror_directory)
    index_manifests, _ = get_entries_from_cache(mirror_url, BuildcacheComponent.INDEX)

    found = {url_util.local_file_path(url) for url in index_manifests}
    expected = {
        url_util.local_file_path(URLBuildcacheEntry.get_index_url(mirror_url)),
        url_util.local_file_path(URLBuildcacheEntry.get_index_url(mirror_url, "test_view")),
    }
    assert found == expected


@pytest.mark.parametrize(
    "source_args",
    (args_for_active_env, args_for_env_by_path, args_for_env_by_name, args_for_hashes_file),
)
def test_buildcache_create_view(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path, source_args
):
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Push all of the mpileaks packages to the cache
    mpileaks_specs = mutable_database.query_local("mpileaks")
    for s in mpileaks_specs:
        buildcache("push", "my-mirror", s.format("{/hash}"))

    # Grab all of the hashes for each mpileaks spec
    mpileaks_0_hashes = set([s.dag_hash() for s in mpileaks_specs[0].traverse()])

    # Make sure the view doesn't exist yet
    with pytest.raises(spack.binary_distribution.FetchIndexError):
        hashes_in_view = read_specs_in_index(mirror_directory, "test_view")

    # Create a view using a parametrized source that contains one of the mpileaks
    context, extra_args = source_args(mpileaks_specs[0])
    with context:
        command_args = ["update-index", "--name", "test_view", "my-mirror"] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_0_hashes

    # Test fail to overwrite without force
    expect = "Index already exists. To overwrite or update pass --force or --append respectively"
    with pytest.raises(spack.error.SpackError, match=expect):
        command_args = [
            "update-index",
            "--name",
            "test_view",
            "my-mirror",
            mpileaks_specs[2].format("{/hash}"),
        ]
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_0_hashes


@pytest.mark.parametrize(
    "source_args",
    (args_for_active_env, args_for_env_by_path, args_for_env_by_name, args_for_hashes_file),
)
def test_buildcache_create_view_append(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path, source_args
):
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Push all of the mpileaks packages to the cache
    mpileaks_specs = mutable_database.query_local("mpileaks")
    for s in mpileaks_specs:
        buildcache("push", "my-mirror", s.format("{/hash}"))

    # Grab all of the hashes for each mpileaks spec
    mpileaks_0_hashes = set([s.dag_hash() for s in mpileaks_specs[0].traverse()])
    mpileaks_1_hashes = set([s.dag_hash() for s in mpileaks_specs[1].traverse()])

    # Make sure the view doesn't exist yet
    with pytest.raises(spack.binary_distribution.FetchIndexError):
        hashes_in_view = read_specs_in_index(mirror_directory, "test_view")

    # Test append to empty index view
    context, extra_args = source_args(mpileaks_specs[0])
    with context:
        command_args = [
            "update-index",
            "-y",
            "--append",
            "--name",
            "test_view",
            "my-mirror",
        ] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_0_hashes

    # Test duplicate append (no new specs)
    context, extra_args = source_args(mpileaks_specs[0])
    with context:
        command_args = [
            "update-index",
            "-y",
            "--append",
            "--name",
            "test_view",
            "my-mirror",
        ] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_0_hashes

    # Test empty env append
    context, extra_args = source_args(None)
    with context:
        command_args = [
            "update-index",
            "-y",
            "--append",
            "--name",
            "test_view",
            "my-mirror",
        ] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_0_hashes

    # Test append to existing index view
    context, extra_args = source_args(mpileaks_specs[1])
    with context:
        command_args = [
            "update-index",
            "-y",
            "--append",
            "--name",
            "test_view",
            "my-mirror",
        ] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes and mpileaks_1_hashes exist in the view,
    # and no other hashes
    assert hashes_in_view == (mpileaks_0_hashes | mpileaks_1_hashes)


@pytest.mark.parametrize(
    "source_args",
    (args_for_active_env, args_for_env_by_path, args_for_env_by_name, args_for_hashes_file),
)
def test_buildcache_create_view_overwrite(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path, source_args
):
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Push all of the mpileaks packages to the cache
    mpileaks_specs = mutable_database.query_local("mpileaks")
    for s in mpileaks_specs:
        buildcache("push", "my-mirror", s.format("{/hash}"))

    # Grab all of the hashes for each mpileaks spec
    mpileaks_0_hashes = set([s.dag_hash() for s in mpileaks_specs[0].traverse()])
    mpileaks_1_hashes = set([s.dag_hash() for s in mpileaks_specs[1].traverse()])

    # Make sure the view doesn't exist yet
    with pytest.raises(spack.binary_distribution.FetchIndexError):
        hashes_in_view = read_specs_in_index(mirror_directory, "test_view")

    # Create a view using a parametrized source that contains one of the mpileaks
    context, extra_args = source_args(mpileaks_specs[0])
    with context:
        command_args = ["update-index", "--name", "test_view", "my-mirror"] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_0_hashes

    # Override a view with force
    context, extra_args = source_args(mpileaks_specs[1])
    with context:
        command_args = ["update-index", "--force", "--name", "test_view", "my-mirror"] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_1_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_1_hashes


def test_buildcache_create_view_non_active_env(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path
):
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", "my-mirror", mirror_directory)

    # Push all of the mpileaks packages to the cache
    mpileaks_specs = mutable_database.query_local("mpileaks")
    for s in mpileaks_specs:
        buildcache("push", "my-mirror", s.format("{/hash}"))

    # Grab all of the hashes for each mpileaks spec
    mpileaks_0_hashes = set([s.dag_hash() for s in mpileaks_specs[0].traverse()])

    # Make sure the view doesn't exist yet
    with pytest.raises(spack.binary_distribution.FetchIndexError):
        hashes_in_view = read_specs_in_index(mirror_directory, "test_view")

    # Create a view from an environment name that is different from the current active environment
    _, extra_args = args_for_env_by_name(
        mpileaks_specs[0]
    )  # Get args for env by name using mpileaks[0]
    context, _ = args_for_active_env(
        mpileaks_specs[1]
    )  # Get the context for an active env using mpileaks[1]
    with context:
        command_args = ["update-index", "--name", "test_view", "my-mirror"] + extra_args
        buildcache(*command_args)

    hashes_in_view = read_specs_in_index(mirror_directory, "test_view")
    # Assert all of the hashes for mpileaks_0_hashes exist in the view, and no other hashes
    assert hashes_in_view == mpileaks_0_hashes


@pytest.mark.parametrize("view", (None, "test_view"))
@pytest.mark.disable_clean_stage_check
def test_buildcache_check_index_full(
    tmp_path, mutable_config, mutable_database, mutable_mock_env_path, view
):
    view_args = ["--name", view] if view is not None else []
    mirror_directory = str(tmp_path)
    mirror("add", "--unsigned", *view_args, "my-mirror", mirror_directory)

    # Push all of the mpileaks packages to the cache
    mpileaks_specs = mutable_database.query_local("mpileaks")
    for s in mpileaks_specs:
        buildcache("push", "my-mirror", s.format("{/hash}"))

    # Update index using and active environment containing mpileaks[0]
    context, extra_args = args_for_active_env(mpileaks_specs[0])
    with context:
        buildcache("update-index", "my-mirror", *extra_args)

    out = buildcache("check-index", "--verify", "exists", "manifests", "blobs", "--", "my-mirror")
    # Everything thing be good here
    assert "Index exists in mirror: my-mirror"
    assert "Missing specs: 0"
    assert "Missing blobs: 0"
    if view:
        assert "Unindexed specs: n/a" in out
    else:
        assert "Unindexed specs: 0" in out

    # Remove the index blob
    # This creates index not for both view and non-view indices
    # For non-view indices this is also a missing blob
    index_name = "index.manifest.json"
    if view:
        index_name = os.path.join(view, index_name)
    blob_path = tmp_path / "blobs" / "sha256"
    with open(tmp_path / "v3" / "manifests" / "index" / index_name, "r", encoding="utf-8") as fd:
        manifest = json.load(fd)
        print(manifest)
        digest = manifest["data"][0]["checksum"]
        blob_path = blob_path / digest[:2] / digest

    # Delete the index manifest
    os.remove(blob_path)

    out = buildcache("check-index", "--verify", "exists", "manifests", "blobs", "--", "my-mirror")
    # Everything thing be good here
    assert "Index does not exist in mirror: my-mirror"
    assert "Missing specs: 0"
    if view:
        assert "Unindexed specs: n/a" in out
        assert "Missing blobs: 0"
    else:
        assert "The index blob is missing" in out
        assert "Unindexed specs: 15" in out
        assert "Missing blobs: 1"


def test_buildcache_push_with_group(
    tmp_path: pathlib.Path, monkeypatch, install_mockery, mock_fetch, mutable_mock_env_path
):
    """Tests that --group pushes only specs from the requested group."""
    env_dir = tmp_path / "myenv"
    env_dir.mkdir()
    (env_dir / "spack.yaml").write_text(
        """\
spack:
  specs:
  - libelf
  - group: extra
    specs:
    - libdwarf
  view: false
"""
    )

    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()

    uploader = _mock_uploader(mirror_dir)
    monkeypatch.setattr(
        spack.binary_distribution, "make_uploader", lambda *args, **kwargs: uploader
    )

    with ev.Environment(env_dir) as e:
        e.concretize()
        e.write()
        for _, root in e.concretized_specs():
            PackageInstaller([root.package], explicit=True, fake=True).install()

        buildcache("push", "--unsigned", "--only", "package", "--group", "extra", str(mirror_dir))

    assert uploader.pushed == ["libdwarf"]


@pytest.mark.parametrize("args", [[], ["--group", "default"]])
def test_buildcache_push_skips_install_false(
    args, tmp_path: pathlib.Path, monkeypatch, install_mockery, mock_fetch, mutable_mock_env_path
):
    """Roots marked install: false are not pushed, so pushing after an install succeeds."""
    env_dir = tmp_path / "myenv"
    env_dir.mkdir()
    (env_dir / "spack.yaml").write_text(
        """\
spack:
  specs:
  - libelf
  - spec: libdwarf
    install: false
  view: false
"""
    )

    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()

    uploader = _mock_uploader(mirror_dir)
    monkeypatch.setattr(
        spack.binary_distribution, "make_uploader", lambda *args, **kwargs: uploader
    )

    with ev.Environment(env_dir) as e:
        e.concretize()
        e.install_all(fake=True)
        buildcache("push", "--unsigned", "--only", "package", *args, str(mirror_dir))

    assert uploader.pushed == ["libelf"]


def test_buildcache_push_with_multiple_groups(
    tmp_path: pathlib.Path, monkeypatch, install_mockery, mock_fetch, mutable_mock_env_path
):
    """Tests that --group can be repeated to push specs from multiple groups."""
    env_dir = tmp_path / "myenv"
    env_dir.mkdir()
    (env_dir / "spack.yaml").write_text(
        """\
spack:
  specs:
  - libelf
  - group: extra
    specs:
    - libdwarf
  view: false
"""
    )

    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()

    uploader = _mock_uploader(mirror_dir)
    monkeypatch.setattr(
        spack.binary_distribution, "make_uploader", lambda *args, **kwargs: uploader
    )

    with ev.Environment(env_dir) as e:
        e.concretize()
        e.write()
        for _, root in e.concretized_specs():
            PackageInstaller([root.package], explicit=True, fake=True).install()

        buildcache(
            "push",
            "--unsigned",
            "--only",
            "package",
            "--group",
            "default",
            "--group",
            "extra",
            str(mirror_dir),
        )

    assert set(uploader.pushed) == {"libelf", "libdwarf"}
    assert len(uploader.pushed) == len(set(uploader.pushed))


def test_buildcache_push_group_nonexistent_errors(tmp_path: pathlib.Path, mutable_mock_env_path):
    """Tests that --group with a nonexistent group name raises an error."""
    env_dir = tmp_path / "myenv"
    env_dir.mkdir()
    (env_dir / "spack.yaml").write_text(
        """\
spack:
  specs:
  - libelf
  view: false
"""
    )

    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()

    with ev.Environment(env_dir):
        with pytest.raises(spack.main.SpackCommandError):
            buildcache(
                "push", "--unsigned", "--group", "nonexistent", str(mirror_dir), fail_on_error=True
            )


def test_buildcache_push_group_and_specs_mutually_exclusive(
    tmp_path: pathlib.Path, mutable_mock_env_path
):
    """Tests that --group and explicit specs on the command line are mutually exclusive."""
    env_dir = tmp_path / "myenv"
    env_dir.mkdir()
    (env_dir / "spack.yaml").write_text(
        """\
spack:
  specs:
  - libelf
  view: false
"""
    )

    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()

    with ev.Environment(env_dir):
        with pytest.raises(spack.main.SpackCommandError):
            buildcache(
                "push",
                "--unsigned",
                "--group",
                "default",
                str(mirror_dir),
                "libelf",
                fail_on_error=True,
            )


def test_buildcache_push_group_requires_active_env(tmp_path: pathlib.Path):
    """Tests that ck--group without an active environment produces an error."""
    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()

    with pytest.raises(spack.main.SpackCommandError):
        buildcache("push", "--unsigned", "--group", "default", str(mirror_dir), fail_on_error=True)


def test_buildcache_install_writes_module_files(
    temporary_mirror, install_mockery, tcl_module_filename
):
    """Tests that buildcache install writes the module file of each spec it installs."""
    install("--fake", "--no-cache", "dependent-install")
    buildcache("push", "--unsigned", temporary_mirror, "dependent-install")
    buildcache("update-index", temporary_mirror)
    installed = spack.store.STORE.db.query()
    uninstall("-y", "--all")
    assert not any(os.path.exists(tcl_module_filename(s)) for s in installed)

    buildcache("install", "--unsigned", "dependent-install")

    assert {s.dag_hash() for s in spack.store.STORE.db.query()} == {
        s.dag_hash() for s in installed
    }
    assert all(os.path.exists(tcl_module_filename(s)) for s in installed)
