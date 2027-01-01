# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os
import sys

import pytest

import spack.caches
import spack.compilers.config
import spack.compilers.libraries
import spack.config
import spack.environment as ev
import spack.repo
import spack.spec
import spack.util.spack_yaml as syaml
from spack.test.utilities import UnusableGlobal

#: conftest.py disables compiler detection for every test, but some tests below need the real one
_init_packages_yaml = spack.compilers.config._init_packages_yaml


@pytest.mark.skipif(sys.platform == "win32", reason="Cannot execute bash script on Windows")
def test_compilers_config_reads_no_global(
    mutable_config, mock_packages, mock_executable, monkeypatch
):
    """Tests that the functions in spack.compilers.config read the configuration and the compiler
    cache only from their arguments.
    """
    gcc_path = mock_executable(
        "gcc",
        output="""\
for arg in "$@"; do
    if [ "$arg" = -dumpversion ]; then
        echo '4.5.3'
    fi
done
""",
    )
    prefix = gcc_path.parent.parent
    arch = spack.spec.ArchSpec.default_arch()
    # The repository indexes are built lazily through a cache created from spack.config.CONFIG
    mock_packages.packages_with_tags("compiler")

    with monkeypatch.context() as m:
        for module, attribute in [
            (spack.config, "CONFIG"),
            (spack.caches, "MISC_CACHE"),
            (spack.compilers.libraries, "COMPILER_CACHE"),
        ]:
            m.setattr(module, attribute, UnusableGlobal(f"{module.__name__}.{attribute}"))

        # spack.repo.PATH is broken only for detection: CompilerRemover reads it in satisfies
        with monkeypatch.context() as detection:
            detection.setattr(spack.repo, "PATH", UnusableGlobal("spack.repo.PATH"))

            new_compilers = spack.compilers.config.find_compilers(
                [str(prefix)],
                config=mutable_config,
                repo=mock_packages,
                scope="site",
                max_workers=1,
            )
            assert [x.format("{name}@{version}") for x in new_compilers] == ["gcc@4.5.3"]

        all_compilers = spack.compilers.config.all_compilers(
            mutable_config, repo=mock_packages, init_config=False
        )
        gcc = [x for x in all_compilers if x.satisfies("gcc@=4.5.3")]
        assert len(gcc) == 1
        assert gcc[0].external_path == str(prefix)

        assert gcc[0] in spack.compilers.config.compilers_for_arch(
            arch, config=mutable_config, repo=mock_packages
        )
        assert not spack.compilers.config.select_new_compilers(
            gcc, config=mutable_config, repo=mock_packages
        )
        assert mutable_config.get_config_filename(
            "site", "packages"
        ) in spack.compilers.config.compiler_config_files(mutable_config, repo=mock_packages)

        detector = spack.compilers.libraries.CompilerPropertyDetector(
            gcc[0], repo=mock_packages, cache=spack.compilers.libraries.CompilerCache()
        )
        assert detector.implicit_rpaths() == []

        remover = spack.compilers.config.CompilerRemover(mutable_config, repo=mock_packages)
        removed = remover.mark_compilers(match="gcc@4.5.3", scope="site")
        assert [x.format("{name}@{version}") for x in removed] == ["gcc@4.5.3"]
        remover.flush()

        assert not any(
            x.satisfies("gcc@=4.5.3")
            for x in spack.compilers.config.all_compilers(
                mutable_config, repo=mock_packages, init_config=False
            )
        )


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
@pytest.mark.parametrize("view_version", ["12.1.0", "9.4.0"])
def test_find_compilers_ignores_view_of_active_environment(
    view_version,
    no_packages_yaml,
    mock_packages,
    mutable_mock_env_path,
    mock_executable,
    monkeypatch,
    tmp_path,
):
    """Tests that a compiler in the view of the active environment is not configured as an
    external, and that it doesn't hide a system compiler with the same version.
    """
    view_gcc = mock_executable("gcc", output=f"echo {view_version}", subdir=("env-view", "bin"))
    system_gcc = mock_executable("gcc", output="echo 9.4.0", subdir=("system", "bin"))
    monkeypatch.setenv("PATH", f"{view_gcc.parent}{os.pathsep}{system_gcc.parent}")

    with ev.create("test", with_view=tmp_path / "env-view"):
        new_compilers = spack.compilers.config.find_compilers(
            config=no_packages_yaml, repo=mock_packages, scope="site", max_workers=1
        )

    assert [x.external_path for x in new_compilers] == [str(tmp_path / "system")]


@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
def test_find_compilers_searches_view_given_as_path_hint(
    no_packages_yaml, mock_packages, mutable_mock_env_path, mock_executable, tmp_path
):
    """Tests that the view of the active environment is searched if explicitly requested."""
    view_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("env-view", "bin"))

    with ev.create("test", with_view=tmp_path / "env-view"):
        new_compilers = spack.compilers.config.find_compilers(
            [str(view_gcc.parent)],
            config=no_packages_yaml,
            repo=mock_packages,
            scope="site",
            max_workers=1,
        )

    assert [x.external_path for x in new_compilers] == [str(tmp_path / "env-view")]


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Libraries are not searched in an environment variable on Windows")
def test_find_compilers_ignores_libraries_if_only_the_view_is_in_path(
    no_packages_yaml, mock_packages, mutable_mock_env_path, mock_executable, monkeypatch, tmp_path
):
    """Tests that the view is not searched for libraries when skipping it leaves no directory
    to search. An empty list of hints makes the search for libraries use its default paths.
    """
    view_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("env-view", "bin"))
    view_lib = tmp_path / "env-view" / "lib"
    view_lib.mkdir()
    (view_lib / "libmock-external.a").touch()

    @classmethod
    def _determine_spec_details(cls, prefix, files_in_prefix):
        return spack.spec.Spec.from_detection(
            "gcc@12.1.0 languages=c", external_path=os.path.dirname(prefix)
        )

    gcc_cls = mock_packages.get_pkg_class("gcc")
    monkeypatch.setattr(gcc_cls, "libraries", [r"^libmock-external\.a$"], raising=False)
    monkeypatch.setattr(gcc_cls, "determine_spec_details", _determine_spec_details)

    variable = "DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"
    monkeypatch.setenv(variable, str(view_lib))
    monkeypatch.setenv("PATH", str(view_gcc.parent))

    with ev.create("test", with_view=tmp_path / "env-view"):
        new_compilers = spack.compilers.config.find_compilers(
            config=no_packages_yaml, repo=mock_packages, scope="site", max_workers=1
        )

    assert new_compilers == []


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
def test_compilers_in_view_are_not_written_to_spack_yaml(
    no_packages_yaml, mock_packages, mutable_mock_env_path, mock_executable, monkeypatch, tmp_path
):
    """Tests that, if no compiler is configured, the automatic detection done before concretizing
    an environment adds system compilers to spack.yaml, and not the ones in the view.
    """
    monkeypatch.setattr(spack.compilers.config, "_init_packages_yaml", _init_packages_yaml)
    view_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("env-view", "bin"))
    system_gcc = mock_executable("gcc", output="echo 9.4.0", subdir=("system", "bin"))
    monkeypatch.setenv("PATH", f"{view_gcc.parent}{os.pathsep}{system_gcc.parent}")

    with ev.create("test", with_view=tmp_path / "env-view") as env:
        spack.compilers.config.all_compilers(no_packages_yaml, repo=mock_packages)

    with open(env.manifest_path, encoding="utf-8") as f:
        packages = syaml.load(f)["spack"]["packages"]

    assert [x["prefix"] for x in packages["gcc"]["externals"]] == [str(tmp_path / "system")]
