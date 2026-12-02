import pytest

from crawl_search.crawler import CrawlConfig, Crawler
from crawl_search.index import Index
from crawl_search.ranking import Searcher


def config(**overrides) -> CrawlConfig:
    base = dict(max_pages=50, max_depth=5, workers=4, delay=0.01, timeout=0.6, retries=0)
    base.update(overrides)
    return CrawlConfig(**base)


async def crawl(site, **overrides):
    index = Index()
    crawler = Crawler(index, config(**overrides))
    stats = await crawler.crawl([site.url("/")])
    return index, crawler, stats


def indexed_paths(index: Index, site) -> set[str]:
    rows = index.db.execute("SELECT url FROM docs").fetchall()
    return {url.removeprefix(site.base) for (url,) in rows}


async def test_full_crawl(site):
    index, crawler, stats = await crawl(site)
    paths = indexed_paths(index, site)

    assert {"/python.html", "/docs/guide.html", "/chain/1.html", "/chain/3.html"} <= paths
    # two pairs share their text, and only one of each pair is kept:
    # about.html / dup.html, and "/" / "/index.html" (the same file under two URLs)
    assert len(paths & {"/about.html", "/dup.html"}) == 1
    assert len(paths & {"/", "/index.html"}) == 1
    assert stats.duplicates == 2

    # robots.txt: fetched, obeyed, and the budget was not spent on the blocked URL
    assert "/robots.txt" in site.paths()
    assert "/private/secret.html" not in site.paths()
    assert stats.robots_blocked == 1

    # the slow page timed out and was counted, not retried (retries=0)
    assert site.paths().count("/slow.html") == 1
    assert "/slow.html" not in paths
    assert stats.errors == 1

    # noindex: visited but not indexed, and its links were not followed
    assert "/noindex.html" in site.paths() and "/noindex.html" not in paths
    assert "/hidden-target.html" not in site.paths()
    assert stats.noindex == 1

    # fragment variants of one URL are fetched once
    assert site.paths().count("/about.html") + site.paths().count("/dup.html") == 2
    assert site.paths().count("/about.html") <= 1

    # script text never reaches the index
    assert Searcher(index).search("zzzscriptword").total == 0


async def test_search_after_crawl(site):
    index, _, _ = await crawl(site)
    s = Searcher(index)
    top = s.search("asyncio coroutines")
    assert top.hits[0].url == site.url("/python.html")
    assert "<mark>" in top.hits[0].snippet
    # anchor text from the home page ("Ranking guide") points at the guide
    assert s.search("ranking").hits[0].url == site.url("/docs/guide.html")
    assert s.search('"inverse document frequency"').hits[0].url == site.url("/docs/guide.html")
    assert s.search("quokkaquokka").total == 0


async def test_max_depth(site):
    index, _, _ = await crawl(site, max_depth=1)
    paths = indexed_paths(index, site)
    assert "/chain/1.html" in paths
    assert "/chain/2.html" not in paths


async def test_max_pages(site):
    _, crawler, stats = await crawl(site, max_pages=3)
    assert stats.fetched == 3
    assert len(crawler.visited) <= 3


async def test_politeness_delay_between_requests(site):
    # four workers and four slots per host: only the delay can space requests out
    await crawl(site, max_pages=4, delay=0.25, per_host=4, timeout=2)
    times = [t for t, p in site.requests if p != "/robots.txt"]
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert len(times) == 4
    assert min(gaps) >= 0.2


async def test_ignore_robots(site):
    await crawl(site, respect_robots=False)
    assert "/private/secret.html" in site.paths()
    assert "/robots.txt" not in site.paths()


async def test_recrawl_is_incremental(site):
    index = Index()
    first = await Crawler(index, config()).crawl([site.url("/")])
    docs_after_first = index.stats()["documents"]
    second = await Crawler(index, config()).crawl([site.url("/")])
    assert first.indexed == docs_after_first
    assert second.indexed == 0
    assert second.unchanged == docs_after_first
    assert index.stats()["documents"] == docs_after_first


@pytest.mark.parametrize("seed", ["not a url", "ftp://example.com/"])
async def test_bad_seeds_are_ignored(seed):
    stats = await Crawler(Index(), config()).crawl([seed])
    assert stats.fetched == 0
