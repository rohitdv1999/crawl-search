"""The crawl loop: a bounded pool of workers pulling from the frontier."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import aiohttp

from .dedupe import Deduper, content_hash, simhash
from .fetcher import Fetcher
from .frontier import Frontier, Item
from .index import Index
from .parser import parse_html
from .robots import RobotsCache
from .urlnorm import host_of, normalize_url

log = logging.getLogger("crawl_search")


@dataclass
class CrawlConfig:
    max_pages: int = 100
    max_depth: int = 3
    workers: int = 8
    per_host: int = 2
    delay: float = 0.5  # seconds between requests to one host
    timeout: float = 10.0
    retries: int = 2
    backoff: float = 0.5
    respect_robots: bool = True
    same_host_only: bool = True  # stay on the seed hosts
    near_distance: int | None = 3  # SimHash Hamming radius; None disables near-dup checks
    user_agent: str = "crawl-search/0.1"


@dataclass
class CrawlStats:
    fetched: int = 0
    indexed: int = 0
    unchanged: int = 0
    duplicates: int = 0
    near_duplicates: int = 0
    robots_blocked: int = 0
    skipped_non_html: int = 0
    noindex: int = 0
    errors: int = 0
    elapsed: float = 0.0


class Crawler:
    def __init__(self, index: Index, config: CrawlConfig | None = None) -> None:
        self.index = index
        self.config = config or CrawlConfig()
        self.stats = CrawlStats()
        self.visited: list[str] = []  # URLs indexed or inspected, in fetch order
        self._deduper = Deduper(self.config.near_distance)
        self._deduper.load(index.fingerprints())  # resume: known pages count as duplicates
        self._seed_hosts: set[str] = set()

    async def crawl(self, seeds: list[str]) -> CrawlStats:
        cfg = self.config
        started = time.monotonic()
        frontier = Frontier(cfg.max_pages, cfg.delay, cfg.per_host)
        for seed in seeds:
            url = normalize_url(seed)
            if url:
                self._seed_hosts.add(host_of(url))
                frontier.add(url, 0)

        headers = {"User-Agent": cfg.user_agent, "Accept": "text/html,*/*;q=0.5"}
        connector = aiohttp.TCPConnector(limit=cfg.workers * 2)
        async with aiohttp.ClientSession(headers=headers, connector=connector) as session:
            fetcher = Fetcher(session, cfg.timeout, cfg.retries, cfg.backoff)
            robots = RobotsCache(fetcher, cfg.user_agent)
            workers = [
                asyncio.create_task(self._worker(frontier, fetcher, robots))
                for _ in range(cfg.workers)
            ]
            await asyncio.gather(*workers)

        self.index.commit()
        self.stats.elapsed = round(time.monotonic() - started, 3)
        return self.stats

    async def _worker(self, frontier: Frontier, fetcher: Fetcher, robots: RobotsCache) -> None:
        while (item := await frontier.get()) is not None:
            refund = False
            try:
                refund = await self._process(item, frontier, fetcher, robots)
            except Exception:  # one bad page must not kill the pool
                log.exception("failed processing %s", item.url)
                self.stats.errors += 1
            finally:
                await frontier.done(item, refund=refund)

    async def _process(
        self, item: Item, frontier: Frontier, fetcher: Fetcher, robots: RobotsCache
    ) -> bool:
        """Handle one URL. Returns True when the page budget should be refunded."""
        cfg, stats = self.config, self.stats
        if cfg.respect_robots:
            if not await robots.allowed(item.url):
                stats.robots_blocked += 1
                return True
            crawl_delay = await robots.crawl_delay(item.url)
            if crawl_delay:
                frontier.set_delay(item.host, crawl_delay)

        result = await fetcher.fetch(item.url)
        stats.fetched += 1
        if result.error or not result.ok:
            stats.errors += 1
            log.info("fetch failed %s (%s)", item.url, result.error or result.status)
            return False
        if result.content_type not in ("text/html", "application/xhtml+xml", ""):
            stats.skipped_non_html += 1
            return False

        final = normalize_url(result.final_url) or item.url
        if final != item.url:
            frontier.mark_seen(final)  # a redirect target is the same page, don't queue it again

        page = parse_html(result.text, final)
        if page.noindex:
            stats.noindex += 1
        else:
            self._index_page(final, page)
        self.visited.append(final)

        if not page.nofollow and item.depth < cfg.max_depth:
            for link, _anchor in page.links:
                if cfg.same_host_only and host_of(link) not in self._seed_hosts:
                    continue
                frontier.add(link, item.depth + 1)
        return False

    def _index_page(self, url: str, page) -> None:
        stats = self.stats
        chash = content_hash(page.text)
        sim = simhash(page.text)
        kind, original = self._deduper.check(url, chash, sim)
        if kind == "exact" and original == url:
            stats.unchanged += 1  # same URL, same content as last crawl
        elif kind == "exact":
            stats.duplicates += 1
            log.info("duplicate of %s: %s", original, url)
        elif kind == "near":
            stats.near_duplicates += 1
            log.info("near-duplicate of %s: %s", original, url)
        else:
            self.index.add_document(url, page.title, page.text, chash, sim)
            self._deduper.add(url, chash, sim)
            stats.indexed += 1
        # Anchor text points at the target whether or not this page was a duplicate.
        self.index.add_anchors(url, page.links)
        if stats.indexed % 50 == 0:
            self.index.commit()
