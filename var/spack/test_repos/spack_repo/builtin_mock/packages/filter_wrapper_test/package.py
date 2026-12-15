# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os

from spack.mixins import filter_compiler_wrappers
from spack.package import *


class FilterWrapperTest(Package):
    """Test package for filter_compiler_wrappers functionality."""

    homepage = "http://www.example.com"
    url = "http://www.example.com/filter-wrapper-test-1.0.tar.gz"

    version("1.0", md5="0123456789abcdef0123456789abcdef")

    # Depend on compiler languages so the spec will have c/cxx/fortran dependencies
    depends_on("c", type="build")
    depends_on("cxx", type="build")
    depends_on("fortran", type="build")

    # Register the callback to filter compiler wrappers in bin/config.sh
    filter_compiler_wrappers("config.sh", relative_root="bin")

    def install(self, spec, prefix):
        mkdirp(prefix.bin)

        # Create a config file that records the compiler wrapper paths
        # from the environment (CC, CXX, FC) that Spack sets up
        config_path = join_path(prefix.bin, "config.sh")
        with open(config_path, "w") as f:
            f.write("#!/bin/sh\n")
            f.write("# Recorded compiler wrapper paths\n")
            f.write(f"CC={os.environ.get('CC', 'unset')}\n")
            f.write(f"CXX={os.environ.get('CXX', 'unset')}\n")
            f.write(f"FC={os.environ.get('FC', 'unset')}\n")

        # Verify that we actually wrote the wrapper paths (including the cce path)
        # This proves that filter_compiler_wrappers has work to do
        with open(config_path, "r") as f:
            written_content = f.read()

        fc_path = os.environ.get("FC", "")

        # The test MUST set FC to a path containing 'cce' to test the precedence rules
        # (i.e., that longer paths are replaced before shorter substring paths)
        assert "cce" in fc_path, (
            "Test setup error: FC path must contain 'cce' to test"
            f" substring replacement. FC={fc_path}"
        )

        # Verify we wrote the cce-containing path to the file
        assert "cce" in written_content, (
            f"Expected to write cce path to config file. FC={fc_path}, content={written_content}"
        )
