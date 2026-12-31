# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Regression tests for concretizer error messages.

Every test asserts two properties:
1. The correct exception type is raised.
2. The message contains every "actionable part" -- a string from the user's
   input (spec token, config key, package name) that helps identify what to
   change.
"""

import pathlib
from io import StringIO
from typing import List

import pytest

import spack.concretize
import spack.error
import spack.main
import spack.solver.asp
import spack.spec
from spack.config import Configuration

version_error_messages = [
    "Cannot satisfy",
    "        required because quantum-espresso depends on fftw@:1.0",
    "          required because quantum-espresso ^fftw@1.1: requested explicitly",
    "        required because quantum-espresso ^fftw@1.1: requested explicitly",
]

external_error_messages = [
    "Cannot build quantum-espresso, since it is configured `buildable:false` and "
    "no externals satisfy the request"
]

variant_error_messages = [
    "'fftw' requires conflicting variant values '~mpi' and '+mpi'",
    "        required because quantum-espresso depends on fftw+mpi when +invino",
    "          required because quantum-espresso+invino ^fftw~mpi requested explicitly",
    "        required because quantum-espresso+invino ^fftw~mpi requested explicitly",
]

external_config = {
    "packages:quantum-espresso": {
        "buildable": False,
        "externals": [{"spec": "quantum-espresso@1.0~veritas", "prefix": "/path/to/qe"}],
    }
}


@pytest.mark.parametrize(
    "error_messages,config_set,spec",
    [
        (version_error_messages, {}, "quantum-espresso^fftw@1.1:"),
        (external_error_messages, external_config, "quantum-espresso+veritas"),
        (variant_error_messages, {}, "quantum-espresso+invino^fftw~mpi"),
    ],
)
def test_error_messages(
    error_messages, config_set, spec, mock_packages, mutable_config: Configuration
):
    for path, conf in config_set.items():
        mutable_config.set(path, conf)

    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError) as e:
        _ = spack.concretize.concretize_one(spec)

    for em in error_messages:
        assert em in str(e.value), str(e.value)


@pytest.mark.parametrize(
    "spec", ["deprecated-versions@1.1.0", "deprecated-client ^deprecated-versions@1.1.0"]
)
def test_deprecated_version_error(spec, mock_packages, mutable_config: Configuration):
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError, match="deprecated"):
        _ = spack.concretize.concretize_one(spec)

    mutable_config.set("packages:all:deprecation:allow", [{"severity": "critical"}])
    spack.concretize.concretize_one(spec)


@pytest.mark.parametrize(
    "spec", ["deprecated-versions@99.9", "deprecated-client ^deprecated-versions@99.9"]
)
def test_nonexistent_version_error(spec, mock_packages, mutable_config):
    with pytest.raises(spack.solver.asp.InvalidVersionError, match="deprecated-versions@99.9"):
        _ = spack.concretize.concretize_one(spec)


@pytest.mark.parametrize(
    "spec",
    [
        "mpileaks ^mpi target=x86_64",
        "mpileaks %mpi target=x86_64",
        "mpileaks ^mpi+debug",
        "mpi cflags=-O2",
    ],
)
def test_virtual_constrained_beyond_versions_error(spec, mock_packages, mutable_config):
    # Virtual specs support only version constraints: anything else is reserved, since it could
    # denote a property of the virtual or of its provider.
    with pytest.raises(
        spack.solver.asp.UnsatisfiableSpecError,
        match="the virtual package 'mpi' supports only version constraints",
    ) as e:
        _ = spack.concretize.concretize_one(spec)

    assert "cannot concretize" in str(e.value)


def test_internal_error_handling_formatting(tmp_path: pathlib.Path):
    log = StringIO()
    input_to_output = [
        (spack.spec.Spec("foo+x"), spack.spec.Spec("foo@=1.0~x")),
        (spack.spec.Spec("bar+y"), spack.spec.Spec("x@=1.0~y")),
        (spack.spec.Spec("baz+z"), None),
    ]
    spack.main._handle_solver_bug(
        spack.solver.asp.OutputDoesNotSatisfyInputError(input_to_output), root=tmp_path, out=log
    )

    output = log.getvalue()
    assert "the following specs were not solved:\n    - baz+z\n" in output
    assert (
        "the following specs were concretized, but do not satisfy the input:\n"
        "    - input: foo+x\n"
        "      output: foo@=1.0~x\n"
        "    - input: bar+y\n"
        "      output: x@=1.0~y"
    ) in output

    files = {f.name: str(f) for f in tmp_path.glob("spack-asp-*/*.json")}
    assert {"input-1.json", "input-2.json", "output-1.json", "output-2.json"} == set(files.keys())

    assert spack.spec.Spec.from_specfile(files["input-1.json"]) == spack.spec.Spec("foo+x")
    assert spack.spec.Spec.from_specfile(files["input-2.json"]) == spack.spec.Spec("bar+y")
    assert spack.spec.Spec.from_specfile(files["output-1.json"]) == spack.spec.Spec("foo@=1.0~x")
    assert spack.spec.Spec.from_specfile(files["output-2.json"]) == spack.spec.Spec("x@=1.0~y")


def assert_actionable_error(exc_info, *required_part: str) -> None:
    """Verify that the error message contains every required part, which is usually a string that
    the user can recognize in their own input.
    """
    msg = str(exc_info.value)
    missing = [h for h in required_part if h not in msg]
    assert not missing, f"Error message is missing parts {missing!r}\nFull message:\n{msg}"


@pytest.mark.parametrize(
    "input_spec,expected_parts",
    [
        # fftw is constrained to ~mpi by the explicit request, but quantum-espresso
        # requires fftw+mpi when +invino. Both values cannot coexist.
        pytest.param(
            "quantum-espresso+invino^fftw~mpi", ["fftw", "mpi"], id="variant_value_conflict"
        ),
        # The user requests a variant that does not exist on the package.
        pytest.param(
            "quantum-espresso+nonexistent",
            ["quantum-espresso", "nonexistent", "No such variant"],
            id="variant_undefined",
        ),
        # version_based has when="@2.0:". The error must name the variant, not the version.
        pytest.param(
            "conditional-variant-pkg@1.0+version_based",
            ["Cannot set variant 'version_based' for 'conditional-variant-pkg@1.0'", "when @2.0:"],
            id="variant_unavailable_at_version",
        ),
        # Same, with cxxstd having when="@1.60.0:" and an exact set of values being requested.
        pytest.param(
            "conditional-values-in-variant@1.50.0 cxxstd:=17",
            [
                "Cannot set variant 'cxxstd' for 'conditional-values-in-variant@1.50.0'",
                "when @1.60.0:",
            ],
            id="exact_variant_unavailable_at_version",
        ),
        # quantum-espresso has only version 1.0; @:0.1 cannot be satisfied.
        pytest.param(
            "quantum-espresso@:0.1",
            ["quantum-espresso@:0.1", "No version exists"],
            id="version_constraint_unsatisfied",
        ),
        # hypre propagates ~~shared to its deps, but openblas is explicitly +shared.
        pytest.param(
            "hypre ~~shared ^openblas +shared",
            ["shared", "hypre", "'openblas' requires conflicting variant values"],
            id="propagation_excluded",
        ),
        # dependency-foo-bar (++bar) and direct-dep-foo-bar (~~bar) both propagate
        # variant "bar" with different values to their shared transitive dependency.
        pytest.param(
            "parent-foo-bar ^dependency-foo-bar++bar ^direct-dep-foo-bar~~bar",
            ["cannot both propagate variant 'bar'"],
            id="propagation_conflict_to_dep",
        ),
        # gmake is a build dependency of a transitive dep, not directly reachable
        # via link/run from multivalue-variant.
        pytest.param(
            "multivalue-variant ^gmake",
            ["'gmake' is not a direct 'build' or 'test' dependency of 'multivalue-variant'"],
            id="literal_not_in_dag",
        ),
        # Same as above, for a virtual.
        pytest.param(
            "dttop ^vdtbuild2",
            ["'vdtbuild2' is not a direct 'build' or 'test' dependency of 'dttop'"],
            id="virtual_literal_not_in_dag",
        ),
        # The latest version of the root needs dep-with-variants@999, and the other version doesn't
        # depend on it. The error must name the version constraint.
        pytest.param(
            "non-existing-conditional-dep ^dep-with-variants@1.0",
            ["Cannot satisfy 'dep-with-variants@999'"],
            id="literal_in_dag_with_wrong_version",
        ),
        # mvapich2 file_systems uses auto_or_any_combination_of, but "auto" and "lustre"
        # come from disjoint sets and cannot be combined.
        pytest.param(
            "mvapich2 file_systems=auto,lustre",
            ["mvapich2", "file_systems", "the value 'auto' is mutually exclusive"],
            id="variant_disjoint_sets",
        ),
        # The requested platform is not the one Spack runs on. The error must name both.
        pytest.param(
            "libelf platform=linux",
            ["'libelf platform=linux' is not compatible with this machine (platform=test)"],
            id="platform_mismatch",
        ),
        # "fortan" is not a known virtual (typo of "fortran"). The error must name the
        # unknown virtual and quote the originating spec, and must not be a generic internal error.
        pytest.param(
            "zlib %c,cxx,fortan=gcc",
            ["fortan", "zlib %c,cxx,fortan=gcc", "not a known virtual"],
            id="unknown_virtual_on_edge",
        ),
        # Two unknown virtuals on the same edge: both must appear in the single error raised.
        pytest.param(
            "zlib %c,fortan,cxxxx=gcc",
            ["fortan", "cxxxx", "zlib %c,cxxxx,fortan=gcc"],
            id="two_unknown_virtuals_on_edge",
        ),
        # libdwarf links libelf, so libelf cannot be compiled with a newer gcc than libdwarf.
        # The error must name the bound, the dependency violating it, and the dependent.
        pytest.param(
            "libdwarf %gcc@9.4.0 ^libelf %gcc@10.2.1",
            [
                "a package that links or runs libelf requires it to be compiled with gcc@:9.4.0",
                "libdwarf is compiled with gcc@9.4.0, and links or runs libelf, which is "
                "compiled with gcc@10.2.1",
            ],
            id="propagated_compiler_version_bound",
        ),
    ],
)
def test_input_spec_driven_errors(
    input_spec: str, expected_parts: List[str], mock_packages, mutable_config
) -> None:
    """Tests errors caused by a token in the CLI input spec. The message must name both the
    affected package and the specific token (variant, version, flag, dep) the user supplied.
    """
    with pytest.raises(spack.error.SpackError) as exc_info:
        spack.concretize.concretize_one(input_spec)
    assert_actionable_error(exc_info, *expected_parts)


@pytest.mark.parametrize(
    "specs,expected",
    [
        # dtbuild2 is a build dependency of a build dependency of dttop
        (
            ["dttop ^dtbuild2", "dtbuild2"],
            ["'dtbuild2' is not a direct 'build' or 'test' dependency of 'dttop'"],
        ),
        # libelf does not depend on mpi
        (
            ["libelf ^mpich", "mpileaks ^mpich"],
            ["'mpich' is not a direct 'build' or 'test' dependency of 'libelf'"],
        ),
        (
            ["libelf ^mpi", "mpileaks"],
            ["'mpi' is not a direct 'build' or 'test' dependency of 'libelf'"],
        ),
    ],
)
def test_dependency_of_another_root_error(
    specs: List[str], expected: List[str], mock_packages, mutable_config: Configuration
) -> None:
    """Tests that, when specs are concretized together, a ^dependency is searched among the
    dependencies of the spec that requests it. The error must name both.
    """
    mutable_config.set("concretizer:unify", True)
    with pytest.raises(spack.solver.asp.UnsatisfiableSpecError) as exc_info:
        spack.concretize.concretize_spec_pairs([(spack.spec.Spec(x), None) for x in specs])
    assert_actionable_error(exc_info, *expected)


def test_target_not_compatible_with_host_error(mock_packages, mutable_config: Configuration):
    """With host-compatible targets only, requesting a target from another family must name the
    spec and say the machine cannot build for it, without a generic "conflicting values" message.
    """
    mutable_config.set("concretizer:targets:host_compatible", True)
    with pytest.raises(spack.error.SpackError) as exc_info:
        spack.concretize.concretize_one("libelf target=ppc64le")
    assert_actionable_error(
        exc_info, "'libelf target=ppc64le' is not compatible with this machine"
    )
    assert "Conflicting target values" not in str(exc_info.value)


def test_requirement_error_names_config_location(mock_packages, concretize_scope):
    """A requirement that cannot be satisfied must say which config file and line it came from,
    so the user knows what to edit."""
    pathlib.Path(concretize_scope, "packages.yaml").write_text(
        "packages:\n  mpileaks:\n    require:\n    - '@2.3'\n", encoding="utf-8"
    )
    with pytest.raises(spack.error.SpackError) as exc_info:
        spack.concretize.concretize_one("mpileaks@2.1")
    assert_actionable_error(
        exc_info, "@2.3 is a requirement for package mpileaks", "packages.yaml:4: "
    )


@pytest.mark.parametrize(
    "packages_config,input_spec,expected_parts",
    [
        # quantum-espresso is set buildable:false; the available external does not
        # satisfy +veritas, so no valid spec can be found.
        pytest.param(
            {
                "packages:quantum-espresso": {
                    "buildable": False,
                    "externals": [
                        {"spec": "quantum-espresso@1.0~veritas", "prefix": "/path/to/qe"}
                    ],
                }
            },
            "quantum-espresso+veritas",
            ["quantum-espresso", "it is configured `buildable:false`"],
            id="buildable_false",
        ),
        # The user provided a packages.yaml `require:` with a message field. The error must surface
        # the custom message so the user knows the policy and the package name so they can find
        # the config section.
        pytest.param(
            {
                "packages:libelf": {
                    "require": [{"spec": "%clang", "message": "must be compiled with clang"}]
                }
            },
            "libelf%gcc",
            ["libelf", "must be compiled with clang"],
            id="requirement_unsatisfied_custom_message",
        ),
        # With no custom message the error must still quote the requirement itself, not just
        # say that "a requirement" for the package could not be satisfied
        pytest.param(
            {"packages:libelf": {"require": ["%clang"]}},
            "libelf%gcc",
            ["libelf", "cannot satisfy requirement '%clang'"],
            id="requirement_unsatisfied_generic",
        ),
        # A `require:` entry names a virtual that does not exist. The error must name the
        # unknown virtual and quote the originating spec so the user can find and fix the
        # config entry.
        pytest.param(
            {"packages:zlib": {"require": ["%[virtuals=fortan]gcc"]}},
            "zlib",
            ["fortan", "%[virtuals=fortan]gcc"],
            id="unknown_virtual_in_requirement",
        ),
        # Two unknown virtuals in a single requirement spec: both must appear in the error.
        pytest.param(
            {"packages:zlib": {"require": ["%[virtuals=fortan,cxxxx]gcc"]}},
            "zlib",
            ["fortan", "cxxxx", "%[virtuals=fortan,cxxxx]gcc"],
            id="two_unknown_virtuals_in_requirement",
        ),
    ],
)
def test_config_driven_errors(
    packages_config,
    input_spec: str,
    expected_parts: List[str],
    mock_packages,
    mutable_config: Configuration,
) -> None:
    """Tests errors caused by user configuration, e,g, a setting in packages.yaml. The message must
    identify the package and the config value to fix.
    """
    for path, conf in packages_config.items():
        mutable_config.set(path, conf)

    with pytest.raises(spack.error.SpackError) as exc_info:
        spack.concretize.concretize_one(input_spec)
    assert_actionable_error(exc_info, *expected_parts)


@pytest.mark.parametrize(
    "input_spec,expected_handles",
    [
        # conflict-parent@0.9 has conflicts("^conflict~foo", when="@0.9"). When the user requests
        # `^conflict~foo` the conflict fires. The auto-generated message includes the package name
        # and the when-spec version, giving the user two places to look.
        pytest.param(
            "conflict-parent@0.9 ^conflict~foo",
            ["conflict-parent", "'^conflict~foo' conflicts with '@0.9'"],
            id="conflicts_directive",
        ),
        # requires-clang has `requires("%clang", msg="can only be compiled with Clang")`. When
        # compiled with %gcc the requirement is unsatisfied and the custom message is shown
        pytest.param("requires-clang %gcc", ["requires-clang", "Clang"], id="requires_directive"),
    ],
)
def test_package_py_driven_errors(
    input_spec: str, expected_handles: List[str], mock_packages, mutable_config
) -> None:
    """Tests errors involving directives in package.py recipes. The error message must name the
    package whose directive caused the failure.
    """
    with pytest.raises(spack.error.SpackError) as exc_info:
        spack.concretize.concretize_one(input_spec)
    assert_actionable_error(exc_info, *expected_handles)
