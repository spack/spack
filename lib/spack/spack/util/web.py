# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

import concurrent.futures
import email.message
import errno
import functools
import io
import itertools
import json
import os
import random
import re
import selectors
import shutil
import socket
import ssl
import stat
import sys
import time
import traceback
import urllib.parse
import warnings
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPSConnection, IncompleteRead
from pathlib import Path, PurePosixPath
from typing import IO, Any, Callable, Dict, Iterable, List, Optional, Set, Tuple, TypeVar, Union
from urllib.error import HTTPError, URLError
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPHandler,
    HTTPSHandler,
    Request,
    build_opener,
)

from spack.vendor.typing_extensions import ParamSpec

import spack
import spack.config
import spack.error
import spack.util.executable
import spack.util.url
import spack.util.url as url_util
from spack.util import lang, tty
from spack.util import s3 as s3_util
from spack.util.filesystem import mkdirp, working_dir

from .executable import CommandNotFoundError, Executable
from .gcs import GCSBlob, GCSBucket, GCSHandler


class Retry:
    """Wrapper class around retry logic"""

    def __init__(
        self,
        total: int = 5,
        backoff_factor: float = 1.0,
        backoff_jitter: float = 0.0,
        backoff_max: float = 120.0,
    ):
        self.total = total
        self.count = 0
        self.backoff_factor = backoff_factor
        self.backoff_jitter = backoff_jitter
        self.backoff_max = backoff_max

        if self.backoff_max <= 0:
            raise ValueError("Maximum backoff must be a positive value")
        if self.total < 1:
            raise ValueError("Retry total must be at least 1")

    def is_last_attempt(self):
        """Return if this the retry counter is on last attempt"""
        return self.count >= self.total - 1

    def is_exhausted(self):
        """Return if this the retry counter is exhausted"""
        return self.count >= self.total

    def backoff(self) -> float:
        """Return the backoff duration in seconds for the current attempt"""
        value: float = self.backoff_factor * (2 ** (self.count - 1))
        if self.backoff_jitter != 0.0:
            value += random.random() * self.backoff_jitter
        return float(max(0, min(self.backoff_max, value)))

    def sleep(self) -> None:
        """Sleep for the backoff duration of the current attempt"""
        time.sleep(self.backoff())

    def __iter__(self):
        """Convenient iterator function that handles doing backoff automatically"""
        self.count = 0
        while True:
            yield self.count
            self.count += 1
            if self.is_exhausted():
                break
            self.sleep()


def is_transient_error(e: Exception) -> bool:
    """Return True for HTTP/network errors that are worth retrying."""

    if isinstance(e, HTTPError) and (500 <= e.code < 600 or e.code == 429):
        return True
    if isinstance(e, URLError) and isinstance(e.reason, socket.timeout):
        return True
    if isinstance(e, (socket.timeout, IncompleteRead)):
        return True
    # exceptions not inherited from the above used in urllib3 and botocore.
    if type(e).__name__ in (
        "ConnectionClosedError",
        "IncompleteReadError",
        "ProtocolError",
        "ReadTimeoutError",
        "ResponseStreamingError",
    ):
        return True
    return False


def is_precondition_error(e: Exception) -> bool:
    """Return True if HTTP/Boto3 error is related to a precondition error.

    Examples of precontition errors:
        HTTP status code 412
        Boto error 'PreconditionFailed'
    """
    if isinstance(e, HTTPError) and 412 == e.code:
        return True

    # Handle boto errors types by string name to avoid import
    if "PreconditionFailed" in str(e):
        return True

    return False


_P = ParamSpec("_P")
_R = TypeVar("_R")


def retry_on_transient_error(
    f: Callable[_P, _R], retry: Optional[Retry] = None
) -> Callable[_P, _R]:
    """Retry a function on transient HTTP/network errors with exponential backoff."""

    @functools.wraps(f)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        _retry = retry or Retry()
        for _ in _retry:
            try:
                return f(*args, **kwargs)
            except Exception as e:
                if not _retry.is_last_attempt() and is_transient_error(e):
                    continue
                raise
        raise AssertionError("unreachable")

    return wrapper


class DetailedHTTPError(HTTPError):
    def __init__(
        self, req: Request, code: int, msg: str, hdrs: email.message.Message, fp: Optional[IO]
    ) -> None:
        self.req = req
        super().__init__(req.get_full_url(), code, msg, hdrs, fp)

    def __str__(self):
        # Note: HTTPError, is actually a kind of non-seekable response object, so
        # best not to read the response body here (even if it may include a human-readable
        # error message).
        # Note: use self.filename, not self.url, because the latter requires fp to be an
        # IO object, which is not the case after unpickling.
        return f"{self.req.get_method()} {self.filename} returned {self.code}: {self.msg}"

    def __reduce__(self):
        # fp is an IO object and not picklable, the rest should be.
        return DetailedHTTPError, (self.req, self.code, self.msg, self.hdrs, None)


class DetailedURLError(URLError):
    def __init__(self, req: Request, reason):
        super().__init__(reason)
        self.req = req

    def __str__(self):
        return f"{self.req.get_method()} {self.req.get_full_url()} errored with: {self.reason}"

    def __reduce__(self):
        return DetailedURLError, (self.req, self.reason)


class SpackHTTPDefaultErrorHandler(HTTPDefaultErrorHandler):
    def http_error_default(self, req, fp, code, msg, hdrs):
        raise DetailedHTTPError(req, code, msg, hdrs, fp)


#: Seconds to wait for a connection attempt before starting the next one (RFC 8305)
CONNECTION_ATTEMPT_DELAY = 0.25

_CONNECT_IN_PROGRESS = {
    errno.EINPROGRESS,
    errno.EWOULDBLOCK,
    getattr(errno, "WSAEWOULDBLOCK", errno.EWOULDBLOCK),
}


def race_connect(
    addrinfos: List[Tuple[Any, ...]],
    timeout: Optional[float],
    source_address: Optional[Tuple[str, int]] = None,
    delay: float = CONNECTION_ATTEMPT_DELAY,
) -> socket.socket:
    """Returns a socket connected to the first address in ``addrinfos`` that accepts a connection.

    Attempts start in order, each ``delay`` seconds after the previous one or as soon as the
    previous one fails. Attempts in progress are not canceled when a new one starts (RFC 8305).

    Args:
        addrinfos: ``(family, type, proto, canonname, sockaddr)`` tuples, as returned by
            :func:`socket.getaddrinfo`, in the order they are tried
        timeout: seconds allowed for the whole connect phase, also set as the timeout of the
            returned socket. None waits indefinitely.
        source_address: ``(host, port)`` each socket is bound to before connecting
        delay: seconds to wait for an attempt before starting the next one

    Raises:
        socket.timeout: if no attempt succeeds within ``timeout``
        OSError: the error of the first attempt, if all attempts fail
    """
    deadline = None if timeout is None else time.monotonic() + timeout
    remaining = list(addrinfos)
    pending: List[socket.socket] = []
    errors: List[OSError] = []
    next_attempt = time.monotonic()
    selector = selectors.DefaultSelector()
    try:
        while remaining or pending:
            now = time.monotonic()

            # Try a new connection if it's time for the next attempt
            # or previous attempts all failed
            if remaining and (not pending or now >= next_attempt):
                family, socktype, proto, _, sockaddr = remaining.pop(0)
                sock = socket.socket(family, socktype, proto)
                try:
                    sock.setblocking(False)
                    if source_address:
                        sock.bind(source_address)
                    err = sock.connect_ex(sockaddr)
                    if err != 0 and err not in _CONNECT_IN_PROGRESS:
                        raise OSError(err, os.strerror(err))
                except OSError as e:
                    sock.close()
                    errors.append(e)
                    continue
                selector.register(sock, selectors.EVENT_WRITE)
                pending.append(sock)
                next_attempt = now + delay

            # Raise if we are past the deadline
            if deadline is not None and now >= deadline:
                raise socket.timeout("timed out")

            waits = []
            if remaining:
                waits.append(next_attempt - now)
            if deadline is not None:
                waits.append(deadline - now)
            for key, _ in selector.select(max(0.0, min(waits)) if waits else None):
                sock = key.fileobj  # type: ignore[assignment]
                selector.unregister(sock)
                pending.remove(sock)
                err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if err == 0:
                    sock.settimeout(timeout)
                    return sock
                sock.close()
                errors.append(OSError(err, os.strerror(err)))
                next_attempt = time.monotonic()
    finally:
        for sock in pending:
            sock.close()
        selector.close()

    if errors:
        raise errors[0]
    raise OSError("getaddrinfo returned an empty list")


def _interleave_families(addrinfos: List[Tuple[Any, ...]]) -> List[Tuple[Any, ...]]:
    """Alternates address families, starting with the first one in ``addrinfos``."""
    if not addrinfos:
        return []
    first_family = addrinfos[0][0]
    first = [ai for ai in addrinfos if ai[0] == first_family]
    others = [ai for ai in addrinfos if ai[0] != first_family]
    return [ai for pair in itertools.zip_longest(first, others) for ai in pair if ai is not None]


def create_connection(
    address: Tuple[str, int],
    timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
    source_address: Optional[Tuple[str, int]] = None,
) -> socket.socket:
    """Same as :func:`socket.create_connection`, but races the resolved addresses."""
    host, port = address
    if timeout is socket._GLOBAL_DEFAULT_TIMEOUT:  # type: ignore[attr-defined]
        timeout = socket.getdefaulttimeout()
    addrinfos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    return race_connect(_interleave_families(addrinfos), timeout, source_address)


class SpackHTTPConnection(HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # http.client has no public hook for the connect step
        self._create_connection = create_connection


class SpackHTTPSConnection(HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # http.client has no public hook for the connect step
        self._create_connection = create_connection


class SpackHTTPHandler(HTTPHandler):
    """An HTTP handler that races connection attempts across the resolved addresses."""

    def do_open(self, http_class, req, **http_conn_args):
        return super().do_open(SpackHTTPConnection, req, **http_conn_args)


class SpackHTTPSHandler(HTTPSHandler):
    """An HTTPS handler that races connection attempts across the resolved addresses, and shows
    more detailed error messages on connection failure."""

    def do_open(self, http_class, req, **http_conn_args):
        return super().do_open(SpackHTTPSConnection, req, **http_conn_args)

    def https_open(self, req):
        try:
            return super().https_open(req)
        except HTTPError:
            raise
        except URLError as e:
            raise DetailedURLError(req, e.reason) from e


def custom_ssl_certs() -> Optional[Tuple[bool, str]]:
    """Returns a tuple (is_file, path) if custom SSL certifates are configured and valid."""
    ssl_certs = spack.config.CONFIG.get("config:ssl_certs")
    if not ssl_certs:
        return None
    path = spack.config.substitute_path_variables(ssl_certs)
    if not os.path.isabs(path):
        tty.debug(f"certs: relative path not allowed: {path}")
        return None
    try:
        st = os.stat(path)
    except OSError as e:
        tty.debug(f"certs: error checking path {path}: {e}")
        return None

    file_type = stat.S_IFMT(st.st_mode)

    if file_type != stat.S_IFREG and file_type != stat.S_IFDIR:
        tty.debug(f"certs: not a file or directory: {path}")
        return None

    return (file_type == stat.S_IFREG, path)


def ssl_create_default_context():
    """Create the default SSL context for urllib with custom certificates if configured."""
    certs = custom_ssl_certs()
    if certs is None:
        return ssl.create_default_context()
    is_file, path = certs
    if is_file:
        tty.debug(f"urllib: certs: using cafile {path}")
        return ssl.create_default_context(cafile=path)
    else:
        tty.debug(f"urllib: certs: using capath {path}")
        return ssl.create_default_context(capath=path)


def set_curl_env_for_ssl_certs(curl: Executable) -> None:
    """configure curl to use custom certs in a file at runtime. See:
    https://curl.se/docs/sslcerts.html item 4"""
    certs = custom_ssl_certs()
    if certs is None:
        return
    is_file, path = certs
    if not is_file:
        tty.debug(f"curl: {path} is not a file: default certs will be used.")
        return
    tty.debug(f"curl: using CURL_CA_BUNDLE={path}")
    curl.add_default_env("CURL_CA_BUNDLE", path)


def _urlopen():
    s3 = s3_util.UrllibS3Handler()
    gcs = GCSHandler()
    error_handler = SpackHTTPDefaultErrorHandler()

    # One opener with HTTPS ssl enabled
    with_ssl = build_opener(
        s3,
        gcs,
        SpackHTTPHandler(),
        SpackHTTPSHandler(context=ssl_create_default_context()),
        error_handler,
    )

    # One opener with HTTPS ssl disabled
    without_ssl = build_opener(
        s3,
        gcs,
        SpackHTTPHandler(),
        SpackHTTPSHandler(context=ssl._create_unverified_context()),
        error_handler,
    )

    # And dynamically dispatch based on the config:verify_ssl.
    def dispatch_open(fullurl, data=None, timeout=None):
        opener = with_ssl if spack.config.CONFIG.get("config:verify_ssl", True) else without_ssl
        timeout = timeout or spack.config.CONFIG.get("config:connect_timeout", 10)
        return opener.open(fullurl, data, timeout)

    return dispatch_open


#: Dispatches to the correct OpenerDirector.open, based on Spack configuration.
urlopen = lang.Singleton(_urlopen)

#: User-Agent used in Request objects
SPACK_USER_AGENT = "Spackbot/{0}".format(spack.spack_version)


# Also, HTMLParseError is deprecated and never raised.
class HTMLParseError(Exception):
    pass


class LinkParser(HTMLParser):
    """This parser just takes an HTML page and strips out the hrefs on the
    links, as well as some javascript tags used on GitLab servers.
    Good enough for a really simple spider."""

    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.extend(val for key, val in attrs if key == "href")

        # GitLab uses a javascript function to place dropdown links:
        #  <div class="js-source-code-dropdown" ...
        #   data-download-links="[{"path":"/graphviz/graphviz/-/archive/12.0.0/graphviz-12.0.0.zip",...},...]"/>  # noqa: E501
        if tag == "div" and ("class", "js-source-code-dropdown") in attrs:
            try:
                links_str = next(val for key, val in attrs if key == "data-download-links")
                links = json.loads(links_str)
                self.links.extend(x["path"] for x in links)
            except Exception:
                pass


class ExtractMetadataParser(HTMLParser):
    """This parser takes an HTML page and selects the include-fragments,
    used on GitHub, https://github.github.io/include-fragment-element,
    as well as a possible base url."""

    def __init__(self):
        super().__init__()
        self.fragments = []
        self.base_url = None

    def handle_starttag(self, tag, attrs):
        # <include-fragment src="..." />
        if tag == "include-fragment":
            for attr, val in attrs:
                if attr == "src":
                    self.fragments.append(val)

        # <base href="..." />
        elif tag == "base":
            for attr, val in attrs:
                if attr == "href":
                    self.base_url = val


def read_from_url(url, accept_content_type=None):
    if isinstance(url, str):
        url = urllib.parse.urlparse(url)

    # Timeout in seconds for web requests
    request = Request(url.geturl(), headers={"User-Agent": SPACK_USER_AGENT})

    try:
        response = urlopen(request)
    except OSError as e:
        raise SpackWebError(f"Download of {url.geturl()} failed: {e.__class__.__name__}: {e}")

    if accept_content_type:
        try:
            content_type = get_header(response.headers, "Content-type")
            reject_content_type = not content_type.startswith(accept_content_type)
        except KeyError:
            content_type = None
            reject_content_type = True

        if reject_content_type:
            msg = "ignoring page {}".format(url.geturl())
            if content_type:
                msg += " with content type {}".format(content_type)
            tty.debug(msg)
            return None, None, None

    return response.url, response.headers, response


def _read_text(url: str) -> str:
    request = Request(url, headers={"User-Agent": SPACK_USER_AGENT})
    with urlopen(request) as response:
        return io.TextIOWrapper(response, encoding="utf-8").read()


def _read_json(url: str):
    request = Request(url, headers={"User-Agent": SPACK_USER_AGENT})
    with urlopen(request) as response:
        return json.load(response)


_read_text_with_retry = retry_on_transient_error(_read_text)
_read_json_with_retry = retry_on_transient_error(_read_json)


def read_text(url: str) -> str:
    """Fetch url and return the response body decoded as UTF-8 text."""
    try:
        return _read_text_with_retry(url)
    except OSError as e:
        raise SpackWebError(f"Download of {url} failed: {e.__class__.__name__}: {e}")


def read_json(url: str):
    """Fetch url and return the response body parsed as JSON."""
    try:
        return _read_json_with_retry(url)
    except OSError as e:
        raise SpackWebError(f"Download of {url} failed: {e.__class__.__name__}: {e}")


def push_to_url(
    local_file_path,
    remote_path,
    keep_original=True,
    content_type: Optional[str] = None,
    if_match: Optional[str] = None,
):
    remote_url = urllib.parse.urlparse(remote_path)
    if if_match and remote_url.scheme != "s3":
        warnings.warn(
            "Pushing to URL with `if_match` is only supported for s3:// URLS\n"
            "Files may be overwritten unexpectedly."
        )

    if remote_url.scheme == "file":
        remote_file_path = url_util.local_file_path(remote_url)
        mkdirp(os.path.dirname(remote_file_path))
        if keep_original:
            shutil.copy(local_file_path, remote_file_path)
        else:
            try:
                shutil.move(local_file_path, remote_file_path)
            except OSError as e:
                if e.errno == errno.EXDEV:
                    # NOTE(opadron): The above move failed because it crosses
                    # filesystem boundaries.  Copy the file (plus original
                    # metadata), and then delete the original.  This operation
                    # needs to be done in separate steps.
                    shutil.copy2(local_file_path, remote_file_path)
                    os.remove(local_file_path)
                else:
                    raise

    elif remote_url.scheme == "s3":
        extra_args = {}
        if if_match is not None:
            # API ref https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutObject.html
            extra_args.update({"IfMatch": if_match})
        if content_type is not None:
            extra_args.update({"ContentType": content_type})

        s3_util.push_object(remote_path, local_file_path, extra_args)

        if not keep_original:
            os.remove(local_file_path)

    elif remote_url.scheme == "gs":
        gcs = GCSBlob(remote_url)
        gcs.upload_to_blob(local_file_path)
        if not keep_original:
            os.remove(local_file_path)

    else:
        raise NotImplementedError(f"Unrecognized URL scheme: {remote_url.scheme}")


def base_curl_fetch_args(url, timeout=0):
    """Return the basic fetch arguments typically used in calls to curl.

    The arguments include those for ensuring behaviors such as failing on
    errors for codes over 400, printing HTML headers, resolving 3xx redirects,
    status or failure handling, and connection timeouts.

    It also uses the following configuration option to set an additional
    argument as needed:

    * config:connect_timeout (int): connection timeout
    * config:verify_ssl (str): Perform SSL verification

    Arguments:
        url (str): URL whose contents will be fetched
        timeout (int): Connection timeout, which is only used if higher than
            config:connect_timeout

    Returns (list): list of argument strings
    """
    curl_args = [
        "-f",  # fail on >400 errors
        "-D",
        "-",  # "-D -" prints out HTML headers
        "-L",  # resolve 3xx redirects
        url,
    ]
    if not spack.config.CONFIG.get("config:verify_ssl"):
        curl_args.append("-k")

    if sys.stdout.isatty() and tty.msg_enabled():
        curl_args.append("-#")  # status bar when using a tty
    else:
        curl_args.append("-sS")  # show errors if fail

    connect_timeout = spack.config.CONFIG.get("config:connect_timeout", 10)
    if timeout:
        connect_timeout = max(int(connect_timeout), int(timeout))
    if connect_timeout > 0:
        curl_args.extend(["--connect-timeout", str(connect_timeout)])

    return curl_args


def check_curl_code(returncode: int) -> None:
    """Check standard return code failures for provided arguments.

    Arguments:
        returncode: curl return code

    Raises FetchError if the curl returncode indicates failure
    """
    if returncode == 0:
        return
    elif returncode == 22:
        # This is a 404. Curl will print the error.
        raise spack.error.FetchError("URL was not found!")
    elif returncode == 60:
        # This is a certificate error.  Suggest spack -k
        raise spack.error.FetchError(
            "Curl was unable to fetch due to invalid certificate. "
            "This is either an attack, or your cluster's SSL "
            "configuration is bad.  If you believe your SSL "
            "configuration is bad, you can try running spack -k, "
            "which will not check SSL certificates."
            "Use this at your own risk."
        )

    raise spack.error.FetchError(f"Curl failed with error {returncode}")


def require_curl() -> Executable:
    try:
        path = spack.util.executable.which_string("curl", required=True)
    except CommandNotFoundError as e:
        raise spack.error.FetchError(f"curl is required but not found: {e}") from e
    curl = spack.util.executable.Executable(path)
    set_curl_env_for_ssl_certs(curl)
    return curl


def fetch_url_text(url, curl: Optional[Executable] = None, dest_dir="."):
    """Retrieves text-only URL content using the configured fetch method.
    It determines the fetch method from:

    * config:url_fetch_method (str): fetch method to use (e.g., 'curl')

    If the method is ``curl``, it also uses the following configuration
    options:

    * config:connect_timeout (int): connection time out
    * config:verify_ssl (str): Perform SSL verification

    Arguments:
        url (str): URL whose contents are to be fetched
        curl (spack.util.executable.Executable or None): (optional) curl
            executable if curl is the configured fetch method
        dest_dir (str): (optional) destination directory for fetched text
            file

    Returns (str or None): path to the fetched file

    Raises FetchError if the curl returncode indicates failure
    """
    if not url:
        raise spack.error.FetchError("A URL is required to fetch its text")

    tty.debug("Fetching text at {0}".format(url))

    filename = os.path.basename(url)
    path = os.path.join(dest_dir, filename)

    fetch_method = spack.config.CONFIG.get("config:url_fetch_method")
    tty.debug("Using '{0}' to fetch {1} into {2}".format(fetch_method, url, path))
    if fetch_method and fetch_method.startswith("curl"):
        curl_exe = curl or require_curl()
        curl_args = fetch_method.split()[1:] + ["-O"]
        curl_args.extend(base_curl_fetch_args(url))

        # Curl automatically downloads file contents as filename
        with working_dir(dest_dir, create=True):
            _ = curl_exe(*curl_args, fail_on_error=False, output=os.devnull)
            check_curl_code(curl_exe.returncode)

        return path

    else:
        try:
            output = read_text(url)
            if output:
                with working_dir(dest_dir, create=True):
                    with open(filename, "w", encoding="utf-8") as f:
                        f.write(output)

                return path

        except (SpackWebError, OSError, ValueError) as err:
            raise spack.error.FetchError(f"Urllib fetch failed: {err}")

    return None


def _url_exists_urllib_impl(url):
    with urlopen(
        Request(url, method="HEAD", headers={"User-Agent": SPACK_USER_AGENT}),
        timeout=spack.config.CONFIG.get("config:connect_timeout", 10),
    ) as _:
        pass


_url_exists_urllib = retry_on_transient_error(_url_exists_urllib_impl)


def url_exists(url, curl=None):
    """Determines whether url exists.

    A scheme-specific process is used for Google Storage (``gs``) and Amazon
    Simple Storage Service (``s3``) URLs; otherwise, the configured fetch
    method defined by ``config:url_fetch_method`` is used.

    Arguments:
        url (str): URL whose existence is being checked
        curl (spack.util.executable.Executable or None): (optional) curl
            executable if curl is the configured fetch method

    Returns (bool): True if it exists; False otherwise.
    """
    tty.debug("Checking existence of {0}".format(url))
    url_result = urllib.parse.urlparse(url)

    # Use curl if configured to do so
    fetch_method = spack.config.CONFIG.get("config:url_fetch_method", "urllib")
    use_curl = fetch_method.startswith("curl") and url_result.scheme not in ("gs", "s3")
    if use_curl:
        curl_exe = curl or require_curl()

        # Telling curl to fetch the first byte (-r 0-0) is supposed to be
        # portable.
        curl_args = fetch_method.split()[1:] + ["--stderr", "-", "-s", "-f", "-r", "0-0", url]
        if not spack.config.CONFIG.get("config:verify_ssl"):
            curl_args.append("-k")
        _ = curl_exe(*curl_args, fail_on_error=False, output=os.devnull)
        return curl_exe.returncode == 0

    # Otherwise use urllib.
    try:
        _url_exists_urllib(url)
        return True
    except Exception as e:
        tty.debug(f"Failure reading {url}: {e}")
        return False


def remove_url(url, recursive=False):
    url = urllib.parse.urlparse(url)

    local_path = url_util.local_file_path(url)
    if local_path:
        if recursive:
            shutil.rmtree(local_path)
        else:
            os.remove(local_path)
        return

    if url.scheme == "s3":
        s3_util.delete_objects(url, recursive)
        return

    elif url.scheme == "gs":
        if recursive:
            bucket = GCSBucket(url)
            bucket.destroy(recursive=recursive)
        else:
            blob = GCSBlob(url)
            blob.delete_blob()
        return

    # Don't even try for other URL schemes.


def _iter_local_prefix(path):
    for root, _, files in os.walk(path):
        for f in files:
            yield os.path.relpath(os.path.join(root, f), path)


def list_url(url, recursive=False):
    url = urllib.parse.urlparse(url)
    local_path = url_util.local_file_path(url)

    if local_path:
        if recursive:
            # convert backslash to forward slash as required for URLs
            return [str(PurePosixPath(Path(p))) for p in _iter_local_prefix(local_path)]
        return [
            subpath
            for subpath in os.listdir(local_path)
            if os.path.isfile(os.path.join(local_path, subpath))
        ]

    if url.scheme == "s3":
        return s3_util.list_objects(url, recursive)

    elif url.scheme == "gs":
        gcs = GCSBucket(url)
        return gcs.get_all_blobs(recursive=recursive)


def list_url_mtimes(url: str) -> Dict[str, float]:
    """Recursively list files under a URL with their modification times.

    Args:
        url: URL to list
    Returns:
        Dictionary from paths relative to the URL to modification times.
    """
    parsed_url = urllib.parse.urlparse(url)
    local_path = url_util.local_file_path(parsed_url)

    if local_path:
        return {
            str(PurePosixPath(Path(p))): os.stat(os.path.join(local_path, p)).st_mtime
            for p in _iter_local_prefix(local_path)
        }
    elif parsed_url.scheme == "s3":
        return s3_util.list_objects_mtimes(parsed_url)
    else:
        raise NotImplementedError(f"Unrecognized URL scheme: {parsed_url.scheme}")


def stat_url(url: str) -> Optional[Tuple[int, float]]:
    """Get stat result for a URL.

    Args:
        url: URL to get stat result for
    Returns:
        A tuple of (size, mtime) if the URL exists, None otherwise.
    """
    parsed_url = urllib.parse.urlparse(url)

    if parsed_url.scheme == "file":
        local_file_path = url_util.local_file_path(parsed_url)
        assert isinstance(local_file_path, str)
        try:
            url_stat = Path(local_file_path).stat()
        except FileNotFoundError:
            return None
        return url_stat.st_size, url_stat.st_mtime

    elif parsed_url.scheme == "s3":
        return s3_util.stat_object(url)
    else:
        raise NotImplementedError(f"Unrecognized URL scheme: {parsed_url.scheme}")


def spider(
    root_urls: Union[str, Iterable[str]], depth: int = 0, *, executor: concurrent.futures.Executor
):
    """Get web pages from root URLs.

    If depth is specified (e.g., depth=2), then this will also follow up to <depth> levels
    of links from each root.

    Args:
        root_urls: root urls used as a starting point for spidering
        depth: level of recursion into links
        executor: executor the requests are submitted to

    Returns:
        A dict of pages visited (URL) mapped to their full text and the set of visited links.
    """
    if isinstance(root_urls, str):
        root_urls = [root_urls]

    current_depth = 0
    pages, links, spider_args = {}, set(), []

    _visited: Set[str] = set()
    go_deeper = current_depth < depth
    for root_str in root_urls:
        root = urllib.parse.urlparse(root_str)
        spider_args.append((root, go_deeper, _visited))

    while current_depth <= depth:
        tty.debug(f"SPIDER: [depth={current_depth}, max_depth={depth}, urls={len(spider_args)}]")
        results = [executor.submit(_spider, *one_search_args) for one_search_args in spider_args]
        spider_args = []
        go_deeper = current_depth < depth
        for future in results:
            sub_pages, sub_links, sub_spider_args, sub_visited = future.result()
            _visited.update(sub_visited)
            sub_spider_args = [(x, go_deeper, _visited) for x in sub_spider_args]
            pages.update(sub_pages)
            links.update(sub_links)
            spider_args.extend(sub_spider_args)

        current_depth += 1

    return pages, links


def _spider(url: urllib.parse.ParseResult, collect_nested: bool, _visited: Set[str]):
    """Fetches URL and any pages it links to.

    Prints out a warning only if the root can't be fetched; it ignores errors with pages
    that the root links to.

    Args:
        url: url being fetched and searched for links
        collect_nested: whether we want to collect arguments for nested spidering on the
            links found in this url
        _visited: links already visited

    Returns:
        A tuple of:
        - pages: dict of pages visited (URL) mapped to their full text.
        - links: set of links encountered while visiting the pages.
        - spider_args: argument for subsequent call to spider
        - visited: updated set of visited urls
    """
    pages: Dict[str, str] = {}  # dict from page URL -> text content.
    links: Set[str] = set()  # set of all links seen on visited pages.
    subcalls: List[str] = []

    try:
        response_url, _, response = read_from_url(url, "text/html")
        if not response_url or not response:
            return pages, links, subcalls, _visited

        with response:
            page = io.TextIOWrapper(response, encoding="utf-8").read()
        pages[response_url] = page

        # Parse out the include-fragments in the page
        # https://github.github.io/include-fragment-element
        metadata_parser = ExtractMetadataParser()
        metadata_parser.feed(page)

        # Change of base URL due to <base href="..." /> tag
        response_url = metadata_parser.base_url or response_url

        fragments = set()
        while metadata_parser.fragments:
            raw_link = metadata_parser.fragments.pop()
            abs_link = url_util.join(response_url, raw_link.strip(), resolve_href=True)

            fragment_response_url = None
            try:
                # This seems to be text/html, though text/fragment+html is also used
                fragment_response_url, _, fragment_response = read_from_url(abs_link, "text/html")
            except Exception as e:
                msg = f"Error reading fragment: {(type(e), str(e))}:{traceback.format_exc()}"
                tty.debug(msg)

            if not fragment_response_url or not fragment_response:
                continue

            with fragment_response:
                fragment = io.TextIOWrapper(fragment_response, encoding="utf-8").read()
            fragments.add(fragment)

            pages[fragment_response_url] = fragment

        # Parse out the links in the page and all fragments
        link_parser = LinkParser()
        link_parser.feed(page)
        for fragment in fragments:
            link_parser.feed(fragment)

        while link_parser.links:
            raw_link = link_parser.links.pop()
            abs_link = url_util.join(response_url, raw_link.strip(), resolve_href=True)
            links.add(abs_link)

            # Skip stuff that looks like an archive
            if any(raw_link.endswith(s) for s in spack.util.url.ALLOWED_ARCHIVE_TYPES):
                continue

            # Skip already-visited links
            if abs_link in _visited:
                continue

            # If we're not at max depth, follow links.
            if collect_nested:
                subcalls.append(abs_link)
                _visited.add(abs_link)

    except OSError as e:
        tty.debug(f"[SPIDER] Unable to read: {url}")
        tty.debug(str(e), level=2)
        if isinstance(e, URLError) and isinstance(e.reason, ssl.SSLError):
            tty.warn(
                "Spack was unable to fetch url list due to a "
                "certificate verification problem. You can try "
                "running spack -k, which will not check SSL "
                "certificates. Use this at your own risk."
            )

    except HTMLParseError as e:
        # This error indicates that Python's HTML parser sucks.
        msg = "Got an error parsing HTML."
        tty.warn(msg, url, "HTMLParseError: " + str(e))

    except Exception as e:
        # Other types of errors are completely ignored,
        # except in debug mode
        tty.debug(f"Error in _spider: {type(e)}:{str(e)}", traceback.format_exc())

    finally:
        tty.debug(f"SPIDER: [url={url}]")

    return pages, links, subcalls, _visited


def get_header(headers, header_name):
    """Looks up a dict of headers for the given header value.

    Looks up a dict of headers, [headers], for a header value given by
    [header_name].  Returns headers[header_name] if header_name is in headers.
    Otherwise, the first fuzzy match is returned, if any.

    This fuzzy matching is performed by discarding word separators and
    capitalization, so that for example, "Content-length", "content_length",
    "conTENtLength", etc., all match.  In the case of multiple fuzzy-matches,
    the returned value is the "first" such match given the underlying mapping's
    ordering, or unspecified if no such ordering is defined.

    If header_name is not in headers, and no such fuzzy match exists, then a
    KeyError is raised.
    """

    def unfuzz(header):
        return re.sub(r"[ _-]", "", header).lower()

    try:
        return headers[header_name]
    except KeyError:
        unfuzzed_header_name = unfuzz(header_name)
        for header, value in headers.items():
            if unfuzz(header) == unfuzzed_header_name:
                return value
        raise


def parse_etag(header_value):
    """Parse a strong etag from an ETag: <value> header value.
    We don't allow for weakness indicators because it's unclear
    what that means for cache invalidation."""
    if header_value is None:
        return None

    # First follow rfc7232 section 2.3 mostly:
    #  ETag       = entity-tag
    #  entity-tag = [ weak ] opaque-tag
    #  weak       = %x57.2F ; "W/", case-sensitive
    #  opaque-tag = DQUOTE *etagc DQUOTE
    #  etagc      = %x21 / %x23-7E / obs-text
    #             ; VCHAR except double quotes, plus obs-text
    # obs-text    = %x80-FF

    # That means quotes are required.
    valid = re.match(r'"([\x21\x23-\x7e\x80-\xFF]+)"$', header_value)
    if valid:
        return valid.group(1)

    # However, not everybody adheres to the RFC (some servers send
    # wrong etags, but also s3:// is simply a different standard).
    # In that case, it's common that quotes are omitted, everything
    # else stays the same.
    valid = re.match(r"([\x21\x23-\x7e\x80-\xFF]+)$", header_value)

    return valid.group(1) if valid else None


class SpackWebError(spack.error.SpackError):
    """Superclass for Spack web spidering errors."""


class NoNetworkConnectionError(SpackWebError):
    """Raised when an operation can't get an internet connection."""

    def __init__(self, message, url):
        super().__init__("No network connection: " + str(message), "URL was: " + str(url))
        self.url = url
