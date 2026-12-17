# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

# Note: order is important for some callers: it should be consistent
# across Spack instances and should also list c, c++, and Fortran first
#: Language virtuals wrapped by the compiler wrapper (same ones for which a flag exists)
COMPILER_WRAPPER_LANGUAGES = ("c", "cxx", "fortran", "hip-lang")

LEGACY_COMPILER_WRAPPER_LANGUAGES = ("c", "cxx", "fortran")


class WrapperAttributes:
    def __init__(self, lang, compiler_attr):
        self.lang = lang
        self.compiler_attr = compiler_attr


wrapper_vars = {
    "CC": WrapperAttributes("c", "cc"),
    "CXX": WrapperAttributes("cxx", "cxx"),
    "FC": WrapperAttributes("fortran", "fortran"),
    "F77": WrapperAttributes("fortran", "fortran"),
    "HIPCXX": WrapperAttributes("hip-lang", "hip"),
}


LEGACY_COMPILER_WRAPPER_ATTRIBUTES = ["cc", "cxx", "fortran"]

lang_wrapper_deps = {
    "c": "compiler-wrapper",
    "cxx": "compiler-wrapper",
    "fortran": "compiler-wrapper",
    "hip-lang": "compiler-wrapper@1.2.0:",
}
