"""Fast, safe, streaming extraction of tar archives that distribute software.

Archives are read front to back in a single pass from a file path or any readable binary stream,
parsing only the header fields required for extraction. Owners, groups, timestamps, and full mode
bits from the archive are ignored; extracted files and directories receive caller-specified
permissions.
"""

import contextlib
import errno
import importlib
import os
import stat
import sys
import zlib
from typing import IO, Any, Dict, Iterable, Iterator, List, Optional, Set, Tuple, Union

if sys.platform == "win32":
    import _winapi
    import ctypes
    import msvcrt
    from ctypes.wintypes import HANDLE, LPWSTR, ULONG, USHORT

    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _FILE_SHARE_READ_WRITE = 0x1 | 0x2
    _CREATE_NEW = 1
    _OPEN_EXISTING = 3
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _FILE_ATTRIBUTE_READONLY = 0x1
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")

    class _UnicodeString(ctypes.Structure):
        _fields_ = [("Length", USHORT), ("MaximumLength", USHORT), ("Buffer", LPWSTR)]

    class _ObjectAttributes(ctypes.Structure):
        _fields_ = [
            ("Length", ULONG),
            ("RootDirectory", HANDLE),
            ("ObjectName", ctypes.POINTER(_UnicodeString)),
            ("Attributes", ULONG),
            ("Security", ctypes.c_void_p * 2),
        ]

    def _open(path: str, access: int, flags: int, share: int = 3) -> int:
        """Open what is at ``path``, sharing reads and writes unless told otherwise."""
        return _winapi.CreateFile(path, access, share, 0, _OPEN_EXISTING, flags, 0)

    def _fd(handle: int) -> int:
        """Wrap ``handle`` in a file descriptor, which owns it from then on."""
        try:
            return msvcrt.open_osfhandle(handle, os.O_NOINHERIT)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise

    def _is_plain_dir(handle: int) -> bool:
        """Whether ``handle`` is open on a directory without a reparse point, which a junction
        and a symlink have. This asks what is open, not what a path leads to by now."""
        info = (ULONG * 2)()  # FILE_ATTRIBUTE_TAG_INFO, which is information class 9
        if not _kernel32.GetFileInformationByHandleEx(HANDLE(handle), 9, info, 8):
            raise ctypes.WinError(ctypes.get_last_error())
        links = stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT
        return info[0] & links == stat.FILE_ATTRIBUTE_DIRECTORY

    def _keeper(handle: int) -> int:
        """Create the keeper of the directory that ``handle`` is open on: a file that is not
        shared, so that nobody else can open it to remove it, and that is deleted when its
        handle is closed. Its name is resolved from ``handle``, which the system refuses in a
        directory that was made a junction, where a path would lead to the junction's target."""
        name = _UnicodeString(len(_KEEPER) * 2, len(_KEEPER) * 2, _KEEPER)
        # Names are case-insensitive (0x40)
        attributes = _ObjectAttributes(
            ctypes.sizeof(_ObjectAttributes), handle, ctypes.pointer(name), 0x40
        )
        keeper, status = HANDLE(), (ctypes.c_void_p * 2)()
        # With DELETE access (0x10000): a new (2) file (0x40), deleted on close (0x1000)
        error = _ntdll.NtCreateFile(
            *(ctypes.byref(keeper), 0x10000, ctypes.byref(attributes), status, None),
            *(_FILE_ATTRIBUTE_NORMAL, 0, 2, 0x40 | 0x1000, None, 0),
        )
        if error < 0:
            raise ctypes.WinError(_ntdll.RtlNtStatusToDosError(error))
        return keeper.value or 0

    def _final_path(handle: int, path: str) -> str:
        """The extended-length path of what ``handle`` is open on, with the junctions, symlinks
        and substituted drives on the way to it resolved; ``path`` on a volume that cannot tell,
        such as a RAM disk without a mount point."""
        buffer = ctypes.create_unicode_buffer(32768)
        found = _kernel32.GetFinalPathNameByHandleW(HANDLE(handle), buffer, 32768, 0)
        return buffer.value if found else path

    def _resolve_dest(dest: str) -> str:
        """Resolve the links on the way to ``dest`` once, into an extended-length path, which
        has no length limit and is not interpreted further."""
        if not dest.startswith("\\\\?\\"):
            # A UNC path takes another prefix: \\?\UNC\server\share
            dest = "\\\\?\\" + ("UNC" + dest[1:] if dest.startswith("\\\\") else dest)
        handle = _open(dest, 0, _FILE_FLAG_BACKUP_SEMANTICS, 7)
        try:
            return _final_path(handle, dest)
        finally:
            _winapi.CloseHandle(handle)


__version__ = "1.1.0"
__all__ = ["Error", "Member", "TarReader", "UnsupportedCompression", "extract"]

REGTYPE = b"0"
AREGTYPE = b"\0"
LNKTYPE = b"1"
SYMTYPE = b"2"
DIRTYPE = b"5"
_PAX_HEADER = b"x"
_PAX_GLOBAL_HEADER = b"g"
_GNU_LONGNAME = b"L"
_GNU_LONGLINK = b"K"
# Solaris 'X' extended headers are omitted so they are rejected as an unsupported member type.
_EXTENDED = (_PAX_HEADER, _PAX_GLOBAL_HEADER, _GNU_LONGNAME, _GNU_LONGLINK)
# Contiguous files ('7') are omitted because implementations disagree on whether they carry data.
_DATA_TYPES = (REGTYPE, AREGTYPE)
# Directories, devices, and FIFOs never carry a data payload.
_NO_DATA_TYPES = (DIRTYPE, b"3", b"4", b"6")

_WINDOWS = sys.platform == "win32"
_BLOCK = 512
_EOF_BLOCK = bytes(_BLOCK)
# Minimum file size (8 GiB) that does not fit in an 11-digit octal ustar size field.
_PAX_SIZE = 8**11
_CHUNK = 64 * 1024
_BUF = 1024 * 1024
# Pax keys that alter file contents, encoding, or permissions in ways that only some readers apply.
_REFUSED_KEYS = frozenset(
    (
        b"hdrcharset",
        b"mode",
        b"SCHILY.realsize",
        b"SUN.holesdata",
        b"SCHILY.xattr.system.posix_acl_access",
        b"SCHILY.xattr.system.posix_acl_default",
        b"LIBARCHIVE.xattr.system.posix_acl_access",
        b"LIBARCHIVE.xattr.system.posix_acl_default",
    )
)
_REFUSED_PREFIXES = (b"GNU.sparse.", b"SCHILY.acl.")
# Per-member pax keys that are ambiguous when placed in a global pax header.
_MEMBER_KEYS = frozenset((b"path", b"linkpath", b"size"))
_MAX_EXTENDED = 1024 * 1024
# Cap pax decimal lengths to avoid quadratic int() conversion on huge digit strings.
_MAX_DIGITS = 32
# POSIX ustar magic with version "00", or "\0\0" as emitted by some Java archivers.
_POSIX_MAGICS = (b"ustar\x0000", b"ustar\0\0\0")
_V7_MAGIC = bytes(8)
_OTHER_MAGICS = (b"ustar  \0", _V7_MAGIC)
_MAX_OPEN_DIRS = 64
# The name of the keepers of this process on Windows: no archive can name a member like it.
_KEEPER = f".untar-{os.urandom(8).hex()}"
# Limit directory nesting depth; deep paths degrade to quadratic creation time on macOS.
_MAX_DEPTH = 1024
_DRIVES = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


class Error(ValueError):
    """The archive is invalid or cannot be extracted safely."""


class UnsupportedCompression(Error):
    """The archive is compressed in a format that this Python cannot decompress."""


class Member:
    """A tar archive member containing only the fields needed for extraction."""

    __slots__ = ("linkname", "mode", "name", "size", "type")

    def __init__(
        self, name: str, type: bytes, mode: int, size: int, linkname: str
    ) -> None:
        self.name = name
        self.type = type
        self.mode = mode
        self.size = size
        self.linkname = linkname

    def isreg(self) -> bool:
        return self.type in _DATA_TYPES

    def isdir(self) -> bool:
        return self.type == DIRTYPE

    def issym(self) -> bool:
        return self.type == SYMTYPE

    def islnk(self) -> bool:
        return self.type == LNKTYPE

    def __repr__(self) -> str:
        return f"Member({self.name!r}, type={self.type!r}, mode={oct(self.mode)}, size={self.size})"


def _int(field: bytes, terminated: bool = True) -> int:
    """Parse a size field encoded in octal or positive GNU base-256."""
    if field[0] == 0o200:
        return int.from_bytes(field[1:], "big")
    elif field[0] == 0o377:
        raise Error("Archive contains a negative number")
    return _octal(field, terminated)


def _octal(field: bytes, terminated: bool = True) -> int:
    """Parse an octal field with optional leading spaces and trailing spaces or NULs."""
    digits = field.rstrip(b" \0")
    if not terminated or len(digits) < len(field):
        if digits.isdigit():
            try:
                return int(digits, 8)
            except ValueError:
                pass
        else:
            digits = digits.lstrip(b" ")
            if not digits.strip(b"01234567"):
                return int(digits, 8) if digits else 0
    raise Error(f"Archive contains an invalid number {field!r}")


def _name(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Error(f"Archive contains a name that is not UTF-8 {raw!r}") from None


def _long_name(data: bytes) -> str:
    """Parse a NUL-terminated GNU long name or link target without embedded NULs."""
    name = data.rstrip(b"\0")
    if not name:
        raise Error("Archive contains an empty GNU long name")
    if len(name) == len(data):
        raise Error(
            f"Archive contains a GNU long name without a NUL at its end {name!r}"
        )
    if 0 in name:
        raise Error(f"Archive contains a GNU long name with a NUL inside {name!r}")
    return _name(name)


def _pax_name(key: str, value: bytes) -> str:
    """Parse a pax path or linkpath, rejecting empty values, NULs, and newlines."""
    if not value or 0 in value:
        raise Error(f"Archive contains an invalid pax {key} {value!r}")
    # Line-based pax parsers split records on newlines even when the record length spans past them.
    if 0x0A in value:
        raise Error(f"Archive contains a newline in the pax {key}")
    return _name(value)


def _pax_size(value: bytes) -> int:
    """Parse a pax size: ASCII decimal digits without leading zeros."""
    if (
        not value
        or value.strip(b"0123456789")
        or len(value) > _MAX_DIGITS
        or (value[0] == 0x30 and len(value) > 1)
    ):
        raise Error(f"Archive contains an invalid pax size {value[:_MAX_DIGITS]!r}")
    return int(value)


def _checksum_ok(header: bytes) -> bool:
    # Some writers emit an 8-digit octal checksum without a trailing NUL or space.
    field = header[148:156]
    expected = _octal(field, False)
    # The low 16 bits of adler32 compute the exact unsigned byte sum mod 65521 (safe for <= 256 B).
    total = (zlib.adler32(header[:256], 0) & 0xFFFF) + (
        zlib.adler32(header[256:], 0) & 0xFFFF
    )
    return expected == total - sum(field) + 256


def _pax_records(data: bytes) -> Dict[bytes, bytes]:
    """Parse ``<length> <key>=<value>\\n`` records from a pax extended header."""
    records: Dict[bytes, bytes] = {}
    pos = 0
    while pos < len(data):
        space = data.find(b" ", pos, pos + _MAX_DIGITS + 1)
        length = data[pos:space]
        if space < 0 or not length.isdigit() or length[0] == 0x30:
            raise Error("Archive contains an invalid pax header")
        end = pos + int(length)
        if end <= space or end > len(data) or data[end - 1] != 0x0A:
            raise Error("Archive contains an invalid pax header")
        key, equals, value = data[space + 1 : end - 1].partition(b"=")
        if not key or not equals or key[0] in b" \t" or 0 in key:
            raise Error("Archive contains an invalid pax record")
        if key in records:
            raise Error(f"Archive contains the pax {key!r} twice in one header")
        if key in _REFUSED_KEYS or key.startswith(_REFUSED_PREFIXES):
            raise Error(f"Archive contains the pax {key!r}, which is not supported")
        records[key] = value
        pos = end
    return records


def _fill(stream: IO[bytes], size: int) -> bytes:
    """Read up to size bytes from stream, looping across short reads until EOF."""
    data = stream.read(size)
    while 0 < len(data) < size:
        more = stream.read(size - len(data))
        if not more:
            break
        data += more
    return data


class TarReader:
    """Single-pass streaming reader for ustar, pax, and GNU tar archives.

    Iterating over a ``TarReader`` yields ``Member`` objects. Call ``chunks()`` to read the
    payload of the current regular file; any unread payload is skipped automatically when
    advancing to the next member.
    """

    def __init__(self, stream: IO[bytes]) -> None:
        self.stream = stream
        self.remaining = 0
        self.buf = b""
        self.pos = 0

    def _more(self, size: int) -> None:
        """Buffer at least size bytes (or until EOF)."""
        rest = self.buf[self.pos :]
        parts = [rest] if rest else []
        have = len(rest)
        while have < size:
            more = self.stream.read(max(_BUF, size - have))
            if not more:
                break
            parts.append(more)
            have += len(more)
        self.buf = b"".join(parts)
        self.pos = 0

    def _read(self, size: int) -> bytes:
        if self.pos + size > len(self.buf):
            self._more(size)
            if size > len(self.buf):
                raise Error("Archive is truncated")
        pos = self.pos
        self.pos = pos + size
        return self.buf[pos : pos + size]

    def _skip(self, size: int) -> None:
        if self.pos + size <= len(self.buf):
            self.pos += size
            return
        size -= len(self.buf) - self.pos
        self.buf, self.pos = b"", 0
        while size:
            more = self.stream.read(min(size, _BUF))
            if not more:
                raise Error("Archive is truncated")
            size -= len(more)

    def _end(self) -> None:
        """Verify that only zero padding follows the end-of-archive marker."""
        rest = self.buf[self.pos :]
        self.buf, self.pos = b"", 0
        while not rest.strip(b"\0"):
            rest = self.stream.read(_BUF)
            if not rest:
                return
        raise Error("Archive contains data after the end-of-archive marker")

    def _header(self) -> Optional[bytes]:
        """Read the next header block, or return None at the end of the archive."""
        if self.pos == len(self.buf):
            self._more(_BLOCK)
            if not self.buf:
                return None
        header = self._read(_BLOCK)
        if header == _EOF_BLOCK:
            if self._read(_BLOCK) != _EOF_BLOCK:
                raise Error("Archive contains a lone zero block")
            return None
        if not _checksum_ok(header):
            raise Error("Archive contains a header with an invalid checksum")
        return header

    def chunks(self, size: int = _CHUNK) -> Iterator[memoryview]:
        """Yield unread data from the current member in chunks of up to size bytes."""
        while self.remaining:
            if self.pos >= len(self.buf):
                self._more(1)
                if not self.buf:
                    raise Error("Archive is truncated")
            pos = self.pos
            n = min(size, self.remaining, len(self.buf) - pos)
            self.pos = pos + n
            self.remaining -= n
            yield memoryview(self.buf)[pos : pos + n]

    def __iter__(self) -> Iterator[Member]:
        self._more(_BLOCK)
        if not self.buf:
            raise Error("Archive is empty")
        # Readers that classify the archive format from the first header treat later pax headers
        # as regular files if the first header is v7 (empty magic).
        v7 = self.buf[257:265] == _V7_MAGIC
        padding = 0
        while True:
            self._skip(self.remaining + padding)
            self.remaining = 0

            # A member's name and link target each come from one source, and pax headers and GNU
            # long names do not mix, so conflicting overrides cannot produce different trees
            # across implementations.
            name: Optional[str] = None
            linkname: Optional[str] = None
            pax_size: Optional[int] = None
            seen = b""
            budget = _MAX_EXTENDED
            while True:
                header = self._header()
                if header is None:
                    if seen:
                        raise Error("Archive ends after an extended header")
                    self._end()
                    return
                type = header[156:157]
                if type not in _EXTENDED:
                    break
                size = _int(header[124:136])
                budget -= size
                if budget < 0:
                    raise Error("Archive contains extended headers of more than 1 MiB")
                data = self._read(size)
                self._read(-size % _BLOCK)
                if type == _GNU_LONGNAME or type == _GNU_LONGLINK:
                    if type[0] in seen:
                        raise Error(
                            f"Archive contains two {type!r} headers for one member"
                        )
                    if _PAX_HEADER[0] in seen:
                        raise Error(
                            "Archive contains both a pax header and a GNU long name for "
                            "one member"
                        )
                    if type == _GNU_LONGNAME:
                        name = _long_name(data)
                    else:
                        linkname = _long_name(data)
                    seen += type
                    continue
                if v7 or header[257:265] == _V7_MAGIC:
                    raise Error(
                        "Archive contains a pax header, and a header without magic"
                    )
                pax = _pax_records(data)
                if type == _PAX_GLOBAL_HEADER:
                    if seen:
                        raise Error(
                            "Archive contains a global pax header after an extended header"
                        )
                    if not _MEMBER_KEYS.isdisjoint(pax):
                        raise Error(
                            "Archive contains a global pax path, linkpath or size"
                        )
                    continue
                if seen:
                    raise Error(
                        "Archive contains two pax headers for one member"
                        if _PAX_HEADER[0] in seen
                        else "Archive contains both a pax header and a GNU long name for "
                        "one member"
                    )
                seen = _PAX_HEADER
                if b"path" in pax:
                    name = _pax_name("path", pax[b"path"])
                if b"linkpath" in pax:
                    linkname = _pax_name("linkpath", pax[b"linkpath"])
                if b"size" in pax:
                    pax_size = _pax_size(pax[b"size"])

            nul = header.find(b"\0", 0, 100)
            raw_name = header[:nul] if nul >= 0 else header[:100]
            # Only ustar headers carry a path prefix at offset 345; GNU incremental headers store
            # timestamps there.
            magic = header[257:265]
            if magic in _POSIX_MAGICS:
                # star's xstar format splits offset 345..500 into a 131-byte prefix and timestamps.
                if header[508:512] == b"tar\0" and 0 not in header[345:476]:
                    raise Error("Archive contains a star header with a long prefix")
                if header[345]:
                    raw_name = header[345:500].split(b"\0", 1)[0] + b"/" + raw_name
            elif magic not in _OTHER_MAGICS:
                raise Error(f"Archive contains a header with the magic {magic!r}")
            elif header[345]:
                raise Error(
                    "Archive contains a name prefix in a header that is not ustar"
                )
            if name is None:
                if nul >= 0 and header.count(b"\0", nul, 100) != 100 - nul:
                    raise Error(
                        f"Archive contains bytes after the NUL of the name {header[:100]!r}"
                    )
                name = _name(raw_name)
            if "\\" in name:
                raise Error(f"Archive contains a backslash in the name {name}")
            if type == AREGTYPE and name.endswith("/"):
                # V7 archives represent directories as type '\0' with a trailing slash in the ustar
                # name field; reject if the trailing slash came only from an extended header.
                if not raw_name.endswith(b"/"):
                    raise Error(
                        f"Archive contains {name}, named like a directory by its extended "
                        "header only"
                    )
                type = DIRTYPE

            mode = _octal(header[100:108])
            if pax_size is None:
                size = _int(header[124:136])
            else:
                # A pax size must match the ustar size unless the file is >= 8 GiB, where writers
                # place either 0 or an unterminated 12-digit octal value (bsdtar) in the header.
                size = _int(header[124:136], False)
                if pax_size != size and (size or pax_size < _PAX_SIZE):
                    raise Error(
                        f"Archive contains {name} with pax size {pax_size} and size {size}"
                    )
                size = pax_size

            if type in _DATA_TYPES:
                linkname = ""
                self.remaining = size
            elif type == SYMTYPE or type == LNKTYPE:
                if linkname is None:
                    raw = header[157:257].rstrip(b"\0")
                    if 0 in raw:
                        raise Error(
                            f"Archive contains bytes after the NUL of the link target {raw!r}"
                        )
                    linkname = _name(raw)
                if size:
                    raise Error(
                        f"Archive contains {name} of type {type!r} with size {size}"
                    )
            else:
                if linkname is not None or header[157]:
                    raise Error(
                        f"Archive contains {name} of type {type!r} with a link target"
                    )
                linkname = ""
                if type == DIRTYPE:
                    name = name.rstrip("/") or name
                if type not in _NO_DATA_TYPES:
                    if type == b"S":
                        raise Error(
                            f"Archive contains a sparse file {name}, which is not supported"
                        )
                    self.remaining = size
                elif size:
                    raise Error(
                        f"Archive contains {name} of type {type!r} with size {size}"
                    )
            padding = -self.remaining % _BLOCK
            yield Member(name, type, mode, size, linkname)


class _Prepend:
    """A stream wrapper that yields ``head`` before reading from ``stream``."""

    def __init__(self, head: bytes, stream: IO[bytes]) -> None:
        self.head = head
        self.stream = stream

    def read(self, size: int) -> bytes:
        if not self.head:
            return self.stream.read(size)
        data, self.head = self.head[:size], self.head[size:]
        if len(data) < size:
            data += self.stream.read(size - len(data))
        return data


class _Inflate:
    """zlib's gzip decompressor, with the interface of the decompressors of bz2 and lzma."""

    def __init__(self) -> None:
        self.inflate = zlib.decompressobj(31)
        self.needs_input = True

    def decompress(self, data: bytes, size: int) -> bytes:
        out = self.inflate.decompress(self.inflate.unconsumed_tail + data, size)
        self.needs_input = not self.inflate.unconsumed_tail and len(out) < size
        return out

    @property
    def eof(self) -> bool:
        return self.inflate.eof

    @property
    def unused_data(self) -> bytes:
        return self.inflate.unused_data


def _decompressor(format: str) -> Tuple[Any, Any]:
    """The decompressor of a format, and what it raises for invalid data. Its module is
    imported here, as not every Python has it: zstd is in the standard library since 3.14."""
    if format == "gzip":
        return _Inflate, zlib.error
    if format == "bzip2":
        import bz2

        return bz2.BZ2Decompressor, OSError
    if format == "xz":
        import lzma

        return lzma.LZMADecompressor, lzma.LZMAError
    zstd: Any = importlib.import_module("compression.zstd")
    return zstd.ZstdDecompressor, zstd.ZstdError


class _Decompress:
    """A gzip, bzip2, xz or zstd stream wrapper. It reads one or more compressed streams, and
    refuses anything after them but zeros."""

    def __init__(self, stream: _Prepend, format: str) -> None:
        self.stream = stream
        self.format = format
        try:
            self.new, self.errors = _decompressor(format)
        except ImportError:
            raise UnsupportedCompression(
                f"Archive is compressed with {format}, which this Python does not support"
            ) from None
        self.decompressor = self.new()

    def read(self, size: int) -> bytes:
        while True:
            d, data = self.decompressor, b""
            if d.eof:
                data = d.unused_data.lstrip(b"\0")
                while not data:
                    data = self.stream.read(_BUF)
                    if not data:
                        return b""
                    data = data.lstrip(b"\0")
                d = self.decompressor = self.new()
            elif d.needs_input:
                data = self.stream.read(_BUF)
                if not data:
                    raise Error("Archive is truncated")
            try:
                out = d.decompress(data, size)
            except self.errors as e:
                raise Error(f"Archive is not valid {self.format}: {e}") from e
            if out:
                return out


@contextlib.contextmanager
def _open_archive(
    src: Union[str, "os.PathLike[str]", IO[bytes]],
) -> Iterator[IO[bytes]]:
    """Open a file path or binary stream, decompressing it if its first bytes say so."""
    file = open(src, "rb") if isinstance(src, (str, os.PathLike)) else None  # noqa: SIM115
    try:
        stream = file or src
        magic = _fill(stream, 10)  # type: ignore[arg-type]
        head: Any = _Prepend(magic, stream)  # type: ignore[arg-type]
        if magic.startswith(b"\x1f\x8b"):
            head = _Decompress(head, "gzip")
        elif magic.startswith(b"BZh") and magic[4:10] in (b"1AY&SY", b"\x17rE8P\x90"):
            head = _Decompress(head, "bzip2")
        elif magic.startswith(b"\xfd7zXZ\0"):
            head = _Decompress(head, "xz")
        elif magic.startswith(b"\x28\xb5\x2f\xfd"):
            head = _Decompress(head, "zstd")
        yield head
    finally:
        if file is not None:
            file.close()


def _common(a: List[str], b: List[str]) -> int:
    """Return the number of leading elements shared by ``a`` and ``b``."""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _parts(name: str) -> List[str]:
    """Split a member name into normalized path components, rejecting unsafe or overly deep paths."""
    parts = [p for p in name.split("/") if p and p != "."]
    if (
        name.startswith("/")
        or ".." in parts
        or name[1:2] == ":"
        and name[0] in _DRIVES
        or _WINDOWS
        and any("\\" in p or ":" in p for p in parts)
    ):
        raise Error(f"Archive contains unsafe path {name}")
    if len(parts) > _MAX_DEPTH:
        raise Error(f"Archive contains a path more than {_MAX_DEPTH} levels deep")
    return parts


def _resolve(parts: List[str], linkname: str) -> Optional[List[str]]:
    """Resolve a relative symlink target from ``parts``, or return None if it escapes the root."""
    if linkname.startswith("/"):
        return None
    target = parts[:-1]
    for part in linkname.split("/"):
        if part == "..":
            if not target:
                return None
            target = target[:-1]
        elif part and part != ".":
            target = target + [part]
    return target


_DIR_FD = all(
    getattr(os, name, None) in os.supports_dir_fd
    for name in (
        "open",
        "mkdir",
        "symlink",
        "link",
        "rename",
        "stat",
        "unlink",
        "rmdir",
        "chown",
    )
) and all(
    getattr(os, name, None) in os.supports_follow_symlinks
    for name in ("link", "stat", "chown")
)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)
# Without blocking, should the entry be a FIFO by now.
_SOURCE_FLAGS = os.O_RDONLY | _O_NOFOLLOW | _O_BINARY | getattr(os, "O_NONBLOCK", 0)
_DEST_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
_DIR_FLAGS = _DEST_FLAGS | _O_NOFOLLOW
_FILE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW | _O_BINARY


def _create(path: str, dir_fd: Optional[int], mode: int) -> int:
    """Exclusively create and open a new file without following symlinks."""
    if sys.platform == "win32":
        # On Windows, os.open with O_CREAT | O_EXCL follows a dangling symlink and creates its
        # target; CreateFile with CREATE_NEW | FILE_FLAG_OPEN_REPARSE_POINT fails on any existing
        # reparse point.
        flags = _FILE_FLAG_OPEN_REPARSE_POINT | (
            _FILE_ATTRIBUTE_NORMAL if mode & stat.S_IWRITE else _FILE_ATTRIBUTE_READONLY
        )
        handle = _winapi.CreateFile(
            path, _GENERIC_WRITE, _FILE_SHARE_READ_WRITE, 0, _CREATE_NEW, flags, 0
        )
        return _fd(handle)
    return os.open(path, _FILE_FLAGS, mode, dir_fd=dir_fd)


def _open_file(path: str, dir_fd: Optional[int]) -> Tuple[int, int]:
    """Open an extracted file for reading, and return it with its mode. What was opened is
    checked: a symlink that has taken its place since is not followed, and a FIFO not waited
    for."""
    if sys.platform == "win32":
        fd = _fd(_open(path, _GENERIC_READ, _FILE_FLAG_OPEN_REPARSE_POINT))
    else:
        fd = os.open(path, _SOURCE_FLAGS, dir_fd=dir_fd)
    s = os.fstat(fd)
    link = getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if link or not stat.S_ISREG(s.st_mode):
        os.close(fd)
        raise Error(f"{path} changed while it was extracted")
    return fd, stat.S_IMODE(s.st_mode)


class _Pinned(str):
    """A directory path on Windows with two open handles. The one on the directory omits
    FILE_SHARE_DELETE, so that neither the directory nor its ancestors can be renamed or
    deleted. The other is on its keeper, a file in it that nobody else can open or remove, and
    that is deleted when the handle is closed: a directory that is not empty cannot be made a
    junction or a symlink. Together they keep the path leading to the same directory for as long
    as it is open."""

    handle: int
    keeper: int


def _set_mtime(fd: int, mtime: float) -> None:
    """Set the access and modification times of an open file descriptor."""
    if sys.platform != "win32":
        os.utime(fd, (mtime, mtime))
    else:
        # Windows os.utime does not accept file descriptors; call SetFileTime on the OS handle
        # (in 100 ns intervals since 1601-01-01).
        t = ctypes.c_uint64(int((mtime + 11644473600) * 10**7))
        handle = msvcrt.get_osfhandle(fd)
        times = (None, ctypes.byref(t), ctypes.byref(t))
        if not _kernel32.SetFileTime(HANDLE(handle), *times):
            raise ctypes.WinError(ctypes.get_last_error())


#: An open directory: an integer file descriptor on POSIX, or a path string (pinned on Windows).
Dir = Union[int, str]


def _at(parent: Dir, name: str) -> Tuple[str, Optional[int]]:
    if isinstance(parent, int):
        return name, parent
    return os.path.join(parent, name), None


def _open_dir(parent: Dir, name: str) -> Dir:
    """Open child directory ``name`` inside ``parent`` without following symlinks or junctions."""
    if isinstance(parent, int):
        try:
            return os.open(name, _DIR_FLAGS, dir_fd=parent)
        except OSError as e:
            if e.errno in (errno.ELOOP, errno.ENOTDIR):
                raise Error(
                    f"Archive writes through {name}, which is not a directory"
                ) from e
            raise
    path = os.path.join(parent, name)
    if sys.platform == "win32":
        flags = _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT
        handle = _open(path, _GENERIC_READ, flags)
        try:
            if not _is_plain_dir(handle):
                raise Error(f"Archive writes through {name}, which is not a directory")
            d = _Pinned(path)
            d.handle, d.keeper = handle, _keeper(handle)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise
        return d
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise Error(f"Archive writes through {name}, which is not a directory")
    return path


def _lstat(parent: Dir, name: str) -> Optional[os.stat_result]:
    path, dir_fd = _at(parent, name)
    try:
        return os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _close(d: Dir) -> None:
    if isinstance(d, int):
        os.close(d)
    elif sys.platform == "win32" and isinstance(d, _Pinned):
        _winapi.CloseHandle(d.keeper)
        _winapi.CloseHandle(d.handle)


def _rmdir(parent: Dir, name: str) -> bool:
    path, dir_fd = _at(parent, name)
    try:
        os.rmdir(path, dir_fd=dir_fd)
    except OSError:
        return False
    return True


def _remove_files(d: Dir) -> List[str]:
    """Unlink all non-directory entries in ``d`` and return the names of its subdirectories."""
    subdirs = []
    for name in [name for name in os.listdir(d) if name != _KEEPER]:
        path, dir_fd = _at(d, name)
        with contextlib.suppress(OSError):
            s = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
            if stat.S_ISDIR(s.st_mode):
                subdirs.append(name)
            else:
                os.unlink(path, dir_fd=dir_fd)
    return subdirs


_UNSUPPORTED = {
    errno.EPERM,
    errno.ENOSYS,
    errno.EOPNOTSUPP,
    getattr(errno, "ENOTSUP", 0),
}


def _unsupported(e: OSError) -> bool:
    """Return True if ``e`` indicates that the platform or filesystem does not support links."""
    return e.errno in _UNSUPPORTED or _WINDOWS and not isinstance(e, FileExistsError)


class _Extractor:
    """Extracts archive members into a temporary directory inside ``dest`` and moves the final
    root into place upon completion.

    Maintains a stack of open ancestor directories for the current member. On POSIX, at most the
    deepest ``_MAX_OPEN_DIRS`` descriptors are kept open at once to bound file descriptor usage;
    on Windows, every ancestor on the current path stays open so the entire chain remains pinned.
    """

    def __init__(
        self,
        dest: Union[str, int],
        root_marker: Optional[str],
        file_mode: int,
        dir_mode: int,
        gid: Optional[int],
        mtime: Optional[float],
        data: bool,
    ) -> None:
        self.file_mode = file_mode
        self.dir_mode = dir_mode
        self.gid = gid
        self.mtime = mtime
        self.data = data
        self.root: List[str] = []
        self.descending = True
        self.marker_name = root_marker
        self.marker: Optional[List[str]] = None
        # Deferred symlink copies (link path -> target path) when the OS does not support symlinks.
        self.links: Dict[Tuple[str, ...], Tuple[str, ...]] = {}
        # Paths of copied symlinks; no subsequent member may be extracted at or beneath them.
        self.copies: Set[Tuple[str, ...]] = set()
        # Symlinks on Windows that do not lead to a directory yet, as (path, target).
        self.dangling: List[Tuple[List[str], str]] = []
        self.names: List[str] = []
        self.dirs: List[Dir] = []
        # The name up to its last slash of the regular file that was extracted last, and the
        # directory it is in, for as long as the next member can go there without navigating.
        self.dirname: Optional[str] = None
        self.parent: Dir = -1

        if isinstance(dest, int):
            self.dest: Dir = os.dup(dest)
        else:
            os.makedirs(dest, exist_ok=True)
            dest = os.path.abspath(dest)
            if sys.platform == "win32":
                dest = _resolve_dest(dest)
            self.dest = os.open(dest, _DEST_FLAGS) if _DIR_FD else dest
        while True:
            tmp_name = f".untar-{os.urandom(4).hex()}"
            path, dir_fd = _at(self.dest, tmp_name)
            try:
                os.mkdir(path, 0o700, dir_fd=dir_fd)
                break
            except FileExistsError:
                pass
        self.tmp_name = tmp_name
        try:
            self.tmp = _open_dir(self.dest, tmp_name)
        except (Error, OSError):
            _rmdir(self.dest, tmp_name)
            raise
        if sys.platform == "win32" and isinstance(self.tmp, _Pinned):
            # Verify that no ancestor of dest was swapped for a junction or symlink before tmp was
            # pinned: the open tmp is where the path that it was created by leads.
            path = os.path.normcase(self.tmp)
            if os.path.normcase(_final_path(self.tmp.handle, path)) != path:
                self.close()
                raise Error(f"Destination {dest} changed while it was opened")

        # Probe the destination filesystem once to see whether umask, default ACLs, or setgid
        # inheritance require explicit fchmod/fchown calls after file and directory creation.
        path, dir_fd = _at(self.tmp, "probe")
        os.close(_create(path, dir_fd, file_mode))
        s = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        os.unlink(path, dir_fd=dir_fd)
        self.chown = gid is not None and s.st_gid != gid
        self.chmod_files = not _WINDOWS and stat.S_IMODE(s.st_mode) != file_mode
        os.mkdir(path, dir_mode, dir_fd=dir_fd)
        s = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        os.rmdir(path, dir_fd=dir_fd)
        self.chmod_dirs = not _WINDOWS and stat.S_IMODE(s.st_mode) != dir_mode

    def close(self) -> None:
        """Close all open directory handles and remove the temporary extraction directory."""
        while self.dirs:
            _close(self.dirs.pop())
            name = self.names.pop()
            n, parent = self._open_ancestor(len(self.names))
            if n < len(self.names) or not _rmdir(parent, name):
                break
        for d in self.dirs:
            _close(d)
        with contextlib.suppress(OSError):
            if set(os.listdir(self.tmp)) - {_KEEPER}:
                self._remove_tmp()
        _close(self.tmp)
        _rmdir(self.dest, self.tmp_name)
        _close(self.dest)

    def _remove_tmp(self) -> None:
        """Empty ``self.tmp`` in O(N) time and with a single active directory descriptor by moving
        nested subdirectories directly into ``self.tmp`` before removing their parents."""
        todo = _remove_files(self.tmp)
        taken = set(todo)
        i = 0
        while todo:
            name = todo.pop()
            with contextlib.suppress(OSError, Error):
                d = _open_dir(self.tmp, name)
                try:
                    for sub in _remove_files(d):
                        while str(i) in taken:
                            i += 1
                        path, dir_fd = _at(d, sub)
                        new_path, new_dir_fd = _at(self.tmp, str(i))
                        os.rename(
                            path, new_path, src_dir_fd=dir_fd, dst_dir_fd=new_dir_fd
                        )
                        taken.add(str(i))
                        todo.append(str(i))
                finally:
                    _close(d)
            # Also what could not be opened: a junction is removed, not what it leads to.
            _rmdir(self.tmp, name)

    def _attrs(self, d: Dir, mode: int, chmod: bool) -> None:
        if isinstance(d, str):
            if self.chown or chmod:
                fd = os.open(d, _DIR_FLAGS)
                try:
                    self._attrs(fd, mode, chmod)
                finally:
                    os.close(fd)
            return
        # Call fchown before fchmod because chown can clear setuid/setgid bits.
        if self.chown:
            os.fchown(d, -1, self.gid)  # type: ignore
        if chmod:
            os.fchmod(d, mode)  # type: ignore

    def _dir(self, parts: List[str]) -> Dir:
        """Navigate to ``tmp/parts``, creating any missing directories along the way."""
        n, parent = self._open_ancestor(_common(self.names, parts))
        keep = max(n - len(self.names) + len(self.dirs), 0)
        for d in self.dirs[keep:]:
            _close(d)
        del self.names[n:], self.dirs[keep:]
        for name in parts[n:]:
            try:
                d = _open_dir(parent, name)
            except FileNotFoundError:
                d = self._mkdir(parent, name)
            self._push(name, d)
            parent = d
        return parent

    def _mkdir(self, parent: Dir, name: str) -> Dir:
        path, dir_fd = _at(parent, name)
        os.mkdir(path, self.dir_mode, dir_fd=dir_fd)
        d = _open_dir(parent, name)
        self._attrs(d, self.dir_mode, self.chmod_dirs)
        return d

    def _push(self, name: str, d: Dir) -> None:
        self.names.append(name)
        self.dirs.append(d)
        if _DIR_FD and len(self.dirs) > _MAX_OPEN_DIRS:
            _close(self.dirs.pop(0))

    def _open_ancestor(self, n: int) -> Tuple[int, Dir]:
        """Return ``(n, dir)`` if ancestor depth ``n`` is still open on the stack, else ``(0, tmp)``."""
        closed = len(self.names) - len(self.dirs)
        if n > closed:
            return n, self.dirs[n - closed - 1]
        return 0, self.tmp

    def _file(
        self,
        parent: Dir,
        name: str,
        mode: int,
        chunks: Iterable[Union[bytes, memoryview]],
    ) -> None:
        path, dir_fd = _at(parent, name)
        fd = _create(path, dir_fd, mode)
        try:
            # Without data, the file stays empty: the reader skips what is not read from it
            for chunk in chunks if self.data else ():
                view = memoryview(chunk)
                while view:
                    view = view[os.write(fd, view) :]
            self._attrs(fd, mode, self.chmod_files)
            if self.mtime is not None:
                _set_mtime(fd, self.mtime)
        finally:
            os.close(fd)

    def _track(self, member: Member, parts: List[str]) -> None:
        """Track the shallowest ``root_marker`` match and the common ancestor directory ``root``."""
        if parts[-1:] == [self.marker_name] and (
            self.marker is None or len(parts) < len(self.marker)
        ):
            self.marker = parts
        common = _common(parts, self.root)
        if common == len(parts):
            if not member.isdir():
                raise Error(
                    f"Archive contains non-directory {member.name} where a directory is"
                )
        elif common < len(self.root):
            self.root = self.root[:common]
            self.descending = False
        elif self.descending:
            self.root = parts if member.isdir() else parts[:-1]
            self.descending = member.isdir()

    def add(self, member: Member, reader: TarReader) -> None:
        dirname, _, leaf = member.name.rpartition("/")
        mode = self.file_mode if member.mode & 0o100 else self.file_mode & ~0o111
        if (
            dirname == self.dirname
            and member.isreg()
            and leaf not in ("", ".", "..", self.marker_name)
        ):
            # Most members are regular files next to the one before them. All of the name but
            # its last component was checked with that file, whose directory is still open and
            # is below the root already. The last component is created in that directory by
            # descriptor, so it cannot lead elsewhere.
            self._file(self.parent, leaf, mode, reader.chunks(_BUF))
            return
        self.dirname = None
        parts = _parts(member.name)
        self._track(member, parts)
        if not parts:
            return
        if self.copies:
            for i in range(1, len(parts) + 1):
                if tuple(parts[:i]) in self.copies:
                    raise Error(
                        f"Archive contains {member.name} at or below the symlink "
                        f"{'/'.join(parts[:i])}"
                    )
        if not member.isdir() and member.name.endswith(("/", "/.")):
            raise Error(
                f"Archive contains non-directory {member.name} named like a directory"
            )
        parent = self._dir(parts[:-1])
        path, dir_fd = _at(parent, parts[-1])
        if member.isdir():
            try:
                self._push(parts[-1], self._mkdir(parent, parts[-1]))
            except FileExistsError:
                self._dir(parts)
        elif member.isreg():
            self._file(parent, parts[-1], mode, reader.chunks(_BUF))
            # Not at the top, where the last component is all of the name and can be a drive.
            # Not after a symlink was copied either: a member is refused in the place of one
            # that is yet to be copied, where nothing exists so far.
            if dirname and isinstance(parent, int) and not self.copies:
                self.dirname, self.parent = dirname, parent
        elif member.issym():
            if not member.linkname:
                raise Error(f"Archive contains symlink {member.name} without a target")
            # A symlink on Windows is one to a file or one to a directory from its creation, and
            # the separators in its target are backslashes: any other symlink leads nowhere.
            to_dir = _WINDOWS and self._leads_to_dir(parts, member.linkname)
            link = member.linkname.replace("/", os.sep)
            try:
                os.symlink(link, path, to_dir, dir_fd=dir_fd)
            except OSError as e:
                if not _unsupported(e):
                    raise
                # Fall back to copying the file a symlink points to when symlinks are unavailable,
                # and refuse a symlink that cannot be copied rather than dropping it.
                target = _resolve(parts, member.linkname)
                if target is None:
                    raise Error(
                        f"Archive contains symlink {member.name} to {member.linkname}, "
                        "which cannot be copied"
                    )
                key = tuple(parts)
                self.copies.add(key)
                if not self._copy(target, parts):
                    self.links[key] = tuple(target)
                return
            if _WINDOWS and not to_dir:
                self.dangling.append((parts, member.linkname))
            if self.chown:
                os.chown(path, -1, self.gid, dir_fd=dir_fd, follow_symlinks=False)  # type: ignore
        elif member.islnk():
            if member.linkname.endswith(("/", "/.")):
                raise Error(
                    f"Archive hardlinks {member.linkname}, named like a directory"
                )
            source = _parts(member.linkname)
            if source == parts:
                raise Error(f"Archive hardlinks {member.name} to itself")
            if not self._copy(source, parts, link=True):
                raise Error(
                    f"Archive hardlinks {member.linkname}, which is not extracted"
                )
        else:
            raise Error(
                f"Archive contains {member.name} of unsupported type {member.type!r}"
            )

    def _leads_to_dir(self, parts: List[str], linkname: str) -> bool:
        """Whether the symlink ``parts`` to ``linkname`` leads to a directory in the archive."""
        target = _resolve(parts, linkname)
        return target is not None and os.path.isdir(
            os.path.join(str(self.tmp), *target)
        )

    def _retarget(self) -> None:
        """Make the symlinks that lead to a directory extracted after them symlinks to a
        directory. One may lead there through another that is made anew, so repeat for as long
        as that helps, and for as many symlinks as Windows follows on one path."""
        for _ in range(32):
            rest = []
            for parts, linkname in self.dangling:
                if self._leads_to_dir(parts, linkname):
                    path, _ = _at(self._dir(parts[:-1]), parts[-1])
                    os.unlink(path)
                    os.symlink(linkname.replace("/", os.sep), path, True)
                else:
                    rest.append((parts, linkname))
            if len(rest) == len(self.dangling):
                break
            self.dangling = rest

    def _open_existing(self, parts: List[str]) -> Tuple[Dir, List[Dir]]:
        """Open existing directory ``tmp/parts`` from the deepest open ancestor on the stack."""
        common, d = self._open_ancestor(_common(self.names, parts))
        opened: List[Dir] = []
        try:
            for name in parts[common:]:
                d = _open_dir(d, name)
                if _DIR_FD and opened:
                    _close(opened.pop())
                opened.append(d)
        except BaseException:
            for o in opened:
                _close(o)
            raise
        return d, opened

    def _copy(self, source: List[str], dest: List[str], link: bool = False) -> bool:
        """Hardlink or copy an already-extracted entry ``source`` to ``dest``, and return whether
        ``source`` is extracted. A directory can be neither hardlinked nor copied."""
        if not source:
            return False
        if link and tuple(source) in self.copies:
            raise Error(f"Archive hardlinks {'/'.join(source)}, which is a symlink")
        # Open dest's parent first because navigating the stack may close descriptors that source
        # would otherwise reuse.
        parent = self._dir(dest[:-1])
        try:
            source_parent, opened = self._open_existing(source[:-1])
        except (FileNotFoundError, Error):
            return False
        try:
            s = _lstat(source_parent, source[-1])
            if s is None:
                return False
            if link and stat.S_ISLNK(s.st_mode):
                raise Error(f"Archive hardlinks {'/'.join(source)}, which is a symlink")
            path, dir_fd = _at(source_parent, source[-1])
            if stat.S_ISDIR(s.st_mode):
                if link:
                    raise Error(
                        f"Archive hardlinks {'/'.join(source)}, which is a directory"
                    )
                # An empty directory in its place would silently lose what the symlink led to.
                raise Error(
                    f"Archive contains symlink {'/'.join(dest)} to the directory "
                    f"{'/'.join(source)}, which cannot be copied"
                )
            if link:
                dest_path, dest_fd = _at(parent, dest[-1])
                try:
                    os.link(
                        path,
                        dest_path,
                        src_dir_fd=dir_fd,
                        dst_dir_fd=dest_fd,
                        follow_symlinks=False,
                    )
                    return True
                except OSError as e:
                    if not _unsupported(e):
                        raise
            if not stat.S_ISREG(s.st_mode):
                return False
            # The entry may have been swapped since lstat: copy what is opened, and its mode.
            src, mode = _open_file(path, dir_fd)
            try:
                chunks = iter(lambda: os.read(src, _CHUNK), b"")
                self._file(parent, dest[-1], mode, chunks)
            finally:
                os.close(src)
            return True
        finally:
            for d in opened:
                _close(d)

    def finish(self) -> str:
        """Resolve any deferred symlink copies, move the extracted root into ``dest``, and return
        its archive path."""
        root: List[str] = []
        if self.marker_name is not None:
            if self.marker is None:
                raise Error(f"Archive contains no member named {self.marker_name}")
            root = self.marker[:-1]
        if self.root[: len(root)] != root:
            raise Error(f"Archive contains members outside of {'/'.join(root) or '.'}")

        # Resolve deferred symlink chains in topological order.
        while self.links:
            chain = [self.links.popitem()]
            while chain[-1][1] in self.links:
                link = chain[-1][1]
                chain.append((link, self.links.pop(link)))
            for link, target in reversed(chain):
                if not self._copy(list(target), list(link)):
                    raise Error(
                        f"Archive contains symlink {'/'.join(link)} to "
                        f"{'/'.join(target)}, which is not extracted"
                    )

        self._retarget()
        src = self._dir(root)
        names = [name for name in os.listdir(src) if name != _KEEPER]
        for name in names:
            if _lstat(self.dest, name) is not None:
                raise Error(f"{name} exists in the destination")
        for name in names:
            path, dir_fd = _at(src, name)
            new_path, new_dir_fd = _at(self.dest, name)
            os.rename(path, new_path, src_dir_fd=dir_fd, dst_dir_fd=new_dir_fd)
        return "/".join(root)


def extract(
    src: Union[str, "os.PathLike[str]", IO[bytes]],
    dest: Union[str, int],
    *,
    root_marker: Optional[str] = None,
    file_mode: int = 0o755,
    dir_mode: int = 0o755,
    gid: Optional[int] = None,
    mtime: Optional[float] = None,
    data: bool = True,
) -> str:
    """Extract a tar archive ``src`` (a file path or readable binary stream) into ``dest`` (a
    directory path or open directory file descriptor).

    ``dest`` is created if it does not exist. Existing entries in ``dest`` are never overwritten;
    if any top-level entry from the archive already exists in ``dest``, ``untar.Error`` is raised
    and ``dest`` is left untouched.

    If ``root_marker`` is given, only the contents of the parent directory of the shallowest member
    with that filename are moved into ``dest``, and that directory's path in the archive is
    returned (or ``""`` when ``root_marker`` is omitted or at the archive root).

    Files are created with ``file_mode`` (clearing all execute bits unless the archive entry has
    owner execute permission ``0o100``), and directories with ``dir_mode`` (which must include
    owner ``0o700``). If ``gid`` is set, extracted entries are assigned to that group; if ``mtime``
    is set (in seconds since the epoch), all extracted files receive that modification time.

    Where links cannot be created, the file that a link points to is copied instead. A symlink
    that cannot be copied (one to a directory, or to a target outside the archive) is an error.

    With ``data=False``, every entry is created, but regular files are left empty. The archive is
    still read and verified to its end, and it is accepted or rejected as it would be with data:
    that tells whether it can be extracted to this filesystem, without writing its contents.

    Raises ``untar.Error`` for an archive that is invalid or unsafe, its subclass
    ``untar.UnsupportedCompression`` for one that this Python cannot decompress, and ``OSError`` for
    an operation that the operating system refuses: notably ``FileExistsError`` for a name that
    occurs twice in the archive, since entries are never replaced. Catch ``(untar.Error, OSError)``
    to handle every rejected archive, as the command line does.
    """
    if isinstance(dest, int) and not _DIR_FD:
        raise ValueError("dest cannot be a file descriptor on this platform")
    if gid is not None and _WINDOWS:
        raise ValueError("gid is not supported on Windows")
    if dir_mode & 0o700 != 0o700:
        raise ValueError(f"dir_mode {oct(dir_mode)} must give the owner rwx (0o700)")
    extractor = _Extractor(dest, root_marker, file_mode, dir_mode, gid, mtime, data)
    try:
        with _open_archive(src) as stream:
            reader = TarReader(stream)
            for member in reader:
                extractor.add(member, reader)
        return extractor.finish()
    finally:
        extractor.close()


def _main(argv: Optional[List[str]] = None) -> int:
    """CLI entry point: ``python -m untar <archive> <dest>``."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m untar",
        description="Extract a tar archive, optionally compressed, into a directory.",
    )
    parser.add_argument("archive", help="the archive, or - to read standard input")
    parser.add_argument(
        "dest", help="the directory to extract into, created if it does not exist"
    )
    args = parser.parse_args(argv)
    src = sys.stdin.buffer if args.archive == "-" else args.archive
    try:
        extract(src, args.dest)
    except (Error, OSError) as e:
        print(f"untar: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(_main())
