# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

from spack.main import SpackCommand

cd = SpackCommand("cd")


def test_cd():
    """Tests that spack cd without shell support prints instructions and fails."""
    out = cd(fail_on_error=False)
    assert "To set up shell support" in out
    assert cd.returncode == 1
