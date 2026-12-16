# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import os

import pytest

import spack.builder
import spack.concretize


@pytest.mark.disable_clean_stage_check
def test_filter_compiler_wrappers_replaces_wrapper_paths(
    tmp_path, mock_packages, install_mockery, mock_stage, monkeypatch, working_env
):
    """Test that filter_compiler_wrappers replaces Spack wrapper paths with real compiler paths."""
    # Concretize the test package
    spec = spack.concretize.concretize_one("filter-wrapper-test")

    # Verify that the compiler packages provide non-empty compiler executables
    # This is a prerequisite for filter_compiler_wrappers to work: it needs real compiler
    # paths to substitute in place of the wrapper paths from environment variables
    assert spec["c"].package.cc, "Compiler must provide non-empty cc executable"
    assert spec["cxx"].package.cxx, "Compiler must provide non-empty cxx executable"
    assert spec["fortran"].package.fortran, "Compiler must provide non-empty fortran executable"

    # NOTE: filter_compiler_wrappers operates on a mapping of env var (e.g. CC)
    # to compiler package property, so the next bit is focused on mocking of
    # the wrappers by overwriting the env variables. If we went by accessing
    # properties on the package, we'd need to define our own compiler that sets
    # compiler_wrapper_link_paths

    # Create fake Spack wrapper directory with paths that are substrings of each other
    # This tests the sorting logic in filter_compiler_wrappers
    wrapper_dir = tmp_path / "fake_spack_wrappers"
    wrapper_dir.mkdir()

    # Create a subdirectory to test substring replacement order
    # FC wrapper path contains "cc" so we need to ensure longer paths are replaced first
    cce_dir = wrapper_dir / "cce"
    cce_dir.mkdir()

    cc_wrapper = wrapper_dir / "cc"
    cxx_wrapper = wrapper_dir / "c++"
    fc_wrapper = cce_dir / "ftn"  # Contains "cc_wrapper as substring"

    # Create the wrapper files
    cc_wrapper.write_text("#!/bin/sh\n")
    cxx_wrapper.write_text("#!/bin/sh\n")
    fc_wrapper.write_text("#!/bin/sh\n")

    # Verify our test setup: FC path must contain 'cce' (which contains 'cc')
    # This is critical for testing the substring replacement precedence
    assert "cce" in str(fc_wrapper), f"Test setup: FC must contain 'cce'. Got: {fc_wrapper}"
    assert "cc" in str(cc_wrapper), f"Test setup: CC must contain 'cc'. Got: {cc_wrapper}"
    # And verify CC is a substring of FC (the core of the test)
    assert str(cc_wrapper)[:-1] in str(fc_wrapper), (
        f"Test setup: CC path must be substring of FC path. CC={cc_wrapper}, FC={fc_wrapper}"
    )

    # Set environment to point to these wrappers
    # By monkeypatching the environment, we're simulating what Spack's build environment does:
    # it sets CC/CXX/FC to point to Spack's compiler wrappers during the build
    monkeypatch.setenv("CC", str(cc_wrapper))
    monkeypatch.setenv("CXX", str(cxx_wrapper))
    monkeypatch.setenv("FC", str(fc_wrapper))

    # Run the install phases via the builder
    builder = spack.builder.create(spec.package)
    for phase_fn in builder:
        phase_fn.execute()

    # Read the installed config file
    config_path = os.path.join(spec.prefix, "bin", "config.sh")
    assert os.path.exists(config_path), f"Config file should exist at {config_path}"

    with open(config_path, "r", encoding="utf-8") as f:
        content = f.read()

    # The fake Spack wrapper paths should have been replaced by filter_compiler_wrappers
    assert str(wrapper_dir) not in content, (
        f"Spack wrapper paths should have been replaced. Content:\n{content}"
    )

    # Verify they were replaced with real compiler paths
    # Since the package has depends_on("c"), depends_on("cxx"), depends_on("fortran"),
    # these are guaranteed to be in the spec
    cc_real = spec["c"].package.cc
    cxx_real = spec["cxx"].package.cxx
    fc_real = spec["fortran"].package.fortran

    assert cc_real in content, f"Expected real CC path {cc_real} in config. Content:\n{content}"
    assert cxx_real in content, f"Expected real CXX path {cxx_real} in config. Content:\n{content}"
    assert fc_real in content, f"Expected real FC path {fc_real} in config. Content:\n{content}"

    # Check that all real compiler paths are present and correct
    # To properly test substring handling, verify the exact assignments (not just that
    # the strings appear somewhere in the file)
    assert f"CC={cc_real}" in content, (
        f"Expected exact assignment CC={cc_real}. Content:\n{content}"
    )
    assert f"CXX={cxx_real}" in content, (
        f"Expected exact assignment CXX={cxx_real}. Content:\n{content}"
    )
    # Wrappers:
    # c:       /fake_spack_wrappers/cc
    # c++:     /fake_spack_wrappers/c++
    # fortran: /fake_spack_wrappers/cce/fortran
    # Underlying compiler:
    # c:       /real/c-compiler
    # c++:     /real/c++-compiler
    # fortran: /real/fortran-compiler
    # If we do the replacements in the wrong order, we will get a mangled "FC=..."
    assert f"FC={fc_real}" in content, (
        f"Expected exact assignment FC={fc_real}. If this contains mangled paths like "
        f"'/real/gcc' embedded where 'cc' was substring-replaced, that proves the "
        f"replacement order was wrong. Content:\n{content}"
    )
