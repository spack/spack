# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

# Note: order is important for some callers: it should be consistent
# across Spack instances and should also list c, c++, and Fortran first
#: Language virtuals wrapped by the compiler wrapper (same ones for which a flag exists)
COMPILER_WRAPPER_LANGUAGES = ("c", "cxx", "fortran", "hip-lang")

#: Some parts of the code base (like modules) only work with
#: a more-traditional view of what a language is. Also useful
#: when inferring language dependencies for some ad-hoc constructions
#: of older Spec versions that would not use newer languages.
LEGACY_COMPILER_WRAPPER_LANGUAGES = ("c", "cxx", "fortran")

#: The attributes for accessing the underlying C, C++, and Fortran compilers on
#: a compiler package (the compiler attribute associated with
#: ``LEGACY_COMPILER_WRAPPER_LANGUAGES``)
LEGACY_COMPILER_WRAPPER_ATTRIBUTES = ["cc", "cxx", "fortran"]


class WrapperAttributes:
    def __init__(self, lang, compiler_attr):
        self.lang = lang
        self.compiler_attr = compiler_attr


#: For env variables that are broadly understood outside of Spack as referring
#: to compilers (e.g. Autotools), the language virtual and compiler package
#: attribute associated with it.
wrapper_vars = {
    "CC": WrapperAttributes("c", "cc"),
    "CXX": WrapperAttributes("cxx", "cxx"),
    "FC": WrapperAttributes("fortran", "fortran"),
    "F77": WrapperAttributes("fortran", "fortran"),
    "HIPCXX": WrapperAttributes("hip-lang", "hip"),
}

#: For each virtual language dependency, the compiler-wrapper dependency
#: which provides support for it
lang_wrapper_deps = {
    "c": "compiler-wrapper",
    "cxx": "compiler-wrapper",
    "fortran": "compiler-wrapper",
    "hip-lang": "compiler-wrapper@1.2.0:",
}
