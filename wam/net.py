"""Small HTTP helpers on top of urllib, so the tool has no third-party dependencies."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from . import __version__
from .errors import HttpError, NetError

USER_AGENT = f"wam/{__version__} (World of Warcraft addon manager)"
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
_RETRY_STATUS = {429, 500, 502, 503, 504}
# urllib capitalises header names this way (str.capitalize()).
_SECRET_HEADERS = ("Authorization", "X-api-key")


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but never forward credentials to a different host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and _host(new.full_url) != _host(req.full_url):
            for name in _SECRET_HEADERS:
                new.remove_header(name)
        return new


_opener = urllib.request.build_opener(_SafeRedirectHandler)


def display_url(url: str) -> str:
    """URL without the query string (which may contain search terms or tokens)."""
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}{p.path}"


def quote_url(url: str) -> str:
    """Percent-encode characters like spaces that CDNs put into download URLs."""
    p = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(p.path, safe="/%:@!$&'()*+,;=-._~")
    return urllib.parse.urlunsplit((p.scheme, p.netloc, path, p.query, p.fragment))


def _error_message(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read(4096)
    except Exception:  # noqa: BLE001 - best effort only
        return ""
    text = raw.decode("utf-8", "replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        for key in ("message", "error", "errorMessage"):
            if isinstance(data.get(key), str):
                return data[key]
    if text.startswith("<"):  # HTML error page
        return ""
    return text[:200]


def _retry_delay(exc: urllib.error.HTTPError, attempt: int) -> float:
    try:
        return min(float(exc.headers.get("Retry-After")), 30.0)
    except (TypeError, ValueError, AttributeError):
        return float(2 ** attempt)


def open_url(
    url: str,
    *,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, Any] | None = None,
    json_body: Any = None,
    timeout: float = 30,
    retries: int = 3,
):
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(clean)
    url = quote_url(url)
    hdrs = {"User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"

    attempt = 0
    while True:
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            return _opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in _RETRY_STATUS and attempt < retries:
                time.sleep(_retry_delay(exc, attempt))
                attempt += 1
                continue
            resp_headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
            raise HttpError(exc.code, display_url(url), _error_message(exc), resp_headers) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            if attempt < retries:
                time.sleep(float(2 ** attempt))
                attempt += 1
                continue
            reason = getattr(exc, "reason", exc)
            raise NetError(f"cannot reach {display_url(url)}: {reason}") from None


def get_json(url: str, **kwargs: Any) -> Any:
    with open_url(url, **kwargs) as resp:
        raw = resp.read()
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise NetError(f"invalid JSON received from {display_url(url)}") from None


def download(url: str, dest: Path, *, headers: Mapping[str, str] | None = None, timeout: float = 60) -> int:
    """Stream `url` into `dest`. Returns the number of bytes written."""
    total = 0
    with open_url(url, headers=headers, timeout=timeout) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_DOWNLOAD_BYTES:
                raise NetError(f"download from {display_url(url)} is unexpectedly large; aborted")
            out.write(chunk)
    return total
