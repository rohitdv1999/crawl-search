"""Duplicate detection: exact (hash of normalized text) and near (SimHash)."""

from __future__ import annotations

import hashlib
from collections import Counter

from .text import words


def content_hash(text: str) -> str:
    """Hash of the text with case and whitespace/punctuation differences removed."""
    return hashlib.sha256(" ".join(words(text)).encode("utf-8")).hexdigest()


def simhash(text: str, bits: int = 64) -> int:
    """Charikar SimHash over word frequencies.

    Each distinct word votes on every bit with weight equal to its count; the
    sign of the total decides the bit. Similar texts share most votes, so their
    fingerprints differ in only a few bits.
    """
    counts = Counter(words(text))
    if not counts:
        return 0
    votes = [0] * bits
    for word, weight in counts.items():
        raw = hashlib.blake2b(word.encode(), digest_size=bits // 8).digest()
        digest = int.from_bytes(raw, "big")
        for i in range(bits):
            votes[i] += weight if (digest >> i) & 1 else -weight
    return sum(1 << i for i, v in enumerate(votes) if v > 0)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


class Deduper:
    """Remembers fingerprints of pages already kept.

    ``check`` returns (kind, url_of_original) where kind is "exact", "near" or
    None. The near-duplicate scan is linear in the number of kept pages; see
    docs/design.md for the banded-index version needed at scale.
    """

    def __init__(self, near_distance: int | None = 3) -> None:
        self.near_distance = near_distance
        self._exact: dict[str, str] = {}
        self._sims: list[tuple[int, str]] = []

    def load(self, rows) -> None:
        """Seed from (url, content_hash, simhash) rows already in the index."""
        for url, chash, sim in rows:
            self._exact.setdefault(chash, url)
            if sim is not None:
                self._sims.append((sim, url))

    def check(self, url: str, chash: str, sim: int) -> tuple[str | None, str | None]:
        original = self._exact.get(chash)
        if original is not None:
            return "exact", original
        if self.near_distance is not None and sim:
            for other_sim, other_url in self._sims:
                if other_url != url and hamming(sim, other_sim) <= self.near_distance:
                    return "near", other_url
        return None, None

    def add(self, url: str, chash: str, sim: int) -> None:
        self._exact.setdefault(chash, url)
        self._sims = [(s, u) for s, u in self._sims if u != url]
        self._sims.append((sim, url))
