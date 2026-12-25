# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

from spack_repo.builtin_mock.build_systems.generic import Package

from spack.package import *


class GitVersionDep(Package):
    """Dummy package depending on a git version of another package."""

    homepage = "https://github.com/dummy/dummy"
    url = "https://github.com/dummy/dummy/archive/1.0.tar.gz"

    version("1.0", sha256="a5d504c0d52e2e2721e7e7d86988dec2e290d723ced2307145dedd06aeb6fef2")

    depends_on("git-ref-package@git.v2.1.5=develop+opt")
