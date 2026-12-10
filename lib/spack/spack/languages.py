# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

# Note: order is important for some callers: it should be consistent
# across Spack instances and should also list c, c++, and Fortran first
#: Language virtuals wrapped by the compiler wrapper (same ones for which a flag exists)
COMPILER_WRAPPER_LANGUAGES = ("c", "cxx", "fortran", "hip-lang")

LEGACY_COMPILER_WRAPPER_LANGUAGES = ("c", "cxx", "fortran")
