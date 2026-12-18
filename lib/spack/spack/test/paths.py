# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
import os
import pathlib
import subprocess
import sys

import pytest

import spack.paths


def test_paths_in_source_checkout():
    """In a checkout the prefix is three levels up from the spack package."""
    assert spack.paths.module_path == os.path.join(spack.paths.prefix, "lib", "spack", "spack")
    assert os.path.isdir(spack.paths.etc_path)


@pytest.mark.not_on_windows("Creating symlinks requires extra privileges on Windows")
def test_paths_in_wheel(tmp_path: pathlib.Path):
    """A wheel has etc, share and bin in the spack package, which makes the package the prefix."""
    package = tmp_path / "site-packages" / "spack"
    package.mkdir(parents=True)
    for entry in os.scandir(spack.paths.module_path):
        (package / entry.name).symlink_to(entry.path)
    for name in ("etc", "share", "bin"):
        (package / name).symlink_to(os.path.join(spack.paths.prefix, name))

    # spack.paths is evaluated on import, so import it from there in a fresh interpreter
    names = ("prefix", "module_path", "etc_path", "share_path", "sbang_script")
    code = "import spack.paths as p; print(*[getattr(p, n) for n in %r], sep='\\n')" % (names,)
    env = {**os.environ, "PYTHONPATH": str(package.parent)}
    output = subprocess.check_output(
        [sys.executable, "-c", code], env=env, cwd=tmp_path, encoding="utf-8"
    )

    assert dict(zip(names, output.splitlines())) == {
        "prefix": str(package),
        "module_path": str(package),
        "etc_path": str(package / "etc" / "spack"),
        "share_path": str(package / "share" / "spack"),
        "sbang_script": str(package / "bin" / "sbang"),
    }
