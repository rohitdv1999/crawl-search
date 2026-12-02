"""Command line entry point: crawl, search, stats, serve."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .crawler import CrawlConfig, Crawler
from .index import Index
from .ranking import Searcher

BOLD, RESET = "\x1b[1m", "\x1b[0m"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="crawl-search", description=__doc__)
    p.add_argument("--db", default="crawl_search.db", help="index file (default: %(default)s)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("crawl", help="crawl from one or more seed URLs and index the pages")
    c.add_argument("seeds", nargs="+")
    c.add_argument("--max-pages", type=int, default=100)
    c.add_argument("--max-depth", type=int, default=3)
    c.add_argument("--workers", type=int, default=8)
    c.add_argument("--per-host", type=int, default=2, help="concurrent requests per host")
    c.add_argument("--delay", type=float, default=0.5, help="seconds between hits on one host")
    c.add_argument("--timeout", type=float, default=10.0)
    c.add_argument("--retries", type=int, default=2)
    c.add_argument("--ignore-robots", action="store_true")
    c.add_argument("--follow-external", action="store_true", help="leave the seed hosts")
    c.add_argument("--no-near-dup", action="store_true", help="disable SimHash near-duplicates")

    s = sub.add_parser("search", help="query the index")
    s.add_argument("query")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--per-page", type=int, default=10)

    sub.add_parser("stats", help="show index size")

    v = sub.add_parser("serve", help="run the HTTP API")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    return p


def _crawl(args) -> int:
    config = CrawlConfig(
        max_pages=args.max_pages,
        max_depth=args.max_depth,
        workers=args.workers,
        per_host=args.per_host,
        delay=args.delay,
        timeout=args.timeout,
        retries=args.retries,
        respect_robots=not args.ignore_robots,
        same_host_only=not args.follow_external,
        near_distance=None if args.no_near_dup else 3,
    )
    index = Index(args.db)
    try:
        stats = asyncio.run(Crawler(index, config).crawl(args.seeds))
    finally:
        index.close()
    for name, value in vars(stats).items():
        print(f"{name:>18}: {value}")
    return 0


def _search(args) -> int:
    index = Index(args.db)
    try:
        res = Searcher(index).search(
            args.query,
            page=args.page,
            per_page=args.per_page,
            markers=(BOLD, RESET),
            escape=False,
        )
    finally:
        index.close()
    if not res.hits:
        print("no results")
        return 1
    first = (res.page - 1) * res.per_page + 1
    print(f"{res.total} results, showing {first}-{first + len(res.hits) - 1} ({res.took_ms} ms)\n")
    for n, hit in enumerate(res.hits, first):
        print(f"{n:>3}. {hit.title or hit.url}  [{hit.score}]")
        print(f"     {hit.url}")
        print(f"     {hit.snippet}\n")
    return 0


def _stats(args) -> int:
    index = Index(args.db)
    try:
        for key, value in index.stats().items():
            print(f"{key:>16}: {value}")
    finally:
        index.close()
    return 0


def _serve(args) -> int:
    import os

    import uvicorn

    os.environ["CRAWL_SEARCH_DB"] = args.db
    uvicorn.run("crawl_search.api:app", host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )
    handler = {"crawl": _crawl, "search": _search, "stats": _stats, "serve": _serve}
    return handler[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
