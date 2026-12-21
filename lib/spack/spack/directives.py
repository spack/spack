# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""This package contains directives that can be used within a package.

Directives are functions that can be called inside a package
definition to modify the package, for example::

    class OpenMpi(Package):
        depends_on("hwloc")
        provides("mpi")
        ...

``provides`` and ``depends_on`` are spack directives.

The available directives are:

* ``build_system``
* ``conflicts``
* ``depends_on``
* ``extends``
* ``license``
* ``patch``
* ``provides``
* ``resource``
* ``variant``
* ``version``
* ``requires``
* ``redistribute``
* ``drop_all_can_splice``
* ``drop_all_conflicts``
* ``drop_all_depends_on``
* ``drop_all_deprecated``
* ``drop_all_extends``
* ``drop_all_licenses``
* ``drop_all_maintainers``
* ``drop_all_patches``
* ``drop_all_provides``
* ``drop_all_requires``
* ``drop_all_redistribute``
* ``drop_all_resources``
* ``drop_all_variants``
* ``drop_all_versions``
* ``drop_can_splice``
* ``drop_conflicts``
* ``drop_deprecated``
* ``drop_depends_on``
* ``drop_extends``
* ``drop_license``
* ``drop_maintainers``
* ``drop_patch``
* ``drop_provides``
* ``drop_redistribute``
* ``drop_requires``
* ``drop_resource``
* ``drop_variant``
* ``drop_version``

They're implemented as functions that return a NamedTuple holding the arguments, which is
later called with a package class::

    @directive("example")
    def example_directive(arg1, arg2):
        return _Example(arg1, arg2)

    class _Example(NamedTuple):
        arg1: int
        arg2: int

        def __call__(self, pkg):
            arg1, arg2 = self
            # modify pkg.example based on arg1 and arg2
"""

import collections
import collections.abc
import os
import re
import warnings
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple, Type, Union

import spack.deptypes as dt
import spack.error
import spack.fetch_strategy
import spack.package_base
import spack.patch
import spack.spec
import spack.util.crypto
import spack.util.tty.color
import spack.variant
import spack.version
from spack.dependency import Dependency, intern_dependency
from spack.directives_meta import DirectiveError, directive, get_spec
from spack.enums import (
    LEGACY_DEPRECATION_LABEL,
    Deprecation,
    DeprecationReason,
    DeprecationSeverity,
)
from spack.resource import Resource
from spack.spec import EMPTY_SPEC
from spack.version import StandardVersion, VersionChecksumError, VersionError

__all__ = [
    "DirectiveError",
    "version",
    "conditional",
    "conflicts",
    "depends_on",
    "deprecated",
    "extends",
    "maintainers",
    "license",
    "provides",
    "patch",
    "variant",
    "resource",
    "build_system",
    "requires",
    "redistribute",
    "can_splice",
    "drop_all_can_splice",
    "drop_all_conflicts",
    "drop_all_depends_on",
    "drop_all_deprecated",
    "drop_all_extends",
    "drop_all_licenses",
    "drop_all_maintainers",
    "drop_all_patches",
    "drop_all_provides",
    "drop_all_redistribute",
    "drop_all_requires",
    "drop_all_resources",
    "drop_all_variants",
    "drop_all_versions",
    "drop_can_splice",
    "drop_conflicts",
    "drop_deprecated",
    "drop_depends_on",
    "drop_extends",
    "drop_license",
    "drop_maintainers",
    "drop_patch",
    "drop_provides",
    "drop_redistribute",
    "drop_requires",
    "drop_resource",
    "drop_variant",
    "drop_version",
]

_patch_order_index = 0


SpecType = str
DepType = Union[Tuple[str, ...], str]
WhenType = Optional[Union[spack.spec.Spec, str, bool]]
PackageType = Type[spack.package_base.PackageBase]
PatchesType = Union["_Patch", str, List[Union["_Patch", str]]]


def _noop(pkg: PackageType) -> None:
    """Directive callback for a statically false condition."""


def _make_when_spec(value: Union[WhenType, Tuple[str, ...]]) -> Optional[spack.spec.Spec]:
    """Create a ``Spec`` that indicates when a directive should be applied.

    Directives with ``when`` specs, e.g.:

        patch('foo.patch', when='@4.5.1:')
        depends_on('mpi', when='+mpi')
        depends_on('readline', when=sys.platform() != 'darwin')

    are applied conditionally depending on the value of the ``when``
    keyword argument.  Specifically:

      1. If the ``when`` argument is ``True``, the directive is always applied
      2. If it is ``False``, the directive is never applied
      3. If it is a ``Spec`` string, it is applied when the package's
         concrete spec satisfies the ``when`` spec.

    The first two conditions are useful for the third example case above.
    It allows package authors to include directives that are conditional
    at package definition time, in addition to ones that are evaluated
    as part of concretization.

    Arguments:
        value: a conditional Spec, constant ``bool``, or None if not supplied
           value indicating when a directive should be applied. It can also be a tuple of when
           conditions (as strings) to be combined together.

    """
    # This branch is never taken, but our WhenType type annotation allows it, so handle it too.
    if isinstance(value, spack.spec.Spec):
        return value

    if isinstance(value, tuple):
        assert value, "when stack cannot be empty"
        # avoid a copy when there's only one condition
        if len(value) == 1:
            return get_spec(value[0])
        combined_spec = _WHEN_STACK_CACHE.get(value)
        if combined_spec is None:
            # reduce the when-stack to a single spec by combining all constraints.
            combined_spec = spack.spec._CachedSpec(value[0])
            for cond in value[1:]:
                combined_spec.constrain(get_spec(cond))
            _WHEN_STACK_CACHE[value] = combined_spec
        return combined_spec

    # Unsatisfiable conditions are discarded by the caller, and never
    # added to the package class
    if value is False:
        return None

    # If there is no constraint, the directive should always apply;
    # represent this by returning the unconstrained `Spec()`, which is
    # always satisfied.
    if value is None or value is True:
        return EMPTY_SPEC

    # This is conditional on the spec
    return get_spec(value)


#: Nested `with when(...)` blocks reduce to the same spec over and over. Combined when-specs are
#: only ever used as keys of the package class dictionaries, like the single-condition ones
#: `get_spec` shares.
_WHEN_STACK_CACHE: Dict[Tuple[str, ...], spack.spec.Spec] = {}


SubmoduleCallback = Callable[[spack.package_base.PackageBase], Union[str, List[str], bool]]


@directive(("versions", "deprecations"), supports_when=False)
def version(
    ver: Union[str, int],
    # this positional argument is deprecated, use sha256=... instead
    checksum: Optional[str] = None,
    *,
    # generic version options
    preferred: Optional[bool] = None,
    deprecated: Optional[bool] = None,
    no_cache: Optional[bool] = None,
    # url fetch options
    url: Optional[str] = None,
    extension: Optional[str] = None,
    expand: Optional[bool] = None,
    fetch_options: Optional[dict] = None,
    # url archive verification options
    md5: Optional[str] = None,
    sha1: Optional[str] = None,
    sha224: Optional[str] = None,
    sha256: Optional[str] = None,
    sha384: Optional[str] = None,
    sha512: Optional[str] = None,
    # git fetch options
    git: Optional[str] = None,
    commit: Optional[str] = None,
    tag: Optional[str] = None,
    branch: Optional[str] = None,
    get_full_repo: Optional[bool] = None,
    git_sparse_paths: Optional[
        Union[List[str], Callable[[spack.package_base.PackageBase], List[str]]]
    ] = None,
    submodules: Union[SubmoduleCallback, Optional[bool]] = None,
    submodules_delete: Optional[bool] = None,
    # other version control
    svn: Optional[str] = None,
    hg: Optional[str] = None,
    cvs: Optional[str] = None,
    revision: Optional[str] = None,
    date: Optional[str] = None,
):
    """Declare a version for a package with optional metadata for fetching its code.

    Example::

        version("2.1", sha256="...")
        version("2.0", sha256="...", preferred=True)

    .. versionchanged:: v2.3

       The ``git_sparse_paths`` parameter was added.
    """
    kwargs: dict = {
        key: value
        for key, value in (
            ("sha256", sha256),
            ("sha384", sha384),
            ("sha512", sha512),
            ("preferred", preferred),
            ("deprecated", deprecated),
            ("expand", expand),
            ("url", url),
            ("extension", extension),
            ("no_cache", no_cache),
            ("fetch_options", fetch_options),
            ("git", git),
            ("svn", svn),
            ("hg", hg),
            ("cvs", cvs),
            ("get_full_repo", get_full_repo),
            ("git_sparse_paths", git_sparse_paths),
            ("branch", branch),
            ("submodules", submodules),
            ("submodules_delete", submodules_delete),
            ("commit", commit),
            ("tag", tag),
            ("revision", revision),
            ("date", date),
            ("md5", md5),
            ("sha1", sha1),
            ("sha224", sha224),
            ("checksum", checksum),
        )
        if value is not None
    }
    return _Version(ver, kwargs)


class _Version(NamedTuple):
    ver: Union[str, int]
    kwargs: dict

    def __call__(self, pkg: PackageType) -> None:
        ver, kwargs = self
        if (
            (any(s in kwargs for s in spack.util.crypto.hashes) or "checksum" in kwargs)
            and hasattr(pkg, "has_code")
            and not pkg.has_code
        ):
            raise VersionChecksumError(
                f"{pkg.name}: Checksums not allowed in no-code packages (see '{ver}' version)."
            )

        if not isinstance(ver, (int, str)):
            raise VersionError(
                f"{pkg.name}: declared version '{ver!r}' in package should be a string or int."
            )

        version = StandardVersion.from_string(str(ver))

        # Store kwargs for the package to later with a fetch_strategy.
        pkg.versions[version] = kwargs

        if kwargs.get("deprecated", False):
            _Deprecated(
                f"@={version}", "unspecified", "critical", labels=(LEGACY_DEPRECATION_LABEL,)
            )(pkg)


@directive("conflicts")
def conflicts(conflict_spec: SpecType, when: WhenType = None, msg: Optional[str] = None):
    """Declare a conflict for a package.

    A conflict is a spec that is known to be invalid. For example, a package that cannot build
    with GCC 14 and above can declare::

        conflicts("%gcc@14:")

    To express the same constraint only when the ``foo`` variant is activated::

        conflicts("%gcc@14:", when="+foo")

    Args:
        conflict_spec: constraint defining the known conflict
        when: optional condition that triggers the conflict
        msg: optional user defined message
    """
    return _Conflicts(conflict_spec, when, msg)


class _Conflicts(NamedTuple):
    conflict_spec: SpecType
    when: WhenType
    msg: Optional[str]

    def __call__(self, pkg: PackageType) -> None:
        conflict_spec, when, msg = self
        # If when is not specified the conflict always holds
        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        # Save in a list the conflicts and the associated custom messages
        conflict_spec_list = pkg.conflicts.setdefault(when_spec, [])
        msg_with_name = f"{pkg.name}: {msg}" if msg is not None else msg
        conflict_spec_list.append((get_spec(conflict_spec), msg_with_name))


@directive("deprecations", supports_when=False)
def deprecated(
    spec: Optional[SpecType] = None,
    *,
    reason: str,
    severity: str = "low",
    msg: Optional[str] = None,
    labels: Optional[Sequence[str]] = None,
):
    """Mark a spec constraint as deprecated.

    Args:
        spec: optional spec constraint (e.g. ``"@1.0"``); if omitted, the whole package
            is deprecated.
        reason: why this spec is deprecated.  One of ``"vuln"``, ``"rename"``, ``"retired"``,
            or ``"unspecified"`` when none of them applies.
        severity: how severe the deprecation is.  One of ``"low"`` (default), ``"medium"``,
            ``"high"``, ``"critical"``.
        msg: optional guidance shown when the deprecation is refused, e.g. what to use instead.
            It is required when ``reason`` is ``"unspecified"``.
        labels: optional advisory identifiers (e.g. CVE, GHSA or PYSEC ids) this deprecation
            refers to. Users can skip the deprecation by allowing all of them.
    """
    if isinstance(labels, (list, tuple)) and LEGACY_DEPRECATION_LABEL in labels:
        raise DirectiveError(
            f"label '{LEGACY_DEPRECATION_LABEL}' is reserved: Spack records it for versions "
            "declared with 'deprecated=True', so that they can be selected apart."
        )
    if reason == DeprecationReason.UNSPECIFIED.value and not msg:
        raise DirectiveError(
            f"reason '{reason}' requires a 'msg' argument: say why this spec is deprecated, "
            "and what to use instead."
        )
    return _Deprecated(spec, reason, severity, msg, labels)


class _Deprecated(NamedTuple):
    spec: Optional[SpecType]
    reason: str
    severity: str
    msg: Optional[str] = None
    labels: Optional[Sequence[str]] = None

    def __call__(self, pkg: PackageType) -> None:
        spec, reason, severity, msg, labels = self
        if isinstance(labels, str):
            raise DirectiveError(f"{pkg.name}: 'labels' must be a list of strings, not a string")

        try:
            sev = DeprecationSeverity(severity)  # type: ignore[arg-type]
        except ValueError:
            valid = ", ".join(x.name.lower() for x in DeprecationSeverity)
            raise DirectiveError(
                f"{pkg.name}: '{severity}' is not a valid severity, use one of {valid}"
            ) from None

        try:
            rsn = DeprecationReason(reason)
        except ValueError:
            valid = ", ".join(x.value for x in DeprecationReason)
            raise DirectiveError(
                f"{pkg.name}: '{reason}' is not a valid reason, use one of {valid}"
            ) from None

        constraint = get_spec(spec) if spec is not None else EMPTY_SPEC
        pkg.deprecations.setdefault(constraint, []).append(
            Deprecation(rsn, sev, tuple(labels or ()), msg)
        )


@directive("dependencies", can_patch_dependencies=True)
def depends_on(
    spec: SpecType,
    when: WhenType = None,
    type: DepType = dt.DEFAULT_TYPES,
    *,
    patches: Optional[PatchesType] = None,
):
    """Declare a dependency on another package.

    Example::

        depends_on("hwloc@2:", when="@1:", type="link")

    Args:
        spec: dependency spec
        when: condition when this dependency applies
        type: One or more of ``"build"``, ``"run"``, ``"test"``, or ``"link"`` (either a string or
            tuple). Defaults to ``("build", "link")``.
        patches: single result of :py:func:`patch` directive, a
            ``str`` to be passed to ``patch``, or a list of these
    """
    return _DependsOn(spec, when, type, patches)


class _DependsOn(NamedTuple):
    spec: Union[str, spack.spec.Spec]
    when: WhenType = None
    type: DepType = dt.DEFAULT_TYPES
    patches: Optional[PatchesType] = None

    def __call__(self, pkg: PackageType) -> None:
        spec, when, type, patches = self
        spec = get_spec(spec) if isinstance(spec, str) else spec
        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        if not spec.name:
            raise DependencyError(
                f"Invalid dependency specification in package '{pkg.name}':", str(spec)
            )
        if pkg.name == spec.name:
            raise CircularReferenceError(f"Package '{pkg.name}' cannot depend on itself.")

        depflag = dt.canonicalize(type)

        # call this patches here for clarity -- we want patch to be a list,
        # but the caller doesn't have to make it one.

        # Note: we cannot check whether a package is virtual in a directive
        # because directives are run as part of class instantiation, and specs
        # instantiate the package class as part of the `virtual` check.
        # To be technical, specs only instantiate the package class as part of the
        # virtual check if the provider index hasn't been created yet.
        # TODO: There could be a cache warming strategy that would allow us to
        # ensure `Spec.virtual` is a valid thing to call in a directive.
        # For now, we comment out the following check to allow for virtual packages
        # with package files.
        # if patches and spec.virtual:
        #     raise DependencyPatchError("Cannot patch a virtual dependency.")

        # a single patch, given as a filename or as the result of the patch directive, stands for a
        # one-element list. _Patch is a tuple, so it has to be matched before the list check.
        patch_list: Sequence[Union[_Patch, str]]
        if patches is None:
            patch_list = ()
        elif isinstance(patches, (str, _Patch)):
            patch_list = (patches,)
        else:
            patch_list = patches

        # this is where we actually add the dependency to this package
        deps_by_name = pkg.dependencies.setdefault(when_spec, {})
        dependency = deps_by_name.get(spec.name)

        edges = spec.edges_to_dependencies()
        if edges and not all(x.direct for x in edges):
            raise DirectiveError(
                f"the '^' sigil cannot be used in 'depends_on' directives. Please reformulate "
                f"the directive below as multiple directives:\n\n"
                f'\tdepends_on("{spec}", when="{when_spec}")\n'
            )

        if not dependency:
            dependency = Dependency(spec, depflag=depflag)
        else:
            merged_spec = dependency.spec.copy()
            merged_spec.constrain(spec, deps=False)
            # an existing Dependency may be shared with other packages, so build a new one
            merged = Dependency(merged_spec, depflag=dependency.depflag | depflag)
            merged.patches = dependency.patches
            dependency = merged
        deps_by_name[spec.name] = dependency

        # apply patches to the dependency
        for patch in patch_list:
            if isinstance(patch, str):
                patch = _Patch(patch)
            assert isinstance(patch, _Patch), f"Invalid patch argument: {patch!r}"
            patch(pkg, dependency)

        if dependency.patches is None:
            deps_by_name[spec.name] = intern_dependency(dependency)


@directive("disable_redistribute")
def redistribute(
    source: Optional[bool] = None, binary: Optional[bool] = None, when: WhenType = None
):
    """Declare that the package source and/or compiled binaries should not be redistributed.

    By default, packages allow source/binary distribution (in mirrors/build caches resp.).
    This directive allows users to explicitly disable redistribution for specs.
    """
    return _Redistribute(source, binary, when)


class _Redistribute(NamedTuple):
    source: Optional[bool]
    binary: Optional[bool]
    when: WhenType

    def __call__(self, pkg: PackageType) -> None:
        source, binary, when = self
        if source is None and binary is None:
            return
        elif (source is True) or (binary is True):
            raise DirectiveError(
                "Source/binary distribution are true by default, they can only be "
                "explicitly disabled."
            )

        if source is None:
            source = True
        if binary is None:
            binary = True

        when_spec = _make_when_spec(when)
        if not when_spec:
            return
        if source is False:
            max_constraint = get_spec(f"{pkg.name}@{when_spec.versions}")
            if not max_constraint.satisfies(when_spec):
                raise DirectiveError("Source distribution can only be disabled for versions")

        if when_spec in pkg.disable_redistribute:
            disable = pkg.disable_redistribute[when_spec]
            if not source:
                disable.source = True
            if not binary:
                disable.binary = True
        else:
            pkg.disable_redistribute[when_spec] = spack.package_base.DisableRedistribute(
                source=not source, binary=not binary
            )


@directive(("extendees", "dependencies"), can_patch_dependencies=True)
def extends(
    spec: str,
    when: WhenType = None,
    type: DepType = ("build", "run"),
    *,
    patches: Optional[PatchesType] = None,
):
    """Same as :func:`depends_on`, but also adds this package to the extendee list.
    In case of Python, also adds a dependency on ``python-venv``.

    .. note::

       Notice that the default ``type`` is ``("build", "run")``, which is different from
       :func:`depends_on` where the default is ``("build", "link")``."""

    return _Extends(spec, when, type, patches)


class _Extends(NamedTuple):
    spec: str
    when: WhenType
    type: DepType
    patches: Optional[PatchesType]

    def __call__(self, pkg: PackageType) -> None:
        spec, when, type, patches = self
        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        dep_spec = get_spec(spec)

        _DependsOn(dep_spec, when=when, type=type, patches=patches)(pkg)

        # When extending python, also add a dependency on python-venv. This is done so that
        # Spack environment views are Python virtual environments.
        if dep_spec.name == "python" and not pkg.name == "python-venv":
            _DependsOn("python-venv", when=when, type=("build", "run"))(pkg)

        pkg.extendees[dep_spec.name] = (dep_spec, when_spec)


@directive(("provided", "provided_together"))
def provides(*specs: SpecType, when: WhenType = None):
    """Declare that this package provides a virtual dependency.

    If a package provides ``mpi``, other packages can declare that they depend on ``mpi``,
    and spack can use the providing package to satisfy the dependency.

    Args:
        *specs: virtual specs provided by this package
        when: condition when this provides clause needs to be considered
    """

    return _Provides(specs, when)


class _Provides(NamedTuple):
    specs: Tuple[SpecType, ...]
    when: WhenType

    def __call__(self, pkg: PackageType) -> None:
        specs, when = self
        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        spec_objs = [get_spec(x) for x in specs]
        spec_names = [x.name for x in spec_objs]
        if len(spec_names) > 1:
            pkg.provided_together.setdefault(when_spec, []).append(set(spec_names))

        for provided_spec in spec_objs:
            if pkg.name == provided_spec.name:
                raise CircularReferenceError(f"Package '{pkg.name}' cannot provide itself.")

            pkg.provided.setdefault(when_spec, set()).add(provided_spec)


@directive("splice_specs")
def can_splice(
    target: SpecType, *, when: SpecType, match_variants: Union[None, str, List[str]] = None
):
    """Declare whether the package is ABI-compatible with another package and thus can be spliced
    into concrete versions of that package.

    Args:
        target: The spec that the current package is ABI-compatible with.

        when: An anonymous spec constraining current package for when it is ABI-compatible with
            target.

        match_variants: A list of variants that must match between target spec and current package,
            with special value ``*`` which matches all variants. Example: a ``json`` variant is
            defined on two packages, and they are ABI-compatible whenever they agree on
            the json variant (regardless of whether it is turned on or off). Note that this cannot
            be applied to multi-valued variants and multi-valued variants will be skipped by ``*``.
    """

    return _CanSplice(target, when, match_variants)


class _CanSplice(NamedTuple):
    target: SpecType
    when: SpecType
    match_variants: Union[None, str, List[str]]

    def __call__(self, pkg: PackageType) -> None:
        target, when, match_variants = self
        when_spec = _make_when_spec(when)
        if isinstance(match_variants, str) and match_variants != "*":
            raise ValueError(
                "* is the only valid string for match_variants "
                "if looking to provide a single variant, use "
                f"[{match_variants}] instead"
            )
        if when_spec is None:
            return
        pkg.splice_specs[when_spec] = (get_spec(target), match_variants)


@directive("patches")
def patch(
    url_or_filename: str,
    level: int = 1,
    when: WhenType = None,
    working_dir: str = ".",
    reverse: bool = False,
    sha256: Optional[str] = None,
    archive_sha256: Optional[str] = None,
) -> "_Patch":
    """Declare a patch to apply to package sources. A when spec can be provided to indicate that a
    particular patch should only be applied when the package's spec meets certain conditions.

    Example::

       patch("foo.patch", when="@1.0.0:")
       patch("https://example.com/foo.patch", sha256="...")

    Args:
        url_or_filename: url or relative filename of the patch
        level: patch level (as in the patch shell command)
        when: optional anonymous spec that specifies when to apply the patch
        working_dir: dir to change to before applying
        reverse: reverse the patch
        sha256: sha256 sum of the patch, used to verify the patch (only required for URL patches)
        archive_sha256: sha256 sum of the *archive*, if the patch is compressed (only required for
            compressed URL patches)
    """

    return _Patch(url_or_filename, level, when, working_dir, reverse, sha256, archive_sha256)


class _Patch(NamedTuple):
    url_or_filename: str
    level: int = 1
    when: WhenType = None
    working_dir: str = "."
    reverse: bool = False
    sha256: Optional[str] = None
    archive_sha256: Optional[str] = None

    def __call__(self, pkg: PackageType, dependency: Optional[Dependency] = None) -> None:
        """``pkg`` is the package that declares the patch; the patch file is looked up in its
        directory. The patch is added to ``dependency`` when set, otherwise to ``pkg`` itself."""
        url_or_filename, level, when, working_dir, reverse, sha256, archive_sha256 = self
        target: Union[PackageType, Dependency] = pkg if dependency is None else dependency

        if hasattr(pkg, "has_code") and not pkg.has_code:
            raise UnsupportedPackageDirective(
                "Patches are not allowed in {0}: package has no code.".format(pkg.name)
            )

        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        # If this spec is identical to some other, then append this
        # patch to the existing list.
        if target.patches is None:
            target.patches = {}
        cur_patches = target.patches.setdefault(when_spec, [])

        global _patch_order_index
        ordering_key = (pkg.name, _patch_order_index)
        _patch_order_index += 1

        patch: spack.patch.Patch
        if "://" in url_or_filename:
            if sha256 is None:
                raise ValueError("patch() with a url requires a sha256")

            patch = spack.patch.UrlPatch(
                pkg,
                url_or_filename,
                level,
                working_dir=working_dir,
                reverse=reverse,
                ordering_key=ordering_key,
                sha256=sha256,
                archive_sha256=archive_sha256,
            )
        else:
            patch = spack.patch.FilePatch(
                pkg, url_or_filename, level, working_dir, reverse, ordering_key=ordering_key
            )

        cur_patches.append(patch)


def _create_patch(
    pkg: Type[spack.package_base.PackageBase],
    patch_url_or_filename: str,
    level: int,
    working_dir: str = ".",
    reverse: bool = False,
    sha256: Optional[str] = None,
    archive_sha256: Optional[str] = None,
    ordering_key: Optional[Tuple[str, int]] = None,
) -> spack.patch.Patch:
    """Creates a patch object based on the given parameters.

    Args:
        patch_url_or_filename: url or relative filename of the patch
        level: patch level (as in the patch shell command)
        when: optional anonymous spec that specifies when to apply the patch
        working_dir: dir to change to before applying
        reverse: reverse the patch
        sha256: sha256 sum of the patch, used to verify the patch (only required for URL patches)
        archive_sha256: sha256 sum of the *archive*, if the patch is compressed (only required for
            compressed URL patches)
    """
    patch: spack.patch.Patch
    if "://" in patch_url_or_filename:
        if sha256 is None:
            raise ValueError("patch() with a url requires a sha256")
        patch = spack.patch.UrlPatch(
            pkg,
            patch_url_or_filename,
            level,
            working_dir=working_dir,
            reverse=reverse,
            ordering_key=ordering_key,
            sha256=sha256,
            archive_sha256=archive_sha256,
        )
    else:
        patch = spack.patch.FilePatch(
            pkg, patch_url_or_filename, level, working_dir, reverse, ordering_key=ordering_key
        )
    return patch


def conditional(*values: Union[str, bool], when: Optional[WhenType] = None):
    """Conditional values that can be used in variant declarations."""
    # _make_when_spec returns None when the condition is statically false.
    when = _make_when_spec(when)
    return spack.variant.ConditionalVariantValues(
        spack.variant.ConditionalValue(x, when=when) for x in values
    )


@directive("variants")
def variant(
    name: str,
    default: Optional[Union[bool, str, Tuple[str, ...]]] = None,
    description: str = "",
    values: Optional[Union[collections.abc.Sequence, Callable[[Any], bool]]] = None,
    multi: Optional[bool] = None,
    validator: Optional[Callable[[str, str, Tuple[Any, ...]], None]] = None,
    when: Optional[Union[str, bool]] = None,
    sticky: bool = False,
):
    """Declare a variant for a package.

    Packager can specify a default value as well as a text description.

    Args:
        name: Name of the variant
        default: Default value for the variant, if not specified otherwise the default will be
            False for a boolean variant and 'nothing' for a multi-valued variant
        description: Description of the purpose of the variant
        values: Either a tuple of strings containing the allowed values, or a callable accepting
            one value and returning True if it is valid
        multi: If False only one value per spec is allowed for this variant
        validator: Optional group validator to enforce additional logic. It receives the package
            name, the variant name and a tuple of values and should raise an instance of SpackError
            if the group doesn't meet the additional constraints
        when: Optional condition on which the variant applies
        sticky: The variant should not be changed by the concretizer to find a valid concrete spec

    Raises:
        spack.directives_meta.DirectiveError: If arguments passed to the directive are invalid
    """
    return _Variant(name, default, description, values, multi, validator, when, sticky)


def _format_error(msg, pkg, name):
    msg += " @*r{{[{0}, variant '{1}']}}"
    return spack.util.tty.color.colorize(msg.format(pkg.name, name))


class _Variant(NamedTuple):
    name: str
    default: Optional[Union[bool, str, Tuple[str, ...]]]
    description: str
    values: Optional[Union[collections.abc.Sequence, Callable[[Any], bool]]]
    multi: Optional[bool]
    validator: Optional[Callable[[str, str, Tuple[Any, ...]], None]]
    when: Optional[Union[str, bool]]
    sticky: bool

    def __call__(self, pkg: PackageType) -> None:
        name, default, description, values, multi, validator, when, sticky = self
        if not (
            default is None
            or type(default) in (bool, str)
            or (type(default) is tuple and all(type(x) is str for x in default))
        ):
            if isinstance(default, (list, tuple)):
                did_you_mean = f"default={','.join(str(x) for x in default)!r}"
            else:
                did_you_mean = f"default={str(default)!r}"
            warnings.warn(
                f"default value for variant '{name}' is not a boolean or string: "
                f"default={default!r}. Did you mean {did_you_mean}?",
                stacklevel=3,
                category=spack.error.SpackAPIWarning,
            )

        if name in spack.variant.RESERVED_NAMES:
            raise DirectiveError(
                _format_error(f"The name '{name}' is reserved by Spack", pkg, name)
            )

        # Ensure we have a sequence of allowed variant values, or a
        # predicate for it.
        if values is None:
            if (
                default in (True, False)
                or type(default) is str
                and default.upper() in ("TRUE", "FALSE")
            ):
                values = (True, False)
            else:
                values = lambda x: True

        # The object defining variant values might supply its own defaults for
        # all the other arguments. Ensure we have no conflicting definitions
        # in place.
        for argument, value in (("default", default), ("multi", multi), ("validator", validator)):
            # TODO: we can consider treating 'default' differently from other
            # TODO: attributes and let a packager decide whether to use the fluent
            # TODO: interface or the directive argument
            if hasattr(values, argument) and value is not None:
                raise DirectiveError(
                    _format_error(
                        f"Remove specification of {argument} argument: it is handled "
                        "by an attribute of the 'values' argument",
                        pkg,
                        name,
                    )
                )

        # Allow for the object defining the allowed values to supply its own
        # default value and group validator, say if it supports multiple values.
        default = getattr(values, "default", default)
        validator = getattr(values, "validator", validator)
        multi = getattr(values, "multi", bool(multi))

        # Here we sanitize against a default value being either None
        # or the empty string, as the former indicates that a default
        # was not set while the latter will make the variant unparsable
        # from the command line
        if isinstance(default, tuple):
            default = ",".join(default)

        if default is None or default == "":
            if default is None:
                msg = "either a default was not explicitly set, or 'None' was used"
            else:
                msg = "the default cannot be an empty string"
            raise DirectiveError(_format_error(msg, pkg, name))

        description = str(description).strip()
        when_spec = _make_when_spec(when)

        if not re.match(spack.spec.IDENTIFIER_RE, name):
            raise DirectiveError("variant", f"Invalid variant name in {pkg.name}: '{name}'")

        # variants are stored by condition then by name (so only the last variant of a
        # given name takes precedence *per condition*).
        # NOTE: variant defaults and values can conflict if when conditions overlap.
        variants_by_name = pkg.variants.setdefault(when_spec, {})  # type: ignore[arg-type]
        variants_by_name[name] = spack.variant.Variant(
            name=name,
            default=default,
            description=description,
            values=values,
            multi=multi,
            validator=validator,
            sticky=sticky,
            precedence=pkg.num_variant_definitions(),
        )


@directive("resources")
def resource(
    *,
    name: Optional[str] = None,
    destination: str = "",
    placement: Optional[str] = None,
    when: WhenType = None,
    # additional kwargs are as for `version()`
    **kwargs,
):
    """Declare an external resource to be fetched and staged when building the package.
    Based on the keywords present in the dictionary the appropriate FetchStrategy will
    be used for the resource. Resources are fetched and staged in their own folder
    inside spack stage area, and then moved into the stage area of the package that
    needs them.

    Keyword Arguments:
        name: name for the resource
        when: condition defining when the resource is needed
        destination: path, relative to the package stage area, to which resource should be moved
        placement: optionally rename the expanded resource inside the destination directory

    """

    return _Resource(name, destination, placement, when, kwargs)


class _Resource(NamedTuple):
    name: Optional[str]
    destination: str
    placement: Optional[str]
    when: WhenType
    kwargs: dict

    def __call__(self, pkg: PackageType) -> None:
        name, destination, placement, when, kwargs = self
        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        # Check if the path is relative
        if os.path.isabs(destination):
            msg = "The destination keyword of a resource directive can't be an absolute path.\n"
            msg += f"\tdestination : '{destination}\n'"
            raise RuntimeError(msg)

        # Check if the path falls within the main package stage area
        test_path = "stage_folder_root"

        # Normalized absolute path
        normalized_destination = os.path.normpath(os.path.join(test_path, destination))

        if test_path not in normalized_destination:
            msg = "Destination of a resource must be within the package stage directory.\n"
            msg += f"\tdestination : '{destination}'\n"
            raise RuntimeError(msg)

        resources = pkg.resources.setdefault(when_spec, [])
        resources.append(
            Resource(name, spack.fetch_strategy.from_kwargs(**kwargs), destination, placement)
        )


def build_system(*values, **kwargs):
    """Define the build system used by the package. This defines the ``build_system`` variant.

    Example::

        build_system("cmake", "autotools", "meson", default="cmake")
    """
    default = kwargs.get("default", None) or values[0]
    return variant(
        "build_system",
        values=tuple(values),
        description="Build systems supported by the package",
        default=default,
        multi=False,
    )


@directive(dicts=())
def maintainers(*names: str):
    """Declare the maintainers of a package.

    Args:
        names: GitHub username for the maintainer
    """
    return _Maintainers(names)


class _Maintainers(NamedTuple):
    names: Tuple[str, ...]

    def __call__(self, pkg: PackageType) -> None:
        (names,) = self
        maintainers = set(pkg.maintainers)
        maintainers.update(names)
        pkg.maintainers = sorted(maintainers)


@directive("licenses")
def license(
    license_identifier: str,
    checked_by: Optional[Union[str, List[str]]] = None,
    when: Optional[Union[str, bool]] = None,
):
    """Declare the license(s) the software is distributed under.

    Args:
        license_identifiers: SPDX identifier specifying the license(s) the software
            is distributed under.
        checked_by: string or list of strings indicating which github user checked the
            license (if any).
        when: A spec specifying when the license applies.
    """

    return _License(license_identifier, when)


class _License(NamedTuple):
    license_identifier: str
    when: Optional[Union[str, bool]]

    def __call__(self, pkg: PackageType) -> None:
        license_identifier, when = self
        # If when is not specified the license always holds
        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        for other_when_spec in pkg.licenses:
            if when_spec.intersects(other_when_spec):
                when_message = ""
                if when_spec != EMPTY_SPEC:
                    when_message = f"when {when_spec}"
                other_when_message = ""
                if other_when_spec != EMPTY_SPEC:
                    other_when_message = f"when {other_when_spec}"
                err_msg = (
                    f"{pkg.name} is specified as being licensed as {license_identifier} "
                    f"{when_message}, but it is also specified as being licensed under "
                    f"{pkg.licenses[other_when_spec]} {other_when_message}, which conflict."
                )
                raise OverlappingLicenseError(err_msg)

        pkg.licenses[when_spec] = license_identifier


@directive("requirements")
def requires(
    *requirement_specs: str,
    policy: str = "one_of",
    when: Optional[str] = None,
    msg: Optional[str] = None,
):
    """Declare that a spec must be satisfied for a package.

    For instance, a package whose Fortran code can only be compiled with GCC can declare::

        requires("%fortran=gcc")

    A package that requires Apple-Clang on Darwin can declare instead::

        requires("%apple-clang", when="platform=darwin", msg="Apple Clang is required on Darwin")

    Args:
        requirement_specs: spec expressing the requirement
        policy: either ``"one_of"`` or ``"any_of"``. If ``"one_of"``, exactly one of the
            requirements must be satisfied. If ``"any_of"``, at least one of the requirements must
            be satisfied. Defaults to ``"one_of"``.
        when: optional constraint that triggers the requirement. If None the requirement
            is applied unconditionally.
        msg: optional user defined message
    """

    return _Requires(requirement_specs, policy, when, msg)


class _Requires(NamedTuple):
    requirement_specs: Tuple[str, ...]
    policy: str
    when: Optional[str]
    msg: Optional[str]

    def __call__(self, pkg: PackageType) -> None:
        requirement_specs, policy, when, msg = self
        if policy not in ("one_of", "any_of"):
            err_msg = (
                f"the 'policy' argument of the 'requires' directive in {pkg.name} is set "
                f"to a wrong value (only 'one_of' or 'any_of' are allowed)"
            )
            raise DirectiveError(err_msg)

        when_spec = _make_when_spec(when)
        if not when_spec:
            return

        # Save in a list the requirements and the associated custom messages
        requirement_list = pkg.requirements.setdefault(when_spec, [])
        msg_with_name = f"{pkg.name}: {msg}" if msg is not None else msg
        requirements = tuple(get_spec(s) for s in requirement_specs)
        requirement_list.append((requirements, policy, msg_with_name))


# Drop directive names follow the names of the directives they affect. For ``drop_all_*``, singular
# count nouns are pluralized so names like ``drop_all_versions`` read naturally, while existing
# plural nouns and verb phrases are left unchanged. This is grammatically consistent without
# introducing awkward names like ``drop_all_depends_ons``.
def _merge_dependency_entry(entries, name, dependency):
    """Add a dependency to an existing condition without losing an entry on key collisions."""
    existing = entries.get(name)
    if existing is None:
        entries[name] = dependency
        return

    merged_spec = existing.spec.copy()
    merged_spec.constrain(dependency.spec, deps=False)
    merged = Dependency(merged_spec, depflag=existing.depflag | dependency.depflag)

    if existing.patches or dependency.patches:
        merged.patches = {}
        for patches in (existing.patches, dependency.patches):
            if patches:
                for condition, patch_list in patches.items():
                    merged.patches.setdefault(condition, []).extend(patch_list)
        entries[name] = merged
    else:
        entries[name] = intern_dependency(merged)


def _add_to_directive_dict(filtered, directive_name, condition, entries):
    """Reinsert already validated entries, merging if filtering created a key collision."""
    if directive_name in ("conflicts", "patches", "provided_together", "requirements", "resources"):
        filtered.setdefault(condition, []).extend(entries)
    elif directive_name == "provided":
        filtered.setdefault(condition, set()).update(entries)
    elif directive_name == "dependencies":
        dependencies = filtered.setdefault(condition, {})
        for name, dependency in entries.items():
            _merge_dependency_entry(dependencies, name, dependency)
    elif directive_name == "variants":
        # This matches variant() semantics: later definitions of the same name take precedence.
        filtered.setdefault(condition, {}).update(entries)
    elif directive_name == "disable_redistribute":
        current = filtered.get(condition)
        if current is None:
            filtered[condition] = spack.package_base.DisableRedistribute(
                entries.source, entries.binary
            )
        else:
            current.source |= entries.source
            current.binary |= entries.binary
    elif directive_name == "licenses":
        existing = filtered.get(condition)
        if existing is not None and existing != entries:
            raise OverlappingLicenseError(
                f"filtering license directives created conflicting licenses for {condition}: "
                f"{existing} and {entries}"
            )
        filtered[condition] = entries
    else:
        # can_splice() uses the last declaration for a condition.
        filtered[condition] = entries


def remove_all_directive(*directive_names, when: WhenType = None):
    removal_when = _make_when_spec(when)
    _assert_when_is_version_only(removal_when)
    if removal_when is None:
        return _noop

    def _remove_all_directive(pkg):
        for directive_name in directive_names:
            directive_dict = getattr(pkg, directive_name)
            if removal_when == EMPTY_SPEC:
                directive_dict.clear()
                continue

            complement = removal_when.versions.complement()
            filtered = {}
            for condition, entries in directive_dict.items():
                if not condition.versions.intersects(removal_when.versions):
                    _add_to_directive_dict(filtered, directive_name, condition, entries)
                    continue

                condition = condition.copy()
                condition.versions = condition.versions.intersection(complement)
                if condition.versions != spack.version.VersionList():
                    _add_to_directive_dict(filtered, directive_name, condition, entries)

            directive_dict.clear()
            directive_dict.update(filtered)

    return _remove_all_directive


@directive("splice_specs")
def drop_all_can_splice(when: WhenType = None):
    """Removes all splice declarations from a package."""
    return remove_all_directive("splice_specs", when=when)


@directive("conflicts")
def drop_all_conflicts(when: WhenType = None):
    """Removes all conflicts from a package.

    This is typically used when inheriting from another package if the author
    desires different conflicts than those available in the parent package.
    """
    return remove_all_directive("conflicts", when=when)


@directive("dependencies")
def drop_all_depends_on(when: WhenType = None):
    """Removes all depends_on from a package.

    This is typically used when inheriting from another package if the author
    desires different dependencies than those available in the parent package.
    """
    return remove_all_directive("dependencies", when=when)


@directive("extendees")
def drop_all_extends(when: WhenType = None):
    """Removes all extension relationships from a package.

    This only clears the extension metadata. Use ``drop_all_depends_on()`` as well to remove the
    dependencies that the corresponding ``extends()`` directives created.
    """
    removal_when = _make_when_spec(when)
    _assert_when_is_version_only(removal_when)
    if removal_when is None:
        return _noop

    def _drop_all_extends(pkg):
        if removal_when == EMPTY_SPEC:
            pkg.extendees.clear()
            return

        complement = removal_when.versions.complement()
        filtered = {}
        for name, (spec, condition) in pkg.extendees.items():
            if not condition.versions.intersects(removal_when.versions):
                filtered[name] = (spec, condition)
                continue

            condition = condition.copy()
            condition.versions = condition.versions.intersection(complement)
            if condition.versions != spack.version.VersionList():
                filtered[name] = (spec, condition)

        pkg.extendees.clear()
        pkg.extendees.update(filtered)

    return _drop_all_extends


@directive("licenses")
def drop_all_licenses(when: WhenType = None):
    """Removes all licenses from a package."""
    return remove_all_directive("licenses", when=when)


@directive(dicts=(), supports_when=False)
def drop_all_maintainers():
    """Removes all maintainers from a package."""

    def _drop_all_maintainers(pkg):
        pkg.maintainers = []

    return _drop_all_maintainers


@directive("deprecations", supports_when=False)
def drop_all_deprecated(when: WhenType = None):
    """Removes all deprecations from a package, optionally over a version range."""
    removal_when = _make_when_spec(when)
    _assert_when_is_version_only(removal_when)
    if removal_when is None:
        return _noop

    def _drop_all_deprecated(pkg):
        if removal_when == EMPTY_SPEC:
            pkg.deprecations.clear()
            return

        complement = removal_when.versions.complement()
        filtered = {}
        for constraint, entries in pkg.deprecations.items():
            if not constraint.versions.intersects(removal_when.versions):
                filtered[constraint] = entries
                continue

            constraint = constraint.copy()
            constraint.versions = constraint.versions.intersection(complement)
            if constraint.versions != spack.version.VersionList():
                filtered.setdefault(constraint, []).extend(entries)

        pkg.deprecations.clear()
        pkg.deprecations.update(filtered)

    return _drop_all_deprecated


@directive("patches")
def drop_all_patches(when: WhenType = None):
    """Removes all patches from a package.

    This is typically used when inheriting from another package if the author
    desires different patches than those available in the parent package.
    """
    return remove_all_directive("patches", when=when)


@directive("disable_redistribute")
def drop_all_redistribute(when: WhenType = None):
    """Removes all redistribution restrictions from a package."""
    return remove_all_directive("disable_redistribute", when=when)


@directive("requirements")
def drop_all_requires(when: WhenType = None):
    """Removes all requirements from a package.

    This is typically used when inheriting from another package if the author
    desires different dependencies than those available in the parent package.
    """
    return remove_all_directive("requirements", when=when)


@directive("versions", supports_when=False)
def drop_all_versions():
    """Removes all versions from a package.

    Versions do not have a ``when`` axis, so this directive cannot be conditional. This is
    typically used when inheriting from another package if the author desires different versions
    than those available in the parent package.
    """
    return remove_all_directive("versions")


@directive(("provided", "provided_together"))
def drop_all_provides(when: WhenType = None):
    """Removes all provides from a package (including any ``provides(...)`` groups).

    This is typically used when inheriting from another package if the author
    desires different provides than those available in the parent package.
    """
    return remove_all_directive("provided", "provided_together", when=when)


@directive("variants")
def drop_all_variants(when: WhenType = None):
    """Removes all variants from a package.

    This is typically used when inheriting from another package if the author
    desires different variants than those available in the parent package.
    """
    return remove_all_directive("variants", when=when)


@directive("resources")
def drop_all_resources(when: WhenType = None):
    """Removes all resources from a package.

    This is typically used when inheriting from another package if the author
    desires different resources than those available in the parent package.
    """
    return remove_all_directive("resources", when=when)


def _assert_no_exact_prereleases(spec: spack.spec.Spec, argument: str) -> None:
    exact = next(
        (
            version
            for version in spec.versions
            if isinstance(version, StandardVersion) and version.is_prerelease()
        ),
        None,
    )
    if exact is not None:
        raise DirectiveError(
            f'{argument} cannot contain the exact prerelease "@={exact}"; use the equivalent '
            f'supported constraint "@{exact}" instead'
        )


def _assert_when_is_version_only(when_spec: Optional[spack.spec.Spec]) -> None:
    """Reject a ``drop_*`` ``when=`` clause that constrains anything other than versions.

    A drop directive works by keeping the part of an existing directive that lies *outside*
    the ``when`` constraint, i.e. by intersecting each existing ``when`` with the complement
    of the removal ``when`` (see :meth:`DropDirectiveBase.filter_directives`). We can only
    compute a representable complement for versions, because versions are totally ordered and
    the complement of a version range is again a (finite union of) version range(s) -- see
    :meth:`spack.version.VersionList.complement`.

    No such representation exists for the other components of a spec. The complement of a
    conjunction like ``+foo @1:2`` is the *disjunction* ``~foo`` OR ``@:1`` OR ``@2:``, which a
    single ``Spec`` (a conjunction) cannot express; and there is no syntax for "any compiler
    that is not gcc" or "any cflags not containing -O3". A general ``Spec.complement`` is
    therefore infeasible (see PR #48947), so we restrict ``drop_*`` ``when=`` to versions and
    fail loudly otherwise.
    """
    if when_spec is None:
        return

    offending = []
    if when_spec.name:
        offending.append("package name")
    if when_spec.variants:
        offending.append("variants")
    if when_spec.compiler_flags:
        offending.append("compiler flags")
    if when_spec.architecture is not None:
        offending.append("architecture")
    if when_spec.namespace is not None:
        offending.append("namespace")
    if when_spec.dependencies():
        # Compilers (``%gcc``) and dependency constraints (``^mpi``) both show up here.
        offending.append("dependencies")
    if any(isinstance(version, spack.version.GitVersion) for version in when_spec.versions):
        offending.append("git versions")
    if offending:
        raise DirectiveError(
            f'the "when=" clause of a drop directive may only constrain versions, but '
            f'"{when_spec}" also constrains: {", ".join(offending)}. '
            "Complementing a non-version constraint is not representable as a Spec, so it "
            "is not supported (see PR #48947)."
        )

    _assert_no_exact_prereleases(when_spec, 'the "when=" clause of a drop directive')


class DropDirectiveBase(ABC):
    name = ""
    #: Whether this drop type supports subtracting a version range out of an existing entry's own
    #: spec (only meaningful for spec-bearing directives; patches leave this False).
    supports_version_subtraction = False

    def __init__(self, when):
        self.removal_when = _make_when_spec(when)
        _assert_when_is_version_only(self.removal_when)

    @abstractmethod
    def add_to_filtered(self, filtered, when, directive_entry):
        pass

    @abstractmethod
    def make_directive(self, pkg):
        """Build the directive value that identifies what this drop targets (e.g. the conflict
        Spec, the dependency Spec, the patch, ...). Computed once per package, then compared
        against each existing entry by :meth:`entry_matches_removal`."""

    def entry_matches_removal(self, directive_entry):
        """Whether ``directive_entry`` (one entry from the package's directive dict) is the one
        this drop should remove. The default extracts the comparable directive value from the
        entry via :meth:`directive_of` and compares it against the target built by
        :meth:`make_directive` (stored in ``self.removal_directive``). Subclasses may override
        either :meth:`directive_of` (to say how a value is read out of an entry) or this method
        (to change the matching rule entirely)."""
        return self.directive_of(directive_entry) == self.removal_directive

    def directive_of(self, directive_entry):
        """Extract the comparable directive value from an entry of the directive dict. The
        shape of an entry varies per directive type, so subclasses override this."""
        raise NotImplementedError

    def rebuild_entry(self, directive_entry, new_spec):
        """Return a copy of ``directive_entry`` whose spec has been replaced by ``new_spec``.
        Used by version subtraction to trim an entry's own version range. Subclasses that set
        ``supports_version_subtraction`` must implement this."""
        raise NotImplementedError

    def remove(self):
        removal_when = self.removal_when
        if removal_when is None:
            return _noop
        complement_versions = removal_when.versions.complement()

        def _remove(pkg):
            self.removal_directive = self.make_directive(pkg)
            directive_dict = getattr(pkg, self.name)
            filtered = self.filter_directives(complement_versions, directive_dict, removal_when)
            directive_dict.clear()
            directive_dict.update(filtered)

        return _remove

    def filter_directives(self, complement_versions, directive_dict, removal_when):
        filtered = {}
        for when, directives in directive_dict.items():
            for directive_entry in self.iterate_directives(directives):
                if self.entry_matches_removal(directive_entry):
                    self.apply_when_filter(
                        when, directive_entry, complement_versions, removal_when, filtered
                    )
                elif self.supports_version_subtraction and self.try_subtract_versions(
                    when, directive_entry, complement_versions, removal_when, filtered
                ):
                    pass
                else:
                    self.add_to_filtered(filtered, when, directive_entry)
        return filtered

    def apply_when_filter(
        self, when, directive_entry, complement_versions, removal_when, filtered
    ):
        """Add ``directive_entry`` back to ``filtered``, trimming its ``when`` clause against the
        removal's versions: fully drop it where the whole ``when`` is removed, trim the
        overlapping part, otherwise keep it as-is. Shared by the whole-match path and by version
        subtraction so the ``when``-axis behavior is identical for both."""
        if when == removal_when:
            return  # the entire when-condition is removed: drop this entry
        elif when.versions.intersects(removal_when.versions):
            self.handle_intersection(when, directive_entry, complement_versions, filtered)
        else:
            self.add_to_filtered(filtered, when, directive_entry)

    def try_subtract_versions(
        self, when, directive_entry, complement_versions, removal_when, filtered
    ):
        """If the existing entry differs from the removal spec *only* in its top-level version,
        subtract the removal's version range out of the entry's own spec and re-add the trimmed
        entry (or drop it if nothing is left). Returns True iff it handled the entry.

        This is the generalization of whole-entry matching: e.g. ``drop_depends_on("mpi@1:")``
        turns an inherited ``depends_on("mpi")`` into ``depends_on("mpi@:0")`` instead of leaving
        it untouched. It only fires for specs that differ solely in a top-level version, the one
        case where a representable version complement exists (a general ``Spec.complement`` is
        infeasible -- see PR #48947). Versions carried on a child node (e.g. the compiler in
        ``%gcc@14:``) are out of scope and leave the entry unchanged."""
        existing_spec = self.directive_of(directive_entry)
        if not self._differs_only_in_top_level_version(
            existing_spec, self.removal_directive
        ) or not existing_spec.versions.intersects(self.removal_directive.versions):
            return False

        new_versions = existing_spec.versions.intersection(
            self.removal_directive.versions.complement()
        )
        if new_versions == spack.version.VersionList():
            return True  # the removal fully covers this entry's versions: drop it

        new_spec = existing_spec.copy()
        new_spec.versions = new_versions
        new_entry = self.rebuild_entry(directive_entry, new_spec)

        # Unlike the whole-match path (:meth:`apply_when_filter`), we must NOT drop the entry
        # when ``when == removal_when``: the removal's *version* constraint lived in its spec
        # (already subtracted above), not in its ``when``, so the trimmed entry stays under its
        # own ``when``. We still trim the ``when`` clause where it genuinely overlaps a versioned
        # removal ``when`` (e.g. ``drop_depends_on("mpi@1:", when="@3")``), composing the spec
        # trim with the when trim.
        if removal_when == EMPTY_SPEC:
            self.add_to_filtered(filtered, when, new_entry)
        elif when != removal_when and when.versions.intersects(removal_when.versions):
            self.handle_intersection(when, new_entry, complement_versions, filtered)
        else:
            self.add_to_filtered(filtered, when, new_entry)
        return True

    @staticmethod
    def _differs_only_in_top_level_version(existing_spec, removal_spec):
        """Whether two specs are identical except for their top-level version constraint."""
        a, b = existing_spec.copy(), removal_spec.copy()
        a.versions = spack.spec.Spec().versions
        b.versions = spack.spec.Spec().versions
        return a == b

    def handle_intersection(self, when, directive_entry, complement_versions, filtered):
        new_when = when.copy()
        new_when.versions = when.versions.intersection(complement_versions)
        if new_when.versions != spack.version.VersionList():
            self.add_to_filtered(filtered, new_when, directive_entry)

    def iterate_directives(self, directives):
        return directives


class DropCanSplice(DropDirectiveBase):
    """Drop a splice declaration by target spec."""

    name = "splice_specs"
    supports_version_subtraction = True

    def __init__(self, target, when):
        DropDirectiveBase.__init__(self, when)
        self.target = target

    def make_directive(self, pkg):
        spec = get_spec(self.target)
        _assert_no_exact_prereleases(spec, "a drop directive target")
        return spec

    def entry_matches_removal(self, directive_entry):
        return self.directive_of(directive_entry).satisfies(self.removal_directive)

    def iterate_directives(self, directives):
        return (directives,)

    def directive_of(self, directive_entry):
        return directive_entry[0]

    def rebuild_entry(self, directive_entry, new_spec):
        _, match_variants = directive_entry
        return (new_spec, match_variants)

    def add_to_filtered(self, filtered, when, directive_entry):
        existing = filtered.get(when)
        if existing is not None and existing != directive_entry:
            raise DirectiveError(
                f"filtering can_splice directives created conflicting entries for {when}"
            )
        filtered[when] = directive_entry


class DropConflicts(DropDirectiveBase):
    name = "conflicts"
    supports_version_subtraction = True

    def __init__(self, spec, when):
        DropDirectiveBase.__init__(self, when)
        self.spec = spec

    def make_directive(self, pkg):
        spec = spack.spec.Spec(self.spec)
        _assert_no_exact_prereleases(spec, "a drop directive target")
        return spec

    def entry_matches_removal(self, directive_entry):
        """An existing entry is dropped when its spec *satisfies* the removal spec, i.e. when
        the removal spec is equal to or more general than the existing one. This makes
        ``drop_depends_on("mpi")`` remove an inherited ``depends_on("mpi@1:")`` (since
        ``mpi@1:`` satisfies ``mpi``), while ``drop_depends_on("mpi@1:")`` does *not* wipe a
        general ``depends_on("mpi")`` (``mpi`` does not satisfy ``mpi@1:``). ``satisfies``
        already accounts for package names and anonymous constraints, so no separate name
        check is needed. When the two specs differ *only* in version, the non-satisfying case
        is handled instead by version subtraction (see
        :meth:`DropDirectiveBase.try_subtract_versions`). See PR #48947."""
        return self.directive_of(directive_entry).satisfies(self.removal_directive)

    def add_to_filtered(self, filtered, when, directive_entry):
        filtered.setdefault(when, []).append(directive_entry)

    def directive_of(self, directive_entry):
        return directive_entry[0]

    def rebuild_entry(self, directive_entry, new_spec):
        _, msg = directive_entry
        return (new_spec, msg)


class DropDeprecated(DropConflicts):
    """Drop deprecations by their spec constraint."""

    name = "deprecations"

    def __init__(self, spec):
        # Deprecated constraints are dictionary keys rather than a separate ``when`` axis.
        DropDirectiveBase.__init__(self, None)
        self.spec = spec

    def make_directive(self, pkg):
        spec = get_spec(self.spec) if self.spec is not None else EMPTY_SPEC
        _assert_no_exact_prereleases(spec, "a drop directive target")
        return spec

    def remove(self):
        def _remove(pkg):
            removal_spec = self.make_directive(pkg)
            filtered = {}
            for constraint, entries in pkg.deprecations.items():
                if constraint.satisfies(removal_spec):
                    continue
                if self._differs_only_in_top_level_version(
                    constraint, removal_spec
                ) and constraint.versions.intersects(removal_spec.versions):
                    versions = constraint.versions.intersection(removal_spec.versions.complement())
                    if versions == spack.version.VersionList():
                        continue
                    constraint = constraint.copy()
                    constraint.versions = versions
                filtered.setdefault(constraint, []).extend(entries)
            pkg.deprecations.clear()
            pkg.deprecations.update(filtered)

        return _remove


class DropDependsOn(DropConflicts):
    name = "dependencies"

    def add_to_filtered(self, filtered, when, directive_entry):
        name, dependency = directive_entry
        _merge_dependency_entry(filtered.setdefault(when, {}), name, dependency)

    def iterate_directives(self, directives):
        return directives.items()

    def directive_of(self, directive_entry):
        return directive_entry[1].spec

    def rebuild_entry(self, directive_entry, new_spec):
        # Dependency objects are interned and shared across packages, so we must not mutate the
        # existing one -- build a new (re-interned) Dependency carrying the trimmed spec.
        name, dependency = directive_entry
        new_dependency = Dependency(new_spec, depflag=dependency.depflag)
        new_dependency.patches = dependency.patches
        return (name, intern_dependency(new_dependency))


class DropPatch(DropConflicts):
    name = "patches"
    # Patches are not specs, so there is no version range to subtract.
    supports_version_subtraction = False

    def __init__(self, url_or_filename, level, when, working_dir, reverse, sha256, archive_sha256):
        DropDirectiveBase.__init__(self, when)
        self.url_or_filename = url_or_filename
        self.level = level
        self.working_dir = working_dir
        self.reverse = reverse
        self.sha256 = sha256
        self.archive_sha256 = archive_sha256

    def make_directive(self, pkg):
        return _create_patch(
            pkg,
            self.url_or_filename,
            self.level,
            self.working_dir,
            self.reverse,
            self.sha256,
            self.archive_sha256,
            ordering_key=None,
        )

    def entry_matches_removal(self, directive_entry):
        # Patches are not specs, so there is no satisfaction relation: match by equality.
        return self.directive_of(directive_entry) == self.removal_directive

    def directive_of(self, directive_entry):
        return directive_entry


class DropRequire(DropConflicts):
    """Drop an entire requirement group when any member satisfies the removal spec."""

    name = "requirements"
    supports_version_subtraction = False

    def entry_matches_removal(self, directive_entry):
        specs, _, _ = directive_entry
        return any(spec.satisfies(self.removal_directive) for spec in specs)


class DropProvides(DropConflicts):
    """Drop a provided virtual. ``provided`` is ``{when: set(Spec)}``, so an entry is a bare
    ``Spec``. Otherwise this behaves exactly like :class:`DropConflicts`: satisfaction matching
    plus version subtraction. The companion ``provided_together`` dict is pruned separately in
    :meth:`remove`."""

    name = "provided"

    def iterate_directives(self, directives):
        # ``directives`` is a set(Spec); copy it since we rebuild the dict as we go.
        return list(directives)

    def directive_of(self, directive_entry):
        return directive_entry

    def add_to_filtered(self, filtered, when, directive_entry):
        filtered.setdefault(when, set()).add(directive_entry)

    def rebuild_entry(self, directive_entry, new_spec):
        return new_spec

    def remove(self):
        base_remove = DropConflicts.remove(self)
        if self.removal_when is None:
            return _noop

        def _remove(pkg):
            original_provided = {when: set(specs) for when, specs in pkg.provided.items()}
            base_remove(pkg)
            if pkg.provided != original_provided:
                self._prune_provided_together(pkg)

        return _remove

    def _prune_provided_together(self, pkg):
        """Remove the dropped virtual's name from every ``provided_together`` group, dropping any
        group that falls below two members and any ``when`` key left with no groups. A name is
        pruned from a group only when it no longer appears anywhere in ``pkg.provided`` under an
        intersecting ``when`` (i.e. it was actually removed, not merely version-trimmed)."""
        removed_name = self.removal_directive.name
        if self.removal_when != EMPTY_SPEC:
            complement = self.removal_when.versions.complement()
            pruned = {}
            for when, groups in pkg.provided_together.items():
                outside = when.copy()
                outside.versions = when.versions.intersection(complement)
                if outside.versions != spack.version.VersionList():
                    pruned.setdefault(outside, []).extend(groups)

                inside = when.copy()
                inside.versions = when.versions.intersection(self.removal_when.versions)
                if inside.versions != spack.version.VersionList():
                    for group in groups:
                        group = group - {removed_name}
                        if len(group) >= 2:
                            pruned.setdefault(inside, []).append(group)

            pkg.provided_together.clear()
            pkg.provided_together.update(pruned)
            return

        surviving_names = {
            when: {spec.name for spec in specs} for when, specs in pkg.provided.items()
        }

        def still_provided(group_when):
            return any(
                removed_name in names
                for when, names in surviving_names.items()
                if when == group_when or when.intersects(group_when)
            )

        pruned = {}
        for when, groups in pkg.provided_together.items():
            new_groups = []
            for group in groups:
                if removed_name in group and not still_provided(when):
                    group = group - {removed_name}
                if len(group) >= 2:
                    new_groups.append(group)
            if new_groups:
                pruned[when] = new_groups
        pkg.provided_together.clear()
        pkg.provided_together.update(pruned)


class DropVariant(DropDirectiveBase):
    """Drop a variant by name. ``variants`` is ``{when: {name: Variant}}``. Variants are not
    specs, so there is no satisfaction relation or version subtraction: match by name and apply
    only the standard ``when``-axis trimming."""

    name = "variants"

    def __init__(self, variant_name, when):
        DropDirectiveBase.__init__(self, when)
        self.variant_name = variant_name

    def make_directive(self, pkg):
        return self.variant_name

    def entry_matches_removal(self, directive_entry):
        return directive_entry[0] == self.removal_directive

    def iterate_directives(self, directives):
        return list(directives.items())

    def add_to_filtered(self, filtered, when, directive_entry):
        name, variant_def = directive_entry
        filtered.setdefault(when, {})[name] = variant_def


class DropLicense(DropDirectiveBase):
    """Drop a license by SPDX identifier."""

    name = "licenses"

    def __init__(self, license_identifier, when):
        DropDirectiveBase.__init__(self, when)
        self.license_identifier = license_identifier

    def make_directive(self, pkg):
        return self.license_identifier

    def iterate_directives(self, directives):
        return (directives,)

    def directive_of(self, directive_entry):
        return directive_entry

    def add_to_filtered(self, filtered, when, directive_entry):
        _add_to_directive_dict(filtered, "licenses", when, directive_entry)


class DropRedistribute(DropDirectiveBase):
    """Drop source and/or binary redistribution restrictions."""

    name = "disable_redistribute"

    def __init__(self, source, binary, when):
        DropDirectiveBase.__init__(self, when)
        if source is True or binary is True:
            raise DirectiveError("drop_redistribute only accepts False or None")
        self.drop_source = source is not None
        self.drop_binary = binary is not None
        if source is None and binary is None:
            self.drop_source = self.drop_binary = True

    def make_directive(self, pkg):
        return (self.drop_source, self.drop_binary)

    def add_to_filtered(self, filtered, when, directive_entry):
        current = filtered.get(when)
        if current is None:
            filtered[when] = spack.package_base.DisableRedistribute(
                directive_entry.source, directive_entry.binary
            )
        else:
            current.source |= directive_entry.source
            current.binary |= directive_entry.binary

    def remove(self):
        removal_when = self.removal_when
        if removal_when is None:
            return _noop
        complement = removal_when.versions.complement()

        def _remove(pkg):
            filtered = {}
            for when, restriction in pkg.disable_redistribute.items():
                if not when.versions.intersects(removal_when.versions):
                    self.add_to_filtered(filtered, when, restriction)
                    continue

                outside = when.copy()
                outside.versions = when.versions.intersection(complement)
                if outside.versions != spack.version.VersionList():
                    self.add_to_filtered(filtered, outside, restriction)

                inside = when.copy()
                inside.versions = when.versions.intersection(removal_when.versions)
                source = restriction.source and not self.drop_source
                binary = restriction.binary and not self.drop_binary
                if inside.versions != spack.version.VersionList() and (source or binary):
                    self.add_to_filtered(
                        filtered, inside, spack.package_base.DisableRedistribute(source, binary)
                    )

            pkg.disable_redistribute.clear()
            pkg.disable_redistribute.update(filtered)

        return _remove


class DropResource(DropDirectiveBase):
    """Drop a resource by name. ``resources`` is ``{when: [Resource]}``. Resources are not specs,
    so match by name and apply only the standard ``when``-axis trimming."""

    name = "resources"

    def __init__(self, resource_name, when):
        DropDirectiveBase.__init__(self, when)
        self.resource_name = resource_name

    def make_directive(self, pkg):
        return self.resource_name

    def entry_matches_removal(self, directive_entry):
        return directive_entry.name == self.removal_directive

    def add_to_filtered(self, filtered, when, directive_entry):
        filtered.setdefault(when, []).append(directive_entry)


class DropExtends(DropDirectiveBase):
    """Drop an extension relationship without removing any dependencies.

    ``extendees`` is keyed by name rather than by ``when``. The stored condition is trimmed against
    the removal's ``when`` constraint. Use ``drop_depends_on()`` separately to remove dependencies
    created by ``extends()``.
    """

    name = "extendees"

    def __init__(self, spec, when):
        DropDirectiveBase.__init__(self, when)
        self.spec = spec

    def make_directive(self, pkg):
        return spack.spec.Spec(self.spec)

    def add_to_filtered(self, filtered, when, directive_entry):
        # Not used: DropExtends overrides remove() and does not go through filter_directives.
        raise NotImplementedError

    def remove(self):
        if self.removal_when is None:
            return _noop

        def _remove(pkg):
            removal_spec = spack.spec.Spec(self.spec)
            entry = pkg.extendees.get(removal_spec.name)
            if entry is None:
                return

            extendee_spec, condition = entry
            if not extendee_spec.satisfies(removal_spec):
                return

            if self.removal_when == EMPTY_SPEC:
                pkg.extendees.pop(removal_spec.name)
                return

            versions = condition.versions.intersection(self.removal_when.versions.complement())
            if versions == spack.version.VersionList():
                pkg.extendees.pop(removal_spec.name)
            elif versions != condition.versions:
                condition = condition.copy()
                condition.versions = versions
                pkg.extendees[removal_spec.name] = (extendee_spec, condition)

        return _remove


@directive(dicts=(), supports_when=False)
def drop_maintainers(*names: str):
    """Remove maintainers from a package."""

    def _drop_maintainers(pkg):
        removed = set(names)
        pkg.maintainers = [name for name in pkg.maintainers if name not in removed]

    return _drop_maintainers


@directive("splice_specs")
def drop_can_splice(target: SpecType, when: WhenType = None):
    """Remove a splice declaration from a package."""
    return DropCanSplice(target, when).remove()


@directive("conflicts")
def drop_conflicts(conflict_spec: SpecType, when: WhenType = None):
    """Remove a conflict from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the conflicts in the parent package but delete others.

    Matching is by *satisfaction*: an inherited conflict is removed when its spec satisfies
    ``conflict_spec`` (i.e. ``conflict_spec`` is equal to or more general than it). In addition,
    when the two specs differ *only* in their top-level version, the removal's version range is
    subtracted out of the existing conflict's own range rather than removing it wholesale -- so
    ``drop_conflicts("mpi@1:")`` turns ``conflicts("mpi")`` into ``conflicts("mpi@:0")``. Versions
    carried on a child node (e.g. the compiler in ``%gcc@14:``) are out of scope for this
    subtraction and leave the entry unchanged, since only top-level versions have a representable
    complement (a general ``Spec.complement`` is infeasible -- see PR #48947).

    This code will not throw an error if the user inputs a conflict to delete
    that does not exist.
    """
    return DropConflicts(conflict_spec, when).remove()


@directive("deprecations", supports_when=False)
def drop_deprecated(spec: Optional[SpecType] = None):
    """Remove deprecations matching a spec constraint from a package."""
    return DropDeprecated(spec).remove()


@directive("dependencies")
def drop_depends_on(spec: SpecType, when: WhenType = None):
    """Remove a dependency from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the dependencies in the parent package but delete others.

    Matching is by *satisfaction*: an inherited dependency is removed when its spec satisfies
    ``spec`` (i.e. ``spec`` is equal to or more general than it). In addition, when the two specs
    differ *only* in their top-level version, the removal's version range is subtracted out of the
    existing dependency's own range rather than removing it wholesale -- so
    ``drop_depends_on("mpi@1:")`` turns ``depends_on("mpi")`` into ``depends_on("mpi@:0")``.
    Versions carried on a child node (e.g. the compiler in ``%gcc@14:``) are out of scope for this
    subtraction and leave the entry unchanged, since only top-level versions have a representable
    complement (a general ``Spec.complement`` is infeasible -- see PR #48947).

    This code will not throw an error if the user inputs a dependency to delete
    that does not exist.
    """
    return DropDependsOn(spec, when).remove()


@directive("patches")
def drop_patch(
    url_or_filename: str,
    level: int = 1,
    when: WhenType = None,
    working_dir: str = ".",
    reverse: bool = False,
    sha256: Optional[str] = None,
    archive_sha256: Optional[str] = None,
):
    """Remove a patch from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the patches in the parent package but delete others.

    Patches are matched by equality (they are not specs, so there is no satisfaction relation or
    version subtraction).

    This code will not throw an error if the user inputs a patch to delete
    that does not exist.
    """
    return DropPatch(
        url_or_filename, level, when, working_dir, reverse, sha256, archive_sha256
    ).remove()


@directive("requirements")
def drop_requires(spec: SpecType, when: WhenType = None):
    """Remove a requirement from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the requirements in the parent package but delete others.

    Matching is by *satisfaction*: an inherited requirement is removed when its (first) spec
    satisfies ``spec`` (i.e. ``spec`` is equal to or more general than it). In addition, when the
    two specs differ *only* in their top-level version, the removal's version range is subtracted
    out of the existing requirement's own range rather than removing it wholesale -- so
    ``drop_requires("mpi@1:")`` turns ``requires("mpi")`` into ``requires("mpi@:0")``. Versions
    carried on a child node (e.g. the compiler in ``%gcc@14:``) are out of scope for this
    subtraction and leave the entry unchanged, since only top-level versions have a representable
    complement (a general ``Spec.complement`` is infeasible -- see PR #48947).

    This code will not throw an error if the user inputs a requirement to delete
    that does not exist.
    """
    return DropRequire(spec, when).remove()


@directive("extendees")
def drop_extends(spec: SpecType, when: WhenType = None):
    """Remove an extends from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the extends in the parent package but delete others.

    This removes only the extension relationship. Since ``extends()`` also registers a
    dependency, use ``drop_depends_on()`` as well to fully undo an ``extends()`` directive. When
    dropping ``extends("python")``, the generated ``python-venv`` dependency must also be dropped
    separately. A version-only ``when=`` trims the condition under which the extension applies.

    This code will not throw an error if the user inputs an extends to delete
    that does not exist.
    """
    return DropExtends(spec, when).remove()


@directive(("provided", "provided_together"))
def drop_provides(spec: SpecType, when: WhenType = None):
    """Remove a provided virtual from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the provides in the parent package but delete others.

    Matching is by *satisfaction*: an inherited ``provides`` is removed when its virtual spec
    satisfies ``spec`` (i.e. ``spec`` is equal to or more general than it). In addition, when the
    two specs differ *only* in their top-level version, the removal's version range is subtracted
    out of the existing provided spec's own range rather than removing it wholesale -- so
    ``drop_provides("mpi@1:")`` turns ``provides("mpi")`` into ``provides("mpi@:0")``. Versions
    carried on a child node are out of scope for this subtraction (only top-level versions have a
    representable complement; a general ``Spec.complement`` is infeasible -- see PR #48947). The
    dropped virtual is also pruned from any ``provides(...)`` group it shared (the companion
    ``provided_together`` dict), and a group that falls below two members is removed.

    This code will not throw an error if the user inputs a provides to delete
    that does not exist.
    """
    return DropProvides(spec, when).remove()


@directive("variants")
def drop_variant(name: str, when: WhenType = None):
    """Remove a variant from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the variants in the parent package but delete others.

    Variants are matched by name (they are not specs, so there is no satisfaction relation or
    version subtraction). A version-only ``when=`` still trims the conditions under which the
    variant applies.

    This code will not throw an error if the user inputs a variant to delete
    that does not exist.
    """
    return DropVariant(name, when).remove()


@directive("licenses")
def drop_license(license_identifier: str, when: WhenType = None):
    """Remove a license from a package."""
    return DropLicense(license_identifier, when).remove()


@directive("disable_redistribute")
def drop_redistribute(
    source: Optional[bool] = None, binary: Optional[bool] = None, when: WhenType = None
):
    """Remove source and/or binary redistribution restrictions from a package.

    Passing ``source=False`` or ``binary=False`` removes that restriction. If neither is
    specified, both restrictions are removed.
    """
    return DropRedistribute(source, binary, when).remove()


@directive("resources")
def drop_resource(name: str, when: WhenType = None):
    """Remove a resource from a package.

    This is typically used when inheriting from another package if the author
    desires to keep some of the resources in the parent package but delete others.

    Resources are matched by name (they are not specs, so there is no satisfaction relation or
    version subtraction). A version-only ``when=`` still trims the conditions under which the
    resource applies.

    This code will not throw an error if the user inputs a resource to delete
    that does not exist.
    """
    return DropResource(name, when).remove()


@directive("versions", supports_when=False)
def drop_version(ver: Union[str, int]):
    """Remove package versions that satisfy a version constraint.

    An unadorned version is a prefix constraint, while ``=`` selects an exact version. The
    constraint can also be a range or version list.
    """
    constraint = spack.version.ver(str(ver))

    def _drop_version(pkg):
        for version in list(pkg.versions):
            if version.satisfies(constraint):
                del pkg.versions[version]

    return _drop_version


class DependencyError(DirectiveError):
    """This is raised when a dependency specification is invalid."""


class CircularReferenceError(DependencyError):
    """This is raised when something depends on itself."""


class DependencyPatchError(DirectiveError):
    """Raised for errors with patching dependencies."""


class UnsupportedPackageDirective(DirectiveError):
    """Raised when an invalid or unsupported package directive is specified."""


class OverlappingLicenseError(DirectiveError):
    """Raised when two licenses are declared that apply on overlapping specs."""
