# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

from spack_repo.builtin_mock.build_systems.generic import Package

from spack.package import *


class LanguageForTests(Package):
    """Header-only library by default, which needs a C++ compiler only for its tests"""

    homepage = "http://www.example.com"
    has_code = False

    version("1.0")

    variant("c", default=False, description="Build a C library too")
    variant("fortran", default=False, description="Use Fortran in the library and in its tests")

    depends_on("cxx", type="test")
    depends_on("c", type="build", when="+c")
    depends_on("fortran", type=("build", "test"), when="+fortran")
