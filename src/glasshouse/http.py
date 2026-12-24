"""HTTP layer: rate-limited, retrying, SEC-fair-access-compliant session.

SEC requires a descriptive User-Agent with a contact address and caps
automated traffic at 10 req/s. We stay well under it. The contact email is
read from GLASSHOUSE_CONTACT so forks identify themselves, not us.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests
from requests import HTTPError as HTTPError
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("GLASSHOUSE_DATA_DIR", "data"))
CACHE_DIR = DATA_DIR / "cache"

class SourceError(ValueError):
    """A source is not what it should be, said in our own words only: they may reach the doctor's
    task list, which is given to an agent that can run commands."""


def fault(exc: Exception) -> str:
    """What went wrong, in our words. A server's own words stay out."""
    if isinstance(exc, SourceError):
        return str(exc)
    said = re.match(r"(\d{3}) (?:Client|Server) Error", str(exc))
    code = getattr(getattr(exc, "response", None), "status_code", None) or said and said[1]
    return f"error {code} from the server" if code else type(exc).__name__


_CONTACT = os.environ.get("GLASSHOUSE_CONTACT", "glasshouse-watchdog@example.org")
USER_AGENT = f"Glasshouse/0.1 (public-interest research; {_CONTACT})"

_RATE_LIMIT_DELAY = 0.15  # seconds between requests (SEC cap is 10 req/s)
_last_request_ts = 0.0


MAX_BODY = 250_000_000     # unpacked bytes one answer may hold in memory (the largest real: 5 MB)


class _PublicOnly(HTTPAdapter):
    """Refuses an address on this computer or its network, also after a redirect: a page we
    read could otherwise point us at a private service and have its answer archived."""

    def send(self, request, **kw):
        host = urlsplit(request.url).hostname or ""
        try:
            found = {a[4][0].split("%")[0] for a in socket.getaddrinfo(host, None)}
        except OSError:
            found = set()                 # unknown name: the request itself reports it
        if not host or host.endswith(".local") or any(
                not ipaddress.ip_address(a).is_global for a in found):
            raise requests.exceptions.InvalidURL(f"not a public address: {host}")
        return super().send(request, **kw)


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"})
    retry = Retry(
        total=5,
        status_forcelist=[429, 500, 502, 503, 504],
        backoff_factor=2,
        respect_retry_after_header=True,
    )
    adapter = _PublicOnly(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


_session = build_session()


def _throttle() -> None:
    global _last_request_ts
    wait = _RATE_LIMIT_DELAY - (time.monotonic() - _last_request_ts)
    if wait > 0:
        time.sleep(wait)
    _last_request_ts = time.monotonic()


def get(url: str, params: dict | None = None, timeout: int = 30) -> requests.Response:
    _throttle()
    with _session.get(url, params=params, timeout=timeout, stream=True) as resp:
        resp.raise_for_status()
        body = bytearray()
        for chunk in resp.iter_content(1 << 20):
            body += chunk
            if len(body) > MAX_BODY:
                raise requests.exceptions.ContentDecodingError(f"{url}: more than {MAX_BODY} bytes")
        resp._content = bytes(body)          # what `resp.content` returns
    return resp


def write_whole(path: Path, data: bytes) -> None:
    """Write a file whole or not at all, and never touch one that already says this: a full
    disk must not cut an archived document that nobody can fetch again."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_bytes() == data:
        return
    part = path.with_name(path.name + ".part")
    try:
        with part.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def get_json(url: str, params: dict | None = None, timeout: int = 30):
    return get(url, params=params, timeout=timeout).json()


def download(url: str, dest: Path, timeout: int = 120) -> Path:
    """Stream a (possibly very large) file to dest. Returns dest.

    Skips the download if dest already exists and is non-empty — EDGAR
    filings are immutable, so a completed download never needs refreshing.
    """
    if dest.exists() and dest.stat().st_size > 0:
        logger.debug("cache hit: %s", dest)
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    _throttle()
    tmp = dest.with_suffix(dest.suffix + ".part")
    with _session.get(url, stream=True, timeout=timeout) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                fh.write(chunk)
    tmp.rename(dest)
    logger.info("downloaded %s (%.1f MB)", dest.name, dest.stat().st_size / 1e6)
    return dest
