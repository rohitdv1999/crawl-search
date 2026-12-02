import math

import pytest

from crawl_search.index import Index
from crawl_search.ranking import Searcher, make_snippet, parse_query
from crawl_search.text import normalize


def build(docs: dict[str, tuple[str, str]]) -> Index:
    index = Index()
    for url, (title, body) in docs.items():
        index.add_document(url, title, body)
    return index


def urls(result) -> list[str]:
    return [h.url for h in result.hits]


FRUIT = {
    "a": ("", "apple banana apple apple"),
    "b": ("", "apple banana cherry date elder fig grape"),
    "c": ("", "banana cherry"),
    "d": ("", "cherry date elder fig grape honey"),
}


def test_bm25_known_order():
    s = Searcher(build(FRUIT))
    # more occurrences in a shorter document wins
    assert urls(s.search("apple")) == ["a", "b"]
    # same tf everywhere, so the shortest document wins
    assert urls(s.search("cherry")) == ["c", "d", "b"]


def test_rare_terms_weigh_more():
    s = Searcher(build(FRUIT))
    # "honey" is in one document, "cherry" in three
    assert urls(s.search("honey cherry")) == ["d", "c", "b"]


def test_score_matches_the_formula():
    s = Searcher(build(FRUIT), k1=1.2, b=0.75)
    n, df, avgdl, dl, tf = 4, 2, (4 + 7 + 2 + 6) / 4, 4, 3
    idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
    expected = idf * tf * 2.2 / (tf + 1.2 * (1 - 0.75 + 0.75 * dl / avgdl))
    assert s.search("apple").hits[0].score == pytest.approx(expected, abs=1e-4)


def test_title_boost():
    index = build({"x": ("", "rust guide notes"), "y": ("Rust", "other guide notes")})
    assert urls(Searcher(index).search("rust")) == ["y", "x"]
    assert urls(Searcher(index, title_boost=0.0).search("rust")) == ["x", "y"]


def test_anchor_text_is_searchable_and_refreshes_target():
    index = build({"http://t/": ("Target", "plain body text here")})
    assert Searcher(index).search("split").hits == []
    index.add_anchors("http://s/", [("http://t/", "banana split")])
    assert urls(Searcher(index).search("split")) == ["http://t/"]


def test_phrase_queries_use_positions():
    index = build(
        {
            "p1": ("", "the quick brown fox jumps"),
            "p2": ("", "brown quick fox"),
            "p3": ("", "quick brown dog and quick fox"),
        }
    )
    s = Searcher(index)
    assert set(urls(s.search('"quick brown"'))) == {"p1", "p3"}
    assert urls(s.search('"brown fox"')) == ["p1"]
    assert urls(s.search('quick "brown fox"')) == ["p1"]  # phrase is required
    assert urls(s.search('"fox brown"')) == []


def test_phrase_respects_stopword_gaps():
    index = build({"d1": ("", "a state of the art design"), "d2": ("", "state art")})
    assert urls(Searcher(index).search('"state of the art"')) == ["d1"]


def test_empty_and_stopword_only_queries():
    s = Searcher(build(FRUIT))
    assert s.search("").total == 0
    assert s.search("the of and").total == 0
    assert s.search("zebra").total == 0
    assert Searcher(Index()).search("apple").total == 0


def test_pagination():
    index = Index()
    for i in range(25):
        index.add_document(f"u{i:02}", "", "common " + "filler " * i)
    s = Searcher(index)
    pages = [urls(s.search("common", page=p, per_page=10)) for p in (1, 2, 3, 4)]
    assert [len(p) for p in pages] == [10, 10, 5, 0]
    assert len({u for p in pages for u in p}) == 25
    assert s.search("common", page=2).total == 25
    # shortest document (least filler) ranks first
    assert pages[0][0] == "u00"


def test_incremental_update_replaces_old_terms():
    index = Index()
    index.add_document("u", "", "alpha beta")
    index.add_document("u", "", "gamma delta")
    s = Searcher(index)
    assert s.search("alpha").total == 0
    assert urls(s.search("gamma")) == ["u"]
    assert index.stats()["documents"] == 1


def test_snippet_highlights_and_escapes():
    body = "filler " * 40 + "the <b>crawler</b> indexes pages " + "tail " * 40
    terms = {normalize("crawler"), normalize("pages")}
    snippet = make_snippet(body, terms, width=10)
    assert "<mark>crawler</mark>" in snippet and "<mark>pages</mark>" in snippet
    assert "&lt;b&gt;" in snippet  # raw markup from the page is escaped
    assert snippet.startswith("…") and snippet.endswith("…")


def test_snippet_without_hits_returns_start_of_text():
    assert make_snippet("one two three", {"zzz"}, width=2).startswith("one two")
    assert make_snippet("", {"x"}) == ""


def test_parse_query():
    q = parse_query('Rust "memory safety" tools')
    assert q.terms == ["rust", "memory", "safety", "tool"]
    assert len(q.phrases) == 1 and [o for _, o in q.phrases[0]] == [0, 1]
