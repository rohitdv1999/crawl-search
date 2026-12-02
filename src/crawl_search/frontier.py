"""URL frontier: per-host queues with a politeness delay and a concurrency cap."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from .urlnorm import host_of


@dataclass
class _Host:
    queue: deque[tuple[str, int]] = field(default_factory=deque)
    next_allowed: float = 0.0
    in_flight: int = 0
    delay: float = 0.0


@dataclass(frozen=True)
class Item:
    url: str
    depth: int
    host: str


class Frontier:
    """Breadth-first within each host, round-robin across hosts.

    ``get`` only hands out a URL when its host is past its delay and below its
    concurrency cap, so a worker never has to know about politeness. It returns
    None once nothing is queued and nothing is in flight, or the page budget is
    spent.
    """

    def __init__(
        self,
        max_pages: int,
        delay: float = 0.5,
        per_host: int = 2,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_pages = max_pages
        self.default_delay = delay
        self.per_host = per_host
        self._clock = clock
        self._hosts: dict[str, _Host] = {}
        self._seen: set[str] = set()
        self._issued = 0
        self._in_flight = 0
        self._queued = 0
        self._cond = asyncio.Condition()

    def seen(self, url: str) -> bool:
        return url in self._seen

    def mark_seen(self, url: str) -> None:
        self._seen.add(url)

    def add(self, url: str, depth: int) -> bool:
        """Queue a normalized URL unless it was seen before. Returns True if queued."""
        if url in self._seen:
            return False
        self._seen.add(url)
        host = host_of(url)
        state = self._hosts.setdefault(host, _Host(delay=self.default_delay))
        state.queue.append((url, depth))
        self._queued += 1
        return True

    def set_delay(self, host: str, delay: float) -> None:
        """Raise a host's delay, e.g. to honour Crawl-delay from robots.txt."""
        state = self._hosts.setdefault(host, _Host(delay=self.default_delay))
        state.delay = max(state.delay, delay)

    async def get(self) -> Item | None:
        async with self._cond:
            while True:
                now = self._clock()
                wait: float | None = None
                if self._issued < self.max_pages:
                    pick: tuple[float, str] | None = None
                    for host, st in self._hosts.items():
                        if not st.queue or st.in_flight >= self.per_host:
                            continue
                        if st.next_allowed <= now:
                            if pick is None or st.next_allowed < pick[0]:
                                pick = (st.next_allowed, host)
                        else:
                            remaining = st.next_allowed - now
                            wait = remaining if wait is None else min(wait, remaining)
                    if pick is not None:
                        st = self._hosts[pick[1]]
                        url, depth = st.queue.popleft()
                        st.next_allowed = now + st.delay
                        st.in_flight += 1
                        self._in_flight += 1
                        self._queued -= 1
                        self._issued += 1
                        return Item(url, depth, pick[1])
                finished = self._issued >= self.max_pages or self._queued == 0
                if finished and self._in_flight == 0:
                    self._cond.notify_all()
                    return None
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._cond.wait(), timeout=wait)

    async def done(self, item: Item, refund: bool = False) -> None:
        """Mark a fetch finished. ``refund`` returns the page to the budget (robots skip)."""
        async with self._cond:
            st = self._hosts[item.host]
            st.in_flight -= 1
            self._in_flight -= 1
            st.next_allowed = max(st.next_allowed, self._clock() + st.delay)
            if refund:
                self._issued -= 1
            self._cond.notify_all()
