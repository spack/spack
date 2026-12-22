# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import contextlib
import gzip
import json
import os
import pathlib
import pickle
import platform
import re
import sys
from typing import Any, Dict, List

import pytest

import spack.vendor.archspec.cpu
import spack.vendor.jinja2

import spack.archspec
import spack.binary_distribution
import spack.caches
import spack.cmd
import spack.compilers.config
import spack.compilers.libraries
import spack.concretize
import spack.concretize_ui
import spack.config
import spack.context
import spack.deptypes as dt
import spack.environment as ev
import spack.error
import spack.externals_config
import spack.package_base
import spack.paths
import spack.platforms
import spack.platforms.test
import spack.repo
import spack.solver.asp
import spack.solver.clauses
import spack.solver.compat
import spack.solver.core
import spack.solver.error
import spack.solver.input_analysis
import spack.solver.result
import spack.solver.reuse
import spack.spec
import spack.spec_filter
import spack.store
import spack.util.file_cache
import spack.util.filesystem
import spack.util.hash
import spack.util.lang
import spack.util.parallel
import spack.util.spack_yaml as syaml
import spack.variant as vt
import spack.version.git_ref_lookup
from spack.concretize_ui import BufferedUI, ConcretizationPhase, HeadlessUI, SolveKind
from spack.config import Configuration
from spack.database import Database
from spack.externals import ExternalDependencyError
from spack.old_installer import PackageInstaller
from spack.repo import RepoPath
from spack.solver.asp import Result
from spack.solver.reuse import reusable_external_specs
from spack.spec import Spec
from spack.store import Store
from spack.test.conftest import RepoBuilder
from spack.test.utilities import RecordingUI, UnusableGlobal
from spack.util.filesystem import getuid
from spack.version import Version, VersionList, ver
from spack.version.git_ref_lookup import GitRefLookup


def check_spec(abstract, concrete):
    if abstract.versions.concrete:
        assert abstract.versions == concrete.versions

    if abstract.variants:
        for name in abstract.variants:
            avariant = abstract.variants[name]
            cvariant = concrete.variants[name]
            assert avariant.value == cvariant.value

    if abstract.compiler_flags:
        for flag in abstract.compiler_flags:
            aflag = abstract.compiler_flags[flag]
            cflag = concrete.compiler_flags[flag]
            assert set(aflag) <= set(cflag)

    for name in spack.repo.PATH.get_pkg_class(abstract.name).variant_names():
        assert name in concrete.variants

    for flag in concrete.compiler_flags.valid_compiler_flags():
        assert flag in concrete.compiler_flags

    if abstract.architecture and abstract.architecture.concrete:
        assert abstract.architecture == concrete.architecture


def check_concretize(abstract_spec):
    abstract = Spec(abstract_spec)
    concrete = spack.concretize.concretize_one(abstract)
    assert not abstract.concrete
    assert concrete.concrete
    check_spec(abstract, concrete)
    return concrete


def _true():
    return True


@pytest.fixture(scope="function", autouse=True)
def binary_compatibility(monkeypatch, request):
    """Selects whether we use OS compatibility for binaries, or libc compatibility."""
    if spack.platforms.real_host().name != "linux":
        return

    if "mock_packages" not in request.fixturenames:
        # Only builtin_mock has a mock glibc package
        return

    if "database" in request.fixturenames or "mutable_database" in request.fixturenames:
        # Databases have been created without glibc support
        return

    monkeypatch.setattr(spack.platforms, "using_libc_compatibility", _true)


@pytest.fixture(
    params=[
        # no_deps
        "libelf",
        "libelf@0.8.13",
        # dag
        "callpath",
        "mpileaks",
        "libelf",
        # variant
        "mpich+debug",
        "mpich~debug",
        "mpich debug=True",
        "mpich",
        # compiler flags
        'mpich cppflags="-O3"',
        'mpich cppflags=="-O3"',
        # with virtual
        "mpileaks ^mpi",
        "mpileaks ^mpi@:1.1",
        "mpileaks ^mpi@2:",
        "mpileaks ^mpi@2.1",
        "mpileaks ^mpi@2.2",
        "mpileaks ^mpi@2.2",
        "mpileaks ^mpi@:1",
        "mpileaks ^mpi@1.2:2",
        # conflict not triggered
        "conflict",
        "conflict~foo%clang",
        "conflict-parent%gcc",
        # Direct dependency with different deptypes
        "mpileaks %[deptypes=link] mpich",
    ]
)
def spec(request):
    """Spec to be concretized"""
    return request.param


@pytest.fixture(
    params=[
        # Mocking the host detection
        "haswell",
        "broadwell",
        "skylake",
        "icelake",
        # Using preferred targets from packages.yaml
        "icelake-preference",
        "cannonlake-preference",
    ]
)
def current_host(request, monkeypatch):
    # is_preference is not empty if we want to supply the
    # preferred target via packages.yaml
    cpu, _, is_preference = request.param.partition("-")

    monkeypatch.setattr(spack.platforms.Test, "default", cpu)
    monkeypatch.setattr(
        spack.archspec, "HOST_TARGET_FAMILY", spack.vendor.archspec.cpu.TARGETS["x86_64"]
    )
    if not is_preference:
        target = spack.vendor.archspec.cpu.TARGETS[cpu]
        monkeypatch.setattr(spack.vendor.archspec.cpu, "host", lambda: target)
        yield target
    else:
        target = spack.vendor.archspec.cpu.TARGETS["sapphirerapids"]
        monkeypatch.setattr(spack.vendor.archspec.cpu, "host", lambda: target)
        with spack.config.CONFIG.override("packages:all", {"target": [cpu]}):
            yield target


@pytest.fixture(scope="function", params=[True, False])
def fuzz_dep_order(request, monkeypatch):
    """Meta-function that tweaks the order of iteration over dependencies in a package."""

    def reverser(pkg_name):
        if request.param:
            pkg_cls = spack.repo.PATH.get_pkg_class(pkg_name)
            reversed_dict = dict(reversed(list(pkg_cls.dependencies.items())))
            monkeypatch.setattr(pkg_cls, "dependencies", reversed_dict)

    return reverser


@pytest.fixture()
def repo_with_changing_recipe(tmp_path_factory: pytest.TempPathFactory, mutable_mock_repo):
    repos_dir: pathlib.Path = tmp_path_factory.mktemp("repos_dir")
    root, _ = spack.repo.create_repo(str(repos_dir), "changing")
    packages_dir = pathlib.Path(root, "packages")

    root_pkg_str = """
from spack_repo.builtin_mock.build_systems.generic import Package
from spack.package import *

class Root(Package):
    homepage = "http://www.example.com"
    url      = "http://www.example.com/root-1.0.tar.gz"

    version("1.0", sha256="abcde")
    depends_on("middle")
    depends_on("changing")

    conflicts("^changing~foo")
"""
    package_py = packages_dir / "root" / "package.py"
    package_py.parent.mkdir(parents=True)
    package_py.write_text(root_pkg_str)

    middle_pkg_str = """
from spack_repo.builtin_mock.build_systems.generic import Package
from spack.package import *

class Middle(Package):
    homepage = "http://www.example.com"
    url      = "http://www.example.com/root-1.0.tar.gz"

    version("1.0", sha256="abcde")
    depends_on("changing")
"""
    package_py = packages_dir / "middle" / "package.py"
    package_py.parent.mkdir(parents=True)
    package_py.write_text(middle_pkg_str)

    changing_template = """
from spack_repo.builtin_mock.build_systems.generic import Package
from spack.package import *

class Changing(Package):
    homepage = "http://www.example.com"
    url      = "http://www.example.com/changing-1.0.tar.gz"


{% if not delete_version %}
    version("1.0", sha256="abcde")
{% endif %}
    version("0.9", sha256="abcde")

{% if not delete_variant %}
    variant("fee", default=True, description="nope")
{% endif %}
    variant("foo", default=True, description="nope")
{% if add_variant %}
    variant("fum", default=True, description="nope")
    variant("fum2", default=True, description="nope")
{% endif %}
"""

    with spack.repo.use_repositories(root, override=False) as repos:

        class _ChangingPackage:
            default_context = [
                ("delete_version", True),
                ("delete_variant", False),
                ("add_variant", False),
            ]

            def __init__(self):
                cache_dir = tmp_path_factory.mktemp("cache")
                self.repo_cache = spack.util.file_cache.FileCache(str(cache_dir))
                self.repo = spack.repo.Repo(root, cache=self.repo_cache)

            def change(self, changes=None):
                changes = changes or {}
                context = dict(self.default_context)
                context.update(changes)
                # Remove the repo object and delete Python modules
                repos.remove(self.repo)
                # TODO: this mocks a change in the recipe that should happen in a
                # TODO: different process space. Leaving this comment as a hint
                # TODO: in case tests using this fixture start failing.
                for module in [x for x in sys.modules if x.startswith("spack_repo.changing")]:
                    del sys.modules[module]

                # Change the recipe
                t = spack.vendor.jinja2.Template(changing_template)
                changing_pkg_str = t.render(**context)
                package_py = packages_dir / "changing" / "package.py"
                package_py.parent.mkdir(parents=True, exist_ok=True)
                package_py.write_text(changing_pkg_str)

                # Re-add the repository
                self.repo = spack.repo.Repo(root, cache=self.repo_cache)
                repos.put_first(self.repo)

        _changing_pkg = _ChangingPackage()
        _changing_pkg.change(
            {"delete_version": False, "delete_variant": False, "add_variant": False}
        )
        yield _changing_pkg


@pytest.fixture()
def clang12_with_flags(compiler_factory):
    c = compiler_factory(spec="llvm@12.2.0+clang os=redhat6")
    c["extra_attributes"]["flags"] = {"cflags": "-O3", "cxxflags": "-O3"}
    return c


@pytest.fixture()
def gcc11_with_flags(compiler_factory):
    c = compiler_factory(spec="gcc@11.1.0 languages:=c,c++,fortran os=redhat6")
    c["extra_attributes"]["flags"] = {"cflags": "-O0 -g", "cxxflags": "-O0 -g", "fflags": "-O0 -g"}
    return c


def weights_from_result(result: Result, *, name: str) -> Dict[str, int]:
    weights = {}
    for x in result.criteria:
        if x.name == name and x.kind == spack.solver.result.OptimizationKind.CONCRETE:
            weights["reused"] = x.value
        elif x.name == name and x.kind == spack.solver.result.OptimizationKind.BUILD:
            weights["built"] = x.value
    return weights


# This must use the mutable_config fixture because the test
# adjusting_default_target_based_on_compiler uses the current_host fixture,
# which changes the config.
@pytest.mark.usefixtures("mutable_config", "mock_packages")
class TestConcretize:
    def test_concretize(self, spec):
        check_concretize(spec)

    def test_concretize_mention_build_dep(self):
        spec = check_concretize("cmake-client ^cmake@=3.21.3")

        # Check parent's perspective of child
        to_dependencies = spec.edges_to_dependencies(name="cmake")
        assert len(to_dependencies) == 1
        assert to_dependencies[0].depflag == dt.BUILD

        # Check child's perspective of parent
        cmake = spec["cmake"]
        from_dependents = cmake.edges_from_dependents(name="cmake-client")
        assert len(from_dependents) == 1
        assert from_dependents[0].depflag == dt.BUILD

    def test_concretize_preferred_version(self):
        spec = check_concretize("python")
        assert spec.version == ver("=2.7.11")
        spec = check_concretize("python@3.5.1")
        assert spec.version == ver("=3.5.1")

    def test_concretize_with_restricted_virtual(self):
        check_concretize("mpileaks ^mpich2")

        concrete = check_concretize("mpileaks   ^mpich2@1.1")
        assert concrete["mpich2"].satisfies("mpich2@1.1")

        concrete = check_concretize("mpileaks   ^mpich2@1.2")
        assert concrete["mpich2"].satisfies("mpich2@1.2")

        concrete = check_concretize("mpileaks   ^mpich2@:1.5")
        assert concrete["mpich2"].satisfies("mpich2@:1.5")

        concrete = check_concretize("mpileaks   ^mpich2@:1.3")
        assert concrete["mpich2"].satisfies("mpich2@:1.3")

        concrete = check_concretize("mpileaks   ^mpich2@:1.2")
        assert concrete["mpich2"].satisfies("mpich2@:1.2")

        concrete = check_concretize("mpileaks   ^mpich2@:1.1")
        assert concrete["mpich2"].satisfies("mpich2@:1.1")

        concrete = check_concretize("mpileaks   ^mpich2@1.1:")
        assert concrete["mpich2"].satisfies("mpich2@1.1:")

        concrete = check_concretize("mpileaks   ^mpich2@1.5:")
        assert concrete["mpich2"].satisfies("mpich2@1.5:")

        concrete = check_concretize("mpileaks   ^mpich2@1.3.1:1.4")
        assert concrete["mpich2"].satisfies("mpich2@1.3.1:1.4")

    def test_concretize_with_provides_when(self, mock_packages: RepoPath):
        """Make sure insufficient versions of MPI are not in providers list when
        we ask for some advanced version.
        """
        repo = mock_packages
        assert not any(s.intersects("mpich2@:1.0") for s in repo.providers_for("mpi@2.1"))
        assert not any(s.intersects("mpich2@:1.1") for s in repo.providers_for("mpi@2.2"))
        assert not any(s.intersects("mpich@:1") for s in repo.providers_for("mpi@2"))
        assert not any(s.intersects("mpich@:1") for s in repo.providers_for("mpi@3"))
        assert not any(s.intersects("mpich2") for s in repo.providers_for("mpi@3"))

    def test_provides_handles_multiple_providers_of_same_version(self, mock_packages: RepoPath):
        """ """
        providers = mock_packages.providers_for("mpi@3.0")

        # Note that providers are repo-specific, so we don't misinterpret
        # providers, but vdeps are not namespace-specific, so we can
        # associate vdeps across repos.
        assert Spec("builtin_mock.multi-provider-mpi@1.10.3") in providers
        assert Spec("builtin_mock.multi-provider-mpi@1.10.2") in providers
        assert Spec("builtin_mock.multi-provider-mpi@1.10.1") in providers
        assert Spec("builtin_mock.multi-provider-mpi@1.10.0") in providers
        assert Spec("builtin_mock.multi-provider-mpi@1.8.8") in providers

    def test_different_compilers_get_different_flags(
        self, mutable_config, clang12_with_flags, gcc11_with_flags
    ):
        """Tests that nodes get the flags of the associated compiler."""
        mutable_config.set(
            "packages",
            {
                "llvm": {"externals": [clang12_with_flags]},
                "gcc": {"externals": [gcc11_with_flags]},
            },
        )
        t = spack.vendor.archspec.cpu.host().family
        client = spack.concretize.concretize_one(
            Spec(
                f"cmake-client platform=test os=redhat6 target={t} %gcc@11.1.0"
                f" ^cmake platform=test os=redhat6 target={t} %clang@12.2.0"
            )
        )
        cmake = client["cmake"]
        assert set(client.compiler_flags["cflags"]) == {"-O0", "-g"}
        assert set(cmake.compiler_flags["cflags"]) == {"-O3"}
        assert set(client.compiler_flags["fflags"]) == {"-O0", "-g"}
        assert not set(cmake.compiler_flags["fflags"])

    @pytest.mark.regression("9908")
    def test_spec_flags_maintain_order(self, mutable_config, gcc11_with_flags):
        """Tests that Spack assembles flags in a consistent way (i.e. with the same ordering),
        for successive concretizations.
        """
        mutable_config.set("packages", {"gcc": {"externals": [gcc11_with_flags]}})
        spec_str = "libelf os=redhat6 %gcc@11.1.0"
        for _ in range(3):
            s = spack.concretize.concretize_one(spec_str)
            assert all(
                s.compiler_flags[x] == ["-O0", "-g"] for x in ("cflags", "cxxflags", "fflags")
            )

    def test_hipflags_from_compiler_config(self, compiler_factory, mutable_config):
        """Test that hipflags set on a compiler in config are applied to packages"""
        # This attaches hipflags to a compiler that would not normally be used for HIP,
        # but the flag processing works regardless (whether the compiler wrapper will
        # actually use those flags depends on whether a given compiler invocation is
        # detected as a HIP object build).
        gcc_with_hipflags = compiler_factory(spec="gcc@12.100.100 languages:=c,c++")
        gcc_with_hipflags["extra_attributes"]["flags"] = {"hipflags": "--amdgpu-target=gfx90a"}
        mutable_config.set("packages", {"gcc": {"externals": [gcc_with_hipflags]}})

        s = spack.concretize.concretize_one("mpileaks %gcc@12.100.100")
        assert s.compiler_flags.get("hipflags") == ["--amdgpu-target=gfx90a"]

    @pytest.mark.parametrize(
        "spec_str,expected,not_expected",
        [
            # Simple flag propagation from the root
            ("hypre cflags=='-g' ^openblas", ["hypre cflags='-g'", "^openblas cflags='-g'"], []),
            (
                "hypre cflags='-g' ^openblas",
                ["hypre cflags='-g'", "^openblas"],
                ["^openblas cflags='-g'"],
            ),
            # Setting a flag overrides propagation
            (
                "hypre cflags=='-g' ^openblas cflags='-O3'",
                ["hypre cflags='-g'", "^openblas cflags='-O3'"],
                ["^openblas cflags='-g'"],
            ),
            # Propagation doesn't go across build dependencies
            (
                "cmake-client cflags=='-O2 -g'",
                ["cmake-client cflags=='-O2 -g'", "^cmake"],
                ["cmake cflags=='-O2 -g'"],
            ),
        ],
    )
    def test_compiler_flag_propagation(self, spec_str, expected, not_expected):
        root = spack.concretize.concretize_one(spec_str)

        for constraint in expected:
            assert root.satisfies(constraint)

        for constraint in not_expected:
            assert not root.satisfies(constraint)

    def test_mixing_compilers_only_affects_subdag(self):
        """Tests that, when we mix compilers, the one with lower penalty is used for nodes
        where the compiler is not forced.
        """
        spec = spack.concretize.concretize_one("dt-diamond%clang ^dt-diamond-bottom%gcc")
        # This is intended to traverse the "root" unification set, and check compilers
        # on the nodes in the set
        for x in spec.traverse(deptype=("link", "run")):
            if "c" not in x or not x.name.startswith("dt-diamond"):
                continue
            expected_gcc = x.name != "dt-diamond"
            assert bool(x.dependencies(name="llvm", deptype="build")) is not expected_gcc, x.tree()
            assert bool(x.dependencies(name="gcc", deptype="build")) is expected_gcc
            assert x.satisfies("%clang") is not expected_gcc
            assert x.satisfies("%gcc") is expected_gcc

    def test_disable_mixing_prevents_mixing(self, mutable_config: Configuration):
        with mutable_config.override("concretizer", {"compiler_mixing": False}):
            with pytest.raises(spack.error.UnsatisfiableSpecError):
                spack.concretize.concretize_one("dt-diamond%clang ^dt-diamond-bottom%gcc")

    def test_disable_mixing_is_per_language(self, mutable_config: Configuration):
        with mutable_config.override("concretizer", {"compiler_mixing": False}):
            spack.concretize.concretize_one("openblas %c=llvm %fortran=gcc")

    def test_disable_mixing_override_by_package(self, mutable_config: Configuration):
        with mutable_config.override("concretizer", {"compiler_mixing": ["dt-diamond-bottom"]}):
            root = spack.concretize.concretize_one("dt-diamond%clang ^dt-diamond-bottom%gcc")
            assert root.satisfies("%clang")
            assert root["dt-diamond-bottom"].satisfies("%gcc")
            assert root["dt-diamond-left"].satisfies("%clang")

            with pytest.raises(spack.error.UnsatisfiableSpecError):
                spack.concretize.concretize_one("dt-diamond%clang ^dt-diamond-left%gcc")

    def test_disable_mixing_reuse(self, fake_db_install, mutable_config: Configuration):
        # Install a spec
        left = spack.concretize.concretize_one("dt-diamond-left %gcc")
        fake_db_install(left)
        assert left.satisfies("%c=gcc")
        lefthash = left.dag_hash()[:7]

        # Check if mixing works when it's allowed
        spack.concretize.concretize_one(f"dt-diamond%clang ^/{lefthash}")

        # Now try to use it with compiler mixing disabled
        with mutable_config.override("concretizer", {"compiler_mixing": False}):
            with pytest.raises(spack.error.UnsatisfiableSpecError):
                spack.concretize.concretize_one(f"dt-diamond%clang ^/{lefthash}")

            # Should be able to reuse if the compilers match
            spack.concretize.concretize_one(f"dt-diamond%gcc ^/{lefthash}")

    def test_disable_mixing_reuse_and_built(self, fake_db_install, mutable_config: Configuration):
        r"""In this case we have

        x
        |\
        y z

        Where y is a link dependency and z is a build dependency.
        We install y with a compiler c1, and we make sure we cannot
        ask for `x%c2 ^z%c1 ^/y

        This looks similar to `test_disable_mixing_reuse`. But the
        compiler nodes are handled differently in this case: this
        is the only test that explicitly exercises compiler unmixing
        rule #2.
        """
        dep1 = spack.concretize.concretize_one("libdwarf %gcc")
        fake_db_install(dep1)
        assert dep1.satisfies("%c=gcc")
        dep1hash = dep1.dag_hash()[:7]

        spack.concretize.concretize_one(f"mixing-parent%clang ^cmake%gcc ^/{dep1hash}")

        with mutable_config.override("concretizer", {"compiler_mixing": False}):
            with pytest.raises(spack.error.UnsatisfiableSpecError, match="mixing is disabled"):
                spack.concretize.concretize_one(f"mixing-parent%clang ^cmake%gcc ^/{dep1hash}")

    def test_disable_mixing_allow_compiler_link(self, mutable_config: Configuration):
        """Check if we can use a compiler when mixing is disabled, and
        still depend on a separate compiler package (in the latter case
        not using it as a compiler but rather for some utility it
        provides).
        """
        with mutable_config.override("concretizer", {"compiler_mixing": False}):
            x = spack.concretize.concretize_one("llvm-client%gcc")
            assert x.satisfies("%cxx=gcc")
            assert x.satisfies("%c=gcc")
            assert "llvm" in x

    def test_compiler_run_dep_link_dep_not_forced(self, temporary_store):
        """When a compiler is used as a pure build dependency, its transitive run-reachable deps
        are unified in the build environment, but their pure link-type dependencies must NOT be
        forced onto the package.

        Scenario: compiler-with-deps has a run+link dep on binutils-for-test, which has a pure
        link dep on zlib. A package that depends on zlib and uses compiler-with-deps as its C
        compiler should be free to pick its own zlib (here: zlib@1.2.8) independently of the
        toolchain's zlib (zlib@1.2.11). Without the fix the imposed hash from binutils-for-test
        forces the toolchain version onto the package, causing a conflict.
        """
        # Pre-install the compiler with its transitive deps binutils-for-test and zlib@1.2.11
        compiler = spack.concretize.concretize_one("compiler-with-deps ^zlib@1.2.11")
        assert compiler["zlib"].satisfies("@1.2.11")
        PackageInstaller([compiler.package], fake=True, explicit=True).install()

        # Concretize a package that depends on a different zlib from its compiler's toolchain.
        pkg = spack.concretize.concretize_one(
            "pkg-with-zlib-dep %c=compiler-with-deps ^zlib@1.2.8"
        )

        assert pkg["zlib"].satisfies("@1.2.8")

    def test_disable_mixing_env(
        self, mutable_mock_env_path, tmp_path: pathlib.Path, mock_packages, mutable_config
    ):
        spack_yaml = tmp_path / ev.manifest_name
        spack_yaml.write_text(
            """\
spack:
  specs:
  - dt-diamond%gcc
  - dt-diamond%clang
  concretizer:
    compiler_mixing: false
    unify: when_possible
"""
        )

        with ev.Environment(tmp_path) as e:
            e.concretize()
            for root in e.roots():
                if root.satisfies("%gcc"):
                    assert root["dt-diamond-left"].satisfies("%gcc")
                    assert root["dt-diamond-bottom"].satisfies("%gcc")
                else:
                    assert root["dt-diamond-left"].satisfies("%llvm")
                    assert root["dt-diamond-bottom"].satisfies("%llvm")

    def test_compiler_inherited_upwards(self):
        spec = spack.concretize.concretize_one("dt-diamond ^dt-diamond-bottom%clang")
        for x in spec.traverse(deptype=("link", "run")):
            if "c" not in x:
                continue
            assert x.satisfies("%clang")

    def test_architecture_deep_inheritance(
        self, mock_targets, compiler_factory, mutable_config: Configuration
    ):
        """Make sure that indirect dependencies receive architecture
        information from the root even when partial architecture information
        is provided by an intermediate dependency.
        """
        cnl_compiler = compiler_factory(
            spec="gcc@4.5.0 os=CNL languages:=c,c++,fortran target=nocona"
        )
        with mutable_config.override("packages", {"gcc": {"externals": [cnl_compiler]}}):
            spec_str = "mpileaks os=CNL target=nocona %gcc@4.5.0 ^dyninst os=CNL ^callpath os=CNL"
            spec = spack.concretize.concretize_one(spec_str)
            for s in spec.traverse(root=False, deptype=("link", "run")):
                if s.external:
                    continue
                assert s.target == spec.target

    def test_compiler_flags_from_user_are_grouped(self):
        spec = Spec('pkg-a cflags="-O -foo-flag foo-val" platform=test %gcc')
        spec = spack.concretize.concretize_one(spec)
        cflags = spec.compiler_flags["cflags"]
        assert any(x == "-foo-flag foo-val" for x in cflags)

    def concretize_multi_provider(self):
        s = Spec("mpileaks ^multi-provider-mpi@3.0")
        s = spack.concretize.concretize_one(s)
        assert s["mpi"].version == ver("1.10.3")

    def test_concretize_dependent_with_singlevalued_variant_type(self):
        s = Spec("singlevalue-variant-dependent-type")
        s = spack.concretize.concretize_one(s)

    @pytest.mark.parametrize("spec,version", [("dealii", "develop"), ("xsdk", "0.4.0")])
    def concretize_difficult_packages(self, a, b):
        """Test a couple of large packages that are often broken due
        to current limitations in the concretizer"""
        s = Spec(a + "@" + b)
        s = spack.concretize.concretize_one(s)
        assert s[a].version == ver(b)

    def test_concretize_two_virtuals(self):
        """Test a package with multiple virtual dependencies."""
        spack.concretize.concretize_one("hypre")

    def test_concretize_two_virtuals_with_one_bound(self, mutable_mock_repo):
        """Test a package with multiple virtual dependencies and one preset."""
        spack.concretize.concretize_one("hypre ^openblas")

    def test_concretize_two_virtuals_with_two_bound(self):
        """Test a package with multiple virtual deps and two of them preset."""
        spack.concretize.concretize_one("hypre ^netlib-lapack")

    def test_concretize_two_virtuals_with_dual_provider(self):
        """Test a package with multiple virtual dependencies and force a provider
        that provides both.
        """
        spack.concretize.concretize_one("hypre ^openblas-with-lapack")

    @pytest.mark.parametrize("max_dupes_default", [1, 2, 3])
    def test_concretize_two_virtuals_with_dual_provider_and_a_conflict(
        self, max_dupes_default, mutable_config
    ):
        """Test a package with multiple virtual dependencies and force a
        provider that provides both, and another conflicting package that
        provides one.
        """
        mutable_config.set("concretizer:duplicates:max_dupes:default", max_dupes_default)
        s = Spec("hypre ^openblas-with-lapack ^netlib-lapack")
        with pytest.raises(spack.error.SpackError):
            spack.concretize.concretize_one(s)

    @pytest.mark.parametrize(
        "spec_str,expected_propagation",
        [
            # Propagates past a node that doesn't have the variant
            ("hypre~~shared ^openblas", [("hypre", "~shared"), ("openblas", "~shared")]),
            # Propagates from root node to all nodes
            (
                "ascent~~shared +adios2",
                [("ascent", "~shared"), ("adios2", "~shared"), ("bzip2", "~shared")],
            ),
            # Propagate from a node that is not the root node
            (
                "ascent +adios2 ^adios2~~shared",
                [("ascent", "+shared"), ("adios2", "~shared"), ("bzip2", "~shared")],
            ),
        ],
    )
    def test_concretize_propagate_disabled_variant(self, spec_str, expected_propagation):
        """Tests various patterns of boolean variant propagation"""
        spec = spack.concretize.concretize_one(spec_str)
        for key, expected_satisfies in expected_propagation:
            spec[key].satisfies(expected_satisfies)

    def test_concretize_propagate_variant_not_dependencies(self):
        """Test that when propagating a variant it is not propagated to dependencies that
        do not have that variant"""
        spec = Spec("quantum-espresso~~invino")
        spec = spack.concretize.concretize_one(spec)

        for dep in spec.traverse(root=False):
            assert "invino" not in dep.variants.keys()

    def test_concretize_propagate_validator_accepted_value(self):
        """A propagated value that is accepted by a variant's validator, without being listed
        in the package, is a possible value on the source node"""
        spec = spack.concretize.concretize_one("raiser exc_type==ValueError")
        assert spec.satisfies("exc_type=ValueError")

    def test_concretize_propagate_variant_exclude_dependency_fail(self):
        """Tests that a propagating variant cannot be allowed to be excluded by any of
        the source package's dependencies"""
        spec = Spec("hypre ~~shared ^openblas +shared")
        with pytest.raises(spack.error.UnsatisfiableSpecError):
            spec = spack.concretize.concretize_one(spec)

    def test_concretize_propagate_same_variant_from_direct_dep_fail(self):
        """Test that when propagating a variant from the source package and a direct
        dependency also propagates the same variant with a different value. Raises error"""
        spec = Spec("ascent +adios2 ++shared ^adios2 ~~shared")
        with pytest.raises(spack.error.UnsatisfiableSpecError):
            spec = spack.concretize.concretize_one(spec)

    def test_concretize_propagate_same_variant_in_dependency_fail(self):
        """Test that when propagating a variant from the source package, none of it's
        dependencies can propagate that variant with a different value. Raises error."""
        spec = Spec("ascent +adios2 ++shared ^bzip2 ~~shared")
        with pytest.raises(spack.error.UnsatisfiableSpecError):
            spec = spack.concretize.concretize_one(spec)

    def test_concretize_propagate_same_variant_virtual_dependency_fail(self):
        """Test that when propagating a variant from the source package and a direct
        dependency (that is a virtual pkg) also propagates the same variant with a
        different value. Raises error"""
        spec = Spec("hypre ++shared ^openblas ~~shared")
        with pytest.raises(spack.error.UnsatisfiableSpecError):
            spec = spack.concretize.concretize_one(spec)

    def test_concretize_propagate_same_variant_multiple_sources_diamond_dep_fail(self):
        """Test that fails when propagating the same variant with different values from multiple
        sources that share a dependency"""
        spec = Spec("parent-foo-bar ^dependency-foo-bar++bar ^direct-dep-foo-bar~~bar")
        with pytest.raises(spack.error.UnsatisfiableSpecError):
            spec = spack.concretize.concretize_one(spec)

    def test_concretize_propagate_specified_variant(self):
        """Test that only the specified variant is propagated to the dependencies"""
        spec = Spec("parent-foo-bar ~~foo")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("^dependency-foo-bar~foo")
        assert spec.satisfies("^second-dependency-foo-bar-fee~foo")
        assert spec.satisfies("^direct-dep-foo-bar~foo")

        assert not spec.satisfies("^dependency-foo-bar+bar")
        assert not spec.satisfies("^second-dependency-foo-bar-fee+bar")
        assert not spec.satisfies("^direct-dep-foo-bar+bar")

    def test_concretize_propagate_one_variant(self):
        """Test that you can specify to propagate one variant and not all"""
        spec = Spec("parent-foo-bar ++bar ~foo")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("~foo") and not spec.satisfies("^dependency-foo-bar~foo")
        assert spec.satisfies("+bar") and spec.satisfies("^dependency-foo-bar+bar")

    def test_concretize_propagate_through_first_level_deps(self):
        """Test that boolean valued variants can be propagated past first level
        dependencies even if the first level dependency does have the variant"""
        spec = Spec("parent-foo-bar-fee ++fee")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("+fee") and not spec.satisfies("dependency-foo-bar+fee")
        assert spec.satisfies("^second-dependency-foo-bar-fee+fee")

    def test_concretize_propagate_multiple_variants(self):
        """Test that multiple boolean valued variants can be propagated from
        the same source package"""
        spec = Spec("parent-foo-bar-fee ~~foo ++bar")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("~foo") and spec.satisfies("+bar")
        assert spec.satisfies("^dependency-foo-bar ~foo +bar")
        assert spec.satisfies("^second-dependency-foo-bar-fee ~foo +bar")

    def test_concretize_propagate_multiple_variants_mulitple_sources(self):
        """Test the propagates multiple different variants for multiple sources
        in a diamond dependency"""
        spec = Spec("parent-foo-bar ^dependency-foo-bar++bar ^direct-dep-foo-bar~~foo")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("^second-dependency-foo-bar-fee+bar")
        assert spec.satisfies("^second-dependency-foo-bar-fee~foo")
        assert not spec.satisfies("^dependency-foo-bar~foo")
        assert not spec.satisfies("^direct-dep-foo-bar+bar")

    def test_concretize_propagate_single_valued_variant(self):
        """Test propagation for single valued variants"""
        spec = Spec("multivalue-variant libs==static")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("libs=static")
        assert spec.satisfies("^pkg-a libs=static")

    def test_concretize_propagate_multivalue_variant(self):
        """Test that multivalue variants are propagating the specified value(s)
        to their dependencies. The dependencies should not have the default value"""
        spec = Spec("multivalue-variant foo==baz,fee")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("^pkg-a foo=baz,fee")
        assert spec.satisfies("^pkg-b foo=baz,fee")
        assert not spec.satisfies("^pkg-a foo=bar")
        assert not spec.satisfies("^pkg-b foo=bar")

    def test_concretize_propagate_multiple_multivalue_variant(self):
        """Tests propagating the same mulitvalued variant from different sources allows
        the dependents to accept all propagated values"""
        spec = Spec("multivalue-variant foo==bar ^pkg-a foo==baz")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("multivalue-variant foo=bar")
        assert spec.satisfies("^pkg-a foo=bar,baz")
        assert spec.satisfies("^pkg-b foo=bar,baz")

    def test_concretize_propagate_variant_not_in_source(self):
        """Test that variant is still propagated even if the source pkg
        doesn't have the variant"""
        spec = Spec("callpath++debug")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("^mpich+debug")
        assert not spec.satisfies("callpath+debug")
        assert not spec.satisfies("^dyninst+debug")

    def test_concretize_propagate_variant_multiple_deps_not_in_source(self):
        """Test that a variant can be propagated to multiple dependencies
        when the variant is not in the source package"""
        spec = Spec("netlib-lapack++shared")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("^openblas+shared")
        assert spec.satisfies("^perl+shared")
        assert not spec.satisfies("netlib-lapack+shared")

    def test_concretize_propagate_variant_second_level_dep_not_in_source(self):
        """Test that a variant can be propagated past first level dependencies
        when the variant is not in the source package or any of the first level
        dependencies"""
        spec = Spec("parent-foo-bar ++fee")
        spec = spack.concretize.concretize_one(spec)

        assert spec.satisfies("^second-dependency-foo-bar-fee +fee")
        assert not spec.satisfies("parent-foo-bar +fee")

    def test_no_matching_compiler_specs(self):
        s = Spec("pkg-a %gcc@0.0.0")
        with pytest.raises(spack.solver.asp.InvalidVersionError):
            spack.concretize.concretize_one(s)

    def test_no_compilers_for_arch(self):
        s = Spec("pkg-a arch=linux-rhel0-x86_64")
        with pytest.raises(spack.error.SpackError):
            s = spack.concretize.concretize_one(s)

    def test_virtual_is_fully_expanded_for_callpath(self):
        # force dependence on fake "zmpi" by asking for MPI 10.0
        spec = Spec("callpath ^mpi@10.0")
        assert len(spec.dependencies(name="mpi")) == 1
        assert "fake" not in spec

        spec = spack.concretize.concretize_one(spec)
        assert len(spec.dependencies(name="zmpi")) == 1
        assert all(not d.dependencies(name="mpi") for d in spec.traverse())
        assert all(x in spec for x in ("zmpi", "mpi"))

        edges_to_zmpi = spec.edges_to_dependencies(name="zmpi")
        assert len(edges_to_zmpi) == 1
        assert "fake" in edges_to_zmpi[0].spec

    def test_virtual_is_fully_expanded_for_mpileaks(self):
        spec = Spec("mpileaks ^mpi@10.0")
        assert len(spec.dependencies(name="mpi")) == 1
        assert "fake" not in spec

        spec = spack.concretize.concretize_one(spec)
        assert len(spec.dependencies(name="zmpi")) == 1
        assert len(spec.dependencies(name="callpath")) == 1

        callpath = spec.dependencies(name="callpath")[0]
        assert len(callpath.dependencies(name="zmpi")) == 1

        zmpi = callpath.dependencies(name="zmpi")[0]
        assert len(zmpi.dependencies(name="fake")) == 1

        assert all(not d.dependencies(name="mpi") for d in spec.traverse())
        assert all(x in spec for x in ("zmpi", "mpi"))

    @pytest.mark.parametrize(
        "spec_str,expected,not_expected",
        [
            # clang (llvm~flang) only provides C, and C++ compilers, while gcc has also fortran
            #
            # If we ask mpileaks%clang, then %gcc must be used for fortran, and since
            # %gcc is preferred to clang in config, it will be used for most nodes
            (
                "mpileaks %clang",
                {"mpileaks": "%clang", "libdwarf": "%gcc", "libelf": "%gcc"},
                {"libdwarf": "%clang", "libelf": "%clang"},
            ),
            (
                "mpileaks %clang@:15.0.0",
                {"mpileaks": "%clang", "libdwarf": "%gcc", "libelf": "%gcc"},
                {"libdwarf": "%clang", "libelf": "%clang"},
            ),
            (
                "mpileaks %gcc",
                {"mpileaks": "%gcc", "libdwarf": "%gcc", "libelf": "%gcc"},
                {"mpileaks": "%clang", "libdwarf": "%clang", "libelf": "%clang"},
            ),
            (
                "mpileaks %gcc@10.2.1",
                {"mpileaks": "%gcc", "libdwarf": "%gcc", "libelf": "%gcc"},
                {"mpileaks": "%clang", "libdwarf": "%clang", "libelf": "%clang"},
            ),
            # dyninst doesn't require fortran, so %clang is propagated
            (
                "dyninst %clang",
                {"dyninst": "%clang", "libdwarf": "%clang", "libelf": "%clang"},
                {"libdwarf": "%gcc", "libelf": "%gcc"},
            ),
        ],
    )
    def test_compiler_inheritance(self, spec_str, expected, not_expected):
        """Spack tries to propagate compilers as much as possible, but prefers using a single
        toolchain on a node, rather than mixing them.
        """
        spec = spack.concretize.concretize_one(spec_str)
        for name, constraint in expected.items():
            assert spec[name].satisfies(constraint)

        for name, constraint in not_expected.items():
            assert not spec[name].satisfies(constraint)

    def test_external_package(self):
        """Tests that an external is preferred, if present, and that it does not
        have dependencies.
        """
        spec = spack.concretize.concretize_one("externaltool")
        assert spec.external_path == os.path.sep + os.path.join("path", "to", "external_tool")
        assert not spec.dependencies()

    def test_nobuild_package(self):
        """Test that a non-buildable package raise an error if no specs
        in packages.yaml are compatible with the request.
        """
        spec = Spec("externaltool%clang")
        with pytest.raises(spack.error.SpecError):
            spec = spack.concretize.concretize_one(spec)

    def test_external_and_virtual(self, mutable_config):
        mutable_config.set("packages:stuff", {"buildable": False})
        spec = spack.concretize.concretize_one("externaltest")
        assert spec["externaltool"].external_path == os.path.sep + os.path.join(
            "path", "to", "external_tool"
        )
        # "stuff" is a virtual provided by externalvirtual
        assert spec["stuff"].external_path == os.path.sep + os.path.join(
            "path", "to", "external_virtual_clang"
        )

    def test_compiler_child(self):
        s = Spec("mpileaks target=x86_64 %clang ^dyninst%gcc")
        s = spack.concretize.concretize_one(s)
        assert s["mpileaks"].satisfies("%clang")
        assert s["dyninst"].satisfies("%gcc")

    def test_conflicts_in_spec(self, conflict_spec):
        s = Spec(conflict_spec)
        with pytest.raises(spack.error.SpackError):
            s = spack.concretize.concretize_one(s)

    def test_conflicts_show_cores(self, conflict_spec, monkeypatch):
        s = Spec(conflict_spec)
        with pytest.raises(spack.error.SpackError) as e:
            s = spack.concretize.concretize_one(s)

        assert "conflict" in e.value.message

    def test_conflict_in_all_directives_true(self):
        s = Spec("when-directives-true")
        with pytest.raises(spack.error.SpackError):
            s = spack.concretize.concretize_one(s)

    @pytest.mark.parametrize("spec_str", ["unsat-provider@1.0+foo"])
    def test_no_conflict_in_external_specs(self, spec_str, mutable_config: Configuration):
        # Modify the configuration to have the spec with conflict
        # registered as an external
        ext = Spec(spec_str)
        data = {"externals": [{"spec": spec_str, "prefix": "/fake/path"}]}
        mutable_config.set("packages::{0}".format(ext.name), data)
        ext = spack.concretize.concretize_one(ext)  # failure raises exception

    def test_regression_issue_4492(self):
        # Constructing a spec which has no dependencies, but is otherwise
        # concrete is kind of difficult. What we will do is to concretize
        # a spec, and then modify it to have no dependency and reset the
        # cache values.

        s = Spec("mpileaks")
        s = spack.concretize.concretize_one(s)

        # Check that now the Spec is concrete, store the hash
        assert s.concrete

        # Remove the dependencies and reset caches
        s.clear_dependencies()
        s._concrete = False

        assert not s.concrete

    @pytest.mark.regression("7239")
    def test_regression_issue_7239(self):
        s = spack.concretize.concretize_one("mpileaks")
        assert s["mpileaks"] is s

    @pytest.mark.regression("7705")
    def test_regression_issue_7705(self):
        # spec.package.provides(name) doesn't account for conditional
        # constraints in the concretized spec
        s = Spec("simple-inheritance~openblas")
        s = spack.concretize.concretize_one(s)

        assert not s.package.provides("lapack")

    @pytest.mark.regression("7941")
    def test_regression_issue_7941(self):
        # The string representation of a spec containing
        # an explicit multi-valued variant and a dependency
        # might be parsed differently than the originating spec
        s = Spec("pkg-a foobar=bar ^pkg-b")
        t = Spec(str(s))

        s = spack.concretize.concretize_one(s)
        t = spack.concretize.concretize_one(t)

        assert s.dag_hash() == t.dag_hash()

    @pytest.mark.parametrize(
        "abstract_specs",
        [
            # Establish a baseline - concretize a single spec
            ("mpileaks",),
            # When concretized together with older version of callpath
            # and dyninst it uses those older versions
            ("mpileaks", "callpath@0.9", "dyninst@8.1.1"),
            # Handle recursive syntax within specs
            ("mpileaks", "callpath@0.9 ^dyninst@8.1.1", "dyninst"),
            # Test specs that have overlapping dependencies but are not
            # one a dependency of the other
            ("mpileaks", "direct-mpich"),
        ],
    )
    def test_simultaneous_concretization_of_specs(self, abstract_specs):
        abstract_specs = [Spec(x) for x in abstract_specs]
        concrete_specs = spack.concretize._concretize_specs_together(
            abstract_specs, ui=HeadlessUI()
        )

        # Check there's only one configuration of each package in the DAG
        names = {
            dep.name for spec in concrete_specs for dep in spec.traverse(deptype=("link", "run"))
        }
        for name in names:
            name_specs = {spec[name] for spec in concrete_specs if name in spec}
            assert len(name_specs) == 1

        # Check that there's at least one Spec that satisfies the
        # initial abstract request
        for aspec in abstract_specs:
            assert any(cspec.satisfies(aspec) for cspec in concrete_specs)

        # Make sure the concrete spec are top-level specs with no dependents
        for spec in concrete_specs:
            assert not spec.dependents()

    @pytest.mark.parametrize("spec", ["noversion", "noversion-bundle"])
    def test_noversion_pkg(self, spec):
        """Test concretization failures for no-version packages."""
        with pytest.raises(spack.error.SpackError):
            spack.concretize.concretize_one(spec)

    @pytest.mark.not_on_windows("Not supported on Windows (yet)")
    @pytest.mark.parametrize(
        "spec,compiler_spec,best_achievable",
        [
            (
                "mpileaks%gcc@=4.4.7 ^dyninst@=10.2.1 target=x86_64:",
                "gcc@4.4.7 languages=c,c++,fortran",
                "core2",
            ),
            ("mpileaks target=x86_64: %gcc@=4.8", "gcc@4.8 languages=c,c++,fortran", "haswell"),
            (
                "mpileaks target=x86_64: %gcc@=5.3.0",
                "gcc@5.3.0 languages=c,c++,fortran",
                "broadwell",
            ),
        ],
    )
    @pytest.mark.regression("13361", "20537")
    @pytest.mark.usefixtures("mock_targets")
    def test_adjusting_default_target_based_on_compiler(
        self, spec, compiler_spec, best_achievable, current_host, compiler_factory, mutable_config
    ):
        best_achievable = spack.vendor.archspec.cpu.TARGETS[best_achievable]
        expected = best_achievable if best_achievable < current_host else current_host
        mutable_config.set(
            "packages", {"gcc": {"externals": [compiler_factory(spec=f"{compiler_spec}")]}}
        )
        s = spack.concretize.concretize_one(spec)
        assert str(s.architecture.target) == str(expected)

    @pytest.mark.not_on_windows("Not supported on Windows (yet)")
    @pytest.mark.usefixtures("mock_targets")
    def test_preferred_compiler_kept_by_downgrading_target(
        self, compiler_factory, mutable_config, monkeypatch
    ):
        """When the preferred compiler cannot reach the host target, but a non-preferred
        compiler could, Spack keeps the preferred compiler and downgrades the target
        rather than switching compilers to get a better target.
        """
        core2 = spack.vendor.archspec.cpu.TARGETS["core2"]
        haswell = spack.vendor.archspec.cpu.TARGETS["haswell"]

        # Host is haswell, but the only available gcc (the preferred c/cxx provider) is
        # gcc@4.4.7, which supports at most core2. llvm@15 (available by default) could
        # reach haswell.
        monkeypatch.setattr(spack.platforms.Test, "default", "haswell")
        monkeypatch.setattr(
            spack.archspec, "HOST_TARGET_FAMILY", spack.vendor.archspec.cpu.TARGETS["x86_64"]
        )
        monkeypatch.setattr(spack.vendor.archspec.cpu, "host", lambda: haswell)
        mutable_config.set(
            "packages:gcc",
            {
                "require": "@4.4.7",
                "externals": [compiler_factory(spec="gcc@4.4.7 languages=c,c++,fortran")],
            },
        )

        s = spack.concretize.concretize_one("pkg-a")

        # The preferred compiler is kept and the target is downgraded, instead of
        # switching to llvm to reach a better target.
        assert s.satisfies("%c=gcc@4.4.7")
        assert str(s.architecture.target) == str(core2)

    @pytest.mark.parametrize(
        "constraint,expected", [("%gcc@10.2", "@=10.2.1"), ("%gcc@10.2:", "@=10.2.1")]
    )
    def test_compiler_version_matches_any_entry_in_packages_yaml(self, constraint, expected):
        # The behavior here has changed since #8735 / #14730. Now %gcc@10.2 is an abstract
        # compiler spec, and it should first find a matching compiler gcc@=10.2.1
        s = spack.concretize.concretize_one(f"mpileaks {constraint}")
        gcc_deps = s.dependencies(name="gcc", deptype="build")
        assert len(gcc_deps) == 1
        assert gcc_deps[0].satisfies(expected)

    def test_concretize_anonymous(self):
        with pytest.raises(spack.error.SpackError):
            s = Spec("+variant")
            s = spack.concretize.concretize_one(s)

    @pytest.mark.parametrize("spec_str", ["mpileaks ^%gcc", "mpileaks ^cflags=-g"])
    def test_concretize_anonymous_dep(self, spec_str):
        with pytest.raises(spack.error.SpackError):
            s = Spec(spec_str)
            s = spack.concretize.concretize_one(s)

    @pytest.mark.parametrize(
        "spec_str,expected_str",
        [
            # Unconstrained versions select default compiler (gcc@10.2.1)
            ("bowtie@1.4.0", "%gcc@10.2.1"),
            # Version with conflicts and no valid gcc select another compiler
            ("bowtie@1.3.0", "%clang@15.0.0"),
            # If a higher gcc is available, with a worse os, still prefer that,
            # assuming the two operating systems are compatible
            ("bowtie@1.2.2 %gcc", "%gcc@11.1.0"),
        ],
    )
    def test_compiler_conflicts_in_package_py(
        self, spec_str, expected_str, gcc11_with_flags, mutable_config: Configuration
    ):
        mutable_config.set(
            "concretizer:os_compatible", {"debian6": ["redhat6"], "redhat6": ["debian6"]}
        )
        with mutable_config.override("packages", {"gcc": {"externals": [gcc11_with_flags]}}):
            s = spack.concretize.concretize_one(spec_str)
            assert s.satisfies(expected_str)

    @pytest.mark.parametrize(
        "spec_str,expected,unexpected",
        [
            ("conditional-variant-pkg@1.0", ["two_whens"], ["version_based", "variant_based"]),
            ("conditional-variant-pkg@2.0", ["version_based", "variant_based"], ["two_whens"]),
            (
                "conditional-variant-pkg@2.0~version_based",
                ["version_based"],
                ["variant_based", "two_whens"],
            ),
            (
                "conditional-variant-pkg@2.0+version_based+variant_based",
                ["version_based", "variant_based", "two_whens"],
                [],
            ),
        ],
    )
    def test_conditional_variants(self, spec_str, expected, unexpected):
        s = spack.concretize.concretize_one(spec_str)

        for var in expected:
            assert s.satisfies("%s=*" % var)
        for var in unexpected:
            assert not s.satisfies("%s=*" % var)

    @pytest.mark.parametrize(
        "bad_spec",
        [
            "@1.0~version_based",
            "@1.0+version_based",
            "@2.0~version_based+variant_based",
            "@2.0+version_based~variant_based+two_whens",
        ],
    )
    def test_conditional_variants_fail(self, bad_spec):
        with pytest.raises(
            (spack.error.UnsatisfiableSpecError, spack.spec.InvalidVariantForSpecError)
        ):
            _ = spack.concretize.concretize_one("conditional-variant-pkg" + bad_spec)

    @pytest.mark.parametrize(
        "spec_str,expected,unexpected",
        [
            ("py-extension3 ^python@3.5.1", [], ["py-extension1"]),
            ("py-extension3 ^python@2.7.11", ["py-extension1"], []),
            ("py-extension3@1.0 ^python@2.7.11", ["patchelf@0.9"], []),
            ("py-extension3@1.1 ^python@2.7.11", ["patchelf@0.9"], []),
            ("py-extension3@1.0 ^python@3.5.1", ["patchelf@0.10"], []),
        ],
    )
    def test_conditional_dependencies(self, spec_str, expected, unexpected, fuzz_dep_order):
        """Tests that conditional dependencies are correctly attached.

        The original concretizer can be sensitive to the iteration order over the dependencies of
        a package, so we use a fuzzer function to test concretization with dependencies iterated
        forwards and backwards.
        """
        fuzz_dep_order("py-extension3")  # test forwards and backwards

        s = spack.concretize.concretize_one(spec_str)

        for dep in expected:
            msg = '"{0}" is not in "{1}" and was expected'
            assert dep in s, msg.format(dep, spec_str)

        for dep in unexpected:
            msg = '"{0}" is in "{1}" but was unexpected'
            assert dep not in s, msg.format(dep, spec_str)

    @pytest.mark.parametrize(
        "spec_str,patched_deps",
        [
            ("patch-several-dependencies", [("libelf", 1), ("fake", 2)]),
            ("patch-several-dependencies@1.0", [("libelf", 1), ("fake", 2), ("libdwarf", 1)]),
            (
                "patch-several-dependencies@1.0 ^libdwarf@20111030",
                [("libelf", 1), ("fake", 2), ("libdwarf", 2)],
            ),
            ("patch-several-dependencies ^libelf@0.8.10", [("libelf", 2), ("fake", 2)]),
            ("patch-several-dependencies +foo", [("libelf", 2), ("fake", 2)]),
        ],
    )
    def test_patching_dependencies(self, spec_str, patched_deps):
        s = spack.concretize.concretize_one(spec_str)

        for dep, num_patches in patched_deps:
            assert s[dep].satisfies("patches=*")
            assert len(s[dep].variants["patches"].value) == num_patches

    @pytest.mark.regression("267,303,1781,2310,2632,3628")
    @pytest.mark.parametrize(
        "spec_str, expected",
        [
            # Need to understand that this configuration is possible
            # only if we use the +mpi variant, which is not the default
            ("fftw ^mpich", ["+mpi"]),
            # This spec imposes two orthogonal constraints on a dependency,
            # one of which is conditional. The original concretizer fail since
            # when it applies the first constraint, it sets the unknown variants
            # of the dependency to their default values
            ("quantum-espresso", ["^fftw@1.0+mpi"]),
            # This triggers a conditional dependency on ^fftw@1.0
            ("quantum-espresso", ["^openblas"]),
            # This constructs a constraint for a dependency og the type
            # @x.y:x.z where the lower bound is unconditional, the upper bound
            # is conditional to having a variant set
            ("quantum-espresso", ["^libelf@0.8.12"]),
            ("quantum-espresso~veritas", ["^libelf@0.8.13"]),
        ],
    )
    def test_working_around_conflicting_defaults(self, spec_str, expected):
        s = spack.concretize.concretize_one(spec_str)

        assert s.concrete
        for constraint in expected:
            assert s.satisfies(constraint)

    @pytest.mark.regression("5651")
    def test_package_with_constraint_not_met_by_external(self, mutable_config: Configuration):
        """Check that if we have an external package A at version X.Y in
        packages.yaml, but our spec doesn't allow X.Y as a version, then
        a new version of A is built that meets the requirements.
        """
        packages_yaml = {"libelf": {"externals": [{"spec": "libelf@0.8.13", "prefix": "/usr"}]}}
        mutable_config.set("packages", packages_yaml)

        # quantum-espresso+veritas requires libelf@:0.8.12
        s = spack.concretize.concretize_one("quantum-espresso+veritas")
        assert s.satisfies("^libelf@0.8.12")
        assert not s["libelf"].external

    @pytest.mark.regression("9744")
    def test_cumulative_version_ranges_with_different_length(self):
        s = spack.concretize.concretize_one("cumulative-vrange-root")
        assert s.concrete
        assert s.satisfies("^cumulative-vrange-bottom@2.2")

    @pytest.mark.regression("9937")
    def test_dependency_conditional_on_another_dependency_state(self):
        root_str = "variant-on-dependency-condition-root"
        dep_str = "variant-on-dependency-condition-a"
        spec_str = "{0} ^{1}".format(root_str, dep_str)

        s = spack.concretize.concretize_one(spec_str)
        assert s.concrete
        assert s.satisfies("^variant-on-dependency-condition-b")

        s = spack.concretize.concretize_one(spec_str + "+x")
        assert s.concrete
        assert s.satisfies("^variant-on-dependency-condition-b")

        s = spack.concretize.concretize_one(spec_str + "~x")
        assert s.concrete
        assert not s.satisfies("^variant-on-dependency-condition-b")

    def test_external_that_would_require_a_virtual_dependency(self):
        s = spack.concretize.concretize_one("requires-virtual")

        assert s.external
        assert "stuff" not in s

    def test_transitive_conditional_virtual_dependency(self, mutable_config):
        """Test that an external is used as provider if the virtual is non-buildable"""
        mutable_config.set("packages:stuff", {"buildable": False})
        s = spack.concretize.concretize_one("transitive-conditional-virtual-dependency")

        # Test that the default +stuff~mpi is maintained, and the right provider is selected
        assert s.satisfies("^conditional-virtual-dependency +stuff~mpi")
        assert s.satisfies("^[virtuals=stuff] externalvirtual")

    @pytest.mark.regression("20040")
    def test_conditional_provides_or_depends_on(self):
        # Check that we can concretize correctly a spec that can either
        # provide a virtual or depend on it based on the value of a variant
        s = spack.concretize.concretize_one("v1-consumer ^conditional-provider +disable-v1")
        assert "v1-provider" in s
        assert s["v1"].name == "v1-provider"
        assert s["v2"].name == "conditional-provider"

    @pytest.mark.regression("20079")
    @pytest.mark.parametrize(
        "spec_str,tests_arg,with_dep,without_dep",
        [
            # Check that True is treated correctly and attaches test deps
            # to all nodes in the DAG
            ("pkg-a", True, ["pkg-a"], []),
            ("pkg-a foobar=bar", True, ["pkg-a", "pkg-b"], []),
            # Check that a list of names activates the dependency only for
            # packages in that list
            ("pkg-a foobar=bar", ["pkg-a"], ["pkg-a"], ["pkg-b"]),
            ("pkg-a foobar=bar", ["pkg-b"], ["pkg-b"], ["pkg-a"]),
            # Check that False disregard test dependencies
            ("pkg-a foobar=bar", False, [], ["pkg-a", "pkg-b"]),
        ],
    )
    def test_activating_test_dependencies(self, spec_str, tests_arg, with_dep, without_dep):
        s = spack.concretize.concretize_one(spec_str, tests=tests_arg)

        for pkg_name in with_dep:
            msg = "Cannot find test dependency in package '{0}'"
            node = s[pkg_name]
            assert node.dependencies(deptype="test"), msg.format(pkg_name)

        for pkg_name in without_dep:
            msg = "Test dependency in package '{0}' is unexpected"
            node = s[pkg_name]
            assert not node.dependencies(deptype="test"), msg.format(pkg_name)

    @pytest.mark.regression("19981")
    def test_target_ranges_in_conflicts(self):
        with pytest.raises(spack.error.SpackError):
            spack.concretize.concretize_one("impossible-concretization")

    def test_target_compatibility(self):
        with pytest.raises(spack.error.SpackError):
            spack.concretize.concretize_one(
                Spec("libdwarf target=x86_64 ^libelf target=x86_64_v2")
            )

    @pytest.mark.regression("20040")
    def test_variant_not_default(self):
        s = spack.concretize.concretize_one("ecp-viz-sdk")

        # Check default variant value for the package
        assert "+dep" in s["conditional-constrained-dependencies"]

        # Check that non-default variant values are forced on the dependency
        d = s["dep-with-variants"]
        assert "+foo+bar+baz" in d

    def test_all_patches_applied(self):
        uuidpatch = (
            "a60a42b73e03f207433c5579de207c6ed61d58e4d12dd3b5142eb525728d89ea"
            if sys.platform != "win32"
            else "d0df7988457ec999c148a4a2af25ce831bfaad13954ba18a4446374cb0aef55e"
        )
        localpatch = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        spec = Spec("conditionally-patch-dependency+jasper")
        spec = spack.concretize.concretize_one(spec)
        assert (uuidpatch, localpatch) == spec["libelf"].variants["patches"].value

    def test_dont_select_version_that_brings_more_variants_in(self):
        s = spack.concretize.concretize_one("dep-with-variants-if-develop-root")
        assert s["dep-with-variants-if-develop"].satisfies("@1.0")

    @pytest.mark.regression("20244,20736")
    @pytest.mark.parametrize(
        "spec_str,is_external,expected",
        [
            # These are all externals, and 0_8 is a version not in package.py
            ("externaltool@1.0", True, "@1.0"),
            ("externaltool@0.9", True, "@0.9"),
            ("externaltool@0_8", True, "@0_8"),
            # This external package is buildable, has a custom version
            # in packages.yaml that is greater than the ones in package.py
            # and specifies a variant
            ("external-buildable-with-variant +baz", True, "@1.1.special +baz"),
            ("external-buildable-with-variant ~baz", False, "@1.0 ~baz"),
            ("external-buildable-with-variant@1.0: ~baz", False, "@1.0 ~baz"),
            # This uses an external version that meets the condition for
            # having an additional dependency, but the dependency shouldn't
            # appear in the answer set
            ("external-buildable-with-variant@0.9 +baz", True, "@0.9"),
            # This package has an external version declared that would be
            # the least preferred if Spack had to build it
            ("old-external", True, "@1.0.0"),
        ],
    )
    def test_external_package_versions(self, spec_str, is_external, expected):
        s = spack.concretize.concretize_one(spec_str)
        assert s.external == is_external
        assert s.satisfies(expected)

    @pytest.mark.parametrize("dev_first", [True, False])
    @pytest.mark.parametrize(
        "spec", ["dev-build-test-install", "dev-build-test-dependent ^dev-build-test-install"]
    )
    @pytest.mark.parametrize("mock_db", [True, False])
    def test_reuse_does_not_overwrite_dev_specs(
        self,
        dev_first,
        spec,
        mock_db,
        tmp_path: pathlib.Path,
        temporary_store: Store,
        monkeypatch,
        mutable_config: Configuration,
    ):
        """Test that reuse does not mix dev specs with non-dev specs.

        Tests for either order (dev specs are not reused for non-dev, and
        non-dev specs are not reused for dev specs)
        Tests for a spec in which the root is developed and a spec in
        which a dep is developed.
        Tests for both reuse from database and reuse from buildcache"""
        # dev and non-dev specs that are otherwise identical
        spec = Spec(spec)
        dev_spec = spec.copy()
        dev_spec["dev-build-test-install"].constrain(f"dev_path={tmp_path}")

        # run the test in both orders
        first_spec = dev_spec if dev_first else spec
        second_spec = spec if dev_first else dev_spec

        # concretize and setup spack to reuse in the appropriate manner
        first_spec = spack.concretize.concretize_one(first_spec)

        def mock_fn(*args, **kwargs):
            return [first_spec]

        if mock_db:
            temporary_store.db.add(first_spec)
        else:
            monkeypatch.setattr(spack.binary_distribution, "update_cache_and_get_specs", mock_fn)

        # concretize and ensure we did not reuse
        with mutable_config.override("concretizer:reuse", True):
            second_spec = spack.concretize.concretize_one(second_spec)
        assert first_spec.dag_hash() != second_spec.dag_hash()

    @pytest.mark.regression("20292")
    @pytest.mark.parametrize(
        "context",
        [
            {"add_variant": True, "delete_variant": False},
            {"add_variant": False, "delete_variant": True},
            {"add_variant": True, "delete_variant": True},
        ],
    )
    def test_reuse_installed_packages_when_package_def_changes(
        self, context, mutable_database, repo_with_changing_recipe, mutable_config: Configuration
    ):
        # test applies only with reuse turned off in concretizer
        mutable_config.set("concretizer:reuse", False)

        # Install a spec
        root = spack.concretize.concretize_one("root")
        dependency = root["changing"].copy()
        PackageInstaller([root.package], fake=True, explicit=True).install()

        # Modify package.py
        repo_with_changing_recipe.change(context)

        # Try to concretize with the spec installed previously
        new_root_with_reuse = spack.concretize.concretize_one(
            Spec("root ^/{0}".format(dependency.dag_hash()))
        )

        new_root_without_reuse = spack.concretize.concretize_one("root")

        # validate that the graphs are the same with reuse, but not without
        assert root["changing"].variants == new_root_with_reuse["changing"].variants
        assert root["changing"].variants != new_root_without_reuse["changing"].variants

        # DAG hash should be the same with reuse since only the dependency changed
        assert root.dag_hash() == new_root_with_reuse.dag_hash()

        # Structure and package hash will be different without reuse
        assert root.dag_hash() != new_root_without_reuse.dag_hash()

    @pytest.mark.regression("43663")
    def test_no_reuse_when_variant_condition_does_not_hold(
        self, mutable_database, mock_packages, mutable_config: Configuration
    ):
        mutable_config.set("concretizer:reuse", True)

        # Install a spec for which the `version_based` variant condition does not hold
        old = spack.concretize.concretize_one("conditional-variant-pkg @1")
        PackageInstaller([old.package], fake=True, explicit=True).install()

        # Then explicitly require a spec with `+version_based`, which shouldn't reuse previous spec
        new1 = spack.concretize.concretize_one("conditional-variant-pkg +version_based")
        assert new1.satisfies("@2 +version_based")

        new2 = spack.concretize.concretize_one("conditional-variant-pkg +two_whens")
        assert new2.satisfies("@2 +two_whens +version_based")

    def test_reuse_with_flags(self, mutable_database, mutable_config: Configuration):
        mutable_config.set("concretizer:reuse", True)
        spec = spack.concretize.concretize_one("pkg-a cflags=-g cxxflags=-g")
        PackageInstaller([spec.package], fake=True, explicit=True).install()
        testspec = spack.concretize.concretize_one("pkg-a cflags=-g")
        assert testspec == spec, testspec.tree()

    @pytest.mark.regression("20784")
    def test_concretization_of_test_dependencies(self):
        # With clingo we emit dependency_conditions regardless of the type
        # of the dependency. We need to ensure that there's at least one
        # dependency type declared to infer that the dependency holds.
        s = spack.concretize.concretize_one("test-dep-with-imposed-conditions")
        assert "c" not in s

    @pytest.mark.parametrize(
        "spec_str", ["wrong-variant-in-conflicts", "wrong-variant-in-depends-on"]
    )
    def test_error_message_for_inconsistent_variants(self, spec_str):
        s = Spec(spec_str)
        with pytest.raises(vt.UnknownVariantError):
            s = spack.concretize.concretize_one(s)

    @pytest.mark.regression("22533")
    @pytest.mark.parametrize(
        "spec_str,variant_name,expected_values",
        [
            # Test the default value 'auto'
            ("mvapich2", "file_systems", ("auto",)),
            # Test setting a single value from the disjoint set
            ("mvapich2 file_systems=lustre", "file_systems", ("lustre",)),
            # Test setting multiple values from the disjoint set
            ("mvapich2 file_systems=lustre,gpfs", "file_systems", ("lustre", "gpfs")),
        ],
    )
    def test_mv_variants_disjoint_sets_from_spec(self, spec_str, variant_name, expected_values):
        s = spack.concretize.concretize_one(spec_str)
        assert set(expected_values) == set(s.variants[variant_name].value)

    @pytest.mark.regression("22533")
    def test_mv_variants_disjoint_sets_from_packages_yaml(self, mutable_config: Configuration):
        external_mvapich2 = {
            "mvapich2": {
                "buildable": False,
                "externals": [{"spec": "mvapich2@2.3.1 file_systems=nfs,ufs", "prefix": "/usr"}],
            }
        }
        mutable_config.set("packages", external_mvapich2)

        s = spack.concretize.concretize_one("mvapich2")
        assert set(s.variants["file_systems"].values) == set(["ufs", "nfs"])

    @pytest.mark.regression("22596")
    def test_external_with_non_default_variant_as_dependency(self):
        # This package depends on another that is registered as an external
        # with 'buildable: true' and a variant with a non-default value set
        s = spack.concretize.concretize_one("trigger-external-non-default-variant")

        assert "~foo" in s["external-non-default-variant"]
        assert "~bar" in s["external-non-default-variant"]
        assert s["external-non-default-variant"].external

    @pytest.mark.regression("22718")
    @pytest.mark.parametrize(
        "spec_str,expected_compiler",
        [("mpileaks", "%gcc@10.2.1"), ("mpileaks ^mpich%clang@15.0.0", "%clang@15.0.0")],
    )
    def test_compiler_is_unique(self, spec_str, expected_compiler):
        s = spack.concretize.concretize_one(spec_str)

        for node in s.traverse():
            if not node.satisfies("^ c"):
                continue
            assert node.satisfies(expected_compiler)

    @pytest.mark.parametrize(
        "spec_str,expected_dict",
        [
            # Check the defaults from the package (libs=shared)
            ("multivalue-variant", {"libs=shared": True, "libs=static": False}),
            # Check that libs=static doesn't extend the default
            ("multivalue-variant libs=static", {"libs=shared": False, "libs=static": True}),
        ],
    )
    def test_multivalued_variants_from_cli(self, spec_str, expected_dict):
        s = spack.concretize.concretize_one(spec_str)

        for constraint, value in expected_dict.items():
            assert s.satisfies(constraint) == value

    @pytest.mark.regression("22351")
    @pytest.mark.parametrize(
        "spec_str,expected",
        [
            # Version 1.1.0 is deprecated and should not be selected, unless we
            # explicitly asked for that
            ("deprecated-versions", "deprecated-versions@1.0.0"),
            ("deprecated-versions@=1.1.0", "deprecated-versions@1.1.0"),
        ],
    )
    def test_deprecated_versions_not_selected(
        self, spec_str, expected, mutable_config: Configuration
    ):
        with mutable_config.override("packages:all:deprecation:allow", [{"severity": "critical"}]):
            s = spack.concretize.concretize_one(spec_str)
            s.satisfies(expected)

    @pytest.mark.regression("24196")
    def test_version_badness_more_important_than_default_mv_variants(self):
        # If a dependency had an old version that for some reason pulls in
        # a transitive dependency with a multi-valued variant, that old
        # version was preferred because of the order of our optimization
        # criteria.
        s = spack.concretize.concretize_one("root")
        assert s["gmt"].satisfies("@2.0")

    @pytest.mark.regression("24205")
    def test_provider_must_meet_requirements(self):
        # A package can be a provider of a virtual only if the underlying
        # requirements are met.
        s = Spec("unsat-virtual-dependency")
        with pytest.raises((RuntimeError, spack.error.UnsatisfiableSpecError)):
            s = spack.concretize.concretize_one(s)

    @pytest.mark.regression("23951")
    def test_newer_dependency_adds_a_transitive_virtual(self):
        # Ensure that a package doesn't concretize any of its transitive
        # dependencies to an old version because newer versions pull in
        # a new virtual dependency. The possible concretizations here are:
        #
        # root@1.0 <- middle@1.0 <- leaf@2.0 <- blas
        # root@1.0 <- middle@1.0 <- leaf@1.0
        #
        # and "blas" is pulled in only by newer versions of "leaf"
        s = spack.concretize.concretize_one("root-adds-virtual")
        assert s["leaf-adds-virtual"].satisfies("@2.0")
        assert "blas" in s

    @pytest.mark.regression("26718")
    def test_versions_in_virtual_dependencies(self):
        # Ensure that a package that needs a given version of a virtual
        # package doesn't end up using a later implementation
        s = spack.concretize.concretize_one("hpcviewer@2019.02")
        assert s["java"].satisfies("virtual-with-versions@1.8.0")

    @pytest.mark.regression("26866")
    def test_non_default_provider_of_multiple_virtuals(self, mock_packages: RepoPath):
        s = spack.concretize.concretize_one("many-virtual-consumer ^low-priority-provider")
        assert s["mpi"].name == "low-priority-provider"
        assert s["lapack"].name == "low-priority-provider"

        for virtual_pkg in ("mpi", "lapack"):
            for pkg in mock_packages.providers_for(virtual_pkg):
                if pkg.name == "low-priority-provider":
                    continue
                assert pkg not in s

    @pytest.mark.regression("27237")
    @pytest.mark.parametrize(
        "spec_str,expect_installed",
        [("mpich", True), ("mpich+debug", False), ("mpich~debug", True)],
    )
    def test_concrete_specs_are_not_modified_on_reuse(
        self, mutable_database: Database, spec_str, expect_installed, mutable_config: Configuration
    ):
        # Test the internal consistency of solve + DAG reconstruction
        # when reused specs are added to the mix. This prevents things
        # like additional constraints being added to concrete specs in
        # the answer set produced by clingo.
        with mutable_config.override("concretizer:reuse", True):
            s = spack.concretize.concretize_one(spec_str)
        assert mutable_database.installed(s) is expect_installed
        assert s.satisfies(spec_str)

    @pytest.mark.regression("26721,19736")
    def test_sticky_variant_in_package(self):
        # Here we test that a sticky variant cannot be changed from its default value
        # by the ASP solver if not set explicitly. The package used in the test needs
        # to have +allow-gcc set to be concretized with %gcc and clingo is not allowed
        # to change the default ~allow-gcc
        with pytest.raises(spack.error.SpackError):
            spack.concretize.concretize_one("sticky-variant %gcc")

        s = spack.concretize.concretize_one("sticky-variant+allow-gcc %gcc")
        assert s.satisfies("%gcc") and s.satisfies("+allow-gcc")

        s = spack.concretize.concretize_one("sticky-variant %clang")
        assert s.satisfies("%clang") and s.satisfies("~allow-gcc")

    @pytest.mark.regression("42172")
    @pytest.mark.parametrize(
        "spec,allow_gcc",
        [
            ("sticky-variant@1.0+allow-gcc", True),
            ("sticky-variant@1.0~allow-gcc", False),
            # FIXME (externals as concrete) ("sticky-variant@1.0", False),
        ],
    )
    def test_sticky_variant_in_external(self, spec, allow_gcc, mutable_config: Configuration):
        # setup external for sticky-variant+allow-gcc
        config = {"externals": [{"spec": spec, "prefix": "/fake/path"}], "buildable": False}
        mutable_config.set("packages:sticky-variant", config)

        maybe = spack.util.lang.nullcontext if allow_gcc else pytest.raises
        with maybe(spack.error.SpackError):
            s = spack.concretize.concretize_one("sticky-variant-dependent%gcc")

        if allow_gcc:
            assert s.satisfies("%gcc")
            assert s["sticky-variant"].satisfies("+allow-gcc")
            assert s["sticky-variant"].external

    def test_do_not_invent_new_concrete_versions_unless_necessary(self):
        # ensure we select a known satisfying version rather than creating
        # a new '2.7' version.
        assert ver("=2.7.11") == spack.concretize.concretize_one("python@2.7").version

        # Here there is no known satisfying version - use the one on the spec.
        assert ver("=2.7.21") == spack.concretize.concretize_one("python@=2.7.21").version

    @pytest.mark.parametrize(
        "spec_str,valid",
        [
            ("conditional-values-in-variant@1.62.0 cxxstd=17", False),
            ("conditional-values-in-variant@1.62.0 cxxstd=2a", False),
            ("conditional-values-in-variant@1.72.0 cxxstd=2a", False),
            # Ensure disjoint set of values work too
            ("conditional-values-in-variant@1.72.0 staging=flexpath", False),
            # Ensure conditional values set False fail too
            ("conditional-values-in-variant foo=bar", False),
            ("conditional-values-in-variant foo=foo", True),
        ],
    )
    def test_conditional_values_in_variants(self, spec_str, valid):
        s = Spec(spec_str)
        raises = pytest.raises((RuntimeError, spack.error.UnsatisfiableSpecError))
        with spack.util.lang.nullcontext() if valid else raises:
            s = spack.concretize.concretize_one(s)

    def test_conditional_values_in_conditional_variant(self):
        """Test that conditional variants play well with conditional possible values"""
        s = spack.concretize.concretize_one("conditional-values-in-variant@1.50.0")
        assert "cxxstd" not in s.variants

        s = spack.concretize.concretize_one("conditional-values-in-variant@1.60.0")
        assert "cxxstd" in s.variants

    def test_target_granularity(self, mutable_config: Configuration):
        # The test architecture uses core2 as the default target. Check that when
        # we configure Spack for "generic" granularity we concretize for x86_64
        default_target = spack.platforms.test.Test.default
        generic_target = spack.vendor.archspec.cpu.TARGETS[default_target].generic.name
        s = Spec("python")
        assert spack.concretize.concretize_one(s).satisfies("target=%s" % default_target)
        with mutable_config.override("concretizer:targets", {"granularity": "generic"}):
            assert spack.concretize.concretize_one(s).satisfies("target=%s" % generic_target)

    def test_host_compatible_concretization(self, mutable_config: Configuration):
        # Check that after setting "host_compatible" to false we cannot concretize.
        # Here we use "k10" to set a target non-compatible with the current host
        # to avoid a lot of boilerplate when mocking the test platform. The issue
        # is that the defaults for the test platform are very old, so there's no
        # compiler supporting e.g. icelake etc.
        s = Spec("python target=k10")
        assert spack.concretize.concretize_one(s)
        with mutable_config.override("concretizer:targets", {"host_compatible": True}):
            with pytest.raises(spack.error.SpackError):
                spack.concretize.concretize_one(s)

    def test_add_microarchitectures_on_explicit_request(self, mutable_config: Configuration):
        # Check that if we consider only "generic" targets, we can still solve for
        # specific microarchitectures on explicit requests
        with mutable_config.override("concretizer:targets", {"granularity": "generic"}):
            s = spack.concretize.concretize_one("python target=k10")
        assert s.satisfies("target=k10")

    @pytest.mark.regression("29201")
    def test_delete_version_and_reuse(
        self, mutable_database, repo_with_changing_recipe, mutable_config: Configuration
    ):
        """Test that we can reuse installed specs with versions not
        declared in package.py
        """
        root = spack.concretize.concretize_one("root")
        PackageInstaller([root.package], fake=True, explicit=True).install()
        repo_with_changing_recipe.change({"delete_version": True})

        with mutable_config.override("concretizer:reuse", True):
            new_root = spack.concretize.concretize_one("root")

        assert root.dag_hash() == new_root.dag_hash()

    @pytest.mark.regression("29201")
    def test_installed_version_is_selected_only_for_reuse(
        self, mutable_database, repo_with_changing_recipe, mutable_config: Configuration
    ):
        """Test that a version coming from an installed spec is a possible
        version only for reuse
        """
        # Install a dependency that cannot be reused with "root"
        # because of a conflict in a variant, then delete its version
        dependency = spack.concretize.concretize_one("changing@1.0~foo")
        PackageInstaller([dependency.package], fake=True, explicit=True).install()
        repo_with_changing_recipe.change({"delete_version": True})

        with mutable_config.override("concretizer:reuse", True):
            new_root = spack.concretize.concretize_one("root")

        assert not new_root["changing"].satisfies("@1.0")

    @pytest.mark.regression("28259")
    def test_reuse_with_unknown_namespace_dont_raise(
        self, temporary_store, mock_custom_repository, mutable_config: Configuration
    ):
        with spack.repo.use_repositories(mock_custom_repository, override=False):
            s = spack.concretize.concretize_one("pkg-c")
            assert s.namespace != "builtin_mock"
            PackageInstaller([s.package], fake=True, explicit=True).install()

        with mutable_config.override("concretizer:reuse", True):
            s = spack.concretize.concretize_one("pkg-c")
        assert s.namespace == "builtin_mock"

    @pytest.mark.regression("45538")
    def test_reuse_from_other_namespace_no_raise(
        self,
        temporary_store,
        monkeypatch,
        repo_builder: RepoBuilder,
        mutable_config: Configuration,
    ):
        repo_builder.add_package("zlib")

        builtin = spack.concretize.concretize_one("zlib")
        PackageInstaller([builtin.package], fake=True, explicit=True).install()

        with spack.repo.use_repositories(repo_builder.root, override=False):
            with mutable_config.override("concretizer:reuse", True):
                zlib = spack.concretize.concretize_one(f"{repo_builder.namespace}.zlib")

        assert zlib.namespace == repo_builder.namespace

    @pytest.mark.regression("28259")
    def test_reuse_with_unknown_package_dont_raise(
        self,
        temporary_store,
        monkeypatch,
        repo_builder: RepoBuilder,
        mutable_config: Configuration,
    ):
        repo_builder.add_package("pkg-c")
        with spack.repo.use_repositories(repo_builder.root, override=False):
            s = spack.concretize.concretize_one("pkg-c")
            assert s.namespace == repo_builder.namespace
            PackageInstaller([s.package], fake=True, explicit=True).install()
        del sys.modules[f"spack_repo.{repo_builder.namespace}.packages.pkg_c"]
        repo_builder.remove("pkg-c")
        with spack.repo.use_repositories(repo_builder.root, override=False) as repos:
            repos.repos[0]._pkg_checker.invalidate()
            with mutable_config.override("concretizer:reuse", True):
                s = spack.concretize.concretize_one("pkg-c")
            assert s.namespace == "builtin_mock"

    @pytest.mark.parametrize(
        "specs,checks",
        [
            (["libelf", "libelf@0.8.10"], {"libelf": 1}),
            (["libdwarf%gcc", "libelf%clang"], {"libdwarf": 1, "libelf": 1}),
            (["libdwarf%gcc", "libdwarf%clang"], {"libdwarf": 2, "libelf": 1}),
            (["libdwarf^libelf@0.8.12", "libdwarf^libelf@0.8.13"], {"libdwarf": 2, "libelf": 2}),
            (["hdf5", "zmpi"], {"zmpi": 1, "fake": 1}),
            (["hdf5", "mpich"], {"mpich": 1}),
            (["hdf5^zmpi", "mpich"], {"mpi": 2, "mpich": 1, "zmpi": 1, "fake": 1}),
            (["mpi", "zmpi"], {"mpi": 1, "mpich": 0, "zmpi": 1, "fake": 1}),
            (["mpi", "mpich"], {"mpi": 1, "mpich": 1, "zmpi": 0}),
        ],
    )
    def test_best_effort_coconcretize(self, specs, checks):
        specs = [Spec(s) for s in specs]
        solver = spack.solver.asp.Solver(context=spack.context.default())
        solver.reuse = False
        concrete_specs = set()
        for result in solver.solve_in_rounds(specs):
            for s in result.specs:
                concrete_specs.update(s.traverse())

        for matching_spec, expected_count in checks.items():
            matches = [x for x in concrete_specs if x.satisfies(matching_spec)]
            assert len(matches) == expected_count

    @pytest.mark.parametrize(
        "specs,expected_spec,occurrences",
        [
            # The algorithm is greedy, and it might decide to solve the "best"
            # spec early in which case reuse is suboptimal. In this case the most
            # recent version of libdwarf is selected and concretized to libelf@0.8.13
            (
                [
                    "libdwarf@20111030^libelf@0.8.10",
                    "libdwarf@20130207^libelf@0.8.12",
                    "libdwarf@20130729",
                ],
                "libelf@0.8.12",
                1,
            ),
            # Check we reuse the best libelf in the environment
            (
                [
                    "libdwarf@20130729^libelf@0.8.10",
                    "libdwarf@20130207^libelf@0.8.12",
                    "libdwarf@20111030",
                ],
                "libelf@0.8.12",
                2,
            ),
            (["libdwarf@20130729", "libdwarf@20130207", "libdwarf@20111030"], "libelf@0.8.13", 3),
            # We need to solve in 2 rounds and we expect mpich to be preferred to zmpi
            (["hdf5+mpi", "zmpi", "mpich"], "mpich", 2),
        ],
    )
    def test_best_effort_coconcretize_preferences(self, specs, expected_spec, occurrences):
        """Test package preferences during coconcretization."""
        specs = [Spec(s) for s in specs]
        solver = spack.solver.asp.Solver(context=spack.context.default())
        solver.reuse = False
        concrete_specs = {}
        for result in solver.solve_in_rounds(specs):
            concrete_specs.update(result.specs_by_input)

        counter = 0
        for spec in concrete_specs.values():
            if expected_spec in spec:
                counter += 1
        assert counter == occurrences, concrete_specs

    def test_solve_in_rounds_all_unsolved(self, monkeypatch, mock_packages):
        specs = [Spec(x) for x in ["libdwarf%gcc", "libdwarf%clang"]]
        solver = spack.solver.asp.Solver(context=spack.context.default())
        solver.reuse = False

        simulate_unsolved_property = [(x, None) for x in specs]
        monkeypatch.setattr(spack.solver.asp.Result, "unsolved_specs", simulate_unsolved_property)
        monkeypatch.setattr(spack.solver.asp.Result, "specs", list())

        with pytest.raises(spack.solver.asp.OutputDoesNotSatisfyInputError):
            list(solver.solve_in_rounds(specs))

    def test_coconcretize_reuse_and_virtuals(self, mutable_config):
        reusable_specs = []
        for s in ["mpileaks ^mpich", "zmpi"]:
            reusable_specs.extend(spack.concretize.concretize_one(s).traverse(root=True))

        root_specs = [Spec("mpileaks ^zmpi"), Spec("zmpi")]

        with mutable_config.override("concretizer:reuse", True):
            solver = spack.solver.asp.Solver(context=spack.context.default())
            setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
            result, _, _ = solver.driver.solve(setup, root_specs, reuse=reusable_specs)

        for spec in result.specs:
            assert "zmpi" in spec

    @pytest.mark.regression("30864")
    def test_misleading_error_message_on_version(
        self, mutable_database, mutable_config: Configuration
    ):
        # For this bug to be triggered we need a reusable dependency
        # that is not optimal in terms of optimization scores.
        # We pick an old version of "b"
        reusable_specs = [spack.concretize.concretize_one("non-existing-conditional-dep@1.0")]
        root_spec = Spec("non-existing-conditional-dep@2.0")

        with mutable_config.override("concretizer:reuse", True):
            solver = spack.solver.asp.Solver(context=spack.context.default())
            setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
            with pytest.raises(spack.solver.asp.UnsatisfiableSpecError, match="Cannot satisfy"):
                solver.driver.solve(setup, [root_spec], reuse=reusable_specs)

    @pytest.mark.regression("31148")
    def test_version_weight_and_provenance(self, mutable_config: Configuration):
        """Test package preferences during concretization."""
        reusable_specs = [
            spack.concretize.concretize_one(spec_str) for spec_str in ("pkg-b@0.9", "pkg-b@1.0")
        ]
        root_spec = Spec("pkg-a foobar=bar")

        external_specs = reusable_external_specs(spack.context.default())
        with mutable_config.override("concretizer:reuse", True):
            solver = spack.solver.asp.Solver(context=spack.context.default())
            setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
            result, _, _ = solver.driver.solve(
                setup, [root_spec], reuse=reusable_specs + external_specs
            )
            # Version badness should be > 0 only for reused specs. For instance, for pkg-b
            # the version provenance is:
            #
            # pkg_fact("pkg-b", version_declared("1.0", 0)).
            # pkg_fact("pkg-b", version_origin("1.0", "installed")).
            # pkg_fact("pkg-b", version_origin("1.0", "package_py")).
            # pkg_fact("pkg-b", version_declared("0.9", 1)).
            # pkg_fact("pkg-b", version_origin("0.9", "installed")).
            # pkg_fact("pkg-b", version_origin("0.9", "package_py")).

            weights = weights_from_result(result, name="version badness (non roots)")
            assert weights["reused"] == 4 and weights["built"] == 0

            result_spec = result.specs[0]
            assert result_spec.satisfies("^pkg-b@1.0")
            assert result_spec["pkg-b"].dag_hash() == reusable_specs[1].dag_hash()

    @pytest.mark.regression("51112")
    def test_variant_penalty(self, mutable_config):
        """Test package preferences during concretization."""
        external_specs = reusable_external_specs(spack.context.default())

        # The variant definition is similar to
        #
        # % Variant cxxstd in package trilinos
        # pkg_fact("trilinos",variant_definition("cxxstd",195)).
        # variant_type(195,"single").
        # pkg_fact("trilinos",variant_default_value_from_package_py(195,"14")).
        # pkg_fact("trilinos",variant_penalty(195,"14",1)).
        # pkg_fact("trilinos",variant_penalty(195,"17",2)).
        # pkg_fact("trilinos",variant_penalty(195,"20",3)).
        # pkg_fact("trilinos",variant_possible_value(195,"14")).
        # pkg_fact("trilinos",variant_possible_value(195,"17")).
        # pkg_fact("trilinos",variant_possible_value(195,"20")).

        solver = spack.solver.asp.Solver(context=spack.context.default())
        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())

        # Ensure that since the default value of 14 cannot be taken, we select "17"
        result, _, _ = solver.driver.solve(setup, [Spec("trilinos")], reuse=external_specs)

        weights = weights_from_result(result, name="variant penalty (roots)")
        assert weights["reused"] == 0 and weights["built"] == 2

        trilinos = result.specs[0]
        assert trilinos.satisfies("cxxstd=17")

        # If we disable "17", then "20" is next, and the penalty is higher
        result, _, _ = solver.driver.solve(
            setup, [Spec("trilinos+disable17")], reuse=external_specs
        )

        weights = weights_from_result(result, name="variant penalty (roots)")
        assert weights["reused"] == 0 and weights["built"] == 3

        trilinos = result.specs[0]
        assert trilinos.satisfies("cxxstd=20")

        # Test a disjoint set of values to ensure declared package order is respected
        result, _, _ = solver.driver.solve(setup, [Spec("mvapich2")], reuse=external_specs)

        weights = weights_from_result(result, name="variant penalty (roots)")
        assert weights["reused"] == 0 and weights["built"] == 0
        mvapich2 = result.specs[0]
        assert mvapich2.satisfies("file_systems=auto")

        result, _, _ = solver.driver.solve(setup, [Spec("mvapich2+noauto")], reuse=external_specs)

        weights = weights_from_result(result, name="variant penalty (roots)")
        assert weights["reused"] == 0 and weights["built"] == 2
        mvapich2 = result.specs[0]
        assert mvapich2.satisfies("file_systems=lustre")

    @pytest.mark.regression("51267")
    @pytest.mark.parametrize(
        "packages_config,expected",
        [
            # Two preferences on different virtuals
            (
                """
    packages:
      c:
        prefer:
        - clang
      mpi:
        prefer:
        - mpich2
    """,
                [
                    'provider_weight_from_config("mpi","mpich2",0).',
                    'provider_weight_from_config("c","clang",0).',
                ],
            ),
            # A requirement and a preference on the same virtual
            (
                """
    packages:
      c:
        require:
        - gcc
        prefer:
        - clang
    """,
                [
                    'provider_weight_from_config("c","gcc",0).',
                    'provider_weight_from_config("c","clang",1).',
                ],
            ),
            (
                """
        packages:
          c:
            require:
            - clang
            prefer:
            - gcc
        """,
                [
                    'provider_weight_from_config("c","gcc",1).',
                    'provider_weight_from_config("c","clang",0).',
                ],
            ),
            # Multiple requirements with priorities
            (
                """
    packages:
      all:
        providers:
          mpi: [low-priority-mpi]
      mpi:
        require:
        - any_of: [mpich2, zmpi]
        prefer:
        - mpich
    """,
                [
                    'provider_weight_from_config("mpi","mpich2",0).',
                    'provider_weight_from_config("mpi","zmpi",1).',
                    'provider_weight_from_config("mpi","mpich",2).',
                    'provider_weight_from_config("mpi","low-priority-mpi",3).',
                ],
            ),
            # Configuration with conflicts
            (
                """
    packages:
      all:
        providers:
          mpi: [mpich, low-priority-mpi]
      mpi:
        require:
        - mpich2
        conflict:
        - mpich
    """,
                [
                    'provider_weight_from_config("mpi","mpich2",0).',
                    'provider_weight_from_config("mpi","low-priority-mpi",1).',
                ],
            ),
            (
                """
        packages:
          all:
            providers:
              mpi: [mpich, low-priority-mpi]
          mpi:
            require:
            - mpich2
            conflict:
            - mpich@1
        """,
                [
                    'provider_weight_from_config("mpi","mpich2",0).',
                    'provider_weight_from_config("mpi","mpich",1).',
                    'provider_weight_from_config("mpi","low-priority-mpi",2).',
                ],
            ),
        ],
    )
    def test_requirements_and_weights(self, packages_config, expected, mutable_config):
        """Checks that requirements and strong preferences on virtual packages influence the
        weights for providers, even if "package preferences" are not set consistently.
        """
        packages_yaml = syaml.load_config(packages_config)
        mutable_config.set("packages", packages_yaml["packages"])

        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
        asp_problem = setup.setup([Spec("mpileaks")], reuse=[]).asp_problem

        assert all(x in asp_problem for x in expected)

    def test_reuse_succeeds_with_config_compatible_os(self, mutable_config: Configuration):
        root_spec = Spec("pkg-b")
        s = spack.concretize.concretize_one(root_spec)
        other_os = s.copy()
        mock_os = "ubuntu2204"
        other_os.architecture = spack.spec.ArchSpec(
            "test-{os}-{target}".format(os=mock_os, target=str(s.target))
        )
        reusable_specs = [other_os]
        overrides = {"concretizer": {"reuse": True, "os_compatible": {s.os: [mock_os]}}}
        custom_scope = spack.config.InternalConfigScope("concretize_override", overrides)
        with mutable_config.override(custom_scope):
            solver = spack.solver.asp.Solver(context=spack.context.default())
            setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
            result, _, _ = solver.driver.solve(setup, [root_spec], reuse=reusable_specs)
        concrete_spec = result.specs[0]
        assert concrete_spec.satisfies("os={}".format(other_os.architecture.os))

    def test_git_hash_assigned_version_is_preferred(self):
        hash = "a" * 40
        s = Spec("develop-branch-version@%s=develop" % hash)
        c = spack.concretize.concretize_one(s)
        assert hash in str(c)

    @pytest.mark.parametrize("git_ref", ("a" * 40, "0.2.15", "main"))
    def test_git_ref_version_is_equivalent_to_specified_version(self, git_ref):
        s = Spec("develop-branch-version@git.%s=develop" % git_ref)
        c = spack.concretize.concretize_one(s)
        assert git_ref in str(c)
        assert s.satisfies("@develop")
        assert s.satisfies("@0.1:")

    @pytest.mark.parametrize("git_ref", ("a" * 40, "0.2.15", "fbranch"))
    def test_git_ref_version_succeeds_with_unknown_version(self, git_ref):
        # main is not defined in the package.py for this file
        s = Spec("develop-branch-version@git.%s=main" % git_ref)
        s = spack.concretize.concretize_one(s)
        assert s.satisfies("develop-branch-version@main")

    @pytest.mark.regression("31484")
    def test_installed_externals_are_reused(
        self,
        mutable_database,
        repo_with_changing_recipe,
        tmp_path: pathlib.Path,
        mutable_config: Configuration,
    ):
        """Tests that external specs that are in the DB can be reused, if they result in a
        better optimization score.
        """
        external_conf = {
            "changing": {
                "buildable": False,
                "externals": [{"spec": "changing@1.0", "prefix": str(tmp_path)}],
            }
        }
        mutable_config.set("packages", external_conf)

        # Install the external spec
        middle_pkg = spack.concretize.concretize_one("middle")
        PackageInstaller([middle_pkg.package], fake=True, explicit=True).install()
        assert middle_pkg["changing"].external
        changing_external = middle_pkg["changing"]

        # Modify the package.py file
        repo_with_changing_recipe.change({"delete_variant": True})

        # Try to concretize the external without reuse and confirm the hash changed
        with mutable_config.override("concretizer:reuse", False):
            root_no_reuse = spack.concretize.concretize_one("root")
        assert root_no_reuse["changing"].dag_hash() != changing_external.dag_hash()

        # ... while with reuse we have the same hash
        with mutable_config.override("concretizer:reuse", True):
            root_with_reuse = spack.concretize.concretize_one("root")
        assert root_with_reuse["changing"].dag_hash() == changing_external.dag_hash()

    @pytest.mark.regression("31484")
    def test_user_can_select_externals_with_require(
        self, mutable_database, tmp_path: pathlib.Path, mutable_config: Configuration
    ):
        """Test that users have means to select an external even in presence of reusable specs."""
        external_conf: Dict[str, Any] = {
            "mpi": {"buildable": False},
            "multi-provider-mpi": {
                "externals": [{"spec": "multi-provider-mpi@2.0.0", "prefix": str(tmp_path)}]
            },
        }
        mutable_config.set("packages", external_conf)

        # mpich and others are installed, so check that
        # fresh use the external, reuse does not
        with mutable_config.override("concretizer:reuse", False):
            mpi_spec = spack.concretize.concretize_one("mpi")
            assert mpi_spec.name == "multi-provider-mpi"

        with mutable_config.override("concretizer:reuse", True):
            mpi_spec = spack.concretize.concretize_one("mpi")
            assert mpi_spec.name != "multi-provider-mpi"

        external_conf["mpi"]["require"] = "multi-provider-mpi"
        mutable_config.set("packages", external_conf)

        with mutable_config.override("concretizer:reuse", True):
            mpi_spec = spack.concretize.concretize_one("mpi")
            assert mpi_spec.name == "multi-provider-mpi"

    @pytest.mark.regression("31484")
    def test_installed_specs_disregard_conflicts(
        self,
        mutable_database: Database,
        monkeypatch,
        mutable_config: Configuration,
        mock_packages: RepoPath,
    ):
        """Test that installed specs do not trigger conflicts. This covers for the rare case
        where a conflict is added on a package after a spec matching the conflict was installed.
        """
        # Add a conflict to "mpich" that match an already installed "mpich~debug"
        pkg_cls = mock_packages.get_pkg_class("mpich")
        monkeypatch.setitem(pkg_cls.conflicts, Spec(), [(Spec("~debug"), None)])

        # If we concretize with --fresh the conflict is taken into account
        with mutable_config.override("concretizer:reuse", False):
            s = spack.concretize.concretize_one("mpich")
            assert s.satisfies("+debug")

        # If we concretize with --reuse it is not, since "mpich~debug" was already installed
        with mutable_config.override("concretizer:reuse", True):
            s = spack.concretize.concretize_one("mpich")
            assert mutable_database.installed(s)
            assert s.satisfies("~debug"), s

    @pytest.mark.regression("32471")
    def test_require_targets_are_allowed(self, mutable_config: Configuration, mutable_database):
        """Test that users can set target constraints under the require attribute."""
        # Configuration to be added to packages.yaml
        required_target = spack.vendor.archspec.cpu.TARGETS[
            spack.platforms.test.Test.default
        ].family
        external_conf = {"all": {"require": f"target={required_target}"}}
        mutable_config.set("packages", external_conf)

        with mutable_config.override("concretizer:reuse", False):
            spec = spack.concretize.concretize_one("mpich")

        for s in spec.traverse(deptype=("link", "run")):
            assert s.satisfies(f"target={required_target}")

    target = spack.platforms.test.Test.default

    @pytest.mark.regression("36190")
    @pytest.mark.parametrize(
        "specs",
        [
            ["mpileaks^ callpath ^dyninst@8.1.1:8 ^mpich2@1.3:1"],
            ["multivalue-variant ^pkg-a@2:2"],
            ["v1-consumer ^conditional-provider@1:1 +disable-v1"],
        ],
    )
    def test_result_specs_is_not_empty(self, mutable_config, specs):
        """Check that the implementation of "result.specs" is correct in cases where we
        know a concretization exists.
        """
        specs = [Spec(s) for s in specs]
        external_specs = reusable_external_specs(spack.context.default())
        solver = spack.solver.asp.Solver(context=spack.context.default())
        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
        result, _, _ = solver.driver.solve(setup, specs, reuse=external_specs)
        assert result.specs

    @pytest.mark.regression("38664")
    def test_unsolved_specs_raises_error(self, monkeypatch, mock_packages):
        """Check that the solver raises an exception when input specs are not
        satisfied.
        """
        specs = [Spec("zlib")]
        solver = spack.solver.asp.Solver(context=spack.context.default())
        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())

        simulate_unsolved_property = [(x, None) for x in specs]

        monkeypatch.setattr(spack.solver.asp.Result, "unsolved_specs", simulate_unsolved_property)

        with pytest.raises(
            spack.solver.asp.InternalConcretizerError,
            match="the solver completed but produced specs",
        ):
            solver.driver.solve(setup, specs, reuse=[])

    @pytest.mark.regression("43141")
    @pytest.mark.regression("52567")
    @pytest.mark.parametrize(
        "spec_str,expected_match",
        [
            # A package does not exist
            ("pkg-a ^foo", "since 'foo' does not exist"),
            # Request a compiler for a package that doesn't need it
            ("pkg-c %gcc", "cannot depend on gcc"),
            # Request a compiler for a language the package doesn't use, while another
            # compiler is requested for a language it does use. Only the unusable language
            # must be reported.
            ("pkg-b %c=gcc %fortran=llvm", "cannot depend on fortran"),
        ],
    )
    def test_errors_on_statically_checked_preconditions(self, spec_str, expected_match):
        """Tests that the solver can report a case where the compiler cannot be set"""
        with pytest.raises(spack.error.UnsatisfiableSpecError, match=expected_match):
            spack.concretize.concretize_one(spec_str)

    @pytest.mark.regression("36339")
    @pytest.mark.parametrize(
        "compiler_str,expected",
        [
            ("gcc@:9", "@=9.4.0"),
            ("gcc@:10", "@=10.2.1"),
            ("gcc@10", "@=10.2.1"),
            ("gcc@10:", "@=10.2.1"),
        ],
    )
    def test_compiler_match_constraints_when_selected(self, compiler_str, expected):
        """Test that, when multiple compilers with the same name are in the configuration
        we ensure that the selected one matches all the required constraints.
        """
        s = spack.concretize.concretize_one(f"pkg-a %{compiler_str}")
        assert s["gcc"].satisfies(expected)

    @pytest.mark.parametrize("spec_str", ["mpileaks", "mpileaks ^mpich"])
    def test_virtuals_are_annotated_on_edges(self, spec_str):
        """Tests that information on virtuals is annotated on DAG edges"""
        spec = spack.concretize.concretize_one(spec_str)
        mpi_provider = spec["mpi"].name

        edges = spec.edges_to_dependencies(name=mpi_provider)
        assert len(edges) == 1 and edges[0].virtuals == ("mpi",)
        edges = spec.edges_to_dependencies(name="callpath")
        assert len(edges) == 1 and edges[0].virtuals == ()

    @pytest.mark.parametrize("transitive", [True, False])
    def test_explicit_splices(
        self,
        mutable_config: Configuration,
        database_mutable_config: Database,
        mock_packages,
        transitive,
    ):
        mpich_spec = database_mutable_config.query("mpich")[0]
        splice_info = {
            "target": "mpi",
            "replacement": f"/{mpich_spec.dag_hash()}",
            "transitive": transitive,
        }
        mutable_config.set("concretizer", {"splice": {"explicit": [splice_info]}})

        with pytest.warns(
            UserWarning, match="explicit splice configuration has caused"
        ) as recorded:
            spec = spack.concretize.concretize_one("hdf5 ^zmpi")

        assert spec.satisfies(f"^mpich@{mpich_spec.version}")
        assert spec.build_spec.dependencies(name="zmpi", deptype="link")
        assert spec["mpi"].build_spec.satisfies(mpich_spec)
        assert not spec.build_spec.satisfies(f"^mpich/{mpich_spec.dag_hash()}")
        assert not spec.dependencies(name="zmpi", deptype="link")

        warned = "\n".join(str(x.message) for x in recorded)
        assert "hdf5 ^zmpi" in warned
        assert str(spec) in warned

    def test_explicit_splice_fails_nonexistent(
        self, mutable_config: Configuration, mock_packages, mock_store
    ):
        splice_info = {"target": "mpi", "replacement": "mpich/doesnotexist"}
        mutable_config.set("concretizer", {"splice": {"explicit": [splice_info]}})

        with pytest.raises(spack.spec.InvalidHashError):
            _ = spack.concretize.concretize_one("hdf5^zmpi")

    def test_explicit_splice_fails_no_hash(
        self, mutable_config: Configuration, mock_packages, mock_store
    ):
        splice_info = {"target": "mpi", "replacement": "mpich"}
        mutable_config.set("concretizer", {"splice": {"explicit": [splice_info]}})

        with pytest.raises(spack.solver.asp.InvalidSpliceError, match="must be specified by hash"):
            _ = spack.concretize.concretize_one("hdf5^zmpi")

    def test_explicit_splice_non_match_nonexistent_succeeds(
        self, mutable_config: Configuration, mock_packages, mock_store
    ):
        """When we have a nonexistent splice configured but are not using it, don't fail."""
        splice_info = {"target": "will_not_match", "replacement": "nonexistent/doesnotexist"}
        mutable_config.set("concretizer", {"splice": {"explicit": [splice_info]}})
        spec = spack.concretize.concretize_one("zlib")
        # the main test is that it does not raise
        assert not spec.spliced

    @pytest.mark.db
    @pytest.mark.parametrize(
        "spec_str,mpi_name",
        [("mpileaks", "mpich"), ("mpileaks ^mpich2", "mpich2"), ("mpileaks ^zmpi", "zmpi")],
    )
    def test_virtuals_are_reconstructed_on_reuse(
        self, spec_str, mpi_name, mutable_database: Database, mutable_config: Configuration
    ):
        """Tests that when we reuse a spec, virtual on edges are reconstructed correctly"""
        with mutable_config.override("concretizer:reuse", True):
            spec = spack.concretize.concretize_one(spec_str)
            assert mutable_database.installed(spec)
            mpi_edges = spec.edges_to_dependencies(mpi_name)
            assert len(mpi_edges) == 1
            assert "mpi" in mpi_edges[0].virtuals

    def test_dont_define_new_version_from_input_if_checksum_required(self, working_env):
        os.environ["SPACK_CONCRETIZER_REQUIRE_CHECKSUM"] = "yes"
        with pytest.raises(spack.error.UnsatisfiableSpecError):
            # normally spack concretizes to @=3.0 if it's not defined in package.py, except
            # when checksums are required
            spack.concretize.concretize_one("pkg-a@=3.0")

    @pytest.mark.regression("39570")
    @pytest.mark.db
    def test_reuse_python_from_cli_and_extension_from_db(
        self, mutable_database, mutable_config: Configuration
    ):
        """Tests that reusing python with and explicit request on the command line, when the spec
        also reuses a python extension from the DB, doesn't fail.
        """
        s = spack.concretize.concretize_one("py-extension1")
        python_hash = s["python"].dag_hash()
        PackageInstaller([s.package], fake=True, explicit=True).install()

        with mutable_config.override("concretizer:reuse", True):
            with_reuse = spack.concretize.concretize_one(f"py-extension2 ^/{python_hash}")

        with mutable_config.override("concretizer:reuse", False):
            without_reuse = spack.concretize.concretize_one("py-extension2")

        assert with_reuse.dag_hash() == without_reuse.dag_hash()

    def test_build_dependency_from_cli_hash(self, install_mockery, mutable_config: Configuration):
        """Tests that we can request an installed build dependency by hash, when it has link and
        run dependencies that the root doesn't have.
        """
        dtbuild1 = spack.concretize.concretize_one("dtbuild1")
        PackageInstaller([dtbuild1.package], fake=True, explicit=True).install()

        mutable_config.set("concretizer:unify", True)
        for other_roots in ([], ["dtlink2", "dtrun2"]):
            roots = [f"dttop ^/{dtbuild1.dag_hash()}", *other_roots]
            dttop, *_ = spack.concretize.concretize_spec_pairs([(Spec(x), None) for x in roots])
            assert dttop["dtbuild1"].dag_hash() == dtbuild1.dag_hash()

    @pytest.mark.regression("35536")
    @pytest.mark.parametrize(
        "spec_str,expected_namespaces",
        [
            # Single node with fully qualified namespace
            ("builtin_mock.gmake", {"gmake": "builtin_mock"}),
            # Dependency with fully qualified namespace
            ("hdf5 ^builtin_mock.gmake", {"gmake": "builtin_mock", "hdf5": "duplicates_test"}),
            ("hdf5 ^gmake", {"gmake": "duplicates_test", "hdf5": "duplicates_test"}),
        ],
    )
    def test_select_lower_priority_package_from_repository_stack(
        self, spec_str, expected_namespaces
    ):
        """Tests that a user can explicitly select a lower priority, fully qualified dependency
        from cli.
        """
        # 'builtin_mock" and "duplicates_test" share a 'gmake' package
        additional_repo = os.path.join(
            spack.paths.test_repos_path, "spack_repo", "duplicates_test"
        )
        with spack.repo.use_repositories(additional_repo, override=False):
            s = spack.concretize.concretize_one(spec_str)

        for name, namespace in expected_namespaces.items():
            assert s[name].concrete
            assert s[name].namespace == namespace

    def test_reuse_specs_from_non_available_compilers(
        self, mutable_config, mock_packages, mutable_database
    ):
        """Tests that we can reuse specs with compilers that are not configured locally."""
        # All the specs in the mutable DB have been compiled with %gcc@10.2.1
        mpileaks = [s for s in mutable_database.query_local() if s.name == "mpileaks"]

        # Remove gcc@10.2.1
        remover = spack.compilers.config.CompilerRemover(mutable_config, repo=mock_packages)
        remover.mark_compilers(match="gcc@=10.2.1")
        remover.flush()
        mutable_config.set("concretizer:reuse", True)

        # mpileaks is in the database, it will be reused with gcc@=10.2.1
        root = spack.concretize.concretize_one("mpileaks")
        assert root.satisfies("%gcc@10.2.1")
        assert any(root.dag_hash() == x.dag_hash() for x in mpileaks)

        # fftw is not in the database, therefore it will be compiled with gcc@=9.4.0
        root = spack.concretize.concretize_one("fftw~mpi")
        assert root.satisfies("%gcc@9.4.0")

    @pytest.mark.regression("43406")
    def test_externals_with_platform_explicitly_set(
        self, tmp_path: pathlib.Path, mutable_config: Configuration
    ):
        """Tests that users can specify platform=xxx in an external spec"""
        external_conf = {
            "mpich": {
                "buildable": False,
                "externals": [{"spec": "mpich@=2.0.0 platform=test", "prefix": str(tmp_path)}],
            }
        }
        mutable_config.set("packages", external_conf)
        s = spack.concretize.concretize_one("mpich")
        assert s.external

    @pytest.mark.regression("43267")
    def test_spec_with_build_dep_from_json(self, tmp_path: pathlib.Path):
        """Tests that we can correctly concretize a spec, when we express its dependency as a
        concrete spec to be read from JSON.

        The bug was triggered by missing virtuals on edges that were trimmed from pure build
        dependencies.
        """
        build_dep = spack.concretize.concretize_one("dttop")
        json_file = tmp_path / "build.json"
        json_file.write_text(build_dep.to_json())
        s = spack.concretize.concretize_one(f"dtuse ^{str(json_file)}")
        assert s["dttop"].dag_hash() == build_dep.dag_hash()

    @pytest.mark.regression("44040")
    def test_exclude_specs_from_reuse(self, monkeypatch, mutable_config: Configuration):
        r"""Tests that we can exclude a spec from reuse when concretizing, and that the spec
        is not added back to the solve as a dependency of another reusable spec.

        The expected spec is:

        o callpath@1.0
        |\
        o | mpich@3.0.4
        |\ \
        | |\ \
        | | | o dyninst@8.2
        | |_|/|
        |/| |/|
        | |/|/|
        | | | |\
        | | | | o libdwarf@20130729
        | |_|_|/|
        |/| |_|/|
        | |/| |/|
        | | |/|/
        | | | o libelf@0.8.13
        | |_|/|
        |/| |/|
        | |/|/
        | o | gcc-runtime@10.5.0
        |/| |
        | |/
        o | glibc@2.31
         /
        o gcc@10.5.0
        """
        # Prepare a mock mirror that returns an old version of dyninst
        request_str = "callpath ^mpich"
        reused = spack.concretize.concretize_one(f"{request_str} ^dyninst@8.1.1")
        monkeypatch.setattr(
            spack.solver.reuse, "_specs_from_mirror", lambda binary_index, config, ui: [reused]
        )

        # Exclude dyninst from reuse, so we expect that the old version is not taken into account
        with mutable_config.override(
            "concretizer:reuse",
            {"from": [{"type": "buildcache", "exclude": ["dyninst"]}, {"type": "external"}]},
        ):
            result = spack.concretize.concretize_one(request_str)

        assert result.dag_hash() != reused.dag_hash()
        assert result["mpich"].dag_hash() == reused["mpich"].dag_hash()
        assert result["dyninst"].dag_hash() != reused["dyninst"].dag_hash()
        assert result["dyninst"].satisfies("@=8.2")
        for dep in result["dyninst"].traverse(root=False):
            assert dep.dag_hash() == reused[dep.name].dag_hash()

    @pytest.mark.regression("44091")
    @pytest.mark.parametrize(
        "included_externals",
        [
            ["deprecated-versions"],
            # Try the empty list, to ensure that in that case everything will be included
            # since filtering should happen only when the list is non-empty
            [],
        ],
    )
    def test_include_specs_from_externals_and_libcs(
        self, included_externals, mutable_config: Configuration, tmp_path: pathlib.Path
    ):
        """Tests that when we include specs from externals, we always include libcs."""
        mutable_config.set(
            "packages",
            {
                "deprecated-versions": {
                    "externals": [{"spec": "deprecated-versions@1.1.0", "prefix": str(tmp_path)}]
                }
            },
        )
        request_str = "deprecated-client"

        # When using the external the version is selected even if deprecated
        with mutable_config.override(
            "concretizer:reuse", {"from": [{"type": "external", "include": included_externals}]}
        ):
            result = spack.concretize.concretize_one(request_str)

        assert result["deprecated-versions"].satisfies("@1.1.0")

        # When excluding it, we pick the non-deprecated version
        with mutable_config.override(
            "concretizer:reuse",
            {"from": [{"type": "external", "exclude": ["deprecated-versions"]}]},
        ):
            result = spack.concretize.concretize_one(request_str)

        assert result["deprecated-versions"].satisfies("@1.0.0")

    @pytest.mark.regression("44085")
    def test_can_reuse_concrete_externals_for_dependents(self, mutable_config: Configuration):
        """Test that external specs that are in the DB can be reused. This means they are
        preferred to concretizing another external from packages.yaml
        """
        packages_yaml = {
            "externaltool": {"externals": [{"spec": "externaltool@0.9", "prefix": "/fake/path"}]}
        }
        mutable_config.set("packages", packages_yaml)
        # Concretize with v0.9 to get a suboptimal spec, since we have gcc@10 available
        external_spec = spack.concretize.concretize_one("externaltool@0.9")
        assert external_spec.external

        root_specs = [Spec("sombrero")]
        with mutable_config.override("concretizer:reuse", True):
            solver = spack.solver.asp.Solver(context=spack.context.default())
            setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
            result, _, _ = solver.driver.solve(setup, root_specs, reuse=[external_spec])

        assert len(result.specs) == 1
        sombrero = result.specs[0]
        assert sombrero["externaltool"].dag_hash() == external_spec.dag_hash()

    def test_cannot_reuse_host_incompatible_libc(self):
        """Test whether reuse concretization correctly fails to reuse a spec with a host
        incompatible libc."""
        if not spack.platforms.using_libc_compatibility():
            pytest.skip("This test requires libc nodes")

        # We install b@1 ^glibc@2.30, and b@0 ^glibc@2.28. The former is not host compatible, the
        # latter is.
        fst = spack.concretize.concretize_one("pkg-b@1")
        fst._mark_concrete(False)
        fst.dependencies("glibc")[0].versions = VersionList(["=2.30"])
        fst._mark_concrete(True)
        snd = spack.concretize.concretize_one("pkg-b@0")

        # The spec b@1 ^glibc@2.30 is "more optimal" than b@0 ^glibc@2.28, but due to glibc
        # incompatibility, it should not be reused.
        solver = spack.solver.asp.Solver(context=spack.context.default())
        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
        result, _, _ = solver.driver.solve(setup, [Spec("pkg-b")], reuse=[fst, snd])
        assert len(result.specs) == 1
        assert result.specs[0] == snd

    def test_reuse_compiler_from_unknown_namespace(self):
        """Test that a reusable compiler from a repo that is not configured does not halt
        concretization."""
        externals = reusable_external_specs(spack.context.default())
        gcc = spack.concretize.concretize_one("gcc@14.0.1")
        gcc._mark_concrete(False)
        gcc.namespace = "not_a_repo"
        gcc._mark_concrete(True)

        solver = spack.solver.asp.Solver(context=spack.context.default())
        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
        result, _, _ = solver.driver.solve(setup, [Spec("pkg-b")], reuse=externals + [gcc])
        assert len(result.specs) == 1

    @pytest.mark.regression("45321")
    @pytest.mark.parametrize(
        "corrupted_str",
        [
            "cmake@3.4.3 foo=bar",  # cmake has no variant "foo"
            "mvdefaults@1.0 foo=a,d",  # variant "foo" has no value "d"
            "cmake %gcc",  # spec has no version
        ],
    )
    def test_corrupted_external_does_not_halt_concretization(self, corrupted_str, mutable_config):
        """Tests that having a wrong variant in an external spec doesn't stop concretization"""
        corrupted_spec = Spec(corrupted_str)
        packages_yaml = {
            f"{corrupted_spec.name}": {
                "externals": [{"spec": corrupted_str, "prefix": "/dev/null"}]
            }
        }
        mutable_config.set("packages", packages_yaml)
        # Assert we don't raise due to the corrupted external entry above
        s = spack.concretize.concretize_one("pkg-a")
        assert s.concrete

    @pytest.mark.regression("44828")
    @pytest.mark.not_on_windows("Tests use linux paths")
    def test_correct_external_is_selected_from_packages_yaml(self, mutable_config):
        """Tests that when filtering external specs, the correct external is selected to
        reconstruct the prefix, and other external attributes.
        """
        packages_yaml = {
            "mpileaks": {
                "externals": [
                    {"spec": "mpileaks@2.3 +opt", "prefix": "/tmp/prefix1"},
                    {"spec": "mpileaks@2.3 ~opt", "prefix": "/tmp/prefix2"},
                ]
            }
        }
        concretizer_yaml = {
            "reuse": {"roots": True, "from": [{"type": "external", "exclude": ["+opt"]}]}
        }
        mutable_config.set("packages", packages_yaml)
        mutable_config.set("concretizer", concretizer_yaml)

        s = spack.concretize.concretize_one("mpileaks")

        # Check that we got the properties from the right external
        assert s.external
        assert s.satisfies("~opt")
        assert s.prefix == "/tmp/prefix2"

    def test_git_based_version_must_exist_to_use_ref(self):
        # gmake should fail, only has sha256
        with pytest.raises(spack.error.UnsatisfiableSpecError) as e:
            spack.concretize.concretize_one(f"gmake commit={'a' * 40}")
            assert "Cannot use commit variant with" in e.value.message


@pytest.fixture()
def duplicates_test_repository():
    repository_path = os.path.join(spack.paths.test_repos_path, "spack_repo", "duplicates_test")
    with spack.repo.use_repositories(repository_path) as mock_repo:
        yield mock_repo


@pytest.mark.usefixtures("mutable_config", "duplicates_test_repository")
class TestConcretizeSeparately:
    """Collects test on separate concretization"""

    @pytest.mark.parametrize("strategy", ["minimal", "full"])
    def test_two_gmake(self, strategy, mutable_config: Configuration):
        """Tests that we can concretize a spec with nodes using the same build
        dependency pinned at different versions.

        o hdf5@1.0
        |\
        o | pinned-gmake@1.0
        o | gmake@3.0
         /
        o gmake@4.1

        """
        mutable_config.set("concretizer:duplicates:strategy", strategy)
        s = spack.concretize.concretize_one("hdf5")

        # Check that hdf5 depends on gmake@=4.1
        hdf5_gmake = s["hdf5"].dependencies(name="gmake", deptype="build")
        assert len(hdf5_gmake) == 1 and hdf5_gmake[0].satisfies("@=4.1")

        # Check that pinned-gmake depends on gmake@=3.0
        pinned_gmake = s["pinned-gmake"].dependencies(name="gmake", deptype="build")
        assert len(pinned_gmake) == 1 and pinned_gmake[0].satisfies("@=3.0")

    @pytest.mark.parametrize("strategy", ["minimal", "full"])
    def test_two_setuptools(self, strategy, mutable_config: Configuration):
        """Tests that we can concretize separate build dependencies, when we are dealing
        with extensions.

        o py-shapely@1.25.0
        |\
        | |\
        | o | py-setuptools@60
        |/ /
        | o py-numpy@1.25.0
        |/|
        | |\
        | o | py-setuptools@59
        |/ /
        o | python@3.11.2
        o | gmake@3.0
         /
        o gmake@4.1

        """
        mutable_config.set("concretizer:duplicates:strategy", strategy)
        s = spack.concretize.concretize_one("py-shapely")
        # Requirements on py-shapely
        setuptools = s["py-shapely"].dependencies(name="py-setuptools", deptype="build")
        assert len(setuptools) == 1 and setuptools[0].satisfies("@=60")

        # Requirements on py-numpy
        setuptools = s["py-numpy"].dependencies(name="py-setuptools", deptype="build")
        assert len(setuptools) == 1 and setuptools[0].satisfies("@=59")
        gmake = s["py-numpy"].dependencies(name="gmake", deptype="build")
        assert len(gmake) == 1 and gmake[0].satisfies("@=4.1")

        # Requirements on python
        gmake = s["python"].dependencies(name="gmake", deptype="build")
        assert len(gmake) == 1 and gmake[0].satisfies("@=3.0")

    def test_solution_without_cycles(self):
        """Tests that when we concretize a spec with cycles, a fallback kicks in to recompute
        a solution without cycles.
        """
        s = spack.concretize.concretize_one("cycle-a")
        assert s["cycle-a"].satisfies("+cycle")
        assert s["cycle-b"].satisfies("~cycle")

        s = spack.concretize.concretize_one("cycle-b")
        assert s["cycle-a"].satisfies("~cycle")
        assert s["cycle-b"].satisfies("+cycle")

    @pytest.mark.parametrize("strategy", ["minimal", "full"])
    def test_pure_build_virtual_dependency(self, strategy, mutable_config: Configuration):
        """Tests that we can concretize a pure build virtual dependency, and ensures that
        pure build virtual dependencies are accounted in the list of possible virtual
        dependencies.

        virtual-build@1.0
        | [type=build, virtual=pkgconfig]
        pkg-config@1.0
        """
        mutable_config.set("concretizer:duplicates:strategy", strategy)

        s = spack.concretize.concretize_one("virtual-build")
        assert s["pkgconfig"].name == "pkg-config"

    @pytest.mark.regression("40595")
    def test_no_multiple_solutions_with_different_edges_same_nodes(self):
        r"""Tests that the root node, which has a dependency on py-setuptools without constraint,
        doesn't randomly pick one of the two setuptools (@=59, @=60) needed by its dependency.

        o py-floating@1.25.0/3baitsp
        |\
        | |\
        | | |\
        | o | | py-shapely@1.25.0/4hep6my
        |/| | |
        | |\| |
        | | |/
        | |/|
        | | o py-setuptools@60/cwhbthc
        | |/
        |/|
        | o py-numpy@1.25.0/5q5fx4d
        |/|
        | |\
        | o | py-setuptools@59/jvsa7sd
        |/ /
        o | python@3.11.2/pdmjekv
        o | gmake@3.0/jv7k2bl
         /
        o gmake@4.1/uo6ot3d
        """
        spec_str = "py-floating"

        root = spack.concretize.concretize_one(spec_str)
        assert root["py-shapely"].satisfies("^py-setuptools@=60")
        assert root["py-numpy"].satisfies("^py-setuptools@=59")

        edges = root.edges_to_dependencies("py-setuptools")
        assert len(edges) == 1
        assert edges[0].spec.satisfies("@=60")

    def test_build_environment_is_unified(self, mutable_config: Configuration):
        """A pure build dep that is marked build-tool can creates its own unification set. This
        test ensures that its sibling build dependencies are unified with it, together with their
        runtime dependencies. It ensures the same package cannot appear multiple times in a single
        build environment, for example when it's both a direct build dep, as well as pulled in as
        a transitive runtime dep of a sibling build dep."""
        mutable_config.set("concretizer:duplicates", {"max_dupes": {"unify-build-deps-c": 2}})

        # Fails because unify-build-deps-c version @1 and @2 are needed in the build environment
        with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
            spack.concretize.concretize_one("unify-build-deps-a@1.0")

        # Succeeds because unify-build-deps-c version @2 is not needed in the build environment
        spack.concretize.concretize_one("unify-build-deps-a@2.0")

        # Lastly, a sanity check that max_dupes is a requirement for this to work.
        mutable_config.set("concretizer:duplicates", {"max_dupes": {"unify-build-deps-c": 1}})
        with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
            spack.concretize.concretize_one("unify-build-deps-a@2.0")

    @pytest.mark.regression("43647")
    def test_specifying_different_versions_build_deps(self):
        """Tests that we can concretize a spec with nodes using the same build
        dependency pinned at different versions, when the constraint is specified
        in the root spec.

        o hdf5@1.0
        |\
        o | pinned-gmake@1.0
        o | gmake@3.0
         /
        o gmake@4.1

        """
        hdf5_str = "hdf5@1.0 ^gmake@4.1"
        pinned_str = "pinned-gmake@1.0 ^gmake@3.0"
        input_specs = [Spec(hdf5_str), Spec(pinned_str)]
        solver = spack.solver.asp.Solver(context=spack.context.default())
        result = solver.solve(input_specs)

        assert any(x.satisfies(hdf5_str) for x in result.specs)
        assert any(x.satisfies(pinned_str) for x in result.specs)

    @pytest.mark.regression("44289")
    def test_all_extensions_depend_on_same_extendee(self):
        """Tests that we don't reuse dependencies that bring in a different extendee"""
        setuptools = spack.concretize.concretize_one("py-setuptools ^python@3.10")

        solver = spack.solver.asp.Solver(context=spack.context.default())
        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
        result, _, _ = solver.driver.solve(
            setup, [Spec("py-floating ^python@3.11")], reuse=list(setuptools.traverse())
        )
        assert len(result.specs) == 1

        floating = result.specs[0]
        assert all(setuptools.dag_hash() != x.dag_hash() for x in floating.traverse())
        pythons = [x for x in floating.traverse() if x.name == "python"]
        assert len(pythons) == 1 and pythons[0].satisfies("@3.11")


@pytest.mark.parametrize(
    "v_str,v_opts,checksummed",
    [
        ("1.2.3", {"sha256": f"{1:064x}"}, True),
        # it's not about the version being "infinite",
        # but whether it has a digest
        ("develop", {"sha256": f"{1:064x}"}, True),
        # other hash types
        ("1.2.3", {"checksum": f"{1:064x}"}, True),
        ("1.2.3", {"md5": f"{1:032x}"}, True),
        ("1.2.3", {"sha1": f"{1:040x}"}, True),
        ("1.2.3", {"sha224": f"{1:056x}"}, True),
        ("1.2.3", {"sha384": f"{1:096x}"}, True),
        ("1.2.3", {"sha512": f"{1:0128x}"}, True),
        # no digest key
        ("1.2.3", {"bogus": f"{1:064x}"}, False),
        # git version with full commit sha
        ("1.2.3", {"commit": f"{1:040x}"}, True),
        (f"{1:040x}=1.2.3", {}, True),
        # git version with short commit sha
        ("1.2.3", {"commit": f"{1:07x}"}, False),
        (f"{1:07x}=1.2.3", {}, False),
        # git tag is a moving target
        ("1.2.3", {"tag": "v1.2.3"}, False),
        ("1.2.3", {"tag": "v1.2.3", "commit": f"{1:07x}"}, False),
        # git branch is a moving target
        ("1.2.3", {"branch": "releases/1.2"}, False),
        # git ref is a moving target
        ("git.branch=1.2.3", {}, False),
    ],
)
def test_drop_moving_targets(v_str, v_opts, checksummed):
    v = Version(v_str)
    assert spack.solver.asp._is_checksummed_version((v, v_opts)) == checksummed


class TestConcreteSpecsByHash:
    """Tests the container of concrete specs"""

    @pytest.mark.parametrize(
        "input_specs", [["pkg-a"], ["pkg-a foobar=bar", "pkg-b"], ["pkg-a foobar=baz", "pkg-b"]]
    )
    def test_adding_specs(self, input_specs, config, mock_packages):
        """Tests that concrete specs in the container are equivalent, but stored as different
        objects in memory.
        """
        container = spack.solver.asp.ConcreteSpecsByHash()
        input_specs = [spack.concretize.concretize_one(s) for s in input_specs]
        for s in input_specs:
            container.add(s)

        for root in input_specs:
            for node in root.traverse(root=True):
                assert node == container[node.dag_hash()]
                assert node.dag_hash() in container
                assert node is not container[node.dag_hash()]


@pytest.fixture()
def edges_test_repository():
    repository_path = os.path.join(spack.paths.test_repos_path, "spack_repo", "edges_test")
    with spack.repo.use_repositories(repository_path) as mock_repo:
        yield mock_repo


@pytest.mark.usefixtures("mutable_config", "edges_test_repository")
class TestConcretizeEdges:
    """Collects tests on edge properties"""

    @pytest.mark.parametrize(
        "spec_str,expected_satisfies,expected_not_satisfies",
        [
            ("conditional-edge", ["^zlib@2.0"], ["^zlib-api"]),
            ("conditional-edge~foo", ["^zlib@2.0"], ["^zlib-api"]),
            (
                "conditional-edge+foo",
                ["^zlib@1.0", "^zlib-api", "^[virtuals=zlib-api] zlib"],
                ["^[virtuals=mpi] zlib"],
            ),
        ],
    )
    def test_condition_triggered_by_edge_property(
        self, spec_str, expected_satisfies, expected_not_satisfies
    ):
        """Tests that we can enforce constraints based on edge attributes"""
        s = spack.concretize.concretize_one(spec_str)

        for expected in expected_satisfies:
            assert s.satisfies(expected), str(expected)

        for not_expected in expected_not_satisfies:
            assert not s.satisfies(not_expected), str(not_expected)

    def test_virtuals_provided_together_but_only_one_required_in_dag(self):
        """Tests that we can use a provider that provides more than one virtual together,
        and is providing only one, iff the others are not needed in the DAG.

        o blas-only-client
        | [virtual=blas]
        o openblas (provides blas and lapack together)

        """
        s = spack.concretize.concretize_one("blas-only-client ^openblas")
        assert s.satisfies("^[virtuals=blas] openblas")
        assert not s.satisfies("^[virtuals=blas,lapack] openblas")


def test_reusable_externals_match(mock_packages, tmp_path: pathlib.Path):
    spec = Spec("mpich@4.1~debug build_system=generic arch=linux-ubuntu23.04-zen2 %gcc@13.1.0")
    spec.external_path = str(tmp_path)
    spec.external_modules = ["mpich/4.1"]
    spec._mark_concrete()
    assert spack.solver.reuse._is_reusable(
        spec,
        {
            "mpich": {
                "externals": [
                    {"spec": "mpich@4.1", "prefix": str(tmp_path), "modules": ["mpich/4.1"]}
                ]
            }
        },
        local=False,
        repo=spack.repo.PATH,
    )


def test_reusable_externals_match_virtual(mock_packages, tmp_path: pathlib.Path):
    spec = Spec("mpich@4.1~debug build_system=generic arch=linux-ubuntu23.04-zen2 %gcc@13.1.0")
    spec.external_path = str(tmp_path)
    spec.external_modules = ["mpich/4.1"]
    spec._mark_concrete()
    assert spack.solver.reuse._is_reusable(
        spec,
        {
            "mpi": {
                "externals": [
                    {"spec": "mpich@4.1", "prefix": str(tmp_path), "modules": ["mpich/4.1"]}
                ]
            }
        },
        local=False,
        repo=spack.repo.PATH,
    )


def test_reusable_externals_different_prefix(mock_packages, tmp_path: pathlib.Path):
    spec = Spec("mpich@4.1~debug build_system=generic arch=linux-ubuntu23.04-zen2 %gcc@13.1.0")
    spec.external_path = "/other/path"
    spec.external_modules = ["mpich/4.1"]
    spec._mark_concrete()
    assert not spack.solver.reuse._is_reusable(
        spec,
        {
            "mpich": {
                "externals": [
                    {"spec": "mpich@4.1", "prefix": str(tmp_path), "modules": ["mpich/4.1"]}
                ]
            }
        },
        local=False,
        repo=spack.repo.PATH,
    )


@pytest.mark.parametrize("modules", [None, ["mpich/4.1", "libfabric/1.19"]])
def test_reusable_externals_different_modules(mock_packages, tmp_path: pathlib.Path, modules):
    spec = Spec("mpich@4.1~debug build_system=generic arch=linux-ubuntu23.04-zen2 %gcc@13.1.0")
    spec.external_path = str(tmp_path)
    spec.external_modules = modules
    spec._mark_concrete()
    assert not spack.solver.reuse._is_reusable(
        spec,
        {
            "mpich": {
                "externals": [
                    {"spec": "mpich@4.1", "prefix": str(tmp_path), "modules": ["mpich/4.1"]}
                ]
            }
        },
        local=False,
        repo=spack.repo.PATH,
    )


def test_reusable_externals_different_spec(mock_packages, tmp_path: pathlib.Path):
    spec = Spec("mpich@4.1~debug build_system=generic arch=linux-ubuntu23.04-zen2 %gcc@13.1.0")
    spec.external_path = str(tmp_path)
    spec._mark_concrete()
    assert not spack.solver.reuse._is_reusable(
        spec,
        {"mpich": {"externals": [{"spec": "mpich@4.1 +debug", "prefix": str(tmp_path)}]}},
        local=False,
        repo=spack.repo.PATH,
    )


def test_concretization_version_order():
    versions = [
        (Version("develop"), {}),
        (Version("1.0"), {}),
        (Version("2.0"), {"deprecated": True}),
        (Version("1.1"), {}),
        (Version("1.1alpha1"), {}),
        (Version("0.9"), {"preferred": True}),
    ]
    result = [
        v
        for v, _ in sorted(
            versions, key=spack.package_base.concretization_version_order, reverse=True
        )
    ]
    assert result == [
        Version("0.9"),  # preferred
        Version("2.0"),  # deprecation is accounted for separately
        Version("1.1"),  # latest non-deprecated final version
        Version("1.0"),  # latest non-deprecated final version
        Version("1.1alpha1"),  # prereleases
        Version("develop"),  # likely development version
    ]


@pytest.mark.parametrize(
    "roots,reuse_yaml,expected,not_expected,expected_length",
    [
        (
            ["mpileaks"],
            {"roots": True, "include": ["^mpich"]},
            ["^mpich"],
            ["^mpich2", "^zmpi"],
            # Reused from store + externals
            2 + 15,
        ),
        (
            ["mpileaks"],
            {"roots": True, "include": ["externaltest"]},
            ["externaltest"],
            ["^mpich", "^mpich2", "^zmpi"],
            # Reused from store + externals
            1 + 15,
        ),
    ],
)
@pytest.mark.usefixtures("mutable_database", "mock_store")
@pytest.mark.not_on_windows("Expected length is different on Windows")
def test_filtering_reused_specs(
    roots, reuse_yaml, expected, not_expected, expected_length, mutable_config
):
    """Tests that we can select which specs are to be reused, using constraints as filters"""
    # Assume all specs have a runtime dependency
    mutable_config.set("concretizer:reuse", reuse_yaml)
    context = spack.context.default()
    selector = spack.solver.asp.ReusableSpecsSelector(
        context=context,
        packages_with_externals=spack.externals_config.external_config_with_implicit_externals(
            context
        ),
    )
    specs = selector.reusable_specs(roots)

    assert len(specs) == expected_length

    for constraint in expected:
        assert all(x.satisfies(constraint) for x in specs if not x.external)

    for constraint in not_expected:
        assert all(not x.satisfies(constraint) for x in specs if not x.external)


@pytest.mark.usefixtures("mutable_database", "mock_store")
@pytest.mark.parametrize(
    "reuse_yaml,expected_length",
    [
        (
            {"from": [{"type": "local"}]},
            # Local store + externals
            19 + 15,
        ),
        (
            {"from": [{"type": "buildcache"}]},
            # Local store + externals
            0 + 15,
        ),
    ],
)
@pytest.mark.not_on_windows("Expected length is different on Windows")
def test_selecting_reused_sources(reuse_yaml, expected_length, mutable_config):
    """Tests that we can turn on/off sources of reusable specs"""
    # Assume all specs have a runtime dependency
    mutable_config.set("concretizer:reuse", reuse_yaml)
    context = spack.context.default()
    selector = spack.solver.asp.ReusableSpecsSelector(
        context=context,
        packages_with_externals=spack.externals_config.external_config_with_implicit_externals(
            context
        ),
    )
    specs = selector.reusable_specs(["mpileaks"])
    assert len(specs) == expected_length

    # Compiler wrapper is not reused, as it might have changed from previous installations
    assert not [x for x in specs if x.name == "compiler-wrapper"]


@pytest.mark.parametrize(
    "specs,include,exclude,expected",
    [
        # "foo" discarded by include rules (everything compiled with GCC)
        (["cmake@3.27.9 %gcc", "foo %clang"], ["%gcc"], [], ["cmake@3.27.9 %gcc"]),
        # "cmake" discarded by exclude rules (everything compiled with GCC but cmake)
        (["cmake@3.27.9 %gcc", "foo %gcc"], ["%gcc"], ["cmake"], ["foo %gcc"]),
    ],
)
def test_spec_filters(specs, include, exclude, expected, mock_packages):
    specs = [Spec(x) for x in specs]
    expected = [Spec(x) for x in expected]
    f = spack.spec_filter.SpecFilter(
        factory=lambda: specs, is_usable=lambda x: True, include=include, exclude=exclude
    )
    assert f.selected_specs() == expected


@pytest.mark.regression("38484")
def test_git_ref_version_can_be_reused(install_mockery, mutable_config: Configuration):
    first_spec = spack.concretize.concretize_one(
        spack.spec.Spec("git-ref-package@git.2.1.5=2.1.5~opt")
    )
    PackageInstaller([first_spec.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", True):
        # reproducer of the issue is that spack will solve when there is a change to the base spec
        second_spec = spack.concretize.concretize_one(
            spack.spec.Spec("git-ref-package@git.2.1.5=2.1.5+opt")
        )
        assert second_spec.dag_hash() != first_spec.dag_hash()
        # we also want to confirm that reuse actually works so leave variant off to
        # let solver reuse
        third_spec = spack.spec.Spec("git-ref-package@git.2.1.5=2.1.5")
        assert first_spec.satisfies(third_spec)
        third_spec = spack.concretize.concretize_one(third_spec)
        assert third_spec.dag_hash() == first_spec.dag_hash()


@pytest.mark.parametrize("standard_version", ["2.0.0", "2.1.5", "2.1.6"])
def test_reuse_prefers_standard_over_git_versions(
    standard_version, install_mockery, mutable_config: Configuration
):
    """
    order matters in this test. typically reuse would pick the highest versioned installed match
    but we want to prefer the standard version over git ref based versions
    so install git ref last and ensure it is not picked up by reuse
    """
    standard_spec = spack.concretize.concretize_one(
        spack.spec.Spec(f"git-ref-package@{standard_version}")
    )
    PackageInstaller([standard_spec.package], fake=True, explicit=True).install()

    git_spec = spack.concretize.concretize_one("git-ref-package@git.2.1.5=2.1.5")
    PackageInstaller([git_spec.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", True):
        test_spec = spack.concretize.concretize_one("git-ref-package@2")
        assert git_spec.dag_hash() != test_spec.dag_hash()
        assert standard_spec.dag_hash() == test_spec.dag_hash()


@pytest.mark.parametrize("unify", [True, "when_possible", False])
def test_spec_unification(unify, mutable_config: Configuration, mock_packages):
    mutable_config.set("concretizer:unify", unify)
    a = "pkg-a"
    a_restricted = "pkg-a^pkg-b foo=baz"
    b = "pkg-b foo=none"

    unrestricted = spack.cmd.parse_specs([a, b], concretize=True)
    a_concrete_unrestricted = [s for s in unrestricted if s.name == "pkg-a"][0]
    b_concrete_unrestricted = [s for s in unrestricted if s.name == "pkg-b"][0]
    assert (a_concrete_unrestricted["pkg-b"] == b_concrete_unrestricted) == (unify is not False)

    maybe_fails = pytest.raises if unify is True else spack.util.lang.nullcontext
    with maybe_fails(spack.solver.asp.UnsatisfiableSpecError):
        _ = spack.cmd.parse_specs([a_restricted, b], concretize=True)


@pytest.mark.not_on_windows("parallelism unsupported on Windows")
@pytest.mark.enable_parallelism
def test_parallel_concretization(mutable_config, mock_packages):
    """Test whether parallel unify-false style concretization works."""
    mutable_config.set("concretizer:unify", False)
    specs = [(Spec("pkg-a"), None), (Spec("pkg-b"), None)]
    result = spack.concretize.concretize_spec_pairs(specs)
    assert {s.name for s in result} == {"pkg-a", "pkg-b"}


@pytest.mark.usefixtures("mutable_config", "mock_packages")
@pytest.mark.parametrize(
    "spec_str, error_type",
    [
        (f"git-ref-package@main commit={'a' * 40}", None),
        (f"git-ref-package@main commit={'a' * 39}", AssertionError),
        (f"git-ref-package@2.1.6 commit={'a' * 40}", spack.error.UnsatisfiableSpecError),
        (f"git-ref-package@git.2.1.6=2.1.6 commit={'a' * 40}", None),
        (f"git-ref-package@git.{'a' * 40}=2.1.6 commit={'a' * 40}", None),
    ],
)
def test_spec_containing_commit_variant(spec_str, error_type):
    spec = spack.spec.Spec(spec_str)
    if error_type is None:
        spack.concretize.concretize_one(spec)
    else:
        with pytest.raises(error_type):
            spack.concretize.concretize_one(spec)


@pytest.mark.usefixtures("mutable_config", "mock_packages")
@pytest.mark.parametrize(
    "spec_str",
    [
        f"git-test-commit@git.main commit={'a' * 40}",
        f"git-test-commit@git.v1.0 commit={'a' * 40}",
        "git-test-commit@{sha} commit={sha}",
        "git-test-commit@{sha} commit=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    ],
)
def test_spec_with_commit_interacts_with_lookup(mock_git_version_info, monkeypatch, spec_str):
    # This test will be short lived. Technically we could do further checks with a Lookup
    # but skipping impl since we are going to deprecate
    repo_path, filename, commits = mock_git_version_info
    file_url = pathlib.Path(repo_path).as_uri()
    monkeypatch.setattr(spack.package_base.PackageBase, "git", file_url, raising=False)
    spec = spack.spec.Spec(spec_str.format(sha=commits[-1]))
    spack.concretize.concretize_one(spec)


@pytest.mark.usefixtures("mutable_config", "mock_packages")
@pytest.mark.parametrize("version_str", [f"git.{'a' * 40}=main", "git.2.1.5=main"])
def test_relationship_git_versions_and_commit_variant(version_str):
    """
    Confirm that GitVersions auto assign and populates the commit variant correctly
    """
    # This should be a short lived test and can be deleted when we remove GitVersions
    spec = spack.spec.Spec(f"git-ref-package@{version_str}")
    spec = spack.concretize.concretize_one(spec)
    if spec.version.commit_sha:
        assert spec.version.commit_sha == spec.variants["commit"].value
    else:
        assert "commit" not in spec.variants


@pytest.mark.usefixtures("install_mockery")
def test_abstract_commit_spec_reuse(mutable_config: Configuration):
    commit = "abcd" * 10
    spec_str_1 = f"git-ref-package@develop commit={commit}"
    spec_str_2 = f"git-ref-package commit={commit}"
    spec1 = spack.concretize.concretize_one(spec_str_1)
    PackageInstaller([spec1.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", True):
        spec2 = spack.concretize.concretize_one(spec_str_2)
        assert spec2.dag_hash() == spec1.dag_hash()


@pytest.mark.usefixtures("install_mockery")
@pytest.mark.parametrize(
    "installed_commit, incoming_commit, reusable",
    [("a" * 40, "b" * 40, False), (None, "b" * 40, False), ("a" * 40, None, True)],
)
def test_commit_variant_can_be_reused(
    installed_commit, incoming_commit, reusable, mutable_config: Configuration
):
    # install a non-default variant to test if reuse picks it
    if installed_commit:
        spec_str_1 = f"git-ref-package@develop commit={installed_commit} ~opt"
    else:
        spec_str_1 = "git-ref-package@develop ~opt"

    if incoming_commit:
        spec_str_2 = f"git-ref-package@develop commit={incoming_commit}"
    else:
        spec_str_2 = "git-ref-package@develop"

    spec1 = spack.concretize.concretize_one(spack.spec.Spec(spec_str_1))
    PackageInstaller([spec1.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", True):
        spec2 = spack.spec.Spec(spec_str_2)
        spec2 = spack.concretize.concretize_one(spec2)
        assert (spec1.dag_hash() == spec2.dag_hash()) == reusable


@pytest.mark.regression("42679")
@pytest.mark.parametrize("compiler_str", ["gcc@=9.4.0", "gcc@=9.4.0-foo"])
def test_selecting_compiler_with_suffix(mutable_config, mock_packages, compiler_str):
    """Tests that we can select compilers whose versions differ only for a suffix."""
    packages_yaml = syaml.load_config(
        """
packages:
  gcc:
    externals:
    - spec: "gcc@9.4.0-foo languages='c,c++'"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    s = spack.concretize.concretize_one(f"libelf %{compiler_str}")
    assert s["c"].satisfies(compiler_str)


def test_duplicate_compiler_in_externals(mutable_config, mock_packages):
    """Tests that having duplicate compilers in packages.yaml do not raise and error."""
    packages_yaml = syaml.load_config(
        """
packages:
  gcc:
    externals:
    - spec: "gcc@9.4.0 languages='c,c++'"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
    - spec: "gcc@9.4.0 languages='c,c++'"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    s = spack.concretize.concretize_one("libelf %gcc@9.4")
    assert s["c"].satisfies("gcc@9.4.0")


@pytest.mark.parametrize(
    "spec_str,expected",
    [
        ("gcc@14 %gcc@9.4.0", ["gcc@14", "%c,cxx=gcc@9.4.0", "^gcc-runtime@9.4.0"]),
        # If we don't specify a compiler, we should get the default compiler which is gcc
        ("gcc@14", ["gcc@14", "%c,cxx=gcc@10", "^gcc-runtime@10"]),
    ],
)
def test_compiler_can_depend_on_themselves_to_build(spec_str, expected, config, mock_packages):
    """Tests that a compiler can depend on "itself" to bootstrap."""
    s = spack.concretize.concretize_one(spec_str)
    assert not s.external
    for c in expected:
        assert s.satisfies(c)


def test_compiler_attribute_is_tolerated_in_externals(
    mutable_config, mock_packages, tmp_path: pathlib.Path
):
    """Tests that we don't error out if an external specifies a compiler in the old way,
    provided that a suitable external compiler exists.
    """
    packages_yaml = syaml.load_config(
        f"""
packages:
  cmake:
    externals:
    - spec: "cmake@3.27.4 %gcc@10"
      prefix: {tmp_path}
    buildable: false
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    s = spack.concretize.concretize_one("cmake")
    assert s.external and s.external_path == str(tmp_path)


def test_compiler_can_be_built_with_other_compilers(config, mock_packages):
    """Tests that a compiler can be built also with another compiler."""
    s = spack.concretize.concretize_one("llvm@18 +clang %gcc")
    assert s.satisfies("llvm@18")

    c_compiler = s.dependencies(virtuals=("c",))
    assert len(c_compiler) == 1 and c_compiler[0].satisfies("gcc@10")


@pytest.mark.parametrize(
    "spec_str,expected",
    [
        # Only one compiler is in the DAG, so pick the external associated with it
        ("dyninst %clang", "clang"),
        ("dyninst %gcc", "gcc"),
        # Both compilers are in the DAG, so pick the best external according to other criteria
        ("dyninst %clang ^libdwarf%gcc", "clang"),
        ("dyninst %gcc ^libdwarf%clang", "clang"),
    ],
)
def test_compiler_match_for_externals_is_taken_into_account(
    spec_str, expected, mutable_config, mock_packages, tmp_path: pathlib.Path
):
    """Tests that compiler annotation for externals are somehow taken into account for a match"""
    packages_yaml = syaml.load_config(
        f"""
packages:
  libelf:
    externals:
    - spec: "libelf@0.8.12 %gcc@10"
      prefix: {tmp_path / "gcc"}
    - spec: "libelf@0.8.13 %clang"
      prefix: {tmp_path / "clang"}
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    s = spack.concretize.concretize_one(spec_str)
    libelf = s["libelf"]
    assert libelf.external and libelf.external_path == str(tmp_path / expected)


@pytest.mark.parametrize(
    "spec_str,expected",
    [
        # Only one compiler is in the DAG, so pick the external associated with it
        ("dyninst %gcc@10", "libelf-gcc10"),
        ("dyninst %gcc@9", "libelf-gcc9"),
        # Both compilers are in the DAG, so pick the best external according to other criteria
        ("dyninst %gcc@10 ^libdwarf%gcc@9", "libelf-gcc9"),
    ],
)
def test_compiler_match_for_externals_with_versions(
    spec_str, expected, mutable_config, mock_packages, tmp_path: pathlib.Path
):
    """Tests that version constraints are taken into account for compiler annotations
    on externals
    """
    packages_yaml = syaml.load_config(
        f"""
packages:
  libelf:
    buildable: false
    externals:
    - spec: "libelf@0.8.12 %gcc@10"
      prefix: {tmp_path / "libelf-gcc10"}
    - spec: "libelf@0.8.13 %gcc@9.4.0"
      prefix: {tmp_path / "libelf-gcc9"}
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    s = spack.concretize.concretize_one(spec_str)
    libelf = s["libelf"]
    assert libelf.external and libelf.external_path == str(tmp_path / expected)


def test_specifying_compilers_with_virtuals_syntax(config, mock_packages):
    """Tests that we can pin compilers to nodes using the %[virtuals=...] syntax"""
    # clang will be used for both C and C++, since they are provided together
    mpich = spack.concretize.concretize_one("mpich %[virtuals=fortran] gcc %clang")

    assert mpich["fortran"].satisfies("gcc")
    assert mpich["c"].satisfies("llvm")
    assert mpich["cxx"].satisfies("llvm")

    # gcc is the default compiler
    mpileaks = spack.concretize.concretize_one(
        "mpileaks ^libdwarf %gcc ^mpich %[virtuals=fortran] gcc %clang"
    )

    assert mpileaks["c"].satisfies("gcc")

    libdwarf = mpileaks["libdwarf"]
    assert libdwarf["c"].satisfies("gcc")
    assert libdwarf["c"].satisfies("gcc")

    mpich = mpileaks["mpi"]
    assert mpich["fortran"].satisfies("gcc")
    assert mpich["c"].satisfies("llvm")
    assert mpich["cxx"].satisfies("llvm")


@pytest.mark.regression("49847")
@pytest.mark.xfail(sys.platform == "win32", reason="issues with install mockery")
def test_reuse_when_input_specifies_build_dep(install_mockery, mutable_config: Configuration):
    """Test that we can reuse a spec when specifying build dependencies in the input"""
    pkgb_old = spack.concretize.concretize_one(spack.spec.Spec("pkg-b@0.9 %gcc@9"))
    PackageInstaller([pkgb_old.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", True):
        result = spack.concretize.concretize_one("pkg-b %gcc")
        assert pkgb_old.dag_hash() == result.dag_hash()

        result = spack.concretize.concretize_one("pkg-a ^pkg-b %gcc@9")
        assert pkgb_old.dag_hash() == result["pkg-b"].dag_hash()
        assert result.satisfies("%gcc@9")

        result = spack.concretize.concretize_one("pkg-a %gcc@10 ^pkg-b %gcc@9")
        assert pkgb_old.dag_hash() == result["pkg-b"].dag_hash()


@pytest.mark.regression("49847")
def test_reuse_when_requiring_build_dep(install_mockery, mutable_config: Configuration):
    """Test that we can reuse a spec when specifying build dependencies in requirements"""
    mutable_config.set("packages:all:require", "%gcc")
    pkgb_old = spack.concretize.concretize_one(spack.spec.Spec("pkg-b@0.9"))
    PackageInstaller([pkgb_old.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", True):
        result = spack.concretize.concretize_one("pkg-b")
        assert pkgb_old.dag_hash() == result.dag_hash(), result.tree()


@pytest.mark.regression("50167")
def test_input_analysis_and_conditional_requirements(config, mock_packages):
    """Tests that input analysis doesn't account for conditional requirement
    to discard possible dependencies.

    If the requirement is conditional, and impossible to achieve on the current
    platform, the valid search space is still the complement of the condition that
    activates the requirement.
    """
    libceed = spack.concretize.concretize_one("libceed")
    assert libceed["libxsmm"].satisfies("@main")
    assert libceed["libxsmm"].satisfies("platform=test")


@pytest.mark.parametrize(
    "compiler_str,expected,not_expected",
    [
        # Compilers are matched to some other external, so the compiler that picked is concrete
        ("gcc@10", ["%gcc", "%gcc@10"], ["%clang", "%gcc@9"]),
        ("gcc@9.4.0", ["%gcc", "%gcc@9"], ["%clang", "%gcc@10"]),
        ("clang", ["%clang", "%llvm+clang"], ["%gcc", "%gcc@9", "%gcc@10"]),
    ],
)
@pytest.mark.regression("49841")
def test_installing_external_with_compilers_directly(
    compiler_str, expected, not_expected, mutable_config, mock_packages, tmp_path: pathlib.Path
):
    """Tests that version constraints are taken into account for compiler annotations
    on externals
    """
    spec_str = f"libelf@0.8.12 %{compiler_str}"
    packages_yaml = syaml.load_config(
        f"""
packages:
  libelf:
    buildable: false
    externals:
    - spec: {spec_str}
      prefix: {tmp_path / "libelf"}
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    s = spack.concretize.concretize_one(spec_str)

    assert s.external
    assert all(s.satisfies(c) for c in expected)
    assert all(not s.satisfies(c) for c in not_expected)


@pytest.mark.regression("49841")
def test_using_externals_with_compilers(mutable_config, mock_packages, tmp_path: pathlib.Path):
    """Tests that version constraints are taken into account for compiler annotations
    on externals, even imposed as transitive deps.
    """
    packages_yaml = syaml.load_config(
        f"""
packages:
  libelf:
    buildable: false
    externals:
    - spec: libelf@0.8.12 %gcc@10
      prefix: {tmp_path / "libelf"}
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    with pytest.raises(spack.error.SpackError):
        spack.concretize.concretize_one("dyninst%gcc@10.2.1 ^libelf@0.8.12 %gcc@:9")

    s = spack.concretize.concretize_one("dyninst%gcc@10.2.1 ^libelf@0.8.12 %gcc@10:")

    libelf = s["libelf"]
    assert libelf.external and libelf.satisfies("%gcc")


@pytest.mark.regression("50161")
def test_installed_compiler_and_better_external(install_mockery, mutable_config: Configuration):
    """Tests that we always prefer a higher-priority external compiler, when we have a
    lower-priority compiler installed, and we try to concretize a spec without specifying
    the compiler dependency.
    """
    pkg_b = spack.concretize.concretize_one(spack.spec.Spec("pkg-b %clang"))
    PackageInstaller([pkg_b.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", False):
        pkg_a = spack.concretize.concretize_one("pkg-a")
        assert pkg_a["c"].satisfies("gcc@10"), pkg_a.tree()
        assert pkg_a["pkg-b"]["c"].satisfies("gcc@10")

    with mutable_config.override("concretizer:reuse", False):
        mpileaks = spack.concretize.concretize_one("mpileaks")
        assert mpileaks.satisfies("%gcc@10")


@pytest.mark.regression("50006")
def test_concrete_multi_valued_variants_in_externals(
    mutable_config, mock_packages, tmp_path: pathlib.Path
):
    """Tests that concrete multivalued variants in externals cannot be extended with additional
    values when concretizing.
    """
    packages_yaml = syaml.load_config(
        f"""
packages:
  gcc:
    buildable: false
    externals:
    - spec: gcc@12.1.0 languages:='c,c++'
      prefix: {tmp_path / "gcc-12"}
      extra_attributes:
          compilers:
            c: {tmp_path / "gcc-12"}/bin/gcc
            cxx: {tmp_path / "gcc-12"}/bin/g++

    - spec: gcc@14.1.0 languages:=fortran
      prefix: {tmp_path / "gcc-14"}
      extra_attributes:
        compilers:
            fortran: {tmp_path / "gcc-14"}/bin/gfortran
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("pkg-b %gcc@14")

    s = spack.concretize.concretize_one("pkg-b %gcc")
    assert s["c"].satisfies("gcc@12.1.0"), s.tree()
    assert s["c"].external
    assert s["c"].satisfies("languages=c,c++") and not s["c"].satisfies("languages=fortran")


def test_concrete_multi_valued_in_input_specs(config, mock_packages):
    """Tests that we can use := to specify exactly multivalued variants in input specs."""
    s = spack.concretize.concretize_one("gcc languages:=fortran")
    assert not s.external and s["c"].external
    assert s.satisfies("languages:=fortran")
    assert not s.satisfies("languages=c") and not s.satisfies("languages=c++")


def test_concrete_multi_valued_variants_in_requirements(mutable_config, mock_packages):
    """Tests that concrete multivalued variants can be imposed by requirements."""
    packages_yaml = syaml.load_config(
        """
packages:
  pkg-a:
    require:
    - libs:=static
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("pkg-a libs=shared")
        spack.concretize.concretize_one("pkg-a libs=shared,static")

    s = spack.concretize.concretize_one("pkg-a")
    assert s.satisfies("libs:=static")
    assert not s.satisfies("libs=shared")


def test_concrete_multi_valued_variants_in_depends_on(config, mock_packages):
    """Tests the use of := in depends_on directives"""
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("gmt-concrete-mv-dependency ^mvdefaults foo:=c")
        spack.concretize.concretize_one("gmt-concrete-mv-dependency ^mvdefaults foo:=a,c")
        spack.concretize.concretize_one("gmt-concrete-mv-dependency ^mvdefaults foo:=b,c")

    s = spack.concretize.concretize_one("gmt-concrete-mv-dependency")
    assert s.satisfies("^mvdefaults foo:=a,b"), s.tree()
    assert not s.satisfies("^mvdefaults foo=c")


def test_concrete_multi_valued_variants_when_args(config, mock_packages):
    """Tests the use of := in conflicts and when= arguments"""
    # Check conflicts("foo:=a,b", when="@0.9")
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("mvdefaults@0.9 foo:=a,b")

    for c in ("foo:=a", "foo:=a,b,c", "foo:=a,c", "foo:=b,c"):
        s = spack.concretize.concretize_one(f"mvdefaults@0.9 {c}")
        assert s.satisfies(c)

    # Check depends_on("pkg-b", when="foo:=b,c")
    s = spack.concretize.concretize_one("mvdefaults foo:=b,c")
    assert s.satisfies("^pkg-b")

    for c in ("foo:=a", "foo:=a,b,c", "foo:=a,b", "foo:=a,c"):
        s = spack.concretize.concretize_one(f"mvdefaults {c}")
        assert not s.satisfies("^pkg-b")


@pytest.mark.usefixtures("mock_packages")
@pytest.mark.parametrize(
    "constraint_in_yaml,unsat_request,sat_request",
    [
        # Arch parts
        pytest.param(
            "target=x86_64",
            "target=core2",
            "target=x86_64",
            marks=pytest.mark.skipif(
                platform.machine() != "x86_64", reason="only valid for x86_64"
            ),
        ),
        pytest.param(
            "target=core2",
            "target=x86_64",
            "target=core2",
            marks=pytest.mark.skipif(
                platform.machine() != "x86_64", reason="only valid for x86_64"
            ),
        ),
        ("os=debian6", "os=redhat6", "os=debian6"),
        ("platform=test", "platform=linux", "platform=test"),
        # Variants
        ("~lld", "+lld", "~lld"),
        ("+lld", "~lld", "+lld"),
    ],
)
def test_spec_parts_on_fresh_compilers(
    constraint_in_yaml, unsat_request, sat_request, mutable_config, tmp_path: pathlib.Path
):
    """Tests that spec parts like targets and variants in `%<package> target=<target> <variants>`
    are associated with `package` for `%` just as they would be for `^`, when we concretize
    without reusing.
    """
    packages_yaml = syaml.load_config(
        f"""
    packages:
      llvm::
        buildable: false
        externals:
        - spec: "llvm@20 +clang {constraint_in_yaml}"
          prefix: {tmp_path / "llvm-20"}
    """
    )
    mutable_config.set("packages", packages_yaml["packages"])

    # Check the abstract spec is formed correctly
    abstract_spec = Spec(f"pkg-a %llvm@20 +clang {unsat_request}")
    assert abstract_spec["llvm"].satisfies(f"@20 +clang {unsat_request}")

    # Check that we can't concretize the spec, since llvm is not buildable
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one(abstract_spec)

    # Check we can instead concretize if we use the correct constraint
    s = spack.concretize.concretize_one(f"pkg-a %llvm@20 +clang {sat_request}")
    assert s["c"].external and s["c"].satisfies(f"@20 +clang {sat_request}")


@pytest.mark.usefixtures("mock_packages", "mutable_database")
@pytest.mark.parametrize(
    "constraint_in_yaml,unsat_request,sat_request",
    [
        # Arch parts
        pytest.param(
            "target=x86_64",
            "target=core2",
            "target=x86_64",
            marks=pytest.mark.skipif(
                platform.machine() != "x86_64", reason="only valid for x86_64"
            ),
        ),
        pytest.param(
            "target=core2",
            "target=x86_64",
            "target=core2",
            marks=pytest.mark.skipif(
                platform.machine() != "x86_64", reason="only valid for x86_64"
            ),
        ),
        ("os=debian6", "os=redhat6", "os=debian6"),
        ("platform=test", "platform=linux", "platform=test"),
        # Variants
        ("~lld", "+lld", "~lld"),
        ("+lld", "~lld", "+lld"),
    ],
)
def test_spec_parts_on_reused_compilers(
    constraint_in_yaml,
    unsat_request,
    sat_request,
    mutable_config: Configuration,
    tmp_path: pathlib.Path,
):
    """Tests that requests of the form <package>%<compiler> <requests> are considered for reused
    specs, even though build dependency are not part of the ASP problem.
    """
    packages_yaml = syaml.load_config(
        f"""
    packages:
      c:
        require: llvm
      cxx:
        require: llvm
      llvm::
        buildable: false
        externals:
        - spec: "llvm+clang@20 {constraint_in_yaml}"
          prefix: {tmp_path / "llvm-20"}
      mpileaks:
        buildable: true
    """
    )
    mutable_config.set("packages", packages_yaml["packages"])

    # Install the spec
    installed_spec = spack.concretize.concretize_one(f"mpileaks %llvm@20 {sat_request}")
    PackageInstaller([installed_spec.package], fake=True, explicit=True).install()

    # Make mpileaks not buildable
    mutable_config.set("packages:mpileaks:buildable", False)

    # Check we can't concretize with the unsat request...
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one(f"mpileaks %llvm@20 {unsat_request}")

    # ...but we can with the original constraint
    with mutable_config.override("concretizer:reuse", True):
        s = spack.concretize.concretize_one(f"mpileaks %llvm@20 {sat_request}")

    assert s.dag_hash() == installed_spec.dag_hash()


def test_use_compiler_by_hash(mock_packages, mutable_database, mutable_config: Configuration):
    """Tests that we can reuse an installed compiler specifying its hash"""
    installed_spec = spack.concretize.concretize_one("gcc@14.0")
    PackageInstaller([installed_spec.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", True):
        s = spack.concretize.concretize_one(f"mpileaks %gcc/{installed_spec.dag_hash()}")

    assert s["c"].dag_hash() == installed_spec.dag_hash()


@pytest.mark.parametrize(
    "spec_str,expected,not_expected",
    [
        # Simple build requirement on gcc, as a provider for c
        (
            "mpileaks %gcc",
            ["%[deptypes=build] gcc"],
            ["%[deptypes=link] gcc", "%[deptypes=run] gcc"],
        ),
        # Require mpich as a direct dependency of mpileaks
        (
            "mpileaks %[deptypes=link] mpich",
            ["%[deptypes=build,link] mpich", "^callpath%[deptypes=build,link] mpich"],
            ["%[deptypes=run] mpich"],
        ),
        (
            "mpileaks %[deptypes=link] mpich+debug",  # non-default variant
            ["%[deptypes=build,link] mpich+debug"],
            ["% mpich~debug"],
        ),
        # Require mpich as a direct dependency of two nodes, with compatible constraints
        (
            "mpileaks %mpich+debug ^callpath %mpich@3.0.3",  # non-default variant
            [
                "%[deptypes=build,link] mpich@3.0.3+debug",
                "^callpath %[deptypes=build,link] mpich@3.0.3+debug",
            ],
            ["%mpich~debug"],
        ),
        # Package that has a conditional link dependency on a compiler
        ("emacs +native", ["%[virtuals=c deptypes=build,link] gcc"], []),
        ("emacs +native %gcc", ["%[virtuals=c deptypes=build,link] gcc"], []),
        ("emacs +native %[virtuals=c] gcc", ["%[virtuals=c deptypes=build,link] gcc"], []),
        # Package that depends on llvm as a library and also needs C and C++ compilers
        (
            "llvm-client",
            ["%[virtuals=c,cxx deptypes=build] gcc", "%[deptypes=build,link] llvm"],
            ["%c=llvm"],
        ),
        (
            "llvm-client %c,cxx=gcc",
            ["%[virtuals=c,cxx deptypes=build] gcc", "%[deptypes=build,link] llvm"],
            ["%c=llvm"],
        ),
        ("llvm-client %c,cxx=llvm", ["%[virtuals=c,cxx deptypes=build,link] llvm"], ["%gcc"]),
    ],
)
def test_specifying_direct_dependencies(spec_str, expected, not_expected, config, mock_packages):
    """Tests solving % in different scenarios, either for runtime or buildtime dependencies."""
    concrete_spec = spack.concretize.concretize_one(spec_str)

    for c in expected:
        assert concrete_spec.satisfies(c)

    for c in not_expected:
        assert not concrete_spec.satisfies(c)


@pytest.mark.parametrize(
    "spec_str,conditional_spec,expected",
    [
        # Abstract spec is False, cause the set of possible solutions in the rhs is smaller
        ("mpich", "%[when=+debug] llvm", (False, True)),
        # Abstract spec is True, since we know the condition never applies
        ("mpich~debug", "%[when=+debug] llvm", (True, True)),
        # In this case we know the condition applies
        ("mpich+debug", "%[when=+debug] llvm", (False, False)),
        ("mpich+debug %llvm+clang", "%[when=+debug] llvm", (True, True)),
        ("mpich+debug", "%[when=+debug] gcc", (False, True)),
        # Conditional specs on the lhs
        ("mpich %[when=+debug] gcc", "mpich %gcc", (False, True)),
        ("mpich %[when=+debug] gcc", "mpich %llvm", (False, False)),
        ("mpich %[when=+debug] gcc", "mpich %[when=+debug] gcc", (True, True)),
        ("mpileaks ^[when=+opt] callpath@0.9", "mpileaks ^callpath@1.0", (False, True)),
        ("mpileaks ^[when=+opt] callpath@1.0", "mpileaks ^callpath@1.0", (False, True)),
        ("mpileaks ^[when=+opt] callpath@1.0", "mpileaks ^[when=+opt] callpath@1.0", (True, True)),
        # Conditional specs on both sides
        (
            "mpileaks ^[when=+opt] callpath@1.0",
            "mpileaks ^[when=+opt+debug] callpath@1.0",
            (True, True),
        ),
        (
            "mpileaks ^[when=+opt+debug] callpath@1.0",
            "mpileaks ^[when=+opt] callpath@1.0",
            (False, True),
        ),
        (
            "mpileaks ^[when=+opt] callpath@1.0",
            "mpileaks ^[when=~debug] callpath@1.0",
            (False, True),
        ),
        # Different conditional specs associated with different nodes in the DAG, where one does
        # not apply since the condition is not met
        (
            "mpileaks %[when='%mpi' virtuals=mpi] zmpi ^libelf %[when='%mpi' virtuals=mpi] mpich",
            "mpileaks %[virtuals=mpi] zmpi",
            (False, True),
        ),
        (
            "mpileaks %[when='%mpi' virtuals=mpi] mpich ^libelf %[when='%mpi' virtuals=mpi] zmpi",
            "mpileaks %[virtuals=mpi] mpich",
            (False, True),
        ),
    ],
)
def test_satisfies_conditional_spec(spec_str, conditional_spec, expected, config, mock_packages):
    """Tests satisfies semantic when testing an abstract spec and its concretized counterpart
    with a conditional spec.
    """
    abstract_spec = Spec(spec_str)
    concrete_spec = spack.concretize.concretize_one(spec_str)
    expected_abstract, expected_concrete = expected

    assert abstract_spec.satisfies(conditional_spec) is expected_abstract
    assert concrete_spec.satisfies(conditional_spec) is expected_concrete
    assert concrete_spec.satisfies(abstract_spec)


@pytest.mark.not_on_windows("Tests use linux paths")
@pytest.mark.regression("51001")
def test_selecting_externals_with_compilers_as_root(mutable_config, mock_packages):
    """Tests that we can select externals that have a compiler in their spec, even when
    they are root.
    """
    packages_yaml = syaml.load_config(
        """
packages:
  gcc::
    externals:
    - spec: "gcc@9.4.0 languages='c,c++'"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
  llvm::
    buildable: false
    externals:
    - spec: "llvm@20 +clang"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
  mpich:
    buildable: false
    externals:
    - spec: "mpich@3.4.3 %gcc"
      prefix: /path/mpich/gcc
    - spec: "mpich@3.4.3 %clang"
      prefix: /path/mpich/clang
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    # Select mpich as the root spec
    s = spack.concretize.concretize_one("mpich %clang")
    assert s.external
    assert s.prefix == "/path/mpich/clang"

    s = spack.concretize.concretize_one("mpich %gcc")
    assert s.external
    assert s.prefix == "/path/mpich/gcc"

    # Select mpich as a dependency
    s = spack.concretize.concretize_one("mpileaks ^mpi=mpich %clang")
    assert s["mpi"].external
    assert s["mpi"].prefix == "/path/mpich/clang"

    s = spack.concretize.concretize_one("mpileaks ^mpi=mpich %gcc")
    assert s["mpi"].external
    assert s["mpi"].prefix == "/path/mpich/gcc"


@pytest.mark.not_on_windows("Tests use linux paths")
@pytest.mark.regression("51001")
@pytest.mark.parametrize(
    "external_compiler,spec_str", [("gcc@8", "mpich %gcc@8.4"), ("gcc@8.4.0", "mpich %gcc@8")]
)
def test_selecting_externals_with_compilers_and_versions(
    external_compiler, spec_str, mutable_config, mock_packages
):
    """Tests different scenarios of having a compiler specified with a version constraint, either
    in the input spec or in the external spec.
    """
    packages_yaml = syaml.load_config(
        f"""
packages:
  gcc:
    externals:
    - spec: "gcc@8.4.0 languages='c,c++'"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
  mpich:
    buildable: false
    externals:
    - spec: "mpich@3.4.3 %{external_compiler}"
      prefix: /path/mpich/gcc
    - spec: "mpich@3.4.3 %clang"
      prefix: /path/mpich/clang
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    s = spack.concretize.concretize_one(spec_str)
    assert s.external
    assert s.prefix == "/path/mpich/gcc"


@pytest.mark.regression("51001")
@pytest.mark.parametrize(
    "external_compiler,spec_str,error_match",
    [
        # Compiler is underspecified
        ("gcc", "mpich %gcc", "there are multiple external specs"),
        ("gcc@9", "mpich %gcc", "there are multiple external specs"),
        # Compiler does not exist
        ("%oneapi", "mpich %gcc@8", "there is no"),
    ],
)
def test_errors_when_specifying_externals_with_compilers(
    external_compiler, spec_str, error_match, mutable_config, mock_packages
):
    """Tests different errors that can occur in an external spec with a compiler specified."""
    packages_yaml = syaml.load_config(
        f"""
packages:
  mpich:
    buildable: false
    externals:
    - spec: "mpich@3.4.3 %{external_compiler}"
      prefix: /path/mpich/gcc
    - spec: "mpich@3.4.3 %clang"
      prefix: /path/mpich/clang
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    with pytest.raises(ExternalDependencyError, match=error_match):
        _ = spack.concretize.concretize_one(spec_str)


@pytest.mark.regression("51146,51067")
def test_caret_in_input_cannot_set_transitive_build_dependencies(config, mock_packages):
    """Tests that a caret in the input spec does not set transitive build dependencies, and errors
    with an appropriate message.
    """
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError, match="transitive 'link' or"):
        _ = spack.concretize.concretize_one("multivalue-variant ^gmake")


@pytest.mark.regression("51167")
@pytest.mark.require_provenance
def test_commit_variant_enters_the_hash(mutable_config, mock_packages, monkeypatch):
    """Tests that an implicit commit variant, obtained from resolving the commit sha of a branch,
    enters the hash of the spec.
    """

    first_call = True

    def _mock_resolve(spec) -> None:
        if first_call:
            spec.variants["commit"] = vt.SingleValuedVariant("commit", f"{'b' * 40}")
            return

        spec.variants["commit"] = vt.SingleValuedVariant("commit", f"{'a' * 40}")

    monkeypatch.setattr(spack.package_base.PackageBase, "_resolve_git_provenance", _mock_resolve)

    before = spack.concretize.concretize_one("git-ref-package@develop")
    first_call = False
    after = spack.concretize.concretize_one("git-ref-package@develop")

    assert before.package.needs_commit(before.version)
    assert before.satisfies(f"commit={'b' * 40}")
    assert after.satisfies(f"commit={'a' * 40}")
    assert before.dag_hash() != after.dag_hash()


@pytest.mark.regression("51180")
def test_reuse_with_mixed_compilers(mutable_config: Configuration, mock_packages):
    """Tests that potentially reusing a spec with a mixed compiler set, will not interfere
    with a request on one of the languages for the same package.
    """
    packages_yaml = syaml.load_config(
        """
packages:
  gcc:
    externals:
    - spec: "gcc@15.1 languages='c,c++,fortran'"
      prefix: /path1
      extra_attributes:
        compilers:
          c: /path1/bin/gcc
          cxx: /path1/bin/g++
          fortran: /path1/bin/gfortran
  llvm:
    externals:
    - spec: "llvm@20 +flang+clang"
      prefix: /path2
      extra_attributes:
        compilers:
          c: /path2/bin/clang
          cxx: /path2/bin/clang++
          fortran: /path2/bin/flang
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    s = spack.concretize.concretize_one("openblas %c=gcc %fortran=llvm")
    reusable_specs = list(s.traverse(root=True))

    root_specs = [Spec("openblas %fortran=gcc")]

    with mutable_config.override("concretizer:reuse", True):
        solver = spack.solver.asp.Solver(context=spack.context.default())
        setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
        result, _, _ = solver.driver.solve(setup, root_specs, reuse=reusable_specs)

    assert len(result.specs) == 1
    r = result.specs[0]
    assert r.satisfies("openblas %fortran=gcc")
    assert r.dag_hash() != s.dag_hash()


@pytest.mark.regression("51224")
def test_when_possible_above_all(mutable_config, mock_packages):
    """Tests that the criterion to solve as many specs as possible is above all other criteria."""
    specs = [Spec("pkg-a"), Spec("pkg-b")]
    solver = spack.solver.asp.Solver(context=spack.context.default())

    for result in solver.solve_in_rounds(specs):
        criteria = sorted(result.criteria, reverse=True)
        assert criteria[0].name == "number of input specs not concretized"


@pytest.mark.parametrize(
    "spec,reused_dep",
    [
        # fresh solves
        ("hdf5", None),
        ("hdf5^zmpi", None),
        ("mpileaks ~debug ^[when=+debug] zmpi", None),
        ("zmpi", None),
        ("pkg-with-zlib-dep", None),
        ("hypre^openblas-with-lapack", None),
        ("pkg-a cflags=-O2", None),
        # simple link dep reuse
        ("pkg-with-zlib-dep", "zlib"),
        # self reuse, no compiler-wrapper
        ("zlib", "zlib"),
        # self reuse, with compiler-wrapper
        ("hdf5", "hdf5"),
        ("zmpi", "zmpi"),
        # reuse deps with compiler-wrapper
        ("hdf5^zmpi", "zmpi"),
        ("hypre^openblas-with-lapack", "openblas-with-lapack"),
    ],
)
def test_concretization_cache_roundtrip(
    spec,
    reused_dep,
    mock_packages,
    use_concretization_cache,
    monkeypatch,
    mutable_config: Configuration,
    request,
):
    """Tests whether we can write the results of a clingo solve to the cache
    and load the same spec request from the cache to produce identical specs"""

    assert mutable_config.get("concretizer:concretization_cache:enable")

    # when reusing, install the requested dependency and enable reuse for the solve
    if reused_dep:
        request.getfixturevalue("install_mockery")
        dep = spack.concretize.concretize_one(reused_dep)
        PackageInstaller([dep.package], fake=True, explicit=True).install()
        mutable_config.set("concretizer:reuse", True)

    # run one standard concretization to populate the cache and the setup method
    # memoization
    h = spack.concretize.concretize_one(spec)

    # ASP output should be stable, concretizing the same spec
    # should have the same problem output
    # assert that we're not storing any new cache entries
    def _ensure_no_store(self, problem: str, result, statistics, test=False):
        # always throw, we never want to reach this code path
        assert False, "Concretization cache hit expected"

    # Assert that we're actually hitting the cache
    cache_fetch = spack.solver.asp.ConcretizationCache.fetch

    def _ensure_cache_hits(self, problem: str):
        result, statistics = cache_fetch(self, problem)
        assert result, "Expected successful concretization cache hit"
        assert statistics, "Expected statistics to be non null on cache hit"
        return result, statistics

    monkeypatch.setattr(spack.solver.asp.ConcretizationCache, "store", _ensure_no_store)
    monkeypatch.setattr(spack.solver.asp.ConcretizationCache, "fetch", _ensure_cache_hits)

    # ensure subsequent concretizations of the same spec produce the same spec
    # object
    for _ in range(3):
        hdf5 = spack.concretize.concretize_one(spec)

        assert h.to_json(pretty=True) == hdf5.to_json(pretty=True)
        assert h == hdf5


def test_concretization_cache_roundtrip_result(use_concretization_cache):
    """Ensure the concretization cache doesn't change Solver Result objects."""
    specs = [Spec("hdf5")]
    solver = spack.solver.asp.Solver(context=spack.context.default())

    result1 = solver.solve(specs)
    result2 = solver.solve(specs)

    assert result1 == result2


def test_concretization_cache_reapplies_patches_on_hit(
    mock_packages, use_concretization_cache, monkeypatch
):
    """Tests that adding a patch to a recipe is taken into account when we hit the cache.

    Patches are not part of the ASP facts, so adding a patch to a recipe does not change the cache
    key. This ensures we do post-processing of solve output correctly after a cache hit.
    """
    EXTRA_SHA256 = "a" * 64  # synthetic sha256 simulating a newly added patch

    # First solve: populate the cache. patch@1.0 has foo.patch and baz.patch.
    spec1 = spack.concretize.concretize_one("patch@1.0")
    assert "patches" in spec1.variants
    initial_sha256s = frozenset(spec1.variants["patches"].value)

    # Simulate a recipe change: wrap _inject_patches_variant to inject an extra sha256,
    # as if a new patch directive had been added to the package.
    original_inject = spack.spec._inject_patches_variant

    def inject_with_new_patch(root, *, repo):
        original_inject(root, repo=repo)
        for s in root.traverse():
            if s.name == "patch" and not s.concrete and "patches" in s.variants:
                existing = list(s.variants["patches"].value)
                s.variants["patches"].set(*existing, EXTRA_SHA256)
                break

    monkeypatch.setattr(spack.spec, "_inject_patches_variant", inject_with_new_patch)

    # The cache key has not changed (patches are not in ASP facts), so the second
    # solve must hit the cache without running clingo again.
    def _assert_no_store(self, problem, result, statistics, test=False):
        raise AssertionError("Cache should be hit, not re-solved and stored")

    monkeypatch.setattr(spack.solver.asp.ConcretizationCache, "store", _assert_no_store)

    # Second solve: cache hit + post_process_concretization_result re-runs.
    spec2 = spack.concretize.concretize_one("patch@1.0")

    assert "patches" in spec2.variants
    new_sha256s = frozenset(spec2.variants["patches"].value)

    # The new patch must appear (post_process_concretization_result re-ran on hit).
    assert EXTRA_SHA256 in new_sha256s, "Expected the new patch to be injected on a cache hit"
    # The original patches are still present.
    assert initial_sha256s <= new_sha256s


@pytest.mark.parametrize(
    "spec_str,expected",
    [
        ("patch-when-dependency %gcc@10.2.1 ^mpich@1.0", {"fix.patch"}),
        ("patch-when-dependency %gcc@10.2.1 ^mpich@3.0.4", {"fix.patch", "fix-mpi.patch"}),
    ],
)
def test_patch_condition_on_dependency(spec_str, expected, use_concretization_cache):
    """A patch with a condition on a direct dependency (``%gcc@10:``) or a provided virtual
    (``^mpi@2:``) is applied both on a fresh solve and on a cache hit, where specs are rebuilt
    from serialized solver output."""
    for _ in range(2):
        spec = spack.concretize.concretize_one(spec_str)
        assert {p.relative_path for p in spec.patches} == expected
        # concrete specs record every edge without the direct flag
        assert not any(e.direct for s in spec.traverse() for e in s.edges_to_dependencies())


def test_concretization_cache_count_cleanup(
    use_concretization_cache, mutable_config: Configuration
):
    """Tests to ensure we are cleaning the cache when we should be respective to the
    number of entries allowed in the cache"""
    conc_cache_dir = use_concretization_cache / f"v{spack.solver.asp.ConcretizationCache.VERSION}"
    conc_cache_dir.mkdir(parents=True)

    mutable_config.set("concretizer:concretization_cache:entry_limit", 1000)

    def names():
        return {
            x.name
            for x in conc_cache_dir.iterdir()
            if (not x.is_dir() and not x.name.startswith("."))
        }

    assert len(names()) == 0

    for i in range(1000):
        name = spack.util.hash.b32_hash(f"mock_cache_file_{i}")
        mock_cache_file = conc_cache_dir / name
        mock_cache_file.touch()

    before = names()
    assert len(before) == 1000

    # cleanup should be run after the 1,001st execution
    spack.concretize.concretize_one("hdf5")

    # ensure that half the elements were removed and that one more was created
    after = names()
    assert len(after) == 501
    assert len(after - before) == 1  # one additional hash added by 1001st concretization


_EMPTY_ANSWER = spack.solver.result.Answer(cost=[], attrs=[], opt_priority=[], nmodels=0)


def _gzip_json(obj) -> bytes:
    return gzip.compress(json.dumps(obj).encode())


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda data: data[: len(data) // 2],  # EOFError: truncated deflate stream
        lambda data: data[:10] + b"\xde\xad\xbe\xef" * 4,  # zlib.error: invalid deflate data
        lambda data: gzip.compress(b"\xff\xfe\x80\x81"),  # UnicodeDecodeError: not utf-8
        lambda data: b"not gzip at all",  # BadGzipFile: bad magic number
        lambda data: gzip.compress(b"not json{{{"),  # JSONDecodeError: invalid json
        lambda data: _gzip_json({"_meta": {"version": -1}}),  # unsupported entry version
        lambda data: _gzip_json(  # valid version but malformed answer
            {
                "_meta": {"version": spack.solver.asp.ConcretizationCache.VERSION},
                "answer": {"not": "valid"},
            }
        ),
    ],
    ids=[
        "truncated",
        "bad-deflate",
        "not-utf8",
        "bad-magic",
        "bad-json",
        "bad-version",
        "bad-answer-data",
    ],
)
def test_concretization_cache_removes_corrupt_entries(use_concretization_cache, corrupt):
    """A corrupt concretization cache entry is a cache miss and the entry is deleted."""
    cache = spack.solver.asp.ConcretizationCache(str(use_concretization_cache))
    problem = "corrupt entry test"
    cache.store(problem, _EMPTY_ANSWER, statistics=[])
    cache_path = cache._cache_path_from_problem(problem)
    cache_path.write_bytes(corrupt(cache_path.read_bytes()))

    assert cache.fetch(problem) == (None, None)
    assert not cache_path.exists()


def test_concretization_cache_asp_canonicalization():
    """Canonicalization strips empty lines"""
    input = """\
% ID of the nodes in the "root" link-run sub-DAG
#const min_dupe_id = 0.

% Allow clingo to create nodes
{ attr("node", node(0..X-1, Package))         } :- max_dupes(Package, X), not virtual(Package).
{ attr("virtual_node", node(0..X-1, Package)) } :- max_dupes(Package, X), virtual(Package).
"""
    output = """\
% ID of the nodes in the "root" link-run sub-DAG
#const min_dupe_id = 0.
% Allow clingo to create nodes
{ attr("node", node(0..X-1, Package))         } :- max_dupes(Package, X), not virtual(Package).
{ attr("virtual_node", node(0..X-1, Package)) } :- max_dupes(Package, X), virtual(Package).
"""
    assert spack.solver.asp._strip_asp_problem(input.splitlines()) == output.splitlines()


@pytest.mark.parametrize(
    "node_completion,expected,not_expected",
    [
        ("architecture_only", ["+clang", "~flang", "platform=test"], ["lld=*"]),
        (
            "default_variants",
            ["+clang", "~flang", "+lld", "platform=test"],
            ["~clang", "+flang", "~lld"],
        ),
    ],
)
def test_external_node_completion_from_config(
    node_completion, expected, not_expected, mutable_config, mock_packages
):
    """Tests the different options for external node completion in the configuration file."""
    mutable_config.set("concretizer:externals:completion", node_completion)

    s = spack.concretize.concretize_one("llvm")

    assert s.external
    assert all(s.satisfies(c) for c in expected)
    assert all(not s.satisfies(c) for c in not_expected)


@pytest.mark.parametrize(
    "spec_str,packages_yaml,expected",
    [
        (
            "mpileaks",
            """
packages:
  mpileaks:
    externals:
    - spec: "mpileaks@2.3~debug+opt"
      prefix: /user/path
      dependencies:
      - id: callpath_id
        deptypes: link
      - id: mpich_id
        deptypes:
        - "build"
        - "link"
        virtuals: "mpi"
  callpath:
    externals:
    - spec: "callpath@1.0"
      prefix: /user/path
      id: callpath_id
      dependencies:
      - id: mpich_id
        deptypes:
        - "build"
        - "link"
        virtuals: "mpi"
  mpich:
    externals:
    - spec: "mpich@3.0.4"
      prefix: /user/path
      id: mpich_id
""",
            [
                "%mpi=mpich@3.0.4",
                "^callpath %mpi=mpich@3.0.4",
                "%[deptypes=link] callpath",
                "%[deptypes=build,link] mpich",
            ],
        ),
        # Same, but using `spec:` instead of `id:` for dependencies
        (
            "mpileaks",
            """
packages:
  mpileaks:
    externals:
    - spec: "mpileaks@2.3~debug+opt"
      prefix: /user/path
      dependencies:
      - spec: callpath
        deptypes: link
      - spec: mpich
        virtuals: "mpi"
  callpath:
    externals:
    - spec: "callpath@1.0"
      prefix: /user/path
      dependencies:
      - spec: mpich
        virtuals: "mpi"
  mpich:
    externals:
    - spec: "mpich@3.0.4"
      prefix: /user/path
""",
            [
                "%mpi=mpich@3.0.4",
                "^callpath %mpi=mpich@3.0.4",
                "%[deptypes=link] callpath",
                "%[deptypes=build,link] mpich",
            ],
        ),
    ],
)
def test_external_specs_with_dependencies(
    spec_str, packages_yaml, expected, mutable_config, mock_packages
):
    """Tests that we can reconstruct external specs with dependencies."""
    configuration = syaml.load_config(packages_yaml)
    mutable_config.set("packages", configuration["packages"])
    s = spack.concretize.concretize_one(spec_str)
    assert all(node.external for node in s.traverse())
    assert all(s.satisfies(c) for c in expected)


@pytest.mark.parametrize(
    "default_target,expected",
    [
        # Specific target requested
        ("x86_64_v3", ["callpath target=x86_64_v3", "^mpich target=x86_64_v3"]),
        # With ranges, be conservative by default
        (":x86_64_v3", ["callpath target=x86_64", "^mpich target=x86_64"]),
        ("x86_64:x86_64_v3", ["callpath target=x86_64", "^mpich target=x86_64"]),
        ("x86_64:", ["callpath target=x86_64", "^mpich target=x86_64"]),
    ],
)
@pytest.mark.skipif(
    spack.vendor.archspec.cpu.host().family != "x86_64", reason="test data for x86_64"
)
def test_target_requirements(default_target, expected, mutable_config, mock_packages):
    """Tests different scenarios where targets might be constrained by configuration and are not
    specified in external specs
    """
    configuration = syaml.load_config(
        f"""
packages:
  all:
    require:
    - "target={default_target}"
  callpath:
    buildable: false
    externals:
    - spec: "callpath@1.0"
      prefix: /user/path
      id: callpath_id
      dependencies:
      - id: mpich_id
        deptypes:
        - "build"
        - "link"
        virtuals: "mpi"
  mpich:
    externals:
    - spec: "mpich@3.0.4"
      prefix: /user/path
      id: mpich_id
"""
    )
    mutable_config.set("packages", configuration["packages"])
    s = spack.concretize.concretize_one("callpath")
    assert s.external
    assert all(s.satisfies(x) for x in expected), s.tree()


@pytest.mark.parametrize(
    "spec_str,inline,yaml",
    [
        (
            "cmake-client",
            """
packages:
  cmake-client:
    externals:
    - spec: cmake-client@1.0 %cmake
      prefix: /mock
  cmake:
    externals:
    - spec: cmake@3.23.0
      prefix: /mock
""",
            """
packages:
  cmake-client:
    externals:
    - spec: cmake-client@1.0
      prefix: /mock
      dependencies:
      - spec: cmake
  cmake:
    externals:
    - spec: cmake@3.23.0
      prefix: /mock
""",
        ),
        (
            "mpileaks",
            """
packages:
  mpileaks:
    externals:
    - spec: "mpileaks@2.3~debug+opt %mpi=mpich %[deptypes=link] callpath"
      prefix: /user/path
  callpath:
    externals:
    - spec: "callpath@1.0 %mpi=mpich"
      prefix: /user/path
  mpich:
    externals:
    - spec: "mpich@3.0.4"
      prefix: /user/path
""",
            """
packages:
  mpileaks:
    externals:
    - spec: "mpileaks@2.3~debug+opt"
      prefix: /user/path
      dependencies:
      - spec: callpath
        deptypes: link
      - spec: mpich
        virtuals: "mpi"
  callpath:
    externals:
    - spec: "callpath@1.0"
      prefix: /user/path
      dependencies:
      - spec: mpich
        virtuals: "mpi"
  mpich:
    externals:
    - spec: "mpich@3.0.4"
      prefix: /user/path
""",
        ),
    ],
)
def test_external_inline_equivalent_to_yaml(spec_str, inline, yaml, mutable_config, mock_packages):
    """Tests that the inline syntax for external specs is equivalent to the YAML syntax."""
    configuration = syaml.load_config(inline)
    mutable_config.set("packages", configuration["packages"])
    inline_spec = spack.concretize.concretize_one(spec_str)

    configuration = syaml.load_config(yaml)
    mutable_config.set("packages", configuration["packages"])
    yaml_spec = spack.concretize.concretize_one(spec_str)

    assert inline_spec == yaml_spec


@pytest.mark.regression("51556")
def test_reusing_gcc_same_version_different_libcs(monkeypatch, mutable_config, mock_packages):
    """Tests that Spack can solve for specs when it reuses 2 GCCs at the same version,
    but injecting different libcs.
    """
    packages_yaml = syaml.load_config(
        """
packages:
  gcc:
    externals:
    - spec: "gcc@12.3.0 languages='c,c++,fortran' os=debian6"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
          fortran: /path/bin/gfortran
    - spec: "gcc@12.3.0 languages='c,c++,fortran' os=redhat6"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
          fortran: /path/bin/gfortran
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])
    mutable_config.set("concretizer:reuse", True)

    def _mock_libc(self):
        if self.spec.satisfies("os=debian6"):
            return spack.spec.Spec("glibc@=2.31", external_path="/rocky9/path")
        return spack.spec.Spec("glibc@=2.28", external_path="/rocky8/path")

    monkeypatch.setattr(
        spack.compilers.libraries.CompilerPropertyDetector, "default_libc", _mock_libc
    )

    # This should not raise
    mpileaks = spack.concretize.concretize_one("mpileaks %c=gcc@12")

    assert mpileaks.satisfies("%c=gcc@12")


@pytest.mark.regression("51683")
def test_activating_variant_for_conditional_language_dependency(config, mock_packages):
    """Tests that a dependency on a conditional language can be concretized, and that the solver
    turn on the correct variant to enable the language dependency
    """
    # To trigger the bug, we need at least another node needing fortran, in this case mpich
    s = spack.concretize.concretize_one("mpileaks %fortran=gcc %mpi=mpich")
    assert s.satisfies("+fortran")

    # Try just asking for fortran, without the provider
    s = spack.concretize.concretize_one("mpileaks %fortran %mpi=mpich")
    assert s.satisfies("+fortran")


def test_when_condition_with_direct_dependency_on_virtual_provider(config, mock_packages):
    """If a when condition contains a direct dependency on a provider of a virtual, it should only
    trigger if the provider is used for that current package, and not if the provider happens to be
    a dependency, without its virtual being depended on."""
    s = spack.concretize.concretize_one("direct-dep-virtuals-one")
    assert s.satisfies("%netlib-blas")
    assert s["direct-dep-virtuals-two"].satisfies("%blas=netlib-blas")


def test_conflict_with_direct_dependency_on_virtual_provider(config, mock_packages):
    """Test that conflicts on virtual providers as direct dependencies work"""
    s = spack.concretize.concretize_one("conflict-virtual")
    assert s.satisfies("%blas=netlib-blas")

    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("conflict-virtual +conflict_direct")

    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("conflict-virtual +conflict_transitive")


def test_imposed_spec_dependency_duplication(mock_packages: spack.repo.Repo):
    """Tests that imposed dependencies triggered by identical conditions are grouped together,
    and that imposed dependencies that differ on a deptype are not grouped together."""
    # The trigger-and-effect-deps pkg has 4 conditions, 2 triggers, and 4 effects in total:
    # +x -> depends on pkg-a with deptype link
    # +x -> depends on pkg-b with deptype link
    # +y -> depends on pkg-a with deptype run
    # +y -> depends on pkg-b with deptype run
    pkg = mock_packages.get_pkg_class("trigger-and-effect-deps")
    setup = spack.solver.asp.SpackSolverSetup(context=spack.context.default())
    setup.gen = spack.solver.asp.ProblemInstanceBuilder()
    setup.clauses = spack.solver.clauses.SpecClauseGenerator(repo=spack.repo.PATH)
    setup.package_dependencies_rules(pkg)
    setup.trigger_rules()
    setup.effect_rules()
    asp = setup.gen.asp_problem

    # There should be 4 conditions total
    assert len([line for line in asp if re.search(r"condition\(\d+\)", line)]) == 4
    # There should be 2 triggers total
    assert len([line for line in asp if re.search(r"trigger_id\(\d+\)", line)]) == 2
    # There should be 4 effects total
    assert len([line for line in asp if re.search(r"effect_id\(\d+\)", line)]) == 4


@pytest.mark.regression("51842")
@pytest.mark.parametrize(
    "spec_str,expected",
    [
        ("variant-function-validator", "generator=make %adios2~bzip2"),
        ("variant-function-validator generator=make", "generator=make %adios2~bzip2"),
        ("variant-function-validator generator=ninja", "generator=ninja %adios2+bzip2"),
        ("variant-function-validator generator=other", "generator=other %adios2+bzip2"),
    ],
)
def test_penalties_for_variant_defined_by_function(config, mock_packages, spec_str, expected):
    """Tests that we have penalties for variants defined by functions, and that variant values
    are consistent with defaults and optimization rules.
    """
    s = spack.concretize.concretize_one(spec_str)
    assert s.satisfies(expected)


def test_default_values_used_if_subset_required_by_dependent(config, mock_packages):
    """If a dependent requires *at least* a subset of default values of a multi-valued variant of
    a dependency, that should not influence concretization; the default values should be used."""
    # multivalue-variant-multi-defaults-dependent requires myvariant=bar without baz.
    a = spack.concretize.concretize_one("multivalue-variant-multi-defaults-dependent")
    # we still end up using baz, and we don't drop it to avoid an extra dependency.
    assert a.satisfies("%multivalue-variant-multi-defaults myvariant=bar,baz")


def test_virtual_gets_multiple_dupes(mock_packages: RepoPath, config: Configuration):
    """Tests that virtual packages always get multiple dupes, according to what we have in
    the configuration files.
    """
    specs = [spack.spec.Spec("pkg-with-c-link-dep")]
    possible_graph = spack.solver.input_analysis.NoStaticAnalysis(
        configuration=config, repo=mock_packages
    )
    counter = spack.solver.input_analysis.MinimalDuplicatesCounter(
        specs, tests=False, possible_graph=possible_graph
    )
    gen = spack.solver.asp.ProblemInstanceBuilder()
    counter.possible_packages_facts(gen, spack.solver.core.fn)

    asp = gen.asp_problem
    # "c" is a compiler language virtual and must allow multiple nodes, not be capped at 1
    selected_lines = [line for line in asp if line.startswith('max_dupes("c"')]
    assert len(selected_lines) == 1
    max_dupes_c = selected_lines[0]
    assert 'max_dupes("c",2).' == max_dupes_c, f"should have max_dupes=2, but got: {max_dupes_c}"


def test_compiler_selection_when_external_has_variant_penalty(mutable_config, mock_packages):
    """Tests that a compiler that should be preferred is not swapped with a less preferred
    compiler because of penalties on variants.
    """
    packages_yaml = syaml.load_config(
        """
packages:
  gcc::
    externals:
    - spec: "gcc@15.2.0 languages='c,c++' ~binutils"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
  llvm::
    buildable: false
    externals:
    - spec: "llvm@20 +clang"
      prefix: /path
      extra_attributes:
        compilers:
          c: /path/bin/gcc
          cxx: /path/bin/g++
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    concrete = spack.concretize.concretize_one("libdwarf")

    # GCC is the preferred provider, but has a penalty on its variants
    assert concrete.satisfies("%gcc@15.2.0 ~binutils"), concrete.tree()
    # LLVM is the second provider choice, with no penalty on variants
    assert not concrete.satisfies("%llvm@20 +clang")


def test_mpi_selection_when_external_has_variant_penalty(mutable_config, mock_packages):
    """Tests that conflicting with a default provider doesn't cause a variant values to be
    flipped to avoid the variant dependency.
    """
    packages_yaml = syaml.load_config(
        """
packages:
  all:
    variants: +mpi
  mpich:
    buildable: false
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    concrete = spack.concretize.concretize_one("transitive-conditional-virtual-dependency")

    # GCC is the preferred provider, but has a penalty on its variants
    assert concrete.satisfies("%conditional-virtual-dependency+mpi"), concrete.tree()
    # LLVM is the second provider choice, with no penalty on variants
    assert concrete.satisfies("^mpi=zmpi")


def test_preferring_different_compilers_for_different_languages(mutable_config, mock_packages):
    """Tests that in a case where we prefer different compilers for different languages, steering
    towards using a unique toolchain is lower priority with respect to flipping variants to turn
    off a language, or selecting a non-default provider.
    """
    packages_yaml = syaml.load_config(
        """
packages:
  all:
    providers:
      c:: [llvm, gcc]
      cxx:: [llvm, gcc]
      fortran:: [gcc]
  c:
    prefer:
    - llvm
  cxx:
    prefer:
    - llvm
  fortran:
    prefer:
    - gcc
  mpileaks:
    variants: +fortran
"""
    )
    mutable_config.set("packages", packages_yaml["packages"])

    mpileaks = spack.concretize.concretize_one("mpileaks")

    assert mpileaks.satisfies("%c,cxx=llvm %fortran=gcc"), mpileaks.tree()
    assert mpileaks.satisfies("%mpi=mpich")
    assert mpileaks["mpich"].satisfies("%c,cxx=llvm %fortran=gcc")


def test_specs_from_mirror_warns_when_index_missing(monkeypatch):
    """Tests that we get a warning when a binary mirror has no index."""
    binary_index = spack.binary_distribution.BinaryIndexCache(config=spack.config.CONFIG)

    def fake_update(*, config):
        binary_index.mirrors_without_index = {"file:///fake-mirror"}

    monkeypatch.setattr(binary_index, "update", fake_update)
    monkeypatch.setattr(binary_index, "get_all_built_specs", lambda: [])

    with pytest.warns(UserWarning, match="cannot be used in concretization"):
        spack.solver.reuse._specs_from_mirror(binary_index, spack.config.CONFIG, HeadlessUI())


def test_concretization_cache_remove_entry_oserror(tmp_path):
    """_remove_entry silently ignores OSError (e.g. file already gone)."""
    gone = tmp_path / "nonexistent"
    # Should not raise even though the file doesn't exist
    spack.solver.asp.ConcretizationCache._remove_entry(gone)


def test_concretization_cache_store_cleans_temp_on_error(use_concretization_cache, monkeypatch):
    """store() swallows OSError, logs, and cleans up the temp file.

    A failed cache store must not propagate as a concretization failure -- the cache is an
    optimization, and the concretization that produced ``result`` already succeeded.
    """
    cache = spack.solver.asp.ConcretizationCache(root=str(use_concretization_cache))
    problem = "write failure test"

    def failing_rename(src, dst):
        raise OSError("rename failed")

    monkeypatch.setattr(spack.util.filesystem, "rename", failing_rename)

    # store() must not raise even though os.replace did
    cache.store(problem, _EMPTY_ANSWER, statistics=[])

    # The final cache path should not exist
    cache_path = cache._cache_path_from_problem(problem)
    assert not cache_path.exists()

    # No leftover temp files (in-flight temp files are dot-prefixed)
    temps = [p for p in cache.root.iterdir() if p.name.startswith(".")]
    assert temps == []


def test_concretization_cache_fetch_updates_lru_time(use_concretization_cache):
    """A cache hit refreshes the entry's mtime, so cleanup() sees it as recently used.

    cleanup() prunes in ascending mtime order; if fetch() stopped touching entries,
    the most-used entries would be evicted first instead of last.
    """
    cache = spack.solver.asp.ConcretizationCache(str(use_concretization_cache))
    problem = "lru update test"
    cache.store(problem, _EMPTY_ANSWER, statistics=["stats"])
    cache_path = cache._cache_path_from_problem(problem)

    # backdate the entry, then check that a hit brings its mtime back to the present
    old_time = cache_path.stat().st_mtime - 3600
    os.utime(cache_path, (old_time, old_time))

    result, _ = cache.fetch(problem)
    assert result is not None
    assert cache_path.stat().st_mtime > old_time + 1800


@pytest.mark.not_on_windows("test manipulates POSIX permissions")
@pytest.mark.skipif(getuid() == 0, reason="user is root")
def test_concretization_cache_store_readonly_cache(use_concretization_cache):
    """store() silently skips caching when the cache directory isn't writable.

    The cache is an optimization: not being able to write to it (e.g. a shared
    cache owned by a CI user) must not fail the concretization that produced
    the result.
    """
    cache = spack.solver.asp.ConcretizationCache(str(use_concretization_cache))
    cache.root.mkdir(parents=True, exist_ok=True)
    old_mode = cache.root.stat().st_mode
    os.chmod(cache.root, 0o555)
    try:
        # existing but read-only cache root
        cache.store("read-only store test", _EMPTY_ANSWER, statistics=[])
        assert not cache._cache_path_from_problem("read-only store test").exists()

        # missing cache root that can't be created because its parent is read-only
        nested = spack.solver.asp.ConcretizationCache(str(cache.root / "sub"))
        nested.store("read-only mkdir test", _EMPTY_ANSWER, statistics=[])
        assert not nested.root.exists()
    finally:
        os.chmod(cache.root, old_mode)


@pytest.mark.not_on_windows("test checks POSIX permissions")
def test_concretization_cache_entries_follow_umask(use_concretization_cache):
    """Cache directories and entries follow the umask, so a shared read/write
    cache gets group-usable entries without external fixups."""
    cache = spack.solver.asp.ConcretizationCache(str(use_concretization_cache))

    # typical umask for a setgid, group-writable shared cache
    old_umask = os.umask(0o007)
    try:
        cache.store("umask problem", _EMPTY_ANSWER, statistics=[])
    finally:
        os.umask(old_umask)

    assert cache.root.stat().st_mode & 0o777 == 0o770
    entry = cache._cache_path_from_problem("umask problem")
    assert entry.stat().st_mode & 0o777 == 0o660


def test_concretization_cache_stores_automatic_splice(
    use_concretization_cache, mutable_config, monkeypatch, install_mockery
):
    """Tests that a solve producing an automatic splice is cached, and that a cache hit
    produces the same spliced spec."""
    mutable_config.set("concretizer:reuse", True)

    # Install the old version.  splice-t depends on splice-h, which has:
    #   can_splice("splice-h@1.0.0 +compat", when="@1.0.1 +compat")
    # so splice-h@1.0.0+compat can be spliced in wherever splice-h@1.0.1+compat is needed.
    old = spack.concretize.concretize_one(
        "splice-t@1 ^splice-h@1.0.0+compat ^splice-z@1.0.0+compat"
    )
    PackageInstaller([old.package], fake=True, explicit=True).install()

    # Make splice-t non-buildable so the solver is forced to reuse it via a splice.
    mutable_config.set("packages", {"splice-t": {"buildable": False}})
    mutable_config.set("concretizer:splice", {"automatic": True})

    goal = "splice-t@1 ^splice-h@1.0.1+compat ^splice-z@1.0.0+compat"

    # The solve for ``old`` above was cached; snapshot so we can tell what the next solve adds.
    cache = spack.solver.asp.ConcretizationCache(str(use_concretization_cache))
    entries_before = {entry.name for entry in cache.cache_entries()}

    # First solve: the auto-splice fires, producing a spec with ._build_spec set.
    spec1 = spack.concretize.concretize_one(goal)

    # Confirm the splice actually occurred -- if it didn't, the test doesn't cover the bug.
    assert spec1.build_spec is not spec1, (
        "expected auto-splice to produce a build_spec on the root; "
        "the test premise is wrong if no splice occurred"
    )

    # The spliced solve was written to the cache.
    entries_after = {entry.name for entry in cache.cache_entries()}
    assert len(entries_after - entries_before) == 1

    # Second solve: a cache hit that gets the same spliced spec.
    fetches = []
    original_fetch = spack.solver.asp.ConcretizationCache.fetch

    def counting_fetch(self, *args, **kwargs):
        outcome = original_fetch(self, *args, **kwargs)
        fetches.append(outcome)
        return outcome

    monkeypatch.setattr(spack.solver.asp.ConcretizationCache, "fetch", counting_fetch)

    spec2 = spack.concretize.concretize_one(goal)
    assert fetches and all(answer is not None for answer, _ in fetches)
    assert spec2.build_spec is not spec2
    assert spec1 == spec2


@pytest.mark.regression("52832")
def test_solve_in_rounds_with_no_specs(mock_packages, config):
    """Tests that solving no specs at all yields no result, instead of being unsatisfiable."""
    solver = spack.solver.asp.Solver(context=spack.context.default())
    assert list(solver.solve_in_rounds([])) == []


def test_concretize_separately_reports_progress(mutable_config, mock_packages):
    """Tests that concretizing separately reports the group of user specs, and one event per
    spec, to the injected frontend.
    """
    mutable_config.set("concretizer:unify", False)
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs([(Spec("pkg-a"), None), (Spec("pkg-b"), None)], ui=ui)

    assert len(ui.groups) == 1
    group, kind, total, _ = ui.groups[0]
    assert (group, kind, total) == ("default", SolveKind.SEPARATELY, 2)
    assert [count for _, _, count, _ in ui.concretized] == [1, 2]
    assert {abstract.name for abstract, _, _, _ in ui.concretized} == {"pkg-a", "pkg-b"}

    for abstract, concrete, _, _ in ui.concretized:
        assert concrete.concrete and concrete.satisfies(abstract)


def test_concretize_together_when_possible_reports_progress(mutable_config, mock_packages):
    """Tests that concretizing "when possible" reports the start of the concretization, and one
    event per spec. The two specs cannot be unified, so they are solved in different rounds, and
    the count has to keep increasing across rounds.
    """
    mutable_config.set("concretizer:unify", "when_possible")
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs(
        [(Spec("pkg-a@1.0"), None), (Spec("pkg-a@2.0"), None)], ui=ui
    )

    assert ui.groups == [("default", SolveKind.WHEN_POSSIBLE, 2, 1)]
    assert [count for _, _, count, _ in ui.concretized] == [1, 2]
    assert {str(abstract) for abstract, _, _, _ in ui.concretized} == {"pkg-a@1.0", "pkg-a@2.0"}

    for abstract, concrete, _, _ in ui.concretized:
        assert concrete.concrete and concrete.satisfies(abstract)


def test_concretize_together_reports_progress(mutable_config, mock_packages):
    """Tests that concretizing together reports the start of the concretization, and one event
    per spec.
    """
    mutable_config.set("concretizer:unify", True)
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs([(Spec("pkg-a"), None), (Spec("pkg-b"), None)], ui=ui)

    assert ui.groups == [("default", SolveKind.TOGETHER, 2, 1)]
    assert [count for _, _, count, _ in ui.concretized] == [1, 2]
    assert {abstract.name for abstract, _, _, _ in ui.concretized} == {"pkg-a", "pkg-b"}
    assert len({duration for _, _, _, duration in ui.concretized}) == 1

    for abstract, concrete, _, _ in ui.concretized:
        assert concrete.concrete and concrete.satisfies(abstract)


@pytest.mark.parametrize("unify", [True, False, "when_possible"])
def test_reported_total_matches_number_of_specs(unify, mutable_config, mock_packages):
    """Tests that, whatever the concretization strategy, the total a group announces is the number
    of specs reported as concretized afterwards, and that the counts reported along the way run
    from 1 to that total. Frontends rely on this to show a percentage.
    """
    mutable_config.set("concretizer:unify", unify)
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs(
        [(Spec("pkg-a"), None), (Spec("pkg-b"), None), (Spec("libelf"), None)], ui=ui
    )

    assert len(ui.groups) == 1
    total = ui.groups[0][2]
    assert total == len(ui.concretized) == 3
    assert [count for _, _, count, _ in ui.concretized] == list(range(1, total + 1))


@pytest.mark.parametrize("total,announced", [(2, True), (0, False)])
def test_terminal_ui_announces_pool_only_when_solving(total, announced, capsys):
    """Tests that the terminal frontend stays silent when there is nothing to concretize."""
    ui = spack.concretize_ui.TerminalUI()
    ui.on_group_started(group="default", kind=SolveKind.SEPARATELY, total=total, processes=1)

    assert ("Starting concretization" in capsys.readouterr().out) is announced


@pytest.mark.parametrize("reuse,expected_reused", [(True, True), (False, False)])
def test_reuse_of_compiler_dependencies_follows_reuse_config(
    reuse, expected_reused, temporary_store, mutable_config: Configuration, mock_packages
):
    """Tests that we don't accidentally reuse compiler dependencies, for compilers installed
    by Spack.
    """
    # Scenario: compiler-with-deps is installed with an old zlib in its subtree. An unrelated
    # package is then concretized with gcc as its compiler, so the compiler owning that zlib is
    # not part of the DAG. With reuse:true the old zlib is reused, with reuse:false a fresh
    # zlib@1.2.11 must be built instead.
    compiler = spack.concretize.concretize_one("compiler-with-deps ^zlib@1.2.8")
    assert compiler["zlib"].satisfies("@1.2.8")
    PackageInstaller([compiler.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", reuse):
        s = spack.concretize.concretize_one("pkg-with-zlib-dep %c=gcc")

    # The compiler that owns the old zlib is not part of the DAG at all
    assert "compiler-with-deps" not in s, s.tree()
    assert (s["zlib"].dag_hash() == compiler["zlib"].dag_hash()) is expected_reused, s.tree()
    if not expected_reused:
        assert s["zlib"].satisfies("@1.2.11"), s.tree()


def test_compiler_with_dependencies_is_reused_when_reuse_is_false(
    temporary_store, mutable_config: Configuration, mock_packages
):
    """Tests that a compiler installed by Spack can still be reused with reuse:false, together
    with the dependencies it was installed with.
    """
    # The dependencies of a compiler are not selectable with reuse:false, but they must still be
    # imposable by the compiler being reused, otherwise a compiler with dependencies could never
    # be used without rebuilding it.
    compiler = spack.concretize.concretize_one("compiler-with-deps ^zlib@1.2.8")
    PackageInstaller([compiler.package], fake=True, explicit=True).install()

    with mutable_config.override("concretizer:reuse", False):
        s = spack.concretize.concretize_one("pkg-with-zlib-dep %c=compiler-with-deps")

    assert s["compiler-with-deps"].dag_hash() == compiler.dag_hash(), s.tree()
    assert s["compiler-with-deps"]["zlib"].dag_hash() == compiler["zlib"].dag_hash(), s.tree()


def test_compiler_dependencies_can_be_excluded_from_reuse(
    temporary_store, mutable_config: Configuration, mock_packages
):
    """Tests that the dependencies of a compiler installed by Spack are subject to the
    include/exclude filters of the reuse sources, like any other installed spec.
    """
    compiler = spack.concretize.concretize_one("compiler-with-deps ^zlib@1.2.8")
    PackageInstaller([compiler.package], fake=True, explicit=True).install()

    with mutable_config.override(
        "concretizer:reuse", {"from": [{"type": "local", "exclude": ["zlib"]}]}
    ):
        s = spack.concretize.concretize_one("pkg-with-zlib-dep %c=gcc")

    assert s["zlib"].dag_hash() != compiler["zlib"].dag_hash(), s.tree()
    assert s["zlib"].satisfies("@1.2.11"), s.tree()


@pytest.mark.regression("50809")
def test_compiler_can_be_reused_as_root(temporary_store, mock_packages, mutable_config):
    """Tests that an installed compiler can be reused as a root node"""
    installed = spack.concretize.concretize_one("llvm@18")
    PackageInstaller([installed.package], fake=True, explicit=True).install()

    mutable_config.set("concretizer:unify", True)
    llvm, _ = spack.concretize.concretize_spec_pairs(
        [(Spec(f"llvm/{installed.dag_hash()}"), None), (Spec("pkg-a"), None)]
    )
    assert llvm == installed


def test_parallel_edges_in_a_literal_reach_the_solver(mock_packages, config):
    """A duplicate ^dep clause parses as parallel edges rather than one merged node. The solver
    still builds one node per name from a literal: compatible constraints are merged onto that
    node, conflicting ones are unsatisfiable there instead of a parse error."""
    spec = spack.concretize.concretize_one("mpileaks ^mpich@3.0.4 ^mpich+debug")
    assert len(spec.dependencies(name="mpich")) == 1
    assert spec["mpich"].satisfies("@3.0.4+debug")

    with pytest.raises(spack.error.UnsatisfiableSpecError):
        spack.concretize.concretize_one("mpileaks ^mpich@3.0.3 ^mpich@3.0.4")


@pytest.mark.regression("51829")
def test_asp_facts_with_config_values():
    """Config values are syaml_str / syaml_int subclasses of str / int, and have to be emitted
    as ASP strings and numbers. Booleans are strings."""
    fn = spack.solver.core.fn
    assert str(fn.max_dupes("cmake", syaml.syaml_int(2))) == 'max_dupes("cmake",2)'
    assert str(fn.max_dupes("cmake", 2)) == 'max_dupes("cmake",2)'
    assert str(fn.os_compatible(syaml.syaml_str('a"b\\c'), "d")) == r'os_compatible("a\"b\\c","d")'
    assert str(fn.variant_value("x", True)) == 'variant_value("x","True")'


def test_target_star_concretizes(mock_packages, config):
    """target=* is not a literal unknown target '*' but rather an unconstrained target"""
    concrete = spack.concretize.concretize_one("pkg-a target=*")
    assert concrete.architecture.target_concrete


@pytest.mark.parametrize(
    "unify,expected",
    [
        (True, spack.concretize_ui.SolveKind.TOGETHER),
        (False, spack.concretize_ui.SolveKind.SEPARATELY),
        ("when_possible", spack.concretize_ui.SolveKind.WHEN_POSSIBLE),
    ],
)
def test_solve_kind_from_unify_configuration(unify, expected):
    """Tests the mapping from 'concretizer:unify' to the kind of solve it prescribes."""
    assert spack.concretize.solve_kind(unify) is expected


@pytest.mark.usefixtures("config", "mock_packages")
def test_git_ref_version_is_assigned_once_at_concretization(monkeypatch):
    """A bare git ref gets its Spack version assigned by exactly one lookup when the spec is
    concretized; concretizing the result again does no lookup."""
    calls = []

    def get(self, ref):
        calls.append(ref)
        return "1.2", 0

    monkeypatch.setattr(GitRefLookup, "get", get)
    concrete = spack.concretize.concretize_one("git-test-commit@git.1.x")
    assert str(concrete.version) == "git.1.x=1.2" and calls == ["1.x"]
    assert spack.concretize.concretize_one(concrete) == concrete and calls == ["1.x"]


def test_group_is_announced_when_every_spec_is_already_concrete(mutable_config, mock_packages):
    """Tests that a group is announced even when every input spec is already concrete, so that
    frontends always see it open and close.
    """
    mutable_config.set("concretizer:unify", False)
    pkg_a = spack.concretize.concretize_one(Spec("pkg-a"))
    pkg_b = spack.concretize.concretize_one(Spec("pkg-b"))
    ui = RecordingUI()
    result = spack.concretize.concretize_spec_pairs(
        [(Spec("pkg-a"), pkg_a), (Spec("pkg-b"), pkg_b)], ui=ui
    )

    assert ui.groups == [("default", SolveKind.SEPARATELY, 0, 1)]
    assert ui.groups_ended == 1
    assert not ui.concretized
    assert result == [pkg_a, pkg_b]


def test_concretization_reports_when_it_is_over(mutable_config, mock_packages):
    """Tests that a concretization, and the group inside it report their end exactly once."""
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs([(Spec("pkg-a"), None), (Spec("pkg-b"), None)], ui=ui)

    assert (ui.started, ui.ended) == (1, 1)
    assert (len(ui.groups), ui.groups_ended) == (1, 1)
    assert len(ui.concretized) == 2


def test_every_span_is_closed_when_a_solve_raises(mutable_config, mock_packages):
    """Tests that a concretization that raises still closes both the concretization and the group,
    so that a frontend can tear down what it painted before the error is printed. The exception
    propagates to the caller without being passed to the frontend.
    """
    ui = RecordingUI()

    unsatisfiable = Spec("mpileaks ^mpich@3.0.3 ^mpich@3.0.4")
    with pytest.raises(spack.error.UnsatisfiableSpecError):
        spack.concretize.concretize_spec_pairs(
            [(unsatisfiable, None), (Spec("pkg-b"), None)], ui=ui
        )

    assert (ui.started, ui.ended) == (1, 1)
    assert (len(ui.groups), ui.groups_ended) == (1, 1)
    # A solve that raised has no result to report
    assert len(ui.solves) == len(ui.finished)
    assert ui.finished[-1][0] is None


@pytest.mark.parametrize("total,announced", [(2, True), (0, False)])
def test_terminal_ui_announces_a_group_only_when_it_has_work(total, announced, capsys):
    """Tests that the terminal frontend holds the group header back until it knows the group has
    specs to concretize, so re-concretizing an environment doesn't announce empty groups.
    """
    ui = spack.concretize_ui.TerminalUI()
    ui.on_group_started(group="apps", kind=SolveKind.SEPARATELY, total=total, processes=1)

    assert ("Concretizing the 'apps' group" in capsys.readouterr().out) is announced


def test_terminal_ui_never_announces_the_default_group(capsys):
    """Tests that the group every environment has stays implicit."""
    ui = spack.concretize_ui.TerminalUI()
    ui.on_group_started(group="default", kind=SolveKind.SEPARATELY, total=2, processes=1)

    assert "group of specs" not in capsys.readouterr().out


def test_single_spec_shortcut_opens_a_group(mutable_config, mock_packages):
    """Tests that the single spec shortcut in concretize_spec_pairs reports a group of one, so
    the solve it runs is enclosed like any other.
    """
    mutable_config.set("concretizer:unify", False)
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs([(Spec("pkg-a"), None)], ui=ui)

    assert ui.groups == [("default", SolveKind.TOGETHER, 1, 1)]
    assert (ui.started, ui.ended) == (1, 1)
    assert ui.groups_ended == 1


def test_concretize_one_opens_its_own_spans(mutable_config, mock_packages):
    """Tests that concretize_one, which callers use as an entry point of its own, opens and
    closes both the concretization and the group around its solve.
    """
    ui = RecordingUI()
    concrete = spack.concretize.concretize_one(Spec("pkg-a"), ui=ui)

    assert concrete.concrete
    assert ui.groups == [("default", SolveKind.TOGETHER, 1, 1)]
    assert (ui.started, ui.ended) == (1, 1)
    assert ui.groups_ended == 1
    assert [count for _, _, count, _ in ui.concretized] == [1]


def test_concretize_one_reports_an_already_concrete_spec_as_no_work(mutable_config, mock_packages):
    """Tests that concretize_one on an already concrete spec opens a group with nothing in it,
    rather than reporting a spec it did not solve.
    """
    concrete = spack.concretize.concretize_one(Spec("pkg-a"))
    ui = RecordingUI()
    spack.concretize.concretize_one(concrete, ui=ui)

    assert ui.groups == [("default", SolveKind.TOGETHER, 0, 1)]
    assert ui.groups_ended == 1
    assert not ui.concretized
    assert not ui.solves


#: The process globals a SpackContext replaces, as (module, attribute) pairs.
#: ``spack.repo.PATH`` is missing: ``Spec`` resolves virtuals and computes package hashes
#: through it, so a solve still reads it.
_CONTEXT_GLOBALS = [
    (spack.config, "CONFIG"),
    (spack.caches, "MISC_CACHE"),
    (spack.store, "STORE"),
    (spack.binary_distribution, "BINARY_INDEX"),
]


@pytest.fixture()
def break_globals(monkeypatch):
    """Returns a context manager making every process global in ``_CONTEXT_GLOBALS`` raise.

    It is a context manager rather than a plain fixture so a test can break the globals after
    every other fixture is set up, and restore them before those fixtures are torn down: the
    database and mock package fixtures use ``spack.repo.PATH`` while tearing down.
    """

    @contextlib.contextmanager
    def _break():
        spack.solver.compat.clingo()
        with monkeypatch.context() as m:
            for module, attribute in _CONTEXT_GLOBALS:
                m.setattr(module, attribute, UnusableGlobal(f"{module.__name__}.{attribute}"))
            yield

    return _break


@pytest.fixture()
def injected_context(mutable_config, mock_packages, mock_packages_repo):
    """A context reading from the mock repositories, built before any global is broken.

    It is built once every fixture that pushes a configuration scope has run, so the store
    points at the right install tree. It depends on ``mock_packages`` so that the process-wide
    repositories are the mock ones too: ``Spec`` resolves virtuals through ``spack.repo.PATH``,
    which would otherwise raise ``UnknownNamespaceError`` for ``builtin_mock``.
    """
    mutable_config.set("repos", {"builtin_mock": str(mock_packages_repo.root)})
    return spack.context.from_config(mutable_config)


@pytest.mark.parametrize(
    "requests,config_settings",
    [
        (["pkg-a"], {}),
        (["mpileaks"], {}),
        (["mpi"], {}),
        (["mpileaks"], {"packages:all:require": ["~debug"]}),
        (["mpileaks"], {"packages:all:require": ["+nonexistent-variant"]}),
        (
            ["externaltest"],
            {
                "packages:externaltool": {
                    "externals": [
                        {"spec": "externaltool@1.0", "prefix": "/path/to/external_tool"}
                    ],
                    "buildable": False,
                }
            },
        ),
        (["mpileaks"], {"concretizer:reuse": True}),
        (["mpileaks"], {"concretizer:static_analysis": True}),
        (["git-test-commit@git.main=1.0"], {}),
        # Static analysis evaluates ``can_be_installed`` for ``pkg-b``, which, being
        # non-buildable, falls through to a buildcache query. Concretizing with ``foobar=baz``
        # keeps pkg-b out of the result, so pruning it does not make the solve unsatisfiable.
        (
            ["pkg-a foobar=baz"],
            {
                "concretizer:static_analysis": True,
                "concretizer:reuse": True,
                "packages:pkg-b:buildable": False,
            },
        ),
    ],
    ids=[
        "plain",
        "dependencies",
        "virtual-root",
        "requirement-under-all",
        "unsatisfiable-requirement-under-all",
        "externals",
        "reuse",
        "static-analysis",
        "git-version",
        "static-analysis-buildcache-query",
    ],
)
def test_solve_reads_no_global(
    break_globals, injected_context, mutable_config, requests, config_settings
):
    """A solve driven by an injected context reads everything from it, so breaking every
    process global a SpackContext replaces does not affect it."""
    for key, value in config_settings.items():
        mutable_config.set(key, value)

    with break_globals():
        result = spack.solver.asp.Solver(context=injected_context).solve(
            [Spec(x) for x in requests]
        )

        # Inspect the lazily computed results to trigger repo lookup
        assert result.specs and all(s.concrete for s in result.specs)
        assert result.specs_by_input is not None
        assert result.unsolved_specs == []


def test_solve_in_rounds_reads_no_global(break_globals, injected_context):
    """``solve_in_rounds`` yields between rounds, and must not reach a global either."""
    with break_globals():
        solver = spack.solver.asp.Solver(context=injected_context)
        results = list(solver.solve_in_rounds([Spec("mpileaks"), Spec("libelf")]))

        assert results and any(r.specs for r in results)
        for result in results:
            assert all(s.concrete for s in result.specs)


def test_buildcache_query_reads_no_global(break_globals, injected_context):
    """Querying an injected buildcache index reads the injected configuration."""
    with break_globals():
        query = spack.binary_distribution.BinaryCacheQuery(
            True, index=injected_context.binary_index, config=injected_context.config
        )

        assert query(Spec("pkg-a")) == []


def test_concretization_cache_reads_no_global(
    break_globals, mutable_mock_env_path, mutable_config, mock_packages
):
    """The concretization cache expands ``$env`` in its configured path, which is the one
    place a solve used to reach for the global configuration to find the active environment.
    """
    ev.create("test_conc_cache_globals")

    with ev.read("test_conc_cache_globals") as env:
        mutable_config.set(
            "concretizer:concretization_cache",
            {"enable": True, "url": "$env/concretization", "entry_limit": 10},
        )
        context = spack.context.from_config(spack.config.CONFIG)

        with break_globals():
            solver = spack.solver.asp.Solver(context=context)
            first = solver.solve([Spec("pkg-a")])
            second = solver.solve([Spec("pkg-a")])

        assert first.specs and second.specs
        assert first.specs[0] == second.specs[0]
        # The cache is configured under "$env", so it is written inside the environment.
        assert os.path.isdir(os.path.join(env.path, "concretization"))
        assert not os.path.exists(os.path.join(env.path, "$env"))


def test_git_ref_lookup_uses_the_injected_cache_and_config(
    break_globals, injected_context, monkeypatch, tmp_path
):
    """The ref lookup keeps its metadata in a cache and hands its git settings to the fetcher.
    Both come from the injected context rather than the process-wide singletons.
    """
    monkeypatch.setattr(
        spack.package_base.PackageBase, "git", "https://example.com/repo.git", raising=False
    )
    cache = spack.util.file_cache.FileCache(str(tmp_path / "git_metadata"))
    lookup = spack.version.git_ref_lookup.GitRefLookup(
        "git-test-commit",
        repo=injected_context.repo,
        misc_cache=cache,
        config=injected_context.config,
    )

    with break_globals():
        lookup.data = {"deadbeef": ("1.0", 0)}
        lookup.save()
        lookup.data = {}
        lookup.load_data()
        fetcher_config = lookup.fetcher.config

    assert lookup.data == {"deadbeef": ["1.0", 0]}
    assert fetcher_config is injected_context.config


def test_develop_specs_read_no_global(
    break_globals, mutable_mock_env_path, mutable_config, mock_packages, tmp_path
):
    """Develop specs are declared in configuration and their paths are expanded against it,
    so a solve has to read both from the injected context."""
    develop_dir = tmp_path / "build"
    develop_dir.mkdir()
    ev.create("test_develop_globals")

    with ev.read("test_develop_globals"):
        mutable_config.set(
            "develop", {"develop-test": {"spec": "develop-test@develop", "path": str(develop_dir)}}
        )
        context = spack.context.from_config(spack.config.CONFIG)

        with break_globals():
            result = spack.solver.asp.Solver(context=context).solve([Spec("develop-test@develop")])

        assert result.specs
        assert str(develop_dir) in result.specs[0].variants["dev_path"]


@pytest.mark.use_package_hash
def test_package_hash_is_assigned_through_the_injected_repository(break_globals, injected_context):
    """Assigning a package hash reads package.py and resolves the patches applied to a node,
    so it goes through the injected repositories like the rest of the solve.

    Most tests replace the package hash with a mock that reads no repository at all, which
    would hide both lookups, hence the marker. "patch" is used because it has patches, so the
    patch index is consulted on top of package.py.
    """
    with break_globals():
        result = spack.solver.asp.Solver(context=injected_context).solve([Spec("patch")])
        assert result.specs[0].dag_hash()


@pytest.mark.regression("51964")
def test_concrete_input_specs_skip_the_dependency_precheck(mock_packages, config, monkeypatch):
    """Concrete input specs represent the rest of an environment under unify:true, and may have
    been concretized against an older recipe, so they are not checked against the possible
    dependencies of the roots.
    """
    spec = spack.concretize.concretize_one("pkg-a@1.0 foobar=bar")
    assert "pkg-b" in spec

    # the recipe stops declaring the dependency after the spec was concretized
    pkg_cls = spack.repo.PATH.get_pkg_class("pkg-a")
    monkeypatch.setattr(
        pkg_cls,
        "dependencies",
        {
            when: {name: dep for name, dep in deps.items() if name != "pkg-b"}
            for when, deps in pkg_cls.dependencies.items()
        },
    )

    # an abstract spec is still checked against the possible dependencies
    with pytest.raises(spack.solver.asp.InvalidDependencyError):
        spack.solver.asp.SpackSolverSetup(context=spack.context.default()).setup(
            [spack.spec.Spec("pkg-a ^pkg-b")]
        )

    # the concrete one is not
    spack.solver.asp.SpackSolverSetup(context=spack.context.default()).setup([spec])


#: conftest.py disables compiler detection for every test, the tests below need the real one
_init_packages_yaml = spack.compilers.config._init_packages_yaml


@pytest.fixture
def remove_all_compilers(mutable_config, mock_packages, monkeypatch, tmp_path):
    """Returns a function that removes all compilers from the configuration, and leaves no
    compiler in PATH. The host libc is the same as the one targeted by mock compilers.
    """

    def _remove():
        monkeypatch.setattr(spack.compilers.config, "_init_packages_yaml", _init_packages_yaml)
        compilers = spack.compilers.config.all_compilers_from(mutable_config, repo=mock_packages)
        for name in {c.name for c in compilers}:
            mutable_config.set(f"packages:{name}::", {"buildable": True})
        monkeypatch.setenv("PATH", str(tmp_path))

    return _remove


def test_concretize_without_compilers_when_none_is_needed(remove_all_compilers):
    """Tests that a spec with no compiler in its DAG can be concretized when no compiler is
    available.
    """
    remove_all_compilers()
    spec = spack.concretize.concretize_one("brillig")
    assert spec.concrete
    assert not spec.dependencies()


def test_concretize_with_reused_compiler_and_no_configured_compilers(remove_all_compilers):
    """Tests that a concrete compiler from a reuse source, e.g. a buildcache or an included
    environment, can be used when no compiler is configured, or available in PATH.
    """
    reused_gcc = spack.concretize.concretize_one("gcc@14.0.1 languages=c,c++ %gcc@10.2.1")
    remove_all_compilers()

    def factory(is_usable, configuration):
        return [spack.spec_filter.SpecFilter(lambda: [reused_gcc], is_usable=is_usable)]

    spec = spack.concretize.concretize_one("pkg-b %gcc@14.0.1", factory=factory)
    assert spec["c"].dag_hash() == reused_gcc.dag_hash()


def test_no_available_compiler_error(remove_all_compilers):
    """Tests that concretizing a spec that needs a compiler fails with a clear error, when no
    compiler is configured, or available in PATH, or reusable.
    """
    remove_all_compilers()
    with pytest.raises(spack.compilers.config.NoAvailableCompilerError, match="in PATH"):
        spack.concretize.concretize_one("pkg-b")


def test_root_provider_is_preferred_over_configured_provider(mock_packages, mutable_config):
    """Tests that a root providing a virtual is used as the provider by the other roots, even
    if another provider is preferred in configuration.
    """
    mutable_config.set("concretizer:unify", True)
    mutable_config.set("packages:all:providers:mpi", ["mpich", "zmpi"])
    mpileaks, zmpi = spack.concretize.concretize_spec_pairs(
        [(Spec("mpileaks"), None), (Spec("zmpi"), None)]
    )
    assert mpileaks.satisfies(f"%mpi=zmpi/{zmpi.dag_hash()}")


@pytest.mark.parametrize(
    "spec_str", ["mpileaks %mpi=mpich", "mpileaks ^mpich", "mpileaks ^[virtuals=mpi] mpich"]
)
def test_explicit_provider_with_another_provider_as_root(spec_str, mock_packages, mutable_config):
    """Tests that a root can request a provider explicitly, when another root is a possible
    provider of the same virtual.
    """
    mutable_config.set("concretizer:unify", True)
    mpileaks, zmpi = spack.concretize.concretize_spec_pairs(
        [(Spec(spec_str), None), (Spec("zmpi"), None)]
    )
    assert mpileaks.satisfies("%mpi=mpich")


def test_required_provider_with_another_provider_as_root(mock_packages, mutable_config):
    """Tests that a requirement on a virtual is respected, when a root is a possible provider of
    the same virtual and is not the required one.
    """
    mutable_config.set("concretizer:unify", True)
    mutable_config.set("packages:mpi", {"require": "mpich2"})
    mpileaks, zmpi = spack.concretize.concretize_spec_pairs(
        [(Spec("mpileaks"), None), (Spec("zmpi"), None)]
    )
    assert mpileaks.satisfies("%mpi=mpich2")


@pytest.mark.parametrize("pin_hash", [True, False])
def test_reused_spec_keeps_provider_with_another_provider_as_root(
    pin_hash, temporary_store, mock_packages, mutable_config
):
    """Tests that an installed spec is reused together with its provider of a virtual, when
    another root is a possible provider of the same virtual.
    """
    installed = spack.concretize.concretize_one("mpileaks ^mpich")
    PackageInstaller([installed.package], fake=True, explicit=True).install()

    mutable_config.set("concretizer:unify", True)
    spec_str = f"mpileaks/{installed.dag_hash()}" if pin_hash else "mpileaks"
    mpileaks, zmpi = spack.concretize.concretize_spec_pairs(
        [(Spec(spec_str), None), (Spec("zmpi"), None)]
    )
    assert mpileaks.satisfies(f"mpileaks/{installed.dag_hash()}")


@pytest.mark.parametrize(
    "request_str",
    [
        "%gcc cflags=-O3",
        "%gcc languages:=c",
        "%[deptypes=link] gcc",
        "%c=gcc cflags=-O3",
        "%c=gcc languages:=c",
        "%[deptypes=link] c",
    ],
)
def test_no_reuse_when_input_constrains_build_dep_beyond_installed(
    request_str, install_mockery, mutable_config: Configuration
):
    """Tests that a constraint on a trimmed build dependency of a reused spec, which the
    installed build dependency does not satisfy, gives an unsatisfiable spec error.
    """
    pkgb_old = spack.concretize.concretize_one(spack.spec.Spec("pkg-b@0.9 %gcc@9"))
    PackageInstaller([pkgb_old.package], fake=True, explicit=True).install()
    mutable_config.set("packages:pkg-b:buildable", False)

    with mutable_config.override("concretizer:reuse", True):
        with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
            spack.concretize.concretize_one(f"pkg-b {request_str}")

        for satisfied_request in (
            "%gcc languages:=c,c++",
            "%[deptypes=build] gcc",
            "%c=gcc languages:=c,c++",
            "%[deptypes=build] c",
        ):
            result = spack.concretize.concretize_one(f"pkg-b {satisfied_request}")
            assert pkgb_old.dag_hash() == result.dag_hash()


def test_exact_multivalued_variant_on_direct_dependency(mock_packages, config):
    """Tests that := on a direct dependency sets exactly the requested values."""
    s = spack.concretize.concretize_one(
        "singlevalue-variant-dependent %multivalue-variant libs:=static"
    )
    assert s["multivalue-variant"].satisfies("libs:=static")

    # Every gcc external in the mock configuration provides at least c and c++
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("pkg-b %c=gcc languages:=c")


@pytest.mark.parametrize(
    "spec_str",
    [
        "pkg-b %[deptypes=link] c",
        "pkg-b %[deptypes=link] gcc",
        "mpileaks %[deptypes=run] callpath",
    ],
)
def test_deptypes_on_direct_dependency_not_in_recipe(spec_str, mock_packages, config):
    """Tests that requesting a dependency type that the recipe does not give to the edge is an
    unsatisfiable spec error.
    """
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one(spec_str)


def test_requirement_with_deptypes_on_direct_dependency(mock_packages, mutable_config):
    """Tests that dependency types in a requirement on a direct dependency are enforced, together
    with the other constraints of the requirement.
    """
    mutable_config.set(
        "packages:singlevalue-variant-dependent",
        {"require": "%[deptypes=link] multivalue-variant+debug"},
    )
    s = spack.concretize.concretize_one("singlevalue-variant-dependent")
    assert s.satisfies("%[deptypes=link] multivalue-variant+debug")

    mutable_config.set(
        "packages:singlevalue-variant-dependent",
        {"require": "%[deptypes=run] multivalue-variant+debug"},
    )
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("singlevalue-variant-dependent")

    mutable_config.set("packages:pkg-b", {"require": "%[deptypes=link] c"})
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("pkg-b")


def test_reuse_with_build_type_on_link_dependency(install_mockery, mutable_config):
    """Tests that a request for the build type on an edge that is also a link edge is satisfied
    by a reused spec, whose build edges are trimmed.
    """
    installed = spack.concretize.concretize_one("mpileaks")
    PackageInstaller([installed.package], fake=True, explicit=True).install()
    mutable_config.set("packages:mpileaks:buildable", False)

    with mutable_config.override("concretizer:reuse", True):
        result = spack.concretize.concretize_one("mpileaks %[deptypes=build,link] callpath")
        assert result.dag_hash() == installed.dag_hash()

        with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
            spack.concretize.concretize_one("mpileaks %[deptypes=run] callpath")


@pytest.mark.regression("53290")
@pytest.mark.parametrize("request_str", ["%c=gcc", "%c=gcc@9", "%c"])
def test_reuse_when_input_specifies_virtual_on_build_dep(
    request_str, install_mockery, mutable_config: Configuration
):
    """Tests that a spec can be reused when the input requests its compiler through the virtual
    it provides, e.g. %c=gcc, even though build dependencies of reused specs are trimmed.
    """
    pkgb_old = spack.concretize.concretize_one(spack.spec.Spec("pkg-b@0.9 %gcc@9"))
    PackageInstaller([pkgb_old.package], fake=True, explicit=True).install()
    mutable_config.set("packages:pkg-b:buildable", False)

    with mutable_config.override("concretizer:reuse", True):
        result = spack.concretize.concretize_one(f"pkg-b {request_str}")
        assert pkgb_old.dag_hash() == result.dag_hash()


@pytest.mark.regression("53290")
def test_no_reuse_when_input_specifies_virtual_not_on_build_dep(
    install_mockery, mutable_config: Configuration
):
    """Tests that a reused spec is rejected when the input requests a virtual that its recipe
    can depend on, but that the installed spec does not depend on.
    """
    installed = spack.concretize.concretize_one("mpileaks~fortran")
    PackageInstaller([installed.package], fake=True, explicit=True).install()
    mutable_config.set("packages:mpileaks:buildable", False)

    with mutable_config.override("concretizer:reuse", True):
        with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
            spack.concretize.concretize_one("mpileaks %fortran")


def test_exact_multivalued_variant_on_direct_dependency_from_two_sources(
    mock_packages, mutable_config
):
    """Tests that := on the same direct dependency, requested by the input and by a requirement,
    or by two requirements, is checked for each request instead of on the union of the values.
    """
    mutable_config.set(
        "packages:singlevalue-variant-dependent", {"require": "%multivalue-variant libs:=static"}
    )
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one(
            "singlevalue-variant-dependent %multivalue-variant libs:=shared"
        )

    mutable_config.set(
        "packages:singlevalue-variant-dependent",
        {"require": ["%multivalue-variant libs:=static", "%multivalue-variant libs:=shared"]},
    )
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
        spack.concretize.concretize_one("singlevalue-variant-dependent")


def test_exact_multivalued_variant_on_reused_build_dependency_from_two_sources(
    install_mockery, mutable_config: Configuration
):
    """Tests that := on a trimmed build dependency of a reused spec, requested by the input and by
    a requirement, is checked for each request instead of on the union of the values.
    """
    pkgb_old = spack.concretize.concretize_one(spack.spec.Spec("pkg-b@0.9 %gcc@9"))
    PackageInstaller([pkgb_old.package], fake=True, explicit=True).install()
    mutable_config.set("packages:pkg-b", {"buildable": False, "require": "%gcc languages:=c"})

    with mutable_config.override("concretizer:reuse", True):
        with pytest.raises(spack.solver.asp.UnsatisfiableSpecError):
            spack.concretize.concretize_one("pkg-b %gcc languages:=c,c++")


def test_solver_reports_debug_output(mutable_config, mock_packages):
    """Tests that the ASP program, the result, the timings and the statistics of a solve are
    reported to the injected frontend.
    """
    # This asserts on a solve that runs, so it must not be served by a warm cache
    mutable_config.set("concretizer:concretization_cache:enable", False)
    ui = RecordingUI()
    result = spack.solver.asp.Solver(context=spack.context.default(), ui=ui).solve([Spec("pkg-a")])

    assert ui.solved_specs() == [["pkg-a"]]

    assert len(ui.programs) == 1
    program = ui.programs[0]
    assert any("attr(" in line for line in program)
    # The program is reported before it is stripped and ordered, so it still has its blank lines
    assert any(not line for line in program) and program != sorted(program)

    assert len(ui.finished) == 1
    reported, timer, statistics, cached = ui.finished[0]
    assert reported is result
    assert reported.criteria and reported.nmodels
    assert statistics is not None
    # The concretization cache is off, so this solve actually ran clingo
    assert cached is False
    assert "setup" in timer.phases and "solve" in timer.phases


def test_solve_started_is_reported_once_per_round(mutable_config, mock_packages):
    """Tests that a concretization that takes more than one solve reports the start of each of
    them, with the specs that round is solving for.
    """
    ui = RecordingUI()
    specs = [Spec("pkg-a@1.0"), Spec("pkg-a@2.0")]
    results = list(
        spack.solver.asp.Solver(context=spack.context.default(), ui=ui).solve_in_rounds(specs)
    )

    assert len(results) == len(ui.solves) == 2
    # The first round solves for everything, the second one for what the first left unsolved
    assert ui.solves[0] == specs
    assert ui.solves[1] == [abstract for abstract, _ in results[0].unsolved_specs]
    assert len(ui.programs) == len(ui.finished) == 2


def test_solve_started_is_reported_for_setup_only_solves(mutable_config, mock_packages):
    """Tests that a solve that is only set up reports its start, its ASP program and its end, with
    no result since it was never run.
    """
    ui = RecordingUI()
    spack.solver.asp.Solver(context=spack.context.default(), ui=ui).solve(
        [Spec("pkg-a")], setup_only=True
    )

    assert ui.solved_specs() == [["pkg-a"]]
    assert len(ui.programs) == 1
    assert [result for result, _, _, _ in ui.finished] == [None]


def test_cache_hit_is_reported_to_the_frontend(use_concretization_cache):
    """Tests that a solve served from the concretization cache says so, and reports no phase for
    a solver run that never happened.
    """
    specs = [Spec("pkg-a")]
    ui = RecordingUI()
    solver = spack.solver.asp.Solver(context=spack.context.default(), ui=ui)

    solver.solve(specs)
    solver.solve(specs)

    assert [cached for _, _, _, cached in ui.finished] == [False, True]
    fresh_timer, cached_timer = ui.finished[0][1], ui.finished[1][1]
    assert "solve" in fresh_timer.phases and "ground" in fresh_timer.phases
    assert "solve" not in cached_timer.phases and "cache-check" in cached_timer.phases


def test_single_spec_concretization_reports_to_the_frontend(mutable_config, mock_packages):
    """Tests that the single spec shortcut in concretize_spec_pairs reports to the frontend it
    was given.
    """
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs([(Spec("pkg-a"), None)], ui=ui)

    assert ui.solved_specs() == [["pkg-a"]]
    assert len(ui.finished) == 1


def test_headless_ui_reports_a_keyed_warning_once():
    """Tests that the frontend deduplicates on the key, so several solves rediscovering the same
    fact report it once, and that a warning without a key is reported every time.
    """
    ui = HeadlessUI()

    with pytest.warns(UserWarning, match="no index") as recorded:
        ui.on_warning("mirror foo has no index", key=("no-index", "foo"))
        ui.on_warning("mirror foo has no index", key=("no-index", "foo"))
    assert len(recorded) == 1

    with pytest.warns(UserWarning, match="unkeyed") as recorded:
        ui.on_warning("unkeyed diagnostic")
        ui.on_warning("unkeyed diagnostic")
    assert len(recorded) == 2


class SlowSolveHandle:
    """Wraps a clingo solve handle, so that the first wait() reports the solve as unfinished."""

    def __init__(self, handle) -> None:
        self.handle = handle
        self.waits = 0

    def __enter__(self):
        self.handle.__enter__()
        return self

    def __exit__(self, *args):
        return self.handle.__exit__(*args)

    def __getattr__(self, name):
        return getattr(self.handle, name)

    def wait(self, timeout):
        self.waits += 1
        finished = self.handle.wait(timeout)
        return finished if self.waits > 1 else False


class SlowControl:
    """Wraps a clingo control, so that its solves take one extra turn of the wait loop."""

    def __init__(self, control) -> None:
        self.control = control

    def __getattr__(self, name):
        return getattr(self.control, name)

    def solve(self, *args, **kwargs):
        return SlowSolveHandle(self.control.solve(*args, **kwargs))


def test_a_running_solve_reports_progress(mutable_config, mock_packages, monkeypatch):
    """Tests that a solve that doesn't finish within a turn of the wait loop reports how long it
    has been running and what it has found so far. The models are collected in clingo's thread,
    but the event is emitted from this one.
    """
    # This asserts on a solve that runs, so it must not be served by a warm cache
    mutable_config.set("concretizer:concretization_cache:enable", False)
    real_control = spack.solver.asp.default_clingo_control
    monkeypatch.setattr(
        spack.solver.asp, "default_clingo_control", lambda: SlowControl(real_control())
    )

    ui = RecordingUI()
    spack.solver.asp.Solver(context=spack.context.default(), ui=ui).solve([Spec("pkg-a")])

    assert len(ui.progress) == 1
    elapsed, models, best_cost = ui.progress[0]
    assert elapsed >= 0.0
    assert models >= 1
    assert best_cost is not None
    # The solve finished on the next turn, so it also reported its end
    assert len(ui.finished) == 1


#: Runs a test with process pools, and with the serial fallback that replaces them
WITH_AND_WITHOUT_PARALLELISM = pytest.mark.parametrize(
    "parallel",
    [
        pytest.param(
            True,
            marks=[
                pytest.mark.enable_parallelism,
                pytest.mark.not_on_windows("process pools are disabled on Windows"),
            ],
        ),
        False,
    ],
)


@WITH_AND_WITHOUT_PARALLELISM
def test_worker_error_keeps_its_type_and_replays_its_events(
    parallel, mutable_config, mock_packages
):
    """Tests that a solve failing in a worker task reaches the owning process as the error it
    raised, with the traceback recorded in the task, and that the events it had already reported
    are replayed before it is raised. The serial fallback runs the same task.
    """
    assert spack.util.parallel.ENABLE_PARALLELISM is parallel
    mutable_config.set("concretizer:unify", False)
    ui = RecordingUI()
    # More than one spec, otherwise the single spec path solves in this process
    specs = [(Spec("pkg-b"), None), (Spec("pkg-a@99.99.99"), None)]

    with pytest.raises(spack.solver.error.InvalidVersionError) as exc_info:
        spack.concretize.concretize_spec_pairs(specs, ui=ui)

    # Tracebacks don't pickle, so the task records its own for the parent to print
    assert "concretize.py" in exc_info.value.traceback
    # The solve reported its start before it failed, and that event is replayed
    assert ["pkg-a@99.99.99"] in ui.solved_specs()


@WITH_AND_WITHOUT_PARALLELISM
def test_solves_in_workers_are_replayed_to_the_frontend(parallel, mutable_config, mock_packages):
    """Tests that solves running in a worker task report to the frontend of the owning process.
    The serial fallback builds a buffer per task too, so events don't accumulate across specs.
    """
    assert spack.util.parallel.ENABLE_PARALLELISM is parallel
    mutable_config.set("concretizer:concretization_cache:enable", False)
    mutable_config.set("concretizer:unify", False)
    ui = RecordingUI()
    specs = [(Spec("pkg-a"), None), (Spec("pkg-b"), None)]

    spack.concretize.concretize_spec_pairs(specs, ui=ui)

    # Each solve reports only its own specs
    assert sorted(ui.solved_specs()) == [["pkg-a"], ["pkg-b"]]
    assert [cached for _, _, _, cached in ui.finished] == [False, False]
    # Solves are replayed, so the ASP program crossed the process boundary too
    assert len(ui.programs) == 2
    # A progress tick is live-only, so it is never replayed
    assert ui.progress == []


@pytest.mark.parametrize("solves,asp_program", [(True, True), (True, False), (False, False)])
def test_buffered_ui_records_only_what_is_asked_for(
    solves, asp_program, mutable_config, mock_packages
):
    """Tests that a buffer replays a solve and its ASP program only if it was asked to record
    them. A Result, and an ASP program of tens of MiB, would otherwise cross a pipe per spec.
    """
    buffered = BufferedUI(solves=solves, asp_program=asp_program)
    spack.solver.asp.Solver(context=spack.context.default(), ui=buffered).solve([Spec("pkg-a")])

    ui = RecordingUI()
    buffered.replay(ui)
    expected_solves = [["pkg-a"]] if solves else []
    assert ui.solved_specs() == expected_solves
    assert len(ui.finished) == len(expected_solves)
    assert len(ui.programs) == (1 if asp_program else 0)


def test_buffered_asp_program_round_trips_exactly(mutable_config, mock_packages):
    """Tests that a pickled buffer replays its ASP program exactly, and pickles to a fraction of
    the size of the program.
    """
    ui = RecordingUI()
    spack.solver.asp.Solver(context=spack.context.default(), ui=ui).solve(
        [Spec("pkg-a")], setup_only=True
    )
    program = ui.programs[0]

    buffered = BufferedUI(solves=True, asp_program=True)
    buffered.on_asp_program_generated(program)
    # The buffer is what crosses the pipe from a worker
    pickled = pickle.dumps(buffered)
    replayed = RecordingUI()
    pickle.loads(pickled).replay(replayed)

    assert replayed.programs == [program]
    assert len(pickled) < len(pickle.dumps(program)) / 4


def test_buffered_ui_records_warnings_for_a_frontend_that_renders_no_solve():
    """Tests that a worker buffers its warnings even when its frontend renders no solve."""
    buffered = BufferedUI(solves=False, asp_program=False)
    buffered.on_warning("something happened", key="a-key")

    ui = RecordingUI()
    buffered.replay(ui)

    assert ui.warnings == [("something happened", "a-key")]


@pytest.mark.parametrize("unify", [True, "when_possible", False])
def test_diagnostics_are_reported_under_every_unify_mode(
    unify, mutable_config, database_mutable_config, mock_packages
):
    """Tests that a diagnostic found while concretizing more than one spec is reported to the
    frontend of the concretization, whatever the unification strategy.
    """
    mpich_spec = database_mutable_config.query("mpich")[0]
    splice_info = {"target": "mpi", "replacement": f"/{mpich_spec.dag_hash()}"}
    mutable_config.set("concretizer", {"unify": unify, "splice": {"explicit": [splice_info]}})
    ui = RecordingUI()

    spack.concretize.concretize_spec_pairs(
        [(Spec("hdf5 ^zmpi"), None), (Spec("pkg-a"), None)], ui=ui
    )

    assert any("explicit splice configuration has caused" in message for message, _ in ui.warnings)


@pytest.mark.parametrize(
    "cached,expected",
    [
        (
            False,
            [
                ConcretizationPhase.REUSE,
                ConcretizationPhase.SETUP,
                ConcretizationPhase.GROUND,
                ConcretizationPhase.SOLVE,
                ConcretizationPhase.BUILD,
            ],
        ),
        (True, [ConcretizationPhase.REUSE, ConcretizationPhase.SETUP, ConcretizationPhase.BUILD]),
    ],
)
def test_solve_reports_its_phases(cached, expected, mutable_config, mock_packages, tmp_path):
    """Tests that a solve reports the phases it goes through, in order, and that a result from
    the concretization cache is neither grounded nor solved.
    """
    mutable_config.set("concretizer:concretization_cache:enable", True)
    mutable_config.set("concretizer:concretization_cache:url", str(tmp_path))
    if cached:
        spack.concretize.concretize_one("pkg-a")

    ui = RecordingUI()
    spack.concretize.concretize_one("pkg-a", ui=ui)

    assert ui.finished[-1][3] is cached
    assert ui.phases == expected


def test_rounds_select_reusable_specs_once(mutable_config, mock_packages):
    """Tests that concretizing "when possible" selects reusable specs once for all its rounds,
    and that every round is set up.
    """
    mutable_config.set("concretizer:unify", "when_possible")
    ui = RecordingUI()
    spack.concretize.concretize_spec_pairs(
        [(Spec("pkg-a@1.0"), None), (Spec("pkg-a@2.0"), None)], ui=ui
    )

    assert ui.phases[0] is ConcretizationPhase.REUSE
    assert ui.phases.count(ConcretizationPhase.REUSE) == 1
    assert ui.phases.count(ConcretizationPhase.SETUP) == len(ui.solves) == 2


def check_task_phases(ui: RecordingUI, specs: List[Spec]) -> None:
    """Check that ``ui`` recorded the phases of ``specs`` only as tasks, that each phase names the
    spec of its task, that the phases of each task are in the order a solve goes through them, and
    that each spec is reported done by the task that solved it.
    """
    assert not ui.phases
    order = list(ConcretizationPhase)

    for task, spec, _ in ui.task_phases:
        assert spec is specs[task]

    # Phases are in order a solve goes through them
    for task in range(len(specs)):
        phases = [order.index(phase) for i, _, phase in ui.task_phases if i == task]
        assert phases == sorted(phases)

    assert len(ui.concretized_tasks) == len(specs)
    assert set(ui.concretized_tasks) == set(range(len(specs)))
    for (abstract, _, _, _), task in zip(ui.concretized, ui.concretized_tasks):
        assert task is not None and abstract is specs[task]


def test_serial_tasks_report_every_phase(mutable_config, mock_packages):
    """Tests that concretizing separately without a pool reports the phases of each spec as a
    task, all of them, and that each spec is reported done by the task that solved it.
    """
    mutable_config.set("concretizer:concretization_cache:enable", False)
    mutable_config.set("concretizer:unify", False)
    assert not spack.util.parallel.ENABLE_PARALLELISM, "this test wants the serial fallback"
    ui = RecordingUI()
    specs = [Spec("pkg-a"), Spec("pkg-b")]

    spack.concretize.concretize_spec_pairs([(x, None) for x in specs], ui=ui)

    check_task_phases(ui, specs)
    for task in range(len(specs)):
        phases = [phase for i, _, phase in ui.task_phases if i == task]
        assert phases == [
            ConcretizationPhase.REUSE,
            ConcretizationPhase.SETUP,
            ConcretizationPhase.GROUND,
            ConcretizationPhase.SOLVE,
            ConcretizationPhase.BUILD,
        ]


@pytest.mark.enable_parallelism
def test_tasks_in_workers_report_their_phases(mutable_config, mock_packages):
    """Tests that the phases of solves running in a worker process reach the frontend of the
    owning process as tasks, and that each spec is reported done by the task that solved it. A
    task may finish before the owning process reads its phase, so a task may report no phase.
    """
    mutable_config.set("concretizer:concretization_cache:enable", False)
    mutable_config.set("concretizer:unify", False)
    ui = RecordingUI()
    specs = [Spec("pkg-a"), Spec("pkg-b")]

    spack.concretize.concretize_spec_pairs([(x, None) for x in specs], ui=ui)

    check_task_phases(ui, specs)
