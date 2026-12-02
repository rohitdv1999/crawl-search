# Design notes

## Pipeline

1. **Frontier** holds normalized URLs, one queue per host. It decides *when* a
   URL may be fetched; workers only ask for the next one.
2. **Workers** (a fixed number of asyncio tasks) check `robots.txt`, fetch,
   parse, dedupe, index, and push discovered links back to the frontier.
3. **Index** is a SQLite file with three tables: `docs`, `postings` and
   `anchors`.
4. **Searcher** reads postings for the query terms, scores with BM25, applies
   phrase filters, and builds snippets for the page of results being returned.

## Why SQLite for the index

The brief was "SQLite, or a compact file per shard". I chose SQLite.

| | SQLite | JSON/pickle per shard |
|---|---|---|
| Incremental update | one transaction touches one document's rows | rewrite the whole shard |
| Crash safety | atomic commits, WAL | needs write-to-temp-and-rename discipline |
| Query | indexed lookup per term, nothing loaded up front | load the shard, or a separate term dictionary |
| Size | a row per posting, bigger than a packed list | smallest, with delta/varint coding |
| Dependencies | standard library | standard library |

Postings are keyed by `(term, doc_id, field)` in a `WITHOUT ROWID` table, so a
term lookup is one range scan on the primary key. Positions are stored as a
space-separated string per posting. That is not compact, but it is trivially
inspectable, and the bulk of the cost at this scale is the row overhead anyway.
A production index would store delta-encoded varints in a binary blob per term.

Fields (body, title, anchor text) are separate postings so ranking can weight
them differently without re-tokenizing.

## Tokenizing

`text.analyze` is used for both documents and queries, so they cannot drift
apart. Steps: NFKC normalize, casefold, fold accents only when the result is
plain ASCII (so `cafe` finds `café`, but Devanagari is left alone), drop
stopwords, stem.

Positions count every word *including* stopwords. The stopword is not indexed,
but the gap is kept, so `"state of the art"` matches only where "state" and
"art" are three words apart. Two words in the same positions with different
stopwords in between would also match; that is the same trade-off Lucene makes.

The stemmer strips plural and common verb endings (`-ies`, `-s`, `-ing`, `-ed`,
`-ly`) and a trailing `e`. It is not Porter and produces non-words
(`state` becomes `stat`), which is fine: it only has to map related words to the
same string, and it does the same thing at index and query time.

## Ranking

For a document `d` and query term `t`:

```
idf(t)   = ln(1 + (N - df + 0.5) / (df + 0.5))
body(t)  = idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(d) / avgdl))
field(t) = boost * idf * tf * (k1 + 1) / (tf + k1)      # title, anchor
score    = sum over terms of body(t) + field(t)
```

**Why k1 = 1.2, b = 0.75.** These are the long-standing defaults in Lucene and
Elasticsearch, and they come from the TREC experiments that introduced BM25.

- `k1` controls term-frequency saturation. At 1.2 the third occurrence of a
  word adds much less than the first, so keyword stuffing does not win. Higher
  values let repeated words keep paying off; lower values flatten towards "does
  the word appear at all".
- `b` controls length normalization. 0.75 penalizes long documents mostly, but
  not fully: a long page legitimately has more matches than a short one, but not
  proportionally more relevance. `b = 1` would be full normalization, `b = 0`
  none.

The `ln(1 + ...)` form of idf is the non-negative variant, so a term that
appears in more than half the corpus never makes a score go down.

Title and anchor text are short, so they skip length normalization and use
only the saturating tf term. The boosts (2.0 and 1.0) are additive on purpose:
a title match should lift a document, not decide the ranking on its own. This is
a simplified BM25F. Both boosts are constructor arguments to `Searcher`, and
the test suite checks the formula against a hand-computed score.

Ties break on document id, so results are deterministic.

**Phrases** are a filter: a document must contain all quoted words with the
same relative offsets, in the same field. Free terms are OR-ed and contribute to
the score; phrase terms contribute too.

**Snippets** slide a 30-word window over the body and keep the window with the
most query-term hits (O(words)). Matching is done on stems, so `crawling`
highlights for the query `crawl`. Output is HTML-escaped; the CLI swaps the
`<mark>` tags for ANSI bold.

## Politeness

The frontier keeps, per host: a queue, `next_allowed` (a monotonic timestamp),
an in-flight count and a delay.

- `get()` returns a URL only if its host is past `next_allowed` and below the
  per-host concurrency cap. Otherwise it sleeps until the nearest host becomes
  ready or until another worker finishes and notifies it. Workers never poll.
- Handing out a URL sets `next_allowed = now + delay`; finishing a fetch pushes
  it to at least `finish + delay`. So the gap between two requests to one host is
  at least the delay, even with many workers and a high concurrency cap (a test
  asserts this against the server's own request log).
- `Crawl-delay` from `robots.txt` raises the host's delay; it never lowers it.
- Hosts are served round-robin by earliest `next_allowed`, so one large host
  cannot starve the others.
- `robots.txt` is fetched once per origin (an `asyncio.Lock` per origin
  prevents duplicate fetches). 4xx means no rules, so allow. A 5xx or an
  unreachable host means disallow for this run, the cautious reading. A URL
  skipped by robots is refunded to the page budget.

## URL normalization and dedupe

Normalization happens at the edge, before a URL touches the frontier: resolve
relative links, lowercase scheme and host, drop default ports and fragments,
sort the query string, give an empty path `/`. Redirect targets are also marked
as seen.

Content dedupe has two layers:

1. **Exact**: SHA-256 of the page text reduced to casefolded words. Markup,
   whitespace, case and punctuation differences do not matter. This catches
   mirrors, `/index.html` vs `/`, and print views. The same URL with the same
   hash on a re-crawl is counted as "unchanged", not as a duplicate.
2. **Near**: a 64-bit SimHash over word frequencies. Texts that differ by a
   sentence differ by a few bits; a Hamming distance of 3 or less is treated as
   a duplicate. This is on by default and can be turned off, because short pages
   have noisy fingerprints and may be merged when they should not be.

Fingerprints are stored in the `docs` table, so a resumed crawl starts with
everything it already knows.

## Complexity

Let `L` be the tokens in a page, `H` the number of hosts with queued URLs, `N`
the documents indexed, and `P(t)` the postings for term `t`.

| Operation | Cost |
|---|---|
| Normalize a URL | O(length) |
| Frontier `add` | O(1) |
| Frontier `get` | O(H) scan to pick the ready host |
| Parse + tokenize a page | O(L) |
| Index a page | O(L) rows written, plus a delete of the old rows on update |
| Exact dedupe | O(1) hash lookup |
| Near dedupe | O(N) Hamming comparisons per page |
| Query | O(sum of P(t)) to load, O(C log C) to rank C candidates |
| Phrase check | O(positions of the first term) per candidate |
| Snippet | O(words in the body), only for the returned page |

Memory in the crawler is the frontier plus the `seen` set plus fingerprints.
Memory at query time is the postings of the query terms, so a query made only
of very common words is the expensive case (see "at web scale").

## What would change at web scale

- **Frontier**: the in-memory queue and seen-set become a distributed
  structure. Partition by host hash so every host belongs to exactly one
  frontier shard, which keeps politeness local and needs no cross-node
  coordination. Discovered links are published to a topic (Kafka, or SQS FIFO
  grouped by host) keyed by the host; each fetcher consumes only its
  partitions. The seen-set becomes a Bloom filter per shard in front of a
  persistent store.
- **Fetchers**: stateless workers consuming from the frontier, with DNS caching,
  connection pooling per host, and conditional GETs. Raw pages go to object
  storage so parsing and indexing can be redone without refetching.
- **Parsing and indexing**: a separate consumer reads fetched pages from a
  queue, so a slow indexer applies backpressure to its queue instead of to the
  fetchers.
- **Index**: shard by document (each shard indexes a subset of pages and holds a
  full index for them). A query is scattered to every shard, each returns its
  top-k with scores, and a broker merges. Global statistics (`N`, `df`, `avgdl`)
  need to be shared or approximated, or scores from different shards are not
  comparable. Postings become immutable segments (delta-encoded varints, skip
  lists) merged in the background, as in Lucene, instead of mutable rows.
- **Ranking**: top-k with early termination (WAND or block-max WAND) rather
  than scoring every candidate; a second-stage reranker; link-graph signals such
  as PageRank; query-time caching of hot queries.
- **Near-duplicates**: SimHash fingerprints split into bands, with each band
  indexed in a hash table, so a lookup is near-constant instead of linear.
- **Operations**: per-host rate limits in shared storage, re-crawl scheduling by
  observed change rate, dead-letter queues for repeatedly failing URLs, and
  metrics on queue lag per partition.
