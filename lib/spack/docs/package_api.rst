..
   Copyright Spack Project Developers. See COPYRIGHT file for details.

   SPDX-License-Identifier: (Apache-2.0 OR MIT)

.. meta::
   :description lang=en:
      An overview of the Spack Package API, a stable interface for package authors to interact with the Spack framework.

Spack Package API
=================

This document describes the Spack Package API (:mod:`spack.package`), the stable interface for Spack package authors.
It is assumed you have already read the :doc:`Spack Packaging Guide <packaging_guide_creation>`.

The Spack Package API is the *only* module in the Spack codebase considered public API.
It re-exports essential functions and classes from various Spack modules, allowing package authors to import them directly from :mod:`spack.package` without needing to know Spack's internal structure.

See also the :doc:`Spack builtin repo reference <spack_repo>` and the private :doc:`Spack internal API reference <spack>`.

Spack Package API Versioning
----------------------------

The current Package API version is |package_api_version|, defined in :attr:`spack.package_api_version`.
Notice that the Package API is versioned independently from Spack itself:

* The **minor version** is incremented when new functions or classes are exported from :mod:`spack.package`.
* The **major version** is incremented when functions or classes are removed or have breaking changes to their signatures (a rare occurrence).

This independent versioning allows package authors to utilize new Spack features without waiting for a new Spack release.

Compatibility between Spack and :doc:`package repositories <repositories>` is managed as follows:

* Package repositories declare their minimum required Package API version in their ``repo.yaml`` file using the ``api: vX.Y`` format.
* Spack checks if the declared API version falls within its supported range, specifically between :attr:`spack.min_package_api_version` and :attr:`spack.package_api_version`.

Spack version |spack_version| supports package repositories with a Package API version between |min_package_api_version| and |package_api_version|, inclusive.

Changelog
---------

**v2.8** *(Spack v1.3.0)*

* Added ``package_api_version`` to :mod:`spack.package`, so packages can check which Package API version they are running under.

**v2.7** *(Spack v1.3.0)*

* Added the ``fixes`` argument to the :func:`~spack.package.patch` directive, also accepted on patches passed to :func:`~spack.package.depends_on`.
  It lists the labels of the :func:`~spack.package.deprecated` directives of the patched package that the patch fixes.

**v2.6** *(Spack v1.3.0)*

* Added the :func:`~spack.package.deprecated` directive.
  The concretizer raises a concretization error when a selected deprecation is not allowed by ``deprecation:allow`` in :ref:`packages.yaml <package-deprecations-config>`.

**v2.5** *(Spack v1.2.0)*

* Added ``cuda-lang`` and ``hip-lang`` as language virtuals, analogous to ``c``, ``cxx``, and ``fortran``.
  Packages that use CUDA or HIP can now declare explicit language dependencies on these virtuals.

**v2.4** *(Spack v1.0.3)*

* The ``%%`` operator can be used on input specs to set propagated preferences, which is particularly useful for ``unify: false`` environments.

**v2.3** *(Spack v1.0.3)*

* The :func:`~spack.package.version` directive now supports the ``git_sparse_paths`` parameter, allowing sparse checkouts when fetching from git repositories.

**v2.2** *(Spack v1.0.0)*

* Renamed implicit builder attributes with backward compatibility:

  * ``legacy_buildsystem`` to ``default_buildsystem``,
  * ``legacy_methods`` to ``package_methods``,
  * ``legacy_attributes`` to ``package_attributes``,
  * ``legacy_long_methods`` to ``package_long_methods``.

* Exported :class:`~spack.package.GenericBuilder`, :class:`~spack.package.Package`, and :class:`~spack.package.BuilderWithDefaults` from :mod:`spack.package`.
* Exported numerous utility functions and classes for file operations, library/header search, macOS/Windows support, compiler detection, and build system helpers.

**v2.1** *(Spack v1.0.0)*

* Exported :class:`~spack.package.CompilerError` and :class:`~spack.package.SpackError` from :mod:`spack.package`.

Spack Package API Reference
---------------------------

.. automodule:: spack.package
   :members:
   :show-inheritance:
   :undoc-members:
   :no-value:
   :no-index-entry:
