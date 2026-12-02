"""HTTP fetching with timeouts, retries with backoff, and a small response cache."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import aiohttp

from .cache import TTLCache

RETRY_STATUS = {429, 500, 502, 503, 504}


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int
    content_type: str = ""
    text: str = ""
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300


class Fetcher:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        timeout: float = 10.0,
        retries: int = 2,
        backoff: float = 0.5,
        max_bytes: int = 2_000_000,
        cache: TTLCache[FetchResult] | None = None,
    ) -> None:
        self.session = session
        self.timeout = aiohttp.ClientTimeout(total=timeout)
        self.retries = retries
        self.backoff = backoff
        self.max_bytes = max_bytes
        self.cache = cache if cache is not None else TTLCache(maxsize=128, ttl=300)

    async def fetch(self, url: str) -> FetchResult:
        cached = self.cache.get(url)
        if cached is not None:
            return cached

        result = FetchResult(url, url, 0, error="not attempted")
        for attempt in range(self.retries + 1):
            if attempt:
                await asyncio.sleep(self.backoff * 2 ** (attempt - 1))  # 0.5s, 1s, 2s...
            result = await self._once(url)
            transient = result.error is not None or result.status in RETRY_STATUS
            if not transient:
                break
        if result.ok:
            self.cache.put(url, result)
        return result

    async def _once(self, url: str) -> FetchResult:
        try:
            async with self.session.get(url, timeout=self.timeout) as resp:
                ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                final = str(resp.url)
                if not (ctype.startswith("text/") or "xml" in ctype or ctype == ""):
                    return FetchResult(url, final, resp.status, ctype)
                raw = await self._read_capped(resp)
                text = raw.decode(resp.charset or "utf-8", errors="replace")
                return FetchResult(url, final, resp.status, ctype, text)
        except (TimeoutError, aiohttp.ClientError, UnicodeError) as exc:
            return FetchResult(url, url, 0, error=type(exc).__name__)

    async def _read_capped(self, resp: aiohttp.ClientResponse) -> bytes:
        # StreamReader.read(n) may return less than n, so loop until the cap or EOF
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.content.iter_chunked(64 * 1024):
            chunks.append(chunk)
            size += len(chunk)
            if size >= self.max_bytes:
                break
        return b"".join(chunks)[: self.max_bytes]
