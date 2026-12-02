"""On-disk inverted index backed by SQLite.

Why SQLite and not a JSON/pickle file per shard: it gives atomic, crash-safe
incremental updates (re-crawling one page rewrites only that page's postings),
indexed lookups by term without loading everything into memory, and it ships
in the standard library. The cost is that postings are rows rather than a
tightly packed list, which docs/design.md discusses.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .text import analyze

# Fields are indexed separately so ranking can weight them differently.
BODY, TITLE, ANCHOR = 0, 1, 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    id           INTEGER PRIMARY KEY,
    url          TEXT NOT NULL UNIQUE,
    title        TEXT NOT NULL DEFAULT '',
    body         TEXT NOT NULL,
    length       INTEGER NOT NULL,
    content_hash TEXT,
    simhash      INTEGER,
    crawled_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS docs_hash ON docs(content_hash);
CREATE TABLE IF NOT EXISTS postings (
    term      TEXT NOT NULL,
    doc_id    INTEGER NOT NULL,
    field     INTEGER NOT NULL,
    tf        INTEGER NOT NULL,
    positions TEXT NOT NULL,
    PRIMARY KEY (term, doc_id, field)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS postings_doc ON postings(doc_id);
CREATE TABLE IF NOT EXISTS anchors (
    target TEXT NOT NULL,
    source TEXT NOT NULL,
    text   TEXT NOT NULL,
    PRIMARY KEY (target, source)
);
"""


@dataclass(frozen=True)
class Posting:
    doc_id: int
    field: int
    tf: int
    positions: tuple[int, ...]


@dataclass(frozen=True)
class Doc:
    id: int
    url: str
    title: str
    body: str
    length: int


class Index:
    def __init__(self, path: str | os.PathLike[str] = ":memory:") -> None:
        self.path = str(path)
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(_SCHEMA)

    # -- writing ---------------------------------------------------------

    def add_document(
        self,
        url: str,
        title: str,
        body: str,
        content_hash: str | None = None,
        simhash: int | None = None,
    ) -> int:
        """Insert or replace a page. Re-adding a URL swaps its postings in place."""
        body_terms = analyze(body)
        row = self.db.execute("SELECT id FROM docs WHERE url = ?", (url,)).fetchone()
        # SQLite integers are signed 64-bit; keep the fingerprint inside that range.
        sim = None if simhash is None else simhash - (1 << 63)
        if row:
            doc_id = row[0]
            self.db.execute(
                "UPDATE docs SET title=?, body=?, length=?, content_hash=?, simhash=?,"
                " crawled_at=? WHERE id=?",
                (title, body, len(body_terms), content_hash, sim, time.time(), doc_id),
            )
            self.db.execute("DELETE FROM postings WHERE doc_id = ?", (doc_id,))
        else:
            cur = self.db.execute(
                "INSERT INTO docs(url, title, body, length, content_hash, simhash, crawled_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (url, title, body, len(body_terms), content_hash, sim, time.time()),
            )
            doc_id = cur.lastrowid
        self._write_postings(doc_id, BODY, body_terms)
        self._write_postings(doc_id, TITLE, analyze(title))
        self._write_postings(doc_id, ANCHOR, analyze(self._anchor_text(url)))
        return doc_id

    def add_anchors(self, source: str, links: Iterable[tuple[str, str]]) -> None:
        """Record anchor text of links found on ``source``; refresh targets already indexed."""
        touched: set[str] = set()
        for target, text in links:
            text = text.strip()
            if not text or target == source:
                continue
            self.db.execute(
                "INSERT INTO anchors(target, source, text) VALUES (?,?,?)"
                " ON CONFLICT(target, source) DO UPDATE SET text = excluded.text",
                (target, source, text),
            )
            touched.add(target)
        for target in touched:
            row = self.db.execute("SELECT id FROM docs WHERE url = ?", (target,)).fetchone()
            if row:
                self.db.execute(
                    "DELETE FROM postings WHERE doc_id = ? AND field = ?", (row[0], ANCHOR)
                )
                self._write_postings(row[0], ANCHOR, analyze(self._anchor_text(target)))

    def _anchor_text(self, url: str) -> str:
        rows = self.db.execute("SELECT text FROM anchors WHERE target = ?", (url,)).fetchall()
        return " ".join(r[0] for r in rows)

    def _write_postings(self, doc_id: int, field: int, terms: list[tuple[str, int]]) -> None:
        by_term: dict[str, list[int]] = defaultdict(list)
        for term, pos in terms:
            by_term[term].append(pos)
        self.db.executemany(
            "INSERT INTO postings(term, doc_id, field, tf, positions) VALUES (?,?,?,?,?)",
            [(t, doc_id, field, len(p), " ".join(map(str, p))) for t, p in by_term.items()],
        )

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    # -- reading ---------------------------------------------------------

    def postings(self, terms: Iterable[str]) -> dict[str, list[Posting]]:
        out: dict[str, list[Posting]] = {}
        for term in set(terms):
            rows = self.db.execute(
                "SELECT doc_id, field, tf, positions FROM postings WHERE term = ?", (term,)
            )
            out[term] = [
                Posting(d, f, tf, tuple(int(x) for x in pos.split())) for d, f, tf, pos in rows
            ]
        return out

    def corpus_stats(self) -> tuple[int, float]:
        """(number of documents, average body length in tokens)."""
        n, avg = self.db.execute("SELECT COUNT(*), AVG(length) FROM docs").fetchone()
        return n, float(avg or 0.0)

    def docs(self, ids: Iterable[int]) -> dict[int, Doc]:
        ids = list(ids)
        out: dict[int, Doc] = {}
        for i in range(0, len(ids), 500):  # stay well under SQLite's variable limit
            chunk = ids[i : i + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.db.execute(
                f"SELECT id, url, title, body, length FROM docs WHERE id IN ({marks})", chunk
            ):
                out[row[0]] = Doc(*row)
        return out

    def doc_by_url(self, url: str) -> Doc | None:
        row = self.db.execute(
            "SELECT id, url, title, body, length FROM docs WHERE url = ?", (url,)
        ).fetchone()
        return Doc(*row) if row else None

    def fingerprints(self) -> Iterator[tuple[str, str, int | None]]:
        for url, chash, sim in self.db.execute(
            "SELECT url, content_hash, simhash FROM docs WHERE content_hash IS NOT NULL"
        ):
            yield url, chash, None if sim is None else sim + (1 << 63)

    def stats(self) -> dict[str, int | float]:
        docs, avg = self.corpus_stats()
        terms = self.db.execute("SELECT COUNT(DISTINCT term) FROM postings").fetchone()[0]
        postings = self.db.execute("SELECT COUNT(*) FROM postings").fetchone()[0]
        on_disk = self.path != ":memory:" and os.path.exists(self.path)
        size = os.path.getsize(self.path) if on_disk else 0
        return {
            "documents": docs,
            "terms": terms,
            "postings": postings,
            "avg_doc_length": round(avg, 2),
            "db_bytes": size,
        }
