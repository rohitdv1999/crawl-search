"""Query parsing, BM25 scoring, phrase matching and snippets."""

from __future__ import annotations

import html
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field

from .index import ANCHOR, BODY, TITLE, Index, Posting
from .text import analyze, normalize, word_spans

_QUERY_TOKEN = re.compile(r'"([^"]*)"|(\S+)')


@dataclass
class Query:
    terms: list[str] = field(default_factory=list)  # every scoring term, deduplicated
    phrases: list[list[tuple[str, int]]] = field(default_factory=list)  # (term, offset)


def parse_query(text: str) -> Query:
    """Split a query into free terms and "quoted phrases".

    Phrase offsets keep the gaps left by stopwords, so "state of the art" only
    matches when the surviving words sit at the same distance in the document.
    """
    q = Query()
    seen: set[str] = set()

    def add(term: str) -> None:
        if term not in seen:
            seen.add(term)
            q.terms.append(term)

    for m in _QUERY_TOKEN.finditer(text):
        quoted, bare = m.group(1), m.group(2)
        pairs = analyze(quoted if quoted is not None else bare)
        if quoted is not None and pairs:
            base = pairs[0][1]
            q.phrases.append([(t, p - base) for t, p in pairs])
        for term, _ in pairs:
            add(term)
    return q


@dataclass
class Hit:
    url: str
    title: str
    score: float
    snippet: str


@dataclass
class SearchResult:
    query: str
    total: int
    page: int
    per_page: int
    took_ms: float
    hits: list[Hit]


def _phrase_in(positions_by_term: dict[str, set[int]], phrase: list[tuple[str, int]]) -> bool:
    first_term, first_off = phrase[0]
    for start in positions_by_term.get(first_term, ()):
        if all(
            start + (off - first_off) in positions_by_term.get(term, ()) for term, off in phrase[1:]
        ):
            return True
    return False


class Searcher:
    """BM25 with small additive boosts for title and anchor text.

    Defaults k1=1.2, b=0.75 (the common Lucene/Elasticsearch values); see
    docs/design.md for why.
    """

    def __init__(
        self,
        index: Index,
        k1: float = 1.2,
        b: float = 0.75,
        title_boost: float = 2.0,
        anchor_boost: float = 1.0,
    ) -> None:
        self.index = index
        self.k1, self.b = k1, b
        self.title_boost, self.anchor_boost = title_boost, anchor_boost

    def search(
        self,
        text: str,
        page: int = 1,
        per_page: int = 10,
        snippet_words: int = 30,
        markers: tuple[str, str] = ("<mark>", "</mark>"),
        escape: bool = True,
    ) -> SearchResult:
        started = time.perf_counter()
        page, per_page = max(page, 1), max(per_page, 1)
        query = parse_query(text)
        ranked = self._rank(query)
        start = (page - 1) * per_page
        chosen = ranked[start : start + per_page]
        docs = self.index.docs(d for d, _ in chosen)
        wanted = set(query.terms)
        hits = []
        for doc_id, score in chosen:
            doc = docs[doc_id]
            snippet = make_snippet(doc.body or doc.title, wanted, snippet_words, markers, escape)
            hits.append(Hit(doc.url, doc.title, round(score, 4), snippet))
        return SearchResult(
            text,
            len(ranked),
            page,
            per_page,
            round((time.perf_counter() - started) * 1000, 2),
            hits,
        )

    def _rank(self, query: Query) -> list[tuple[int, float]]:
        if not query.terms:
            return []
        n_docs, avgdl = self.index.corpus_stats()
        if n_docs == 0:
            return []
        postings = self.index.postings(query.terms)

        # per doc: field -> term -> Posting, only for docs we might return
        by_doc: dict[int, dict[int, dict[str, Posting]]] = defaultdict(lambda: defaultdict(dict))
        df: dict[str, int] = {}
        for term, plist in postings.items():
            df[term] = len({p.doc_id for p in plist})
            for p in plist:
                by_doc[p.doc_id][p.field][term] = p

        candidates = set(by_doc)
        for phrase in query.phrases:
            candidates = {d for d in candidates if self._matches_phrase(by_doc[d], phrase)}
        if not candidates:
            return []

        lengths = {d: doc.length for d, doc in self.index.docs(candidates).items()}
        scored: list[tuple[int, float]] = []
        for doc_id in candidates:
            norm = 1 - self.b + self.b * lengths[doc_id] / (avgdl or 1.0)
            total = 0.0
            for term in query.terms:
                if term not in df:
                    continue
                idf = math.log(1 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
                fields = by_doc[doc_id]
                body = fields.get(BODY, {}).get(term)
                if body:
                    total += idf * body.tf * (self.k1 + 1) / (body.tf + self.k1 * norm)
                # short fields: saturate tf but skip length normalization
                for fld, boost in ((TITLE, self.title_boost), (ANCHOR, self.anchor_boost)):
                    p = fields.get(fld, {}).get(term)
                    if p:
                        total += boost * idf * p.tf * (self.k1 + 1) / (p.tf + self.k1)
            scored.append((doc_id, total))
        scored.sort(key=lambda item: (-item[1], item[0]))
        return scored

    @staticmethod
    def _matches_phrase(fields: dict[int, dict[str, Posting]], phrase) -> bool:
        # a phrase only counts if all its words sit in the same field
        for fld in (BODY, TITLE):
            per_term = fields.get(fld, {})
            if all(t in per_term for t, _ in phrase):
                positions = {t: set(per_term[t].positions) for t, _ in phrase}
                if _phrase_in(positions, phrase):
                    return True
        return False


def make_snippet(
    text: str,
    terms: set[str],
    width: int = 30,
    markers: tuple[str, str] = ("<mark>", "</mark>"),
    escape: bool = True,
) -> str:
    """Pick the ``width``-word window with the most query-term hits and highlight them."""
    spans = word_spans(text)
    if not spans:
        return ""
    is_hit = [normalize(text[a:b]) in terms for a, b in spans]
    window = min(width, len(spans))

    best_start = 0
    count = best_count = sum(is_hit[:window])
    for i in range(1, len(spans) - window + 1):
        count += is_hit[i + window - 1] - is_hit[i - 1]
        if count > best_count:
            best_start, best_count = i, count

    lo, hi = best_start, best_start + window
    opener, closer = markers
    prep = html.escape if escape else (lambda s: s)
    out: list[str] = []
    cursor = spans[lo][0]
    for i in range(lo, hi):
        a, b = spans[i]
        out.append(prep(text[cursor:a]))
        word = prep(text[a:b])
        out.append(f"{opener}{word}{closer}" if is_hit[i] else word)
        cursor = b
    snippet = "".join(out)
    return ("… " if lo > 0 else "") + snippet + (" …" if hi < len(spans) else "")
