"""Tokenizing and stemming. Shared by the indexer and the query parser on purpose:
a query only matches if it is analyzed exactly the way the documents were."""

from __future__ import annotations

import re
import unicodedata

# Letters and digits from any script (\w minus the underscore). Python's \w skips
# combining marks, which would chop "नमस्ते" or a decomposed "é" into pieces, so the
# common mark blocks (Latin diacritics, Devanagari, Thai) are allowed inside a word.
_MARKS = (
    "\u0300-\u036f"  # Latin and general diacritics
    "\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963"  # Devanagari
    "\u0e31\u0e34-\u0e3a\u0e47-\u0e4e"  # Thai
)
_WORD = re.compile(rf"[^\W_](?:[^\W_]|[{_MARKS}])*")

_STOPWORD_LIST = (
    "a an and are as at be but by for from has have he her his i if in into is it its "
    "me my no not of on or our she so than that the their them then there these they this "
    "to was we were what when which who will with you your"
)
STOPWORDS = frozenset(_STOPWORD_LIST.split())

_VOWELS = set("aeiouy")


def _fold(word: str) -> str:
    """Casefold, and strip accents only when that leaves plain ASCII.

    The ASCII guard keeps scripts such as Devanagari intact, where combining
    marks are part of the letters, not decoration.
    """
    word = unicodedata.normalize("NFKC", word).casefold()
    decomposed = unicodedata.normalize("NFKD", word)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped if stripped.isascii() else word


def stem(word: str) -> str:
    """A small suffix stripper. Not full Porter: it only needs to be consistent.

    "indexes", "indexing", "indexed" and "index" all map to "index".
    """
    if not word.isascii() or len(word) <= 3:
        return word
    w = word
    if w.endswith("sses"):
        w = w[:-2]
    elif w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]

    for suffix in ("ingly", "edly", "ing", "ed", "ly"):
        if w.endswith(suffix):
            root = w[: -len(suffix)]
            if len(root) >= 3 and any(c in _VOWELS for c in root):
                w = root
                # "running" -> "runn" -> "run", but keep "fall", "pass", "buzz"
                if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":
                    w = w[:-1]
            break

    if w.endswith("e") and len(w) > 3:
        w = w[:-1]
    return w


def normalize(word: str) -> str | None:
    """Fold, drop stopwords, stem. Returns None for a stopword."""
    folded = _fold(word)
    if folded in STOPWORDS:
        return None
    return stem(folded)


def analyze(text: str) -> list[tuple[str, int]]:
    """Return (term, position) pairs.

    Positions count every word, stopwords included, so that a phrase such as
    "state of the art" still lines up while "of" and "the" stay out of the index.
    """
    out: list[tuple[str, int]] = []
    for pos, match in enumerate(_WORD.finditer(text)):
        term = normalize(match.group())
        if term:
            out.append((term, pos))
    return out


def words(text: str) -> list[str]:
    """Plain folded words, no stemming or stopword removal (used for content hashing)."""
    return [_fold(m.group()) for m in _WORD.finditer(text)]


def word_spans(text: str) -> list[tuple[int, int]]:
    """Character spans of every word, in the same order analyze() counts positions."""
    return [m.span() for m in _WORD.finditer(text)]
