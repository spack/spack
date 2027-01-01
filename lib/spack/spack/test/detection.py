# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import collections
import json
import multiprocessing
import os
import pathlib
import sys

import pytest

import spack.detection
import spack.detection.common
import spack.detection.path
import spack.environment as ev
import spack.operating_systems.windows_os as win_os
import spack.repo
import spack.spec
from spack.config import Configuration
from spack.test.utilities import UnusableGlobal


def test_detection_update_config(mutable_config: Configuration):
    # mock detected package
    detected_packages = collections.defaultdict(list)
    detected_packages["cmake"] = [spack.spec.Spec("cmake@3.27.5", external_path="/usr/bin")]

    # update config for new package
    spack.detection.common.update_configuration(detected_packages, config=mutable_config)
    # Check entries in 'packages.yaml'
    packages_yaml = mutable_config.get("packages")
    assert "cmake" in packages_yaml
    assert "externals" in packages_yaml["cmake"]
    externals = packages_yaml["cmake"]["externals"]
    assert len(externals) == 1
    external_gcc = externals[0]
    assert external_gcc["spec"] == "cmake@3.27.5"
    assert external_gcc["prefix"] == "/usr/bin"


def test_dedupe_paths(tmp_path: pathlib.Path):
    """Test that ``dedupe_paths`` deals with symlinked directories, retaining the target"""
    x = tmp_path / "x"
    y = tmp_path / "y"
    z = tmp_path / "z"

    x.mkdir()
    y.mkdir()
    z.symlink_to("x", target_is_directory=True)

    # dedupe repeated dirs, should preserve order
    assert spack.detection.path.dedupe_paths([str(x), str(y), str(x)]) == [str(x), str(y)]
    assert spack.detection.path.dedupe_paths([str(y), str(x), str(y)]) == [str(y), str(x)]

    # dedupe repeated symlinks
    assert spack.detection.path.dedupe_paths([str(z), str(y), str(z)]) == [str(z), str(y)]
    assert spack.detection.path.dedupe_paths([str(y), str(z), str(y)]) == [str(y), str(z)]

    # when both symlink and target are present, only target is retained, and it comes at the
    # priority of the first occurrence.
    assert spack.detection.path.dedupe_paths([str(x), str(y), str(z)]) == [str(x), str(y)]
    assert spack.detection.path.dedupe_paths([str(z), str(y), str(x)]) == [str(x), str(y)]
    assert spack.detection.path.dedupe_paths([str(y), str(z), str(x)]) == [str(y), str(x)]


def test_detect_specs_deduplicates_across_prefixes(tmp_path, monkeypatch, mock_packages):
    """Tests that the same spec detected at two different prefixes should yield only one result.

    Returning both causes duplicate externals in packages.yaml and non-deterministic hashes
    during concretization.
    """
    # Create two independent bin/ directories, each containing the same executable name.
    prefix_a = tmp_path / "prefix_a"
    prefix_b = tmp_path / "prefix_b"
    (prefix_a / "bin").mkdir(parents=True)
    (prefix_b / "bin").mkdir(parents=True)
    exe_a = prefix_a / "bin" / "cmake"
    exe_b = prefix_b / "bin" / "cmake"
    exe_a.touch()
    exe_b.touch()

    cmake_cls = mock_packages.get_pkg_class("cmake")

    # Patch determine_spec_details to always return the same spec, regardless of prefix.
    @classmethod
    def _same_spec(cls, prefix, exes_in_prefix):
        return spack.spec.Spec("cmake@3.17.1")

    monkeypatch.setattr(cmake_cls, "determine_spec_details", _same_spec)

    finder = spack.detection.path.ExecutablesFinder()
    detected = finder.detect_specs(
        pkg=cmake_cls, paths=[str(exe_a), str(exe_b)], repo_path=mock_packages
    )

    # Both prefixes produce cmake@3.17.1; only the first should be kept.
    assert len(detected) == 1


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
def test_by_path_ignores_view_of_active_environment(
    mutable_config, mock_packages, mutable_mock_env_path, mock_executable, monkeypatch, tmp_path
):
    """Tests that the default search, used by ``spack external find``, does not report software
    in the view of the active environment.
    """
    view_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("env-view", "bin"))
    system_gcc = mock_executable("gcc", output="echo 9.4.0", subdir=("system", "bin"))
    monkeypatch.setenv("PATH", f"{view_gcc.parent}{os.pathsep}{system_gcc.parent}")

    with ev.create("test", with_view=tmp_path / "env-view"):
        detected = spack.detection.by_path(["gcc"], repo=mock_packages, max_workers=1)

    assert [x.external_path for x in detected["gcc"]] == [str(tmp_path / "system")]


@pytest.fixture
def spawn_start_method():
    """Start worker processes with "spawn", so that they don't inherit the active environment."""
    previous = multiprocessing.get_start_method()
    multiprocessing.set_start_method("spawn", force=True)
    yield
    multiprocessing.set_start_method(previous, force=True)


@pytest.mark.regression("53352")
@pytest.mark.enable_parallelism
@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
def test_by_path_ignores_view_in_worker_processes(
    mutable_config,
    mock_packages,
    mutable_mock_env_path,
    mock_executable,
    monkeypatch,
    tmp_path,
    spawn_start_method,
):
    """Tests that the view of the active environment is ignored also when the search runs in
    processes where no environment is active.
    """
    view_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("env-view", "bin"))
    system_gcc = mock_executable("gcc", output="echo 9.4.0", subdir=("system", "bin"))
    monkeypatch.setenv("PATH", f"{view_gcc.parent}{os.pathsep}{system_gcc.parent}")

    with ev.create("test", with_view=tmp_path / "env-view"):
        detected = spack.detection.by_path(["gcc"], repo=mock_packages, max_workers=2)

    assert [x.external_path for x in detected["gcc"]] == [str(tmp_path / "system")]


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
@pytest.mark.parametrize(
    "exe_dir,link,target,path_entry",
    [
        # The root of a view in the old format is a symlink to a directory named after a hash
        ("._env-view/abcdef/bin", "env-view", "._env-view/abcdef", "env-view/bin"),
        ("._env-view/abcdef/bin", "env-view", "._env-view/abcdef", "._env-view/abcdef/bin"),
        # A nested directory in a view may be a symlink to a directory in the store
        (
            "store/gcc/libexec/gcc/bin",
            "env-view/libexec/gcc",
            "store/gcc/libexec/gcc",
            "env-view/libexec/gcc/bin",
        ),
    ],
    ids=["old-format-link", "old-format-resolved", "nested-link-to-store"],
)
def test_by_path_ignores_view_with_symlinked_directories(
    exe_dir,
    link,
    target,
    path_entry,
    mutable_config,
    mock_packages,
    mutable_mock_env_path,
    mock_executable,
    monkeypatch,
    tmp_path,
):
    """Tests that directories in a view are recognized both by their path and by the directory
    they resolve to.
    """
    mock_executable("gcc", output="echo 12.1.0", subdir=exe_dir.split("/"))
    (tmp_path / link).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / link).symlink_to(tmp_path / target, target_is_directory=True)
    system_gcc = mock_executable("gcc", output="echo 9.4.0", subdir=("system", "bin"))
    monkeypatch.setenv("PATH", f"{tmp_path / path_entry}{os.pathsep}{system_gcc.parent}")

    with ev.create("test", with_view=tmp_path / "env-view"):
        detected = spack.detection.by_path(["gcc"], repo=mock_packages, max_workers=1)

    assert [x.external_path for x in detected["gcc"]] == [str(tmp_path / "system")]


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
def test_by_path_does_not_ignore_sibling_of_view(
    mutable_config, mock_packages, mutable_mock_env_path, mock_executable, monkeypatch, tmp_path
):
    """Tests that a directory whose name starts with the name of the view is searched."""
    view_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("env-view", "bin"))
    sibling_gcc = mock_executable("gcc", output="echo 9.4.0", subdir=("env-view-tools", "bin"))
    monkeypatch.setenv("PATH", f"{view_gcc.parent}{os.pathsep}{sibling_gcc.parent}")

    with ev.create("test", with_view=tmp_path / "env-view"):
        detected = spack.detection.by_path(["gcc"], repo=mock_packages, max_workers=1)

    assert [x.external_path for x in detected["gcc"]] == [str(tmp_path / "env-view-tools")]


@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
def test_by_path_searches_view_given_as_path_hint(
    mutable_config, mock_packages, mutable_mock_env_path, mock_executable, tmp_path
):
    """Tests that the view of the active environment is searched if explicitly requested."""
    view_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("env-view", "bin"))

    with ev.create("test", with_view=tmp_path / "env-view"):
        detected = spack.detection.by_path(
            ["gcc"], repo=mock_packages, path_hints=[str(view_gcc.parent)], max_workers=1
        )

    assert [x.external_path for x in detected["gcc"]] == [str(tmp_path / "env-view")]


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Libraries are not searched in an environment variable on Windows")
def test_by_path_ignores_libraries_in_view_of_active_environment(
    mutable_config, mock_packages, mutable_mock_env_path, monkeypatch, tmp_path
):
    """Tests that the default search for libraries skips the view of the active environment."""
    view_lib, system_lib = tmp_path / "env-view" / "lib", tmp_path / "system" / "lib"
    for directory in (view_lib, system_lib):
        directory.mkdir(parents=True)
        (directory / "libmock-external.a").touch()

    @classmethod
    def _determine_spec_details(cls, prefix, libs_in_prefix):
        version = "3.4.3" if prefix == str(view_lib) else "3.23.1"
        return spack.spec.Spec.from_detection(
            f"cmake@{version}", external_path=os.path.dirname(prefix)
        )

    # No package in the mock repository is detected by its libraries
    cmake_cls = mock_packages.get_pkg_class("cmake")
    monkeypatch.setattr(cmake_cls, "libraries", [r"^libmock-external\.a$"], raising=False)
    monkeypatch.setattr(cmake_cls, "determine_spec_details", _determine_spec_details)

    variable = "DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"
    monkeypatch.setenv(variable, f"{view_lib}{os.pathsep}{system_lib}")
    monkeypatch.setenv("PATH", "")

    with ev.create("test", with_view=tmp_path / "env-view"):
        detected = spack.detection.by_path(["cmake"], repo=mock_packages, max_workers=1)

    assert [x.external_path for x in detected["cmake"]] == [str(tmp_path / "system")]


@pytest.mark.regression("53352")
@pytest.mark.parametrize("attribute,subdir", [("executables", "bin"), ("libraries", "lib")])
def test_by_path_ignores_view_in_common_windows_paths(
    attribute, subdir, mutable_config, mock_packages, mutable_mock_env_path, monkeypatch, tmp_path
):
    """Tests that the view of the active environment is not searched because of the common paths
    added on Windows, which include the entries in PATH.
    """
    view_dir, system_dir = tmp_path / "env-view" / subdir, tmp_path / "system" / subdir
    for directory in (view_dir, system_dir):
        directory.mkdir(parents=True)
        (directory / "mock-external.bat").touch()

    @classmethod
    def _determine_spec_details(cls, prefix, files_in_prefix):
        version = "3.4.3" if prefix == str(view_dir) else "3.23.1"
        return spack.spec.Spec.from_detection(
            f"cmake@{version}", external_path=os.path.dirname(prefix)
        )

    # Search only for the mock file, to not detect a cmake installed on the machine
    cmake_cls = mock_packages.get_pkg_class("cmake")
    monkeypatch.setattr(cmake_cls, "executables", [])
    monkeypatch.setattr(cmake_cls, "libraries", [], raising=False)
    monkeypatch.setattr(cmake_cls, attribute, ["^mock-external"])
    monkeypatch.setattr(cmake_cls, "determine_spec_details", _determine_spec_details)

    monkeypatch.setenv("PATH", f"{view_dir}{os.pathsep}{system_dir}")
    if sys.platform != "win32":
        monkeypatch.setattr(
            spack.detection.path,
            "common_windows_package_paths",
            lambda pkg_cls=None: [str(view_dir), str(system_dir)],
        )

    with ev.create("test", with_view=tmp_path / "env-view"):
        detected = spack.detection.by_path(["cmake"], repo=mock_packages, max_workers=1)

    assert [x.external_path for x in detected["cmake"]] == [str(tmp_path / "system")]


@pytest.mark.regression("53352")
@pytest.mark.not_on_windows("Cannot execute bash script on Windows")
def test_by_path_ignores_all_views_of_active_environment(
    mutable_config, mock_packages, mock_executable, monkeypatch, tmp_path
):
    """Tests that all the views of the active environment are ignored, not only the default one."""
    default_gcc = mock_executable("gcc", output="echo 12.1.0", subdir=("default-view", "bin"))
    other_gcc = mock_executable("gcc", output="echo 11.1.0", subdir=("other-view", "bin"))
    system_gcc = mock_executable("gcc", output="echo 9.4.0", subdir=("system", "bin"))
    monkeypatch.setenv(
        "PATH", os.pathsep.join(str(x.parent) for x in (default_gcc, other_gcc, system_gcc))
    )
    manifest = tmp_path / "env" / "spack.yaml"
    manifest.parent.mkdir()
    manifest.write_text(
        f"""\
spack:
  specs: []
  view:
    default:
      root: {tmp_path / "default-view"}
    other:
      root: {tmp_path / "other-view"}
"""
    )

    with ev.Environment(manifest.parent):
        detected = spack.detection.by_path(["gcc"], repo=mock_packages, max_workers=1)

    assert [x.external_path for x in detected["gcc"]] == [str(tmp_path / "system")]


def test_prefix_cuts_at_last_bin_or_lib(tmp_path: pathlib.Path):
    """Prefixes should be cut at the LAST occurrence
    of bin/lib/lib64, not the first, so nested paths like .../bin/gcc/bin don't
    produce a garbage prefix."""

    # nested bin: only the last "bin" should be cut
    nested_bin = tmp_path / "bin" / "gcc" / "bin"
    nested_bin.mkdir(parents=True)
    expected_bin = str(tmp_path / "bin" / "gcc")
    assert spack.detection.common.executable_prefix(str(nested_bin)) == expected_bin

    # simple, single "bin"
    simple_bin = tmp_path / "simple" / "bin"
    simple_bin.mkdir(parents=True)
    assert spack.detection.common.executable_prefix(str(simple_bin)) == str(tmp_path / "simple")

    # no "bin" component at all
    no_bin = tmp_path / "opt" / "gcc"
    no_bin.mkdir(parents=True)
    assert spack.detection.common.executable_prefix(str(no_bin)) == str(no_bin)

    # nested lib: only the last "lib" should be cut
    nested_lib = tmp_path / "lib" / "foo" / "lib"
    nested_lib.mkdir(parents=True)
    expected_lib = str(tmp_path / "lib" / "foo")
    assert spack.detection.common.library_prefix(str(nested_lib)) == expected_lib

    # nested lib64: only the last "lib64" should be cut
    nested_lib64 = tmp_path / "lib64" / "foo" / "lib64"
    nested_lib64.mkdir(parents=True)
    expected_lib64 = str(tmp_path / "lib64" / "foo")
    assert spack.detection.common.library_prefix(str(nested_lib64)) == expected_lib64

    # the innermost recognized component wins, regardless of its name
    mixed_lib = tmp_path / "lib64" / "foo" / "lib"
    mixed_lib.mkdir(parents=True)
    assert spack.detection.common.library_prefix(str(mixed_lib)) == str(tmp_path / "lib64" / "foo")


def test_prefix_before_last_supports_windows_paths():
    path = pathlib.PureWindowsPath(r"C:\Apps\Lib64\foo\LIB")
    assert (
        spack.detection.common.prefix_before_last(path, ("lib", "lib64")) == r"C:\Apps\Lib64\foo"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Skip Windows paths on not Windows")
def test_library_prefix_cuts_at_bin_on_windows(tmp_path: pathlib.Path):
    """On Windows, library prefixes fall back to cutting at the last bin directory."""
    nested_win_bin = tmp_path / "winbin" / "foo" / "bin"
    nested_win_bin.mkdir(parents=True)
    expected_win_bin = str(tmp_path / "winbin" / "foo")
    assert spack.detection.common.library_prefix(str(nested_win_bin)) == expected_win_bin


def test_detect_specs_validates_variants_with_injected_repo(tmp_path, monkeypatch, mock_packages):
    """Tests that the variants of the specs returned by determine_spec_details are validated
    against the repository passed to detect_specs, and that invalid specs are discarded.
    """
    prefixes = {"valid": tmp_path / "valid", "invalid": tmp_path / "invalid"}
    for prefix in prefixes.values():
        (prefix / "bin").mkdir(parents=True)
        (prefix / "bin" / "gcc").touch()

    gcc_cls = mock_packages.get_pkg_class("gcc")

    @classmethod
    def _determine_spec_details(cls, prefix, exes_in_prefix):
        languages = "c,c++" if prefix == str(prefixes["valid"] / "bin") else "klingon"
        return spack.spec.Spec.from_detection(
            f"gcc@9.4.0 languages={languages}", external_path=str(prefix)
        )

    monkeypatch.setattr(gcc_cls, "determine_spec_details", _determine_spec_details)

    with monkeypatch.context() as m:
        m.setattr(spack.repo, "PATH", UnusableGlobal("spack.repo.PATH"))
        detected = spack.detection.path.ExecutablesFinder().detect_specs(
            pkg=gcc_cls,
            paths=[str(p / "bin" / "gcc") for p in prefixes.values()],
            repo_path=mock_packages,
        )

    assert len(detected) == 1
    assert detected[0].external_path == str(prefixes["valid"] / "bin")
    assert detected[0].satisfies("languages=c,c++")


#: Windows SDK version used to build the mock Windows Kits and Visual Studio layouts below. The
#: value is arbitrary, the only requirement is it has the ``10.x.y.z`` format
#: of the SDK versions as recorded by the real Visual Studio Installer.
_SDK_VER = "10.0.22621.0"

#: Environment variables read by ``VisualStudioLayout``
_VS_LAYOUT_ENV_VARS = ("ProgramFiles(x86)", "ProgramData", "WDKContentRoot")

#: Location of the CMake and Ninja components within a Visual Studio installation
_VS_CMAKE_EXTENSION = pathlib.Path("Common7", "IDE", "CommonExtensions", "Microsoft", "CMake")


@pytest.fixture()
def clean_vs_env(monkeypatch):
    """Unset the environment variables read by ``VisualStudioLayout``, so tests only see the
    mock layouts they set up, and never a Visual Studio installation on the host."""
    for var in _VS_LAYOUT_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture()
def vs_root(tmp_path, monkeypatch, clean_vs_env):
    """Minimal moc Visual Studio installation tree with the CMake and Ninja components
    Patched to appear as the only Visual Studio install on the system"""
    root = tmp_path / "VS2022"
    (root / _VS_CMAKE_EXTENSION / "CMake" / "bin").mkdir(parents=True)
    (root / _VS_CMAKE_EXTENSION / "Ninja").mkdir(parents=True)
    monkeypatch.setattr(win_os.VisualStudioLayout, "find_vs_install_paths", lambda: [str(root)])
    return root


@pytest.fixture()
def kit_root(tmp_path, monkeypatch, clean_vs_env):
    """Minimal Windows Kits 10 tree with the SDK bin and lib directories, under a
    mock ``ProgramFiles(x86)`` directory."""
    pf86 = tmp_path / "ProgramFiles86"
    kit = pf86 / "Windows Kits" / "10"
    for arch in ("x64", "x86"):
        (kit / "bin" / _SDK_VER / arch).mkdir(parents=True)
    for api in ("um", "ucrt"):
        (kit / "Lib" / _SDK_VER / api / "x64").mkdir(parents=True)
    monkeypatch.setenv("ProgramFiles(x86)", str(pf86))
    return pf86


@pytest.fixture()
def vs_state_json(tmp_path, monkeypatch, vs_root):
    """Mock ``ProgramData`` directory with the instance ``state.json`` of ``vs_root``.

    The Visual Studio Installer writes a ``state.json`` file per Visual Studio instance under
    ``%ProgramData%/Microsoft/VisualStudio/Packages/_Instances``. It lists the packages
    installed in that instance, including the Windows SDK, which is how ``VisualStudioLayout``
    finds out which SDK versions in the Windows Kits tree were installed by Visual Studio.
    """
    programdata = tmp_path / "ProgramData"
    instance_dir = (
        programdata / "Microsoft" / "VisualStudio" / "Packages" / "_Instances" / "ABCDEF"
    )
    instance_dir.mkdir(parents=True)
    state = {
        "installationPath": str(vs_root),
        "packages": [
            {"id": "Microsoft.Windows.SDK.CPP", "version": _SDK_VER},
            {"id": "Microsoft.Windows.UniversalCRT.Tools.x64", "version": _SDK_VER},
        ],
    }
    (instance_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setenv("ProgramData", str(programdata))
    return programdata


@pytest.mark.only_windows("Test is for Windows specific behavior")
@pytest.mark.parametrize(
    "find_paths,relative_path",
    [
        ("find_cmake_paths", _VS_CMAKE_EXTENSION / "CMake" / "bin"),
        ("find_ninja_paths", _VS_CMAKE_EXTENSION / "Ninja"),
    ],
    ids=["cmake", "ninja"],
)
def test_visual_studio_bundled_tool_paths(find_paths, relative_path, vs_root):
    """Tests that the CMake and Ninja finders return the location of each tool within the
    Visual Studio installation."""
    paths = getattr(win_os.VisualStudioLayout, find_paths)()
    assert paths == [str(vs_root / relative_path)]


@pytest.mark.only_windows("Test is for Windows specific behavior")
@pytest.mark.parametrize(
    "llvm_bin_dirs",
    [
        # Current layout, with one bin directory per architecture
        [("x64", "bin"), ("ARM64", "bin")],
        # Older layout, without architecture subdirectories
        [("bin",)],
        # LLVM component not installed
        [],
    ],
    ids=["per-arch-layout", "flat-layout", "not-installed"],
)
def test_visual_studio_llvm_paths(llvm_bin_dirs, vs_root):
    """Tests that ``find_llvm_paths`` returns exactly the LLVM bin directories present in the
    Visual Studio installation, for both the per-architecture and the flat layout, and returns
    nothing when LLVM is not installed."""
    llvm_root = vs_root / "VC" / "Tools" / "Llvm"
    expected = []
    for parts in llvm_bin_dirs:
        bin_dir = llvm_root.joinpath(*parts)
        bin_dir.mkdir(parents=True)
        expected.append(str(bin_dir))

    assert win_os.VisualStudioLayout.find_llvm_paths() == expected


@pytest.mark.only_windows("Test is for Windows specific behavior")
def test_visual_studio_sdk_paths(vs_root, kit_root, vs_state_json):
    """Tests that the SDK bin and lib finders return the Windows Kits directories of the SDK
    version listed in the Visual Studio instance state.json."""
    kit = kit_root / "Windows Kits" / "10"
    expected_bin = {str(kit / "bin" / _SDK_VER / arch) for arch in ("x64", "x86")}
    expected_lib = {str(kit / "Lib" / _SDK_VER / api / "x64") for api in ("um", "ucrt")}

    assert set(win_os.VisualStudioLayout.find_sdk_bin_paths()) == expected_bin
    assert set(win_os.VisualStudioLayout.find_sdk_lib_paths()) == expected_lib


@pytest.mark.only_windows("Test is for Windows specific behavior")
@pytest.mark.parametrize("unset_var", ["ProgramFiles(x86)", "ProgramData"])
def test_visual_studio_sdk_paths_need_kits_and_state_json(
    unset_var, vs_root, kit_root, vs_state_json, monkeypatch
):
    """Tests that the SDK bin and lib finders return nothing when either the Windows Kits tree
    (``ProgramFiles(x86)``) or the Visual Studio instance state.json (``ProgramData``) cannot
    be located."""
    monkeypatch.delenv(unset_var)
    assert win_os.VisualStudioLayout.find_sdk_bin_paths() == []
    assert win_os.VisualStudioLayout.find_sdk_lib_paths() == []


@pytest.mark.only_windows("Test is for Windows specific behavior")
@pytest.mark.parametrize("wdk_installed", [True, False], ids=["sdk-and-wdk", "sdk-only"])
def test_windows_kit_wdk_paths(wdk_installed, kit_root):
    """Tests that, with ``WDKContentRoot`` unset, ``find_windows_driver_development_kit_paths``
    returns the kernel-mode (km) lib directories of the Windows Kits tree, and returns nothing
    when the tree only contains the SDK."""
    km_dir = kit_root / "Windows Kits" / "10" / "Lib" / _SDK_VER / "km" / "x64"
    if wdk_installed:
        km_dir.mkdir(parents=True)

    expected = [str(km_dir)] if wdk_installed else []
    assert win_os.WindowsKitExternalPaths.find_windows_driver_development_kit_paths() == expected
