# crawl-search

An async web crawler and a BM25 inverted-index search engine, in about a
thousand lines of plain Python.

I wanted one small project that touches the whole path from "fetch a page" to
"rank it for a query", with every part readable in an afternoon: a polite
crawler, a persistent positional index, and a ranker that handles phrases and
snippets. It is not trying to replace Elasticsearch. It is trying to show how
the pieces fit, with the trade-offs written down in [docs/design.md](docs/design.md).

## Architecture

```mermaid
flowchart LR
    seeds([seed URLs]) --> F[Frontier<br/>per-host queues<br/>delay + concurrency cap]
    F --> W[Worker pool<br/>asyncio tasks]
    W --> R{robots.txt<br/>allowed?}
    R -- no --> F
    R -- yes --> H[Fetcher<br/>timeout, retry, backoff<br/>TTL/LRU cache]
    H --> P[HTML parser<br/>title, text, links]
    P --> D{Dedupe<br/>hash + SimHash}
    D -- new --> I[(SQLite index<br/>docs, postings,<br/>anchors)]
    D -- duplicate --> X([dropped])
    P -- normalized links --> F
    I --> S[Searcher<br/>BM25 + boosts<br/>phrases, snippets]
    S --> CLI[CLI]
    S --> API[FastAPI<br/>/search /stats]
```

## Features

- **Crawler**: bounded asyncio worker pool; per-host politeness delay and
  concurrency limit; `robots.txt` via `urllib.robotparser` (including
  `Crawl-delay`); max depth and max pages; `<meta name="robots">` noindex and
  nofollow; retries with exponential backoff; request timeouts; a small LRU
  cache with TTL.
- **URL normalization**: lowercase host, default ports and fragments dropped,
  query parameters sorted, relative links resolved.
- **Deduplication**: exact (SHA-256 of case- and whitespace-normalized text)
  and optional near-duplicate detection with a 64-bit SimHash.
- **Indexer**: unicode-aware tokenizer, accent folding, stopwords, a small
  suffix stemmer, positional postings in SQLite, incremental re-indexing
  (re-crawling a page rewrites only that page).
- **Ranking**: BM25 (k1=1.2, b=0.75) with additive title and anchor-text boosts;
  `"exact phrase"` queries using stored positions; highlighted snippets;
  pagination.
- **Interfaces**: a CLI and a FastAPI app.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# crawl (stays on the seed's host by default; be gentle with real sites)
crawl-search crawl https://example.com --max-pages 50 --max-depth 2 --delay 1

# search
crawl-search search "example domain"
crawl-search search '"illustrative examples"' --page 1 --per-page 5

crawl-search stats
crawl-search serve --port 8000
```

The index lives in `crawl_search.db` in the current directory; use
`--db PATH` (before the subcommand) to change it. Running `crawl` again against
the same database updates it in place.

Useful `crawl` flags: `--max-pages`, `--max-depth`, `--workers`, `--per-host`,
`--delay`, `--timeout`, `--retries`, `--follow-external`, `--no-near-dup`,
`--ignore-robots` (only for sites you own).

## API

```bash
curl 'http://127.0.0.1:8000/search?q=python+asyncio&page=1&per_page=10'
curl 'http://127.0.0.1:8000/stats'
```

`GET /search` takes `q` (required; wrap phrases in double quotes), `page`
(default 1) and `per_page` (default 10, max 50). It returns:

```json
{
  "query": "python asyncio",
  "total": 1,
  "page": 1,
  "per_page": 10,
  "took_ms": 0.8,
  "hits": [
    {
      "url": "http://example.test/python.html",
      "title": "Python asyncio tutorial",
      "score": 1.2345,
      "snippet": "<mark>Python</mark> <mark>asyncio</mark> tutorial ..."
    }
  ]
}
```

Snippets are HTML-escaped apart from the `<mark>` tags, so they are safe to
render. `GET /stats` returns document, term and posting counts and the size of
the database file.

## Testing

```bash
pytest -q
```

The suite runs in a few seconds and never touches the internet. Crawler tests
start a local aiohttp server that serves the pages in `tests/fixtures/site`:
linked pages, a duplicate page, a `robots.txt` disallow, a `noindex` page, a
chain for depth limits, and a page that never answers (for the timeout path).
Unit tests cover URL normalization, the tokenizer and stemmer, BM25 ordering on
a tiny corpus (including a check against the formula), phrase search, dedupe,
snippets, pagination, the API and the CLI.

## Limitations and next steps

- Single process, single SQLite file. Sharding and a distributed frontier are
  discussed in the design doc.
- The near-duplicate check is a linear scan over stored fingerprints.
- The stemmer is a simple suffix stripper, English only. CJK text is indexed as
  whole runs of characters, with no word segmentation.
- No JavaScript rendering: pages that build their content in the browser look
  empty to the crawler.
- No link-based ranking (PageRank). Anchor text is used, link structure is not.
- Query language is deliberately small: free terms are OR-ed and scored,
  quoted phrases are required. No field filters, no negation.
- Re-crawls always refetch; conditional requests (`ETag`, `If-Modified-Since`)
  would save bandwidth.

## License

MIT, see [LICENSE](LICENSE).
