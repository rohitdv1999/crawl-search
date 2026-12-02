"""robots.txt handling on top of urllib.robotparser, fetched once per origin."""

from __future__ import annotations

import asyncio
from urllib.robotparser import RobotFileParser

from .fetcher import Fetcher
from .urlnorm import host_of


class _AllowAll:
    def can_fetch(self, *_):
        return True

    def crawl_delay(self, *_):
        return None


class _DenyAll(_AllowAll):
    def can_fetch(self, *_):
        return False


class RobotsCache:
    def __init__(self, fetcher: Fetcher, user_agent: str) -> None:
        self.fetcher = fetcher
        self.user_agent = user_agent
        self._rules: dict[str, object] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _load(self, url: str):
        scheme = url.split("://", 1)[0]
        result = await self.fetcher.fetch(f"{scheme}://{host_of(url)}/robots.txt")
        if result.ok:
            parser = RobotFileParser()
            parser.parse(result.text.splitlines())
            return parser
        # 4xx (no robots.txt) means everything is allowed. A server error or an
        # unreachable host gets the cautious answer for this run.
        if 400 <= result.status < 500:
            return _AllowAll()
        return _DenyAll()

    async def _rules_for(self, url: str):
        origin = url.split("://", 1)[0] + "://" + host_of(url)
        if origin not in self._rules:
            lock = self._locks.setdefault(origin, asyncio.Lock())
            async with lock:  # one robots.txt request per origin, however many workers ask
                if origin not in self._rules:
                    self._rules[origin] = await self._load(url)
        return self._rules[origin]

    async def allowed(self, url: str) -> bool:
        return (await self._rules_for(url)).can_fetch(self.user_agent, url)

    async def crawl_delay(self, url: str) -> float | None:
        delay = (await self._rules_for(url)).crawl_delay(self.user_agent)
        return float(delay) if delay is not None else None
