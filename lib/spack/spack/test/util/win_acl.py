# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

"""Tests for ``util/win_acl.py`` and Windows ACL integration in ``util/filesystem.py``."""

import os
import stat
import sys

import pytest

if sys.platform != "win32":
    pytest.skip("Windows-only tests", allow_module_level=True)

import spack.util.filesystem as fs
import spack.util.win_acl as win_acl
from spack.util.win_acl import (
    AccessControlEntry,
    AceFlags,
    AceType,
    FileAccessRights,
    GenericAccessRights,
    SecurityDescriptor,
    _access_check,
    _can_open_file,
    copy_file_permissions,
    get_file_owner,
    get_file_sddl,
    has_file_access,
    set_exclusive_owner_control,
    set_file_sddl,
)


def test_access_control_entry_to_sddl_string():
    # Without flags: only ace_type, rights, and sid fields are populated
    ace = AccessControlEntry(
        AceType.SDDL_ACCESS_ALLOWED, sid="BA", rights=GenericAccessRights.GENERIC_READ
    )
    assert str(ace) == "(A;;GR;;;BA)"

    # With a flag: the flags field appears in the second position
    ace_with_flags = AccessControlEntry(
        AceType.SDDL_ACCESS_ALLOWED,
        flags=AceFlags.SDDL_CONTAINER_INHERIT,
        rights=GenericAccessRights.GENERIC_READ,
        sid="BA",
    )
    assert str(ace_with_flags) == "(A;CI;GR;;;BA)"


def test_access_control_entry_add_right_accumulates():
    """Successive add_right calls OR masks together; the serialised SDDL reflects the union.

    Covers both generic rights (GR/GW/GX) and file-specific rights (FR/FW).
    """
    ace_generic = AccessControlEntry(AceType.SDDL_ACCESS_ALLOWED, sid="BA")
    ace_generic.add_right(GenericAccessRights.GENERIC_READ)
    ace_generic.add_right(GenericAccessRights.GENERIC_WRITE)
    ace_generic.add_right(GenericAccessRights.GENERIC_EXECUTE)
    assert str(ace_generic) == "(A;;GRGWGX;;;BA)"

    ace_file = AccessControlEntry(AceType.SDDL_ACCESS_ALLOWED, sid="BA")
    ace_file.add_right(FileAccessRights.FILE_GENERIC_READ)
    ace_file.add_right(FileAccessRights.FILE_GENERIC_WRITE)
    assert str(ace_file) == "(A;;FRFW;;;BA)"


def test_security_descriptor_sacl_property(tmp_path):
    """from_file never populates the SACL (requires SE_SECURITY_PRIVILEGE); sacl returns a copy."""
    f = tmp_path / "test.txt"
    f.write_text("hello")
    sd = SecurityDescriptor.from_file(str(f))
    # Standard processes cannot read SACL; from_file does not request it
    assert sd.sacl == []
    # sacl returns a copy; mutations do not feed back into the descriptor
    sd.sacl.append("mutation")
    assert sd.sacl == []


def test_get_sid_for_current_user():
    sid = SecurityDescriptor.get_sid_for_user()
    assert sid.startswith("S-1-")


def test_get_sid_for_named_user():
    # "SYSTEM" is always resolvable on Windows
    sid = SecurityDescriptor.get_sid_for_user("SYSTEM")
    assert sid.startswith("S-1-")


def test_get_file_sddl_returns_string(tmp_path):
    f = tmp_path / "acl_test.txt"
    f.write_text("hello")
    sddl = get_file_sddl(str(f))
    assert isinstance(sddl, str)
    assert "D:" in sddl  # must contain a DACL


def test_get_file_sddl_missing_path(tmp_path):
    with pytest.raises(FileNotFoundError):
        get_file_sddl(str(tmp_path / "nonexistent.txt"))


def test_security_descriptor_add_remove_ace():
    """add_ace must store all ACE fields; remove_ace must excise the entry and update the SDDL."""
    sd = SecurityDescriptor()
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=GenericAccessRights.GENERIC_READ, sid="BA"
        )
    )
    stored = sd.dacl[0]
    assert stored.sid == "BA"
    assert stored.rights == GenericAccessRights.GENERIC_READ
    assert stored.ace_type == AceType.SDDL_ACCESS_ALLOWED
    assert "(A;;GR;;;BA)" in sd.to_sddl()

    removed = sd.remove_ace(sid="BA")
    assert removed == 1
    assert len(sd.dacl) == 0
    assert "(A;;GR;;;BA)" not in sd.to_sddl()


def test_security_descriptor_clear_dacl():
    sd = SecurityDescriptor()
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=FileAccessRights.FILE_GENERIC_READ, sid="BA"
        )
    )
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=FileAccessRights.FILE_GENERIC_WRITE, sid="BA"
        )
    )
    assert len(sd.dacl) == 2
    sd.clear_dacl()
    assert len(sd.dacl) == 0


def test_parse_sddl_roundtrip():
    raw = "O:BAG:SYD:(A;;GR;;;BU)(A;;GW;;;BA)"
    sd = SecurityDescriptor(raw)
    assert sd.owner == "BA"
    assert sd.group == "SY"
    assert len(sd.dacl) == 2

    ace0 = sd.dacl[0]
    assert ace0.ace_type == AceType.SDDL_ACCESS_ALLOWED
    assert ace0.sid == "BU"
    assert ace0.rights == GenericAccessRights.GENERIC_READ

    ace1 = sd.dacl[1]
    assert ace1.ace_type == AceType.SDDL_ACCESS_ALLOWED
    assert ace1.sid == "BA"
    assert ace1.rights == GenericAccessRights.GENERIC_WRITE

    assert sd.to_sddl() == raw


def test_parse_sddl_roundtrip_with_dacl_control_flags():
    """DACL control flags (e.g. AI = auto-inherited) must survive a parse/create roundtrip."""
    raw = "O:BAG:SYD:AI(A;ID;GR;;;BU)"
    sd = SecurityDescriptor(raw)
    assert len(sd.dacl) == 1
    assert sd.to_sddl() == raw


def test_security_descriptor_from_file_sddl(tmp_path):
    f = tmp_path / "sd_test.txt"
    f.write_text("hello")
    sd = SecurityDescriptor.from_file(str(f))
    assert sd.owner is not None
    assert len(sd.dacl) > 0
    count_before = len(sd.dacl)

    guest_ace = AccessControlEntry(
        AceType.SDDL_ACCESS_ALLOWED, rights=FileAccessRights.FILE_GENERIC_READ, sid="BG"
    )
    sd.add_ace(guest_ace)
    sd.apply(str(f))

    sd2 = SecurityDescriptor.from_file(str(f))
    assert len(sd2.dacl) == count_before + 1

    # Round-trip
    sd3 = SecurityDescriptor(get_file_sddl(str(f)))
    assert sd3.owner == sd2.owner
    assert len(sd3.dacl) == len(sd2.dacl)


def test_get_file_owner_returns_string(tmp_path):
    """get_file_owner must return a human-readable account name that resolves to a valid SID."""
    f = tmp_path / "owner_test.txt"
    f.write_text("hello")
    owner_name = get_file_owner(str(f))

    # Must be a human-readable account name, not a raw SID
    assert isinstance(owner_name, str) and owner_name
    assert not owner_name.startswith("S-1-")

    # Must resolve back to a valid SID, confirming the name is a real, known account
    owner_sid = SecurityDescriptor.get_sid_for_user(owner_name)
    assert owner_sid.startswith("S-1-")


def test_get_file_owner_missing_path(tmp_path):
    with pytest.raises(FileNotFoundError):
        get_file_owner(str(tmp_path / "nonexistent.txt"))


def test_copy_file_permissions_preserves_dacl(tmp_path):
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("source")
    dst.write_text("dest")

    copy_file_permissions(str(src), str(dst))

    src_sddl = get_file_sddl(str(src))
    dst_sddl = get_file_sddl(str(dst))

    def dacl_aces(sddl):
        dacl_part = sddl.split("D:")[1] if "D:" in sddl else ""
        paren = dacl_part.find("(")
        return dacl_part[paren:] if paren != -1 else dacl_part

    assert dacl_aces(src_sddl) != "", "source DACL must have at least one ACE"
    assert dacl_aces(src_sddl) == dacl_aces(dst_sddl)


def test_security_descriptor_modify_ace():
    sd = SecurityDescriptor()
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=GenericAccessRights.GENERIC_READ, sid="BA"
        )
    )
    assert sd.dacl[0].rights == GenericAccessRights.GENERIC_READ

    sd.modify_ace(0, rights=FileAccessRights.FILE_ALL_ACCESS)
    assert sd.dacl[0].rights == FileAccessRights.FILE_ALL_ACCESS
    assert sd.dacl[0].sid == "BA"  # unchanged field


def test_security_descriptor_remove_ace_all_matches():
    sd = SecurityDescriptor()
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=GenericAccessRights.GENERIC_READ, sid="SY"
        )
    )
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=GenericAccessRights.GENERIC_WRITE, sid="SY"
        )
    )
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=FileAccessRights.FILE_ALL_ACCESS, sid="BA"
        )
    )
    assert len(sd.dacl) == 3

    removed = sd.remove_ace(sid="SY", remove_all_matches=True)
    assert removed == 2
    assert len(sd.dacl) == 1
    assert sd.dacl[0].sid == "BA"


def test_security_descriptor_add_ace_out_of_range_raises():
    def _ace(sid, rights):
        return AccessControlEntry(AceType.SDDL_ACCESS_ALLOWED, rights=rights, sid=sid)

    sd = SecurityDescriptor()
    sd.add_ace(_ace("BA", GenericAccessRights.GENERIC_READ))

    with pytest.raises(IndexError):
        sd.add_ace(_ace("SY", GenericAccessRights.GENERIC_ALL), index=99)

    with pytest.raises(IndexError):
        sd.add_ace(_ace("SY", GenericAccessRights.GENERIC_ALL), index=-1)


def test_security_descriptor_add_ace_at_index_boundary():
    """index == len(dacl) is a valid append-at-end; the existing ACE must not move."""

    def _ace(sid, rights):
        return AccessControlEntry(AceType.SDDL_ACCESS_ALLOWED, rights=rights, sid=sid)

    sd = SecurityDescriptor()
    sd.add_ace(_ace("BA", GenericAccessRights.GENERIC_READ))

    sd.add_ace(_ace("SY", GenericAccessRights.GENERIC_ALL), index=len(sd.dacl))
    assert sd.dacl[0].sid == "BA"
    assert sd.dacl[1].sid == "SY"
    assert sd.dacl[1].rights == GenericAccessRights.GENERIC_ALL


def test_dacl_entries_are_access_control_entries():
    """DACL entries returned by SecurityDescriptor must be AccessControlEntry objects."""
    sd = SecurityDescriptor()
    sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=GenericAccessRights.GENERIC_READ, sid="BA"
        )
    )
    ace = sd.dacl[0]
    assert isinstance(ace, AccessControlEntry)
    assert ace.sid == "BA"
    assert ace.rights == GenericAccessRights.GENERIC_READ
    assert ace.ace_type == AceType.SDDL_ACCESS_ALLOWED
    assert ace.flags == []


def test_dacl_entries_from_parsed_sddl_are_access_control_entries():
    """The SDDL parser must populate all ACE fields correctly from both Allow and Deny entries."""
    raw = "O:SYD:(A;;FR;;;WD)(D;;FW;;;BG)"
    sd = SecurityDescriptor(raw)
    dacl = sd.dacl
    assert len(dacl) == 2
    assert all(isinstance(ace, AccessControlEntry) for ace in dacl)

    allow_ace = dacl[0]
    assert allow_ace.ace_type == AceType.SDDL_ACCESS_ALLOWED
    assert allow_ace.sid == "WD"
    assert allow_ace.rights == FileAccessRights.FILE_GENERIC_READ

    deny_ace = dacl[1]
    assert deny_ace.ace_type == AceType.SDDL_ACCESS_DENIED
    assert deny_ace.sid == "BG"
    assert deny_ace.rights == FileAccessRights.FILE_GENERIC_WRITE


def test_security_descriptor_from_file(tmp_path):
    """from_file must populate owner and DACL from the real file, and the descriptor must
    round-trip faithfully through to_sddl."""
    f = tmp_path / "from_file.txt"
    f.write_text("hello")

    sd = SecurityDescriptor.from_file(str(f))

    # Owner field must be populated and consistent with the serialized SDDL
    assert sd.owner is not None
    sddl = sd.to_sddl()
    assert f"O:{sd.owner}" in sddl

    # Every sensible DACL contains at least one Allow entry
    assert any(ace.ace_type == AceType.SDDL_ACCESS_ALLOWED for ace in sd.dacl)

    # Round-trip: parsing the SDDL we just produced must yield identical output
    assert SecurityDescriptor(sddl).to_sddl() == sddl


def test_set_file_sddl_roundtrip(tmp_path):
    f = tmp_path / "sddl_rw.txt"
    f.write_text("hello")

    original = get_file_sddl(str(f))
    set_file_sddl(str(f), original)
    after = get_file_sddl(str(f))

    def dacl_aces(sddl):
        dacl_part = sddl.split("D:")[1] if "D:" in sddl else ""
        paren = dacl_part.find("(")
        return dacl_part[paren:] if paren != -1 else dacl_part

    assert dacl_aces(after) == dacl_aces(original)


def test_security_descriptor_apply(tmp_path):
    """Applying a descriptor to a file with a different DACL must make their DACLs identical."""
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("source")
    dst.write_text("dest")

    # Give dst a known minimal DACL that differs from whatever src inherits.
    minimal = SecurityDescriptor()
    minimal.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=FileAccessRights.FILE_ALL_ACCESS, sid="BA"
        )
    )
    minimal.apply(str(dst))

    def dacl_aces(sddl):
        dacl_part = sddl.split("D:")[1] if "D:" in sddl else ""
        paren = dacl_part.find("(")
        return dacl_part[paren:] if paren != -1 else dacl_part

    src_aces = dacl_aces(get_file_sddl(str(src)))
    dst_aces_before = dacl_aces(get_file_sddl(str(dst)))
    assert src_aces and dst_aces_before, "both files must have non-empty DACLs"
    assert dst_aces_before != src_aces, (
        "dst must start with a different DACL for this test to be meaningful"
    )

    SecurityDescriptor(get_file_sddl(str(src))).apply(str(dst))

    assert dacl_aces(get_file_sddl(str(dst))) == src_aces


def test_security_descriptor_apply_null_dacl_is_rejected(tmp_path):
    """Applying a descriptor with an explicit but empty DACL must raise ValueError.

    A NULL DACL on Windows grants all users full access; the implementation must refuse
    to apply it rather than silently skipping or permitting it.
    """
    f = tmp_path / "test.txt"
    f.write_text("hello")

    sd = SecurityDescriptor("D:")
    with pytest.raises(ValueError, match="null DACL"):
        sd.apply(str(f))


def test_security_descriptor_apply_update_ownership_raises_without_write_owner(tmp_path):
    """apply(update_ownership=True) must raise PermissionError when WRITE_OWNER is absent.

    After set_install_permissions the file DACL grants FILE_ALL_ACCESS to the owner,
    which includes WRITE_OWNER - to test the error path we must first restrict the
    DACL to rights that exclude WRITE_OWNER, then attempt the ownership update.
    """
    f = tmp_path / "test.txt"
    f.write_text("hello")
    owner_sid = SecurityDescriptor.from_file(str(f)).owner
    # FR excludes WRITE_OWNER (0x00080000); use P so no inherited ACE sneaks WRITE_OWNER back in.
    # WRITE_OWNER (WO) is the string alias for the above access mask.
    # As the strings are aliases for bit masks, some strings represent the bitwise OR of other
    # access masks (and their string aliases). I.e FA is an OR of every other access right
    # Other string access aliases can imply the WO mask, such as FA (FILE_ALL_ACCESS)
    # so we explicitly set the ACE right to FR (file generic read) which does not include WO
    set_file_sddl(str(f), f"D:P(A;;FR;;;{owner_sid})")

    sd = SecurityDescriptor.from_file(str(f))
    with pytest.raises(PermissionError, match="WRITE_OWNER"):
        sd.apply(str(f), update_ownership=True)


def test_set_install_permissions_file_acl(tmp_path):
    """set_install_permissions sets 644-equivalent permissions on a file.

    The owner receives Allow(full access); Everyone receives Allow(read).
    """
    f = tmp_path / "test.txt"
    f.write_text("hello")

    _FA = int(FileAccessRights.FILE_ALL_ACCESS)
    _FR = int(FileAccessRights.FILE_GENERIC_READ)

    owner_sid = SecurityDescriptor.from_file(str(f)).owner
    # Force a known state without FA so the post-call assertion is not a no-op.
    # P blocks inheritance so the parent directory cannot re-introduce FA.
    # The owner retains implicit WRITE_DAC so set_install_permissions can still
    # modify the DACL even though FRFW does not include explicit WRITE_DAC.
    set_file_sddl(str(f), f"D:P(A;;FRFW;;;{owner_sid})")
    assert not any(
        a.sid == owner_sid and a.grants(_FA) for a in SecurityDescriptor.from_file(str(f)).dacl
    )

    fs.set_install_permissions(str(f))

    sd = SecurityDescriptor.from_file(str(f))
    assert any(
        a.sid == owner_sid and a.ace_type == AceType.SDDL_ACCESS_ALLOWED and a.grants(_FA)
        for a in sd.dacl
    ), "owner must have Allow ACE granting full access"
    assert any(
        a.sid == "WD" and a.ace_type == AceType.SDDL_ACCESS_ALLOWED and a.grants(_FR)
        for a in sd.dacl
    ), "Everyone must have Allow ACE granting read"


def test_set_install_permissions_directory_acl(tmp_path):
    """set_install_permissions sets 755-equivalent permissions on a directory.

    The owner receives Allow(full access); Everyone receives Allow(read+execute).
    """
    d = tmp_path / "subdir"
    d.mkdir()

    _FA = int(FileAccessRights.FILE_ALL_ACCESS)
    _FRFX = int(FileAccessRights.FILE_GENERIC_READ) | int(FileAccessRights.FILE_GENERIC_EXECUTE)

    owner_sid = SecurityDescriptor.from_file(str(d)).owner
    set_file_sddl(str(d), f"D:P(A;;FRFW;;;{owner_sid})")
    assert not any(
        a.sid == owner_sid and a.grants(_FA) for a in SecurityDescriptor.from_file(str(d)).dacl
    )

    fs.set_install_permissions(str(d))

    sd = SecurityDescriptor.from_file(str(d))
    assert any(
        a.sid == owner_sid and a.ace_type == AceType.SDDL_ACCESS_ALLOWED and a.grants(_FA)
        for a in sd.dacl
    ), "owner must have Allow ACE granting full access"
    assert any(
        a.sid == "WD" and a.ace_type == AceType.SDDL_ACCESS_ALLOWED and a.grants(_FRFX)
        for a in sd.dacl
    ), "Everyone must have Allow ACE granting read+execute"


def test_set_install_permissions_expands_restricted_dacl(tmp_path):
    """set_install_permissions adds Everyone-read even when the initial DACL excludes them."""
    f = tmp_path / "test.txt"
    f.write_text("hello")
    owner_sid = SecurityDescriptor.from_file(str(f)).owner

    # Restrict to owner-only: no Everyone in DACL.  Owner needs FA (which includes
    # WRITE_DAC) so that set_install_permissions can modify the ACL.
    set_file_sddl(str(f), f"D:P(A;;FA;;;{owner_sid})")
    assert not any(a.sid == "WD" for a in SecurityDescriptor.from_file(str(f)).dacl)

    fs.set_install_permissions(str(f))

    sd = SecurityDescriptor.from_file(str(f))
    assert any(
        a.sid == "WD"
        and a.ace_type == AceType.SDDL_ACCESS_ALLOWED
        and a.grants(int(FileAccessRights.FILE_GENERIC_READ))
        for a in sd.dacl
    ), "Everyone must have read access after set_install_permissions"


def test_copy_mode_propagates_execute_on_windows(tmp_path):
    """copy_mode ORs FILE_GENERIC_EXECUTE into dst Allow ACEs when src grants execute."""
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("source")
    dst.write_text("dest")

    _FX = int(FileAccessRights.FILE_GENERIC_EXECUTE)

    # Add an execute ACE to src's existing DACL (preserves owner/admin access on src).
    src_sd = SecurityDescriptor.from_file(str(src))
    src_sd.add_ace(
        AccessControlEntry(
            AceType.SDDL_ACCESS_ALLOWED, rights=FileAccessRights.FILE_GENERIC_EXECUTE, sid="WD"
        )
    )
    src_sd.apply(str(src))

    # Give dst a known DACL: owner FA (includes WRITE_DAC so apply() can update it) plus
    # Everyone FR (no execute).  P blocks inheritance so no execute-granting ACE slips in.
    owner_sid = SecurityDescriptor.from_file(str(dst)).owner
    set_file_sddl(str(dst), f"D:P(A;;FA;;;{owner_sid})(A;;FR;;;WD)")

    # Sanity: Everyone on dst must not have execute before copy_mode
    assert not any(
        a.sid == "WD" and a.grants(_FX) for a in SecurityDescriptor.from_file(str(dst)).dacl
    )

    fs.copy_mode(str(src), str(dst))

    dst_dacl = SecurityDescriptor.from_file(str(dst)).dacl
    assert any(
        a.sid == "WD" and a.ace_type == AceType.SDDL_ACCESS_ALLOWED and a.grants(_FX)
        for a in dst_dacl
    ), "Everyone Allow ACE must include FILE_GENERIC_EXECUTE after copy_mode"


def test_copy_mode_only_changes_execute_on_windows(tmp_path):
    """copy_mode leaves dst DACL unchanged when src grants no execute rights."""
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("source")
    dst.write_text("dest")

    # Write a protected DACL with only read access.  The P flag suppresses inheritance so
    # Windows does not re-add execute-granting inherited ACEs from the parent directory.
    set_file_sddl(str(src), "D:P(A;;FR;;;WD)")

    before = get_file_sddl(str(dst))
    fs.copy_mode(str(src), str(dst))
    assert get_file_sddl(str(dst)) == before


_READ = FileAccessRights.FILE_READ_DATA
_EXEC = FileAccessRights.FILE_EXECUTE


@pytest.mark.parametrize(
    "dacl,can_read,can_exec",
    [
        # The current user is never named, only the groups it belongs to
        (None, True, True),
        ("D:P(A;;FRFX;;;AU)", True, True),
        ("D:P(D;;0x1;;;WD)(A;;FA;;;AU)", False, True),
        ("D:P(D;;0x20;;;WD)(A;;FA;;;AU)", True, False),
        # Explicit Deny ACEs for the current user
        ("D:P(D;;0x1;;;{user})(A;;FA;;;AU)", False, True),
        ("D:P(D;;0x20;;;{user})(A;;FA;;;AU)", True, False),
        # An Owner Rights ACE replaces the owner's implicit rights
        ("D:P(D;;0x20;;;OW)(A;;FA;;;AU)", True, False),
        ("D:P(A;;RC;;;OW)", False, False),
    ],
)
def test_has_file_access(tmp_path, dacl, can_read, can_exec):
    """has_file_access evaluates the current user's effective access to a file, and agrees with
    what the OS lets the current process open."""
    path = str(tmp_path / "file.exe")
    open(path, "w", encoding="utf-8").close()
    if dacl:
        set_file_sddl(path, dacl.format(user=SecurityDescriptor.get_sid_for_user()))

    expectations = ((_READ, can_read), (_EXEC, can_exec), (_READ | _EXEC, can_read and can_exec))
    for access, expected in expectations:
        assert has_file_access(path, access) is expected
        assert _can_open_file(path, access) is expected


def test_has_file_access_missing_and_directory(tmp_path):
    assert not has_file_access(str(tmp_path / "missing.exe"), _READ)
    # For directories FILE_EXECUTE is the right to traverse
    directory = tmp_path / "dir"
    directory.mkdir()
    assert has_file_access(str(directory), _READ | _EXEC)
    set_file_sddl(str(directory), "D:P(D;;0x20;;;WD)(A;;FA;;;AU)")
    assert not has_file_access(str(directory), _EXEC)


def test_set_exclusive_owner_control_file(tmp_path):
    """set_exclusive_owner_control gives only the owner access on a file (chmod 700)."""
    f = tmp_path / "secret.txt"
    f.write_text("hello")
    owner_sid = SecurityDescriptor.from_file(str(f)).owner
    # Start with Everyone having read access so we can verify it gets stripped.
    set_file_sddl(str(f), f"D:P(A;;FA;;;{owner_sid})(A;;FR;;;WD)")

    set_exclusive_owner_control(str(f))

    sd = SecurityDescriptor.from_file(str(f))
    _FA = int(FileAccessRights.FILE_ALL_ACCESS)
    assert any(
        a.sid == owner_sid and a.ace_type == AceType.SDDL_ACCESS_ALLOWED and a.grants(_FA)
        for a in sd.dacl
    ), "owner must have an Allow ACE granting FILE_ALL_ACCESS"
    assert not any(a.sid == "WD" for a in sd.dacl), (
        "Everyone must have no ACE after set_exclusive_owner_control"
    )


def test_set_exclusive_owner_control_directory(tmp_path):
    """set_exclusive_owner_control gives only the owner access on a directory (chmod 700)."""
    d = tmp_path / "private"
    d.mkdir()
    owner_sid = SecurityDescriptor.from_file(str(d)).owner
    set_file_sddl(str(d), f"D:P(A;;FA;;;{owner_sid})(A;;FRFX;;;WD)")

    set_exclusive_owner_control(str(d))

    sd = SecurityDescriptor.from_file(str(d))
    _FA = int(FileAccessRights.FILE_ALL_ACCESS)
    _FX = int(FileAccessRights.FILE_GENERIC_EXECUTE)
    assert any(
        a.sid == owner_sid and a.ace_type == AceType.SDDL_ACCESS_ALLOWED and a.grants(_FA)
        for a in sd.dacl
    ), "owner must have an Allow ACE granting FILE_ALL_ACCESS"
    assert not any(a.sid == "WD" and a.grants(_FX) for a in sd.dacl), (
        "Everyone must not have execute access after set_exclusive_owner_control"
    )


def test_has_file_access_falls_back_without_read_control(tmp_path, monkeypatch):
    """Without READ_CONTROL the security descriptor can't be read, so has_file_access asks the
    OS to open the file instead."""
    path = str(tmp_path / "file.exe")
    open(path, "w", encoding="utf-8").close()
    # FILE_READ_DATA | FILE_EXECUTE | SYNCHRONIZE, but not READ_CONTROL
    set_file_sddl(path, "D:P(A;;0x100021;;;OW)")

    with pytest.raises(PermissionError):
        _access_check(path, _READ | _EXEC)
    assert has_file_access(path, _READ | _EXEC)

    probed = []
    monkeypatch.setattr(win_acl, "_can_open_file", lambda p, a: probed.append(p) or False)
    assert not has_file_access(path, _READ | _EXEC)
    assert probed == [path]


def test_has_file_access_falls_back_for_directory_without_read_control(tmp_path):
    """The open in the fallback works on directories too, where FILE_EXECUTE is traverse."""
    directory = str(tmp_path / "dir")
    os.mkdir(directory)
    # FILE_TRAVERSE | SYNCHRONIZE, but not READ_CONTROL
    set_file_sddl(directory, "D:P(A;;0x100020;;;OW)")

    with pytest.raises(PermissionError):
        _access_check(directory, _EXEC)
    assert has_file_access(directory, _EXEC)
    assert not has_file_access(directory, _READ)


@pytest.mark.skipif(not fs._windows_can_symlink(), reason="Test requires symlink privileges")
def test_has_file_access_follows_symlinks(tmp_path):
    target = str(tmp_path / "target.exe")
    open(target, "w", encoding="utf-8").close()
    set_file_sddl(target, "D:P(D;;0x1;;;WD)(A;;FA;;;AU)")
    link = str(tmp_path / "link.exe")
    fs.symlink(target, link)

    assert not has_file_access(link, _READ)
    assert has_file_access(link, _EXEC)
    assert not _can_open_file(link, _READ)


def _spy_on_open(monkeypatch):
    """Record the paths has_file_access opens instead of evaluating their descriptor."""
    opened = []
    can_open_file = win_acl._can_open_file
    monkeypatch.setattr(
        win_acl, "_can_open_file", lambda p, a: opened.append(p) or can_open_file(p, a)
    )
    return opened


def test_has_file_access_opens_remote_paths(tmp_path, monkeypatch):
    """On a networked drive, the server determines executability,
    has_file_access opens the file rather than evaluating its 
    security descriptor locally, as local context has no meaning
    toward executability."""
    path = str(tmp_path / "file.exe")
    open(path, "w", encoding="utf-8").close()
    set_file_sddl(path, "D:P(D;;0x1;;;WD)(A;;FA;;;AU)")

    monkeypatch.setattr(win_acl, "_is_remote_handle", lambda h: True)
    with pytest.raises(OSError, match="network drive"):
        _access_check(path, _READ)

    opened = _spy_on_open(monkeypatch)
    assert has_file_access(path, _EXEC)
    assert not has_file_access(path, _READ)
    assert opened == [path, path]


def test_has_file_access_opens_encrypted_files(tmp_path, monkeypatch):
    """Reading an EFS-encrypted file also takes a key, which the descriptor can't show."""
    path = str(tmp_path / "file.exe")
    open(path, "w", encoding="utf-8").close()
    monkeypatch.setattr(win_acl, "_is_encrypted", lambda p: True)
    opened = _spy_on_open(monkeypatch)
    assert has_file_access(path, _READ | _EXEC)
    assert opened == [path]


def test_has_file_access_opens_for_write_access(tmp_path, monkeypatch):
    """Write access also depends on the read-only attribute,
    which only "open" tests for."""
    path = str(tmp_path / "file.exe")
    open(path, "w", encoding="utf-8").close()
    opened = _spy_on_open(monkeypatch)
    assert has_file_access(path, FileAccessRights.FILE_GENERIC_WRITE)

    os.chmod(path, stat.S_IREAD)  # sets FILE_ATTRIBUTE_READONLY
    try:
        assert not has_file_access(path, FileAccessRights.FILE_GENERIC_WRITE)
        assert has_file_access(path, _READ | _EXEC)
    finally:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    assert opened == [path, path]


def test_has_file_access_empty_access(tmp_path):
    path = str(tmp_path / "file.exe")
    open(path, "w", encoding="utf-8").close()
    assert has_file_access(path, 0)
    assert has_file_access(str(tmp_path), 0)
    assert not has_file_access(str(tmp_path / "missing.exe"), 0)
