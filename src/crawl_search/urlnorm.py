"""URL normalization, so the same page is never queued twice under different spellings."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_url(url: str, base: str | None = None) -> str | None:
    """Return a canonical absolute http(s) URL, or None if it is not crawlable.

    Rules: resolve against ``base``, lowercase scheme and host, drop default
    ports and the fragment, sort query parameters, and give an empty path "/".
    """
    url = url.strip()
    if not url:
        return None
    try:
        raw = urlsplit(url)
        if raw.scheme.lower() in _DEFAULT_PORTS and not raw.netloc:
            return None  # "http://" alone; urljoin would quietly resolve it to the base
        absolute = urljoin(base, url) if base else url
        parts = urlsplit(absolute)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None

    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return None

    host = host.lower()
    if ":" in host:  # bare IPv6 literal needs brackets again
        host = f"[{host}]"
    netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"

    # keep_blank_values so "?a=" and "?a" stay distinct from "no query"
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, query, ""))


def host_of(url: str) -> str:
    """Host (with port if non-default) of an already-normalized URL."""
    return urlsplit(url).netloc
