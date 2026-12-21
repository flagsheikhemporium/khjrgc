# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""HTTP fetching: per-service rate limits, retries and size limits.

Python standard library only, no external dependencies.
"""

import gzip
import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from . import config

# Minimum interval between two requests (seconds) per service
MIN_INTERVAL = {
    "www.sec.gov": 0.125,     # SEC allows 10/s, we use 8/s
    "data.sec.gov": 0.125,
    "efts.sec.gov": 0.15,
    "api.massive.com": 12.5,  # free tier: 5 calls / minute
    "www.nasdaqtrader.com": 1.0,
    "api.finra.org": 1.0,
}
DEFAULT_INTERVAL = 0.5

_last_call: dict = {}


class FetchError(Exception):
    pass


def _redact(url: str) -> str:
    return re.sub(r"(apiKey|apikey|token)=[^&]+", r"\1=***", url)


def _throttle(host: str) -> None:
    gap = MIN_INTERVAL.get(host, DEFAULT_INTERVAL)
    wait = _last_call.get(host, 0.0) + gap - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_call[host] = time.monotonic()


def get(url: str, *, headers=None, max_bytes: int = 80_000_000, retries: int = 5, timeout: int = 60, data: bytes = None):
    """Returns the response as bytes, or None on 404. With data = POST."""
    host = urlparse(url).hostname or ""
    hdrs = {"User-Agent": config.HTTP_USER_AGENT, "Accept-Encoding": "gzip"}
    if host.endswith("sec.gov"):
        if not config.SEC_USER_AGENT:
            raise FetchError("PENNYSTOCK_SEC_USER_AGENT is missing from the settings file (pennystock.env)")
        hdrs["User-Agent"] = config.SEC_USER_AGENT
    if headers:
        hdrs.update(headers)

    for attempt in range(retries):
        _throttle(host)
        req = urllib.request.Request(url, headers=hdrs, data=data, method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise FetchError(f"response too large: {_redact(url)}")
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(min(120, (2 ** attempt) * (10 if e.code == 429 else 2)))
                continue
            raise FetchError(f"HTTP {e.code}: {_redact(url)}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise FetchError(f"{type(e).__name__}: {_redact(url)}") from None
    raise FetchError(f"no response: {_redact(url)}")


def get_text(url: str, encoding: str = "utf-8", **kw):
    data = get(url, **kw)
    return None if data is None else data.decode(encoding, errors="replace")


def get_json(url: str, **kw):
    data = get(url, **kw)
    return None if data is None else json.loads(data)
