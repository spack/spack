# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
from typing import List

import pytest

from spack.vendor.archspec.cpu import TARGETS

import spack.archspec
import spack.concretize
import spack.traverse
from spack.compilers.config import all_compilers_from
from spack.config import Configuration
from spack.externals import (
    DuplicateExternalError,
    ExternalDict,
    ExternalSpecError,
    ExternalSpecsParser,
    _required_target,
    complete_architecture,
    complete_variants_and_architecture,
    extract_dicts_from_configuration,
)

pytestmark = pytest.mark.usefixtures("mock_packages")


@pytest.mark.parametrize(
    "externals_dict,expected_length,expected_queries",
    [
        # Empty dictionary case
        ([], 0, {"gmake": 0}),
        # Single spec case
        (
            [{"spec": "gmake@1.0", "prefix": "/path/to/gmake"}],
            1,
            {"gmake": 1, "gmake@1.0": 1, "gmake@2.0": 0},
        ),
        # Multiple specs case
        (
            [
                {"spec": "gmake@1.0", "prefix": "/path/to/gmake1"},
                {"spec": "gmake@2.0", "prefix": "/path/to/gmake2"},
                {"spec": "gcc@1.0", "prefix": "/path/to/gcc"},
            ],
            3,
            {"gmake": 2, "gmake@2": 1, "gcc": 1, "baz": 0},
        ),
        # Case with modules and extra attributes
        (
            [
                {
                    "spec": "gmake@1.0",
                    "prefix": "/path/to/gmake",
                    "modules": ["module1", "module2"],
                    "extra_attributes": {"attr1": "value1"},
                }
            ],
            1,
            {"gmake": 1},
        ),
    ],
)
def test_basic_parsing(config, mock_packages, externals_dict, expected_length, expected_queries):
    """Tests parsing external specs, in some basic cases"""
    parser = ExternalSpecsParser(externals_dict, repo=mock_packages)

    assert len(parser.all_specs()) == expected_length
    assert len(parser.specs_by_external_id) == expected_length
    for node in parser.all_specs():
        assert node.concrete

    for query, expected in expected_queries.items():
        assert len(parser.query(query)) == expected


@pytest.mark.parametrize(
    "externals_dict,expected_triplet",
    [
        ([{"spec": "gmake@1.0", "prefix": "/path/to/gmake1"}], ("test", "debian6", "aarch64")),
        (
            [{"spec": "gmake@1.0 target=icelake", "prefix": "/path/to/gmake1"}],
            ("test", "debian6", "icelake"),
        ),
        (
            [{"spec": "gmake@1.0 platform=linux target=icelake", "prefix": "/path/to/gmake1"}],
            ("linux", "debian6", "icelake"),
        ),
        (
            [{"spec": "gmake@1.0 os=rhel8", "prefix": "/path/to/gmake1"}],
            ("test", "rhel8", "aarch64"),
        ),
    ],
)
def test_external_specs_architecture_completion(
    config, mock_packages, externals_dict: List[ExternalDict], expected_triplet, monkeypatch
):
    """Tests the completion of external specs architectures when using the default behavior"""
    monkeypatch.setattr(spack.archspec, "HOST_TARGET_FAMILY", TARGETS["aarch64"])
    parser = ExternalSpecsParser(externals_dict, repo=mock_packages)

    expected_platform, expected_os, expected_target = expected_triplet

    for node in parser.all_specs():
        assert node.architecture is not None
        assert node.architecture.platform == expected_platform
        assert node.architecture.os == expected_os
        assert node.target == expected_target


def test_external_specs_parser_with_missing_packages(config, mock_packages):
    """Tests the parsing of external specs when some packages are missing"""
    externals_dict: List[ExternalDict] = [
        {"spec": "gmake@1.0", "prefix": "/path/to/gmake1"},
        {"spec": "gmake@2.0", "prefix": "/path/to/gmake2"},
        {"spec": "gcc@1.0", "prefix": "/path/to/gcc"},
        # This package does not exist in the builtin_mock repository
        {"spec": "baz@1.0", "prefix": "/path/to/baz"},
    ]

    external_specs = ExternalSpecsParser(
        externals_dict, repo=mock_packages, allow_nonexisting=True
    ).all_specs()
    assert len(external_specs) == 3
    assert len([x for x in external_specs if x.satisfies("gmake")]) == 2
    assert len([x for x in external_specs if x.satisfies("gcc")]) == 1

    with pytest.raises(ExternalSpecError, match="Package 'baz' does not exist"):
        ExternalSpecsParser(externals_dict, repo=mock_packages, allow_nonexisting=False)


def test_externals_with_duplicate_id(config, mock_packages):
    """Tests the parsing of external specs when some specs have the same id"""
    externals_dict: List[ExternalDict] = [
        {"spec": "gmake@1.0", "prefix": "/path/to/gmake1", "id": "gmake"},
        {"spec": "gmake@2.0", "prefix": "/path/to/gmake2", "id": "gmake"},
        {"spec": "gcc@1.0", "prefix": "/path/to/gcc", "id": "gcc"},
    ]

    with pytest.raises(DuplicateExternalError, match="cannot have the same external id"):
        ExternalSpecsParser(externals_dict, repo=mock_packages)


@pytest.mark.parametrize(
    "externals_dicts,expected,not_expected",
    [
        # o ascent@0.9.2
        # o adios2@2.7.1
        # o bzip2@1.0.8
        (
            [
                {
                    "spec": "ascent@0.9.2+adios2+shared",
                    "prefix": "/user/path",
                    "id": "ascent",
                    "dependencies": [{"id": "adios2", "deptypes": ["build", "link"]}],
                },
                {
                    "spec": "adios2@2.7.1+shared",
                    "prefix": "/user/path",
                    "id": "adios2",
                    "dependencies": [{"id": "bzip2", "deptypes": ["build", "link"]}],
                },
                {"spec": "bzip2@1.0.8+shared", "prefix": "/user/path", "id": "bzip2"},
            ],
            {
                "ascent": ["%[deptypes=build,link] adios2@2.7.1"],
                "adios2": ["%[deptypes=build,link] bzip2@1.0.8"],
            },
            {},
        ),
        # o ascent@0.9.2
        # |\
        # | o adios2@2.7.1
        # |/
        # o bzip2@1.0.8
        (
            [
                {
                    "spec": "ascent@0.9.2+adios2+shared",
                    "prefix": "/user/path",
                    "id": "ascent",
                    "dependencies": [
                        {"id": "adios2", "deptypes": "link"},
                        {"id": "bzip2", "deptypes": "run"},
                    ],
                },
                {
                    "spec": "adios2@2.7.1+shared",
                    "prefix": "/user/path",
                    "id": "adios2",
                    "dependencies": [{"id": "bzip2", "deptypes": ["build", "link"]}],
                },
                {"spec": "bzip2@1.0.8+shared", "prefix": "/user/path", "id": "bzip2"},
            ],
            {
                "ascent": ["%[deptypes=link] adios2@2.7.1", "%[deptypes=run] bzip2@1.0.8"],
                "adios2": ["%[deptypes=build,link] bzip2@1.0.8"],
            },
            {
                "ascent": [
                    "%[deptypes=build] adios2@2.7.1",
                    "%[deptypes=run] adios2@2.7.1",
                    "%[deptypes=build] bzip2@1.0.8",
                    "%[deptypes=link] bzip2@1.0.8",
                ]
            },
        ),
        # Same, but specifying dependencies by spec: instead of id:
        (
            [
                {
                    "spec": "ascent@0.9.2+adios2+shared",
                    "prefix": "/user/path",
                    "dependencies": [
                        {"spec": "adios2", "deptypes": "link"},
                        {"spec": "bzip2", "deptypes": "run"},
                    ],
                },
                {
                    "spec": "adios2@2.7.1+shared",
                    "prefix": "/user/path",
                    "dependencies": [{"spec": "bzip2", "deptypes": ["build", "link"]}],
                },
                {"spec": "bzip2@1.0.8+shared", "prefix": "/user/path"},
            ],
            {
                "ascent": ["%[deptypes=link] adios2@2.7.1", "%[deptypes=run] bzip2@1.0.8"],
                "adios2": ["%[deptypes=build,link] bzip2@1.0.8"],
            },
            {
                "ascent": [
                    "%[deptypes=build] adios2@2.7.1",
                    "%[deptypes=run] adios2@2.7.1",
                    "%[deptypes=build] bzip2@1.0.8",
                    "%[deptypes=link] bzip2@1.0.8",
                ]
            },
        ),
        # Inline specification for
        # o mpileaks@2.2
        # | \
        # |  o callpath@1.0
        # | /
        # o gcc@15.0.1
        (
            [
                [
                    {"spec": "mpileaks@2.2 %gcc %callpath", "prefix": "/user/path"},
                    {"spec": "callpath@1.0", "prefix": "/user/path"},
                    {"spec": "gcc@15.0.1 languages=c,c++", "prefix": "/user/path"},
                ],
                {"mpileaks": ["%[deptypes=build] gcc@15", "%[deptypes=build,link] callpath@1.0"]},
                {"mpileaks": ["%[deptypes=link] gcc@15"]},
            ]
        ),
        # CMake dependency should be inferred of `deptypes=build`
        # o cmake-client
        # |
        # o cmake@3.23.1
        (
            [
                [
                    {"spec": "cmake-client@1.0 %cmake", "prefix": "/user/path"},
                    {"spec": "cmake@3.23.1", "prefix": "/user/path"},
                ],
                {"cmake-client": ["%[deptypes=build] cmake"]},
                {"cmake-client": ["%[deptypes=link] cmake", "%[deptypes=run] cmake"]},
            ]
        ),
    ],
)
def test_externals_with_dependencies(
    config, mock_packages, externals_dicts: List[ExternalDict], expected, not_expected
):
    """Tests constructing externals with dependencies"""
    parser = ExternalSpecsParser(externals_dicts, repo=mock_packages)

    for query_spec, expected_list in expected.items():
        result = parser.query(query_spec)
        assert len(result) == 1
        assert all(result[0].satisfies(c) for c in expected_list)

    for query_spec, not_expected_list in not_expected.items():
        result = parser.query(query_spec)
        assert len(result) == 1
        assert all(not result[0].satisfies(c) for c in not_expected_list)

    # Assert all nodes have the namespace set
    for node in spack.traverse.traverse_nodes(parser.all_specs()):
        assert node.namespace is not None


@pytest.mark.parametrize(
    "externals_dicts,expected_length,not_expected",
    [
        ([{"spec": "mpileaks", "prefix": "/user/path", "id": "mpileaks"}], 0, ["mpileaks"]),
        ([{"spec": "mpileaks@2:", "prefix": "/user/path", "id": "mpileaks"}], 0, ["mpileaks"]),
    ],
)
def test_externals_without_concrete_version(
    config, mock_packages, externals_dicts: List[ExternalDict], expected_length, not_expected
):
    """Tests parsing externals, when some dicts are malformed and don't have a concrete version"""
    parser = ExternalSpecsParser(externals_dicts, repo=mock_packages)
    result = parser.all_specs()

    assert len(result) == expected_length
    for c in not_expected:
        assert all(not s.satisfies(c) for s in result)


@pytest.mark.parametrize(
    "externals_dict,completion_fn,expected,not_expected",
    [
        (
            [{"spec": "mpileaks@2.3", "prefix": "/user/path"}],
            complete_architecture,
            {"mpileaks": ["platform=test"]},
            {"mpileaks": ["debug=*", "opt=*", "shared=*", "static=*"]},
        ),
        (
            [{"spec": "mpileaks@2.3", "prefix": "/user/path"}],
            complete_variants_and_architecture,
            {"mpileaks": ["platform=test", "~debug", "~opt", "+shared", "+static"]},
            {"mpileaks": ["+debug", "+opt", "~shared", "~static"]},
        ),
    ],
)
def test_external_node_completion(
    config,
    mock_packages,
    externals_dict: List[ExternalDict],
    completion_fn,
    expected,
    not_expected,
):
    """Tests the completion of external specs with different node completion"""
    parser = ExternalSpecsParser(externals_dict, repo=mock_packages, complete_node=completion_fn)

    for query_spec, expected_list in expected.items():
        result = parser.query(query_spec)
        assert len(result) == 1
        for expected in expected_list:
            assert result[0].satisfies(expected)

    for query_spec, expected_list in not_expected.items():
        result = parser.query(query_spec)
        assert len(result) == 1
        for expected in expected_list:
            assert not result[0].satisfies(expected)

    # Assert all nodes have the namespace set
    for node in spack.traverse.traverse_nodes(parser.all_specs()):
        assert node.namespace is not None


@pytest.mark.regression("52179")
def test_external_spec_single_valued_variant_type_is_corrected(config, mock_packages):
    """Tests that an external spec string including a single-valued variant is parsed correctly."""
    externals_dict = [
        {"spec": "dual-cmake-autotools@1.0 build_system=mock_autotools", "prefix": "/usr/dual"}
    ]
    parser = ExternalSpecsParser(
        externals_dict, repo=mock_packages, complete_node=complete_variants_and_architecture
    )
    specs = parser.all_specs()
    assert len(specs) == 1
    spec = specs[0]

    # Single-valued variants return the value, not a tuple of values
    build_system_value = spec.variants["build_system"].value
    assert build_system_value == "mock_autotools", (
        f"Expected 'mock_autotools' but got {build_system_value!r} "
        f"(type: {type(build_system_value).__name__})"
    )


@pytest.mark.regression("52179")
def test_external_spec_multi_valued_variant_is_not_changed(config, mock_packages):
    """Tests that multi-valued variants in external specs are preserved as they are, even if the
    definition in package.py says otherwise.
    """
    # Package.py prescribes a single-valued variant in this case
    externals_dict = [{"spec": "variant-values@1.0 v=foo,bar", "prefix": "/usr/variant-values"}]
    parser = ExternalSpecsParser(
        externals_dict, repo=mock_packages, complete_node=complete_variants_and_architecture
    )
    specs = parser.all_specs()
    assert len(specs) == 1
    assert specs[0].variants["v"].value == ("bar", "foo")


@pytest.mark.regression("52643")
def test_external_compiler_with_non_compiler_dependency(
    mutable_config: Configuration, mock_packages
):
    packages_config = {
        "compiler-with-deps": {
            "externals": [
                {
                    "spec": "compiler-with-deps@1",
                    "prefix": "/usr",
                    "extra_attributes": {
                        "compilers": {
                            "c": "/usr/bin/gcc",
                            "cxx": "/usr/bin/g++",
                            "fortran": "/usr/bin/gfortran",
                        }
                    },
                    "dependencies": [{"id": "bin_id", "deptypes": ["run", "link"]}],
                }
            ]
        },
        "binutils-for-test": {
            "externals": [{"spec": "binutils-for-test@1", "prefix": "/usr", "id": "bin_id"}]
        },
    }
    with mutable_config.override("packages", packages_config) as cfg:
        valid_compilers = all_compilers_from(cfg, repo=mock_packages)
        for c in valid_compilers:
            if c.name == "compiler-with-deps":
                assert c.external
                assert c["binutils-for-test"].external


@pytest.mark.regression("52943")
@pytest.mark.parametrize(
    "external_spec,expected,not_expected",
    [
        # The declared defaults, 'mock_cmake' and 'new', are available on this version
        (
            "conditional-build-system@2.0",
            ["build_system=mock_cmake", "flavor=new"],
            ["build_system=mock_autotools", "flavor=old", "+static", "~static"],
        ),
        # The declared defaults are not available on this version
        (
            "conditional-build-system@1.0",
            ["build_system=mock_autotools", "flavor=old", "~static"],
            ["build_system=mock_cmake", "flavor=new"],
        ),
        # A value given by the user is never overridden
        (
            "conditional-build-system@1.0 flavor=old",
            ["build_system=mock_autotools", "flavor=old"],
            ["flavor=new"],
        ),
    ],
)
def test_external_completion_skips_unavailable_default_values(
    config, mock_packages, external_spec, expected, not_expected
):
    """Tests that completing an external spec doesn't use variant values that are conditional on
    a version the external doesn't have.
    """
    externals_dict: List[ExternalDict] = [{"spec": external_spec, "prefix": "/usr"}]
    parser = ExternalSpecsParser(
        externals_dict, repo=mock_packages, complete_node=complete_variants_and_architecture
    )

    specs = parser.all_specs()
    assert len(specs) == 1
    for constraint in expected:
        assert specs[0].satisfies(constraint), f"{specs[0]} does not satisfy {constraint}"
    for constraint in not_expected:
        assert not specs[0].satisfies(constraint), f"{specs[0]} satisfies {constraint}"


@pytest.mark.regression("52943")
def test_external_with_unavailable_default_value_is_usable(mutable_config: Configuration):
    """Tests that an external can be used when the default value of one of its variants is
    conditional on a version the external doesn't have.
    """
    packages_config = {
        "conditional-build-system": {
            "externals": [{"spec": "conditional-build-system@1.0", "prefix": "/usr"}],
            "buildable": False,
        }
    }
    with mutable_config.override("packages", packages_config):
        s = spack.concretize.concretize_one("conditional-build-system@1.0")

    assert s.external
    assert s.satisfies("build_system=mock_autotools")
    assert s.satisfies("flavor=old")


@pytest.mark.regression("52943")
def test_external_with_value_conditional_on_another_version(mutable_config: Configuration):
    """Tests that an external declared with a variant value that is conditional on a version the
    external doesn't have is still used, since the external spec is concrete.
    """
    packages_config = {
        "conditional-build-system": {
            # 'flavor=new' is declared 'when="@2:"', so it is not available at v1.0
            "externals": [{"spec": "conditional-build-system@1.0 flavor=new", "prefix": "/usr"}],
            "buildable": False,
        }
    }
    with mutable_config.override("packages", packages_config):
        s = spack.concretize.concretize_one("conditional-build-system@1.0")

    assert s.external
    assert s.satisfies("flavor=new")


@pytest.mark.regression("53505")
@pytest.mark.parametrize(
    "host_family,require,expected",
    [
        # one_of with multiple CPU families
        ("x86_64", [{"one_of": ["target=x86_64_v3", "target=armv8.2a"]}], "x86_64_v3"),
        ("aarch64", [{"one_of": ["target=x86_64_v3", "target=armv8.2a"]}], "armv8.2a"),
        ("ppc64le", [{"one_of": ["target=x86_64_v3", "target=armv8.2a"]}], ""),
        # any_of with multiple CPU families
        ("x86_64", [{"any_of": ["target=x86_64_v3", "target=armv8.2a"]}], "x86_64_v3"),
        ("aarch64", [{"any_of": ["target=x86_64_v3", "target=armv8.2a"]}], "armv8.2a"),
        # Comma-separated target list
        ("x86_64", "target=x86_64_v3,armv8.2a", "x86_64_v3"),
        ("aarch64", "target=x86_64_v3,armv8.2a", "armv8.2a"),
        ("ppc64le", "target=x86_64_v3,armv8.2a", ""),
        ("x86_64", ["target=x86_64_v3,armv8.2a"], "x86_64_v3"),
        # Conditional spec with when clauses
        (
            "x86_64",
            [
                {"spec": "target=x86_64_v3", "when": "target=x86_64:"},
                {"spec": "target=armv8.2a", "when": "target=aarch64:"},
            ],
            "x86_64_v3",
        ),
        (
            "aarch64",
            [
                {"spec": "target=x86_64_v3", "when": "target=x86_64:"},
                {"spec": "target=armv8.2a", "when": "target=aarch64:"},
            ],
            "armv8.2a",
        ),
        (
            "ppc64le",
            [
                {"spec": "target=x86_64_v3", "when": "target=x86_64:"},
                {"spec": "target=armv8.2a", "when": "target=aarch64:"},
            ],
            "",
        ),
        # Ambiguous multiple targets within the same host family
        ("x86_64", [{"one_of": ["target=x86_64_v3", "target=x86_64_v4"]}], ""),
        ("x86_64", "target=x86_64_v3,x86_64_v4", ""),
        ("x86_64", "target=x86_64_v3,x86_64_v4,armv8.2a", ""),
        ("aarch64", "target=x86_64_v3,x86_64_v4,armv8.2a", "armv8.2a"),
        # Non-target alternative in one_of means target is not strictly required
        ("x86_64", [{"one_of": ["target=x86_64_v3", "%gcc"]}], ""),
        # Target ranges preserve existing conservative behavior
        ("x86_64", "target=:x86_64_v3", ""),
        ("x86_64", "target=x86_64:x86_64_v3", "x86_64"),
        ("x86_64", "target=x86_64:", "x86_64"),
        # Single unknown target is preserved
        ("x86_64", "target=unknown_custom_target", "unknown_custom_target"),
        # Non-target `when` conditions must not be applied unconditionally
        ("x86_64", [{"when": "%gcc", "spec": "target=x86_64_v3"}], ""),
        ("x86_64", [{"when": "target=x86_64: %gcc", "spec": "target=x86_64_v3"}], ""),
        ("x86_64", [{"when": "@12:", "spec": "target=x86_64_v3"}], ""),
        ("x86_64", [{"when": "+mpi", "spec": "target=x86_64_v3"}], ""),
    ],
)
def test_required_target_multi_family(host_family, require, expected, monkeypatch):
    """Tests extracting required target across CPU families and requirement formats."""
    monkeypatch.setattr(spack.archspec, "HOST_TARGET_FAMILY", TARGETS[host_family])
    assert _required_target({"require": require}) == expected


@pytest.mark.regression("53505")
@pytest.mark.parametrize(
    "host_family,expected", [("x86_64", "x86_64_v3"), ("aarch64", "armv8.2a")]
)
def test_extract_dicts_multi_family_required_target(host_family, expected, monkeypatch):
    """Tests that extract_dicts_from_configuration applies the host-matching required target."""
    monkeypatch.setattr(spack.archspec, "HOST_TARGET_FAMILY", TARGETS[host_family])
    packages_yaml = {
        "all": {"require": [{"one_of": ["target=x86_64_v3", "target=armv8.2a"]}]},
        "gcc": {"externals": [{"spec": "gcc@12.2.0", "prefix": "/usr"}]},
    }
    extracted = extract_dicts_from_configuration(packages_yaml)
    assert len(extracted) == 1
    assert extracted[0]["required_target"] == expected
