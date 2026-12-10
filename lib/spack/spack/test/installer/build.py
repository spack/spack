# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)
"""Tests for the installer.build module (PrefixPivoter and prefix management)."""

import os
import pathlib

import pytest

from spack.installer.build import OVERWRITE_GARBAGE_SUFFIX, PrefixPivoter


@pytest.fixture
def existing_prefix(tmp_path: pathlib.Path) -> pathlib.Path:
    """Creates a standard existing prefix with content."""
    prefix = tmp_path / "existing_prefix"
    prefix.mkdir()
    (prefix / "old_file").write_text("old content")
    return prefix


class TestPrefixPivoter:
    """Tests for the PrefixPivoter class."""

    def test_existing_prefix_kept_returns_old_prefix(
        self, tmp_path: pathlib.Path, existing_prefix: pathlib.Path
    ):
        """Test that an existing prefix is moved aside, and returned for removal when the new
        one is kept."""
        pivoter = PrefixPivoter(str(existing_prefix))

        pivoter.start()
        assert not existing_prefix.exists()
        existing_prefix.mkdir()
        (existing_prefix / "new_file").write_text("new content")

        old_prefix = pivoter.finish(keep=True)
        assert old_prefix is not None
        assert os.listdir(old_prefix) == ["old_file"]
        assert os.listdir(existing_prefix) == ["new_file"]
        # Only the new and the old prefix should remain
        assert len(list(tmp_path.iterdir())) == 2

    def test_existing_prefix_emptied_restores_original_prefix(
        self, tmp_path: pathlib.Path, existing_prefix: pathlib.Path
    ):
        """Test that the original prefix is restored when the build emptied its prefix."""
        pivoter = PrefixPivoter(str(existing_prefix))

        pivoter.start()
        existing_prefix.mkdir()

        assert pivoter.finish(keep=False) is None
        assert (existing_prefix / "old_file").read_text() == "old content"
        # Only the original prefix should remain
        assert len(list(tmp_path.iterdir())) == 1

    def test_existing_prefix_not_emptied_restores_original_prefix(
        self, tmp_path: pathlib.Path, existing_prefix: pathlib.Path
    ):
        """Test that a prefix the build did not empty is moved aside and returned for removal,
        and that the original prefix is restored."""
        pivoter = PrefixPivoter(str(existing_prefix))

        pivoter.start()
        existing_prefix.mkdir()
        (existing_prefix / "partial_file").write_text("partial")

        garbage = pivoter.finish(keep=False)
        assert garbage is not None
        assert os.listdir(garbage) == ["partial_file"]
        assert os.listdir(existing_prefix) == ["old_file"]
        # Only the original prefix and the failed one should remain
        assert len(list(tmp_path.iterdir())) == 2

    def test_existing_prefix_no_prefix_created(
        self, tmp_path: pathlib.Path, existing_prefix: pathlib.Path
    ):
        """Test restoration when the build never created the prefix dir."""
        pivoter = PrefixPivoter(str(existing_prefix))

        pivoter.start()

        assert pivoter.finish(keep=False) is None
        assert (existing_prefix / "old_file").read_text() == "old content"
        assert len(list(tmp_path.iterdir())) == 1

    def test_no_existing_prefix_emptied(self, tmp_path: pathlib.Path):
        """Test that a prefix the build emptied is removed."""
        prefix = tmp_path / "new_prefix"
        pivoter = PrefixPivoter(str(prefix))

        pivoter.start()
        prefix.mkdir()

        assert pivoter.finish(keep=False) is None
        # Nothing should remain
        assert len(list(tmp_path.iterdir())) == 0


class FailingPrefixPivoter(PrefixPivoter):
    """Test subclass that can simulate filesystem failures."""

    def __init__(
        self, prefix: str, fail_on_restore: bool = False, fail_on_move_garbage: bool = False
    ):
        super().__init__(prefix)
        self.fail_on_restore = fail_on_restore
        self.fail_on_move_garbage = fail_on_move_garbage

    def _rename(self, src: str, dst: str) -> None:
        if self.fail_on_restore and dst == self.prefix:
            raise OSError("Simulated rename failure during restore")

        if self.fail_on_move_garbage and dst.endswith(OVERWRITE_GARBAGE_SUFFIX):
            raise OSError("Simulated rename failure moving to garbage")

        super()._rename(src, dst)


class TestPrefixPivoterFailureRecovery:
    """Tests for edge cases and failure recovery in PrefixPivoter."""

    def test_restore_failure_leaves_backup(
        self, tmp_path: pathlib.Path, existing_prefix: pathlib.Path
    ):
        """Test that if restoration fails, the backup is not lost."""
        pivoter = FailingPrefixPivoter(str(existing_prefix), fail_on_restore=True)

        pivoter.start()
        existing_prefix.mkdir()

        with pytest.raises(OSError, match="Simulated rename failure during restore"):
            pivoter.finish(keep=False)

        assert pivoter.tmp_prefix is not None
        assert os.listdir(pivoter.tmp_prefix) == ["old_file"]
        # Only the backup directory should remain
        assert len(list(tmp_path.iterdir())) == 1

    def test_garbage_move_failure_leaves_backup(
        self, tmp_path: pathlib.Path, existing_prefix: pathlib.Path
    ):
        """Test that if moving the failed install to garbage fails, the backup is not lost."""
        pivoter = FailingPrefixPivoter(str(existing_prefix), fail_on_move_garbage=True)

        pivoter.start()
        existing_prefix.mkdir()
        (existing_prefix / "partial_file").write_text("partial")

        with pytest.raises(OSError, match="Simulated rename failure moving to garbage"):
            pivoter.finish(keep=False)

        assert (existing_prefix / "partial_file").exists()
        assert pivoter.tmp_prefix is not None
        assert os.listdir(pivoter.tmp_prefix) == ["old_file"]
        # Backup directory, failed prefix, and empty garbage directory should exist
        assert len(list(tmp_path.iterdir())) == 3
