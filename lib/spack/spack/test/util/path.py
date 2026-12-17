# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import os
import sys

import pytest

import spack.config
import spack.store
import spack.util.path as sup
from spack.config import Configuration
from spack.util import tty

#: Some lines with lots of placeholders
padded_lines = [
    "==> [2021-06-23-15:59:05.020387] './configure' '--prefix=/Users/gamblin2/padding-log-test/opt/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_pla/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga",  # noqa: E501
    "/Users/gamblin2/Workspace/spack/lib/spack/env/clang/clang -dynamiclib -install_name /Users/gamblin2/padding-log-test/opt/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_pla/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga/lib/libz.1.dylib -compatibility_version 1 -current_version 1.2.11 -fPIC -O2 -fPIC -DHAVE_HIDDEN -o libz.1.2.11.dylib adler32.lo crc32.lo deflate.lo infback.lo inffast.lo inflate.lo inftrees.lo trees.lo zutil.lo compress.lo uncompr.lo gzclose.lo gzlib.lo gzread.lo gzwrite.lo  -lc",  # noqa: E501
    "rm -f /Users/gamblin2/padding-log-test/opt/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_placeholder__/__spack_path_pla/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga/lib/libz.a",  # noqa: E501
    "rm -f /Users/gamblin2/padding-log-test/opt/__spack_path_placeholder__/__spack_path_placeholder___/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga/lib/libz.a",  # noqa: E501
]


#: unpadded versions of padded_lines, with [padded-to-X-chars] replacing the padding
fixed_lines = [
    "==> [2021-06-23-15:59:05.020387] './configure' '--prefix=/Users/gamblin2/padding-log-test/opt/[padded-to-512-chars]/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga",  # noqa: E501
    "/Users/gamblin2/Workspace/spack/lib/spack/env/clang/clang -dynamiclib -install_name /Users/gamblin2/padding-log-test/opt/[padded-to-512-chars]/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga/lib/libz.1.dylib -compatibility_version 1 -current_version 1.2.11 -fPIC -O2 -fPIC -DHAVE_HIDDEN -o libz.1.2.11.dylib adler32.lo crc32.lo deflate.lo infback.lo inffast.lo inflate.lo inftrees.lo trees.lo zutil.lo compress.lo uncompr.lo gzclose.lo gzlib.lo gzread.lo gzwrite.lo  -lc",  # noqa: E501
    "rm -f /Users/gamblin2/padding-log-test/opt/[padded-to-512-chars]/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga/lib/libz.a",  # noqa: E501
    "rm -f /Users/gamblin2/padding-log-test/opt/[padded-to-91-chars]/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga/lib/libz.a",  # noqa: E501
]


@pytest.mark.only_windows("Windows path")
@pytest.mark.parametrize(
    "path,expected",
    [
        (r"\\?\C:\spack\opt", r"C:\spack\opt"),
        (r"\\?\UNC\server\share\spack", r"\\server\share\spack"),
        (r"\\?\unc\server\share\spack", r"\\server\share\spack"),
        # drive relative path after the prefix
        (r"\\?\C:spack\opt", r"C:spack\opt"),
        # no drive after the prefix: removing it would break the path, so keep it
        (
            r"\\?\Volume{0b1f7c2e-3a4d-4e5f-8a9b-0c1d2e3f4a5b}\spack",
            r"\\?\Volume{0b1f7c2e-3a4d-4e5f-8a9b-0c1d2e3f4a5b}\spack",
        ),
        (r"\\?\spack\opt", r"\\?\spack\opt"),
        # paths without the extended-length prefix are returned unchanged
        (r"\\server\share\spack", r"\\server\share\spack"),
        (r"C:\spack\opt", r"C:\spack\opt"),
        (r"C:spack\opt", r"C:spack\opt"),
        (r"spack\opt", r"spack\opt"),
        (r"?dir\file", r"?dir\file"),
        ("", ""),
    ],
)
def test_sanitize_win_longpath(path, expected):
    assert sup.sanitize_win_longpath(path) == expected


def test_sanitize_filename():
    """Test filtering illegal characters out of potential filenames"""
    sanitized = sup.sanitize_filename("""a<b>cd/?e:f"g|h*i.\0txt""")
    if sys.platform == "win32":
        assert sanitized == "a_b_cd__e_f_g_h_i._txt"
    else:
        assert sanitized == """a<b>cd_?e:f"g|h*i._txt"""


# This class pertains to path string padding manipulation specifically
# which is used for binary caching. This functionality is not supported
# on Windows as of yet.
@pytest.mark.not_on_windows("Padding functionality unsupported on Windows")
@pytest.mark.parametrize("as_bytes", [False, True])
class TestPathPadding:
    @pytest.fixture(autouse=True)
    def setup(self, as_bytes: bool):
        #: The filter function, either for bytes or str
        self.filter = sup.padding_filter_bytes if as_bytes else sup.padding_filter
        #: A converter of str -> bytes if we're testing the bytes filter
        self.convert = lambda s: s.encode("ascii") if as_bytes else s

    @pytest.mark.parametrize("padded,fixed", zip(padded_lines, fixed_lines))
    def test_padding_substitution(self, padded, fixed):
        """Ensure that all padded lines are unpadded correctly."""
        assert self.convert(fixed) == self.filter(self.convert(padded))

    def test_no_substitution(self):
        """Ensure that a line not containing one full path placeholder
        is not modified."""
        partial = "--prefix=/Users/gamblin2/padding-log-test/opt/__spack_path_pla/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga'"  # noqa: E501
        p = self.convert(partial)
        assert self.filter(p) is p  # Test fast-path identity

    def test_short_substitution(self):
        """Ensure that a single placeholder path component is replaced"""
        short = "--prefix=/Users/gamblin2/padding-log-test/opt/__spack_path_placeholder__/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga'"  # noqa: E501
        short_subst = "--prefix=/Users/gamblin2/padding-log-test/opt/[padded-to-63-chars]/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga'"  # noqa: E501
        assert self.convert(short_subst) == self.filter(self.convert(short))

    def test_partial_substitution(self):
        """Ensure that a single placeholder path component is replaced"""
        short = "--prefix=/Users/gamblin2/padding-log-test/opt/__spack_path_placeholder__/__spack_p/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga'"  # noqa: E501
        short_subst = "--prefix=/Users/gamblin2/padding-log-test/opt/[padded-to-73-chars]/darwin-bigsur-skylake/apple-clang-12.0.5/zlib-1.2.11-74mwnxgn6nujehpyyalhwizwojwn5zga'"  # noqa: E501
        assert self.convert(short_subst) == self.filter(self.convert(short))

    def test_longest_prefix_re(self):
        """Test that longest_prefix_re generates correct regular expressions."""
        assert "(s(?:t(?:r(?:i(?:ng?)?)?)?)?)" == sup.longest_prefix_re("string", capture=True)
        assert "(?:s(?:t(?:r(?:i(?:ng?)?)?)?)?)" == sup.longest_prefix_re("string", capture=False)


@pytest.mark.not_on_windows("Padding functionality unsupported on Windows")
def test_output_filtering(capfd, install_mockery, mutable_config: Configuration):
    """Test filtering padding out of tty messages."""
    long_path = "/" + "/".join([sup.SPACK_PATH_PADDING_CHARS] * 200)
    padding_string = "[padded-to-%d-chars]" % len(long_path)

    # test filtering when padding is enabled
    with mutable_config.override("config:install_tree", {"padded_length": 256}):
        # tty.msg with filtering on the first argument
        with spack.store.filter_padding():
            tty.msg("here is a long path: %s/with/a/suffix" % long_path)
        out, err = capfd.readouterr()
        assert padding_string in out

        # tty.msg with filtering on a laterargument
        with spack.store.filter_padding():
            tty.msg("here is a long path:", "%s/with/a/suffix" % long_path)
        out, err = capfd.readouterr()
        assert padding_string in out

        # tty.error with filtering on the first argument
        with spack.store.filter_padding():
            tty.error("here is a long path: %s/with/a/suffix" % long_path)
        out, err = capfd.readouterr()
        assert padding_string in err

        # tty.error with filtering on a later argument
        with spack.store.filter_padding():
            tty.error("here is a long path:", "%s/with/a/suffix" % long_path)
        out, err = capfd.readouterr()
        assert padding_string in err

    # test no filtering
    tty.msg("here is a long path: %s/with/a/suffix" % long_path)
    out, err = capfd.readouterr()
    assert padding_string not in out


@pytest.mark.not_on_windows("Padding functionality unsupported on Windows")
def test_pad_on_path_sep_boundary():
    """Ensure that padded paths do not end with path separator."""
    pad_length = len(sup.SPACK_PATH_PADDING_CHARS)
    padded_length = 128
    remainder = padded_length % (pad_length + 1)
    path = "a" * (remainder - 1)
    result = sup.add_padding(path, padded_length)
    assert 128 == len(result) and not result.endswith(os.path.sep)


@pytest.mark.parametrize("debug", [1, 2])
def test_path_debug_padded_filter(debug, monkeypatch):
    """Ensure padded filter works as expected with different debug levels."""
    fmt = "{0}{1}{2}{1}{3}"
    prefix = "[+] {0}home{0}user{0}install".format(os.sep)
    suffix = "mypackage"
    string = fmt.format(prefix, os.sep, os.sep.join([sup.SPACK_PATH_PADDING_CHARS] * 2), suffix)
    expected = (
        fmt.format(prefix, os.sep, "[padded-to-{0}-chars]".format(72), suffix)
        if debug <= 1 and sys.platform != "win32"
        else string
    )

    monkeypatch.setattr(tty, "_debug", debug)
    with spack.config.CONFIG.override("config:install_tree", {"padded_length": 128}):
        assert expected == sup.debug_padded_filter(string)


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/opt/spack", "$spack"),
        ("/opt/spack/etc/spack", os.path.join("$spack", "etc", "spack")),
        ("/opt/spack-other", "/opt/spack-other"),
        ("/home/user", "/home/user"),
    ],
)
@pytest.mark.not_on_windows("Uses POSIX paths")
def test_replace_prefix(path, expected):
    assert sup.replace_prefix(path, "/opt/spack", "$spack") == expected
