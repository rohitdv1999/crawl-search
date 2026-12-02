from crawl_search.text import STOPWORDS, analyze, normalize, stem, words


def test_lowercase_and_unicode():
    assert [t for t, _ in analyze("Hello WORLD")] == ["hello", "world"]
    # accents fold to ASCII, other scripts are kept
    assert normalize("Café") == normalize("cafe")
    assert [t for t, _ in analyze("naïve 東京 नमस्ते")][1:] == ["東京", "नमस्ते"]


def test_stopwords_leave_gaps_in_positions():
    pairs = analyze("the state of the art")
    assert pairs == [(normalize("state"), 1), ("art", 4)]
    assert "the" in STOPWORDS


def test_punctuation_and_underscores_split():
    assert [t for t, _ in analyze("foo_bar, baz-qux!")] == ["foo", "bar", "baz", "qux"]


def test_stemmer_groups_inflections():
    groups = [
        ["index", "indexes", "indexing", "indexed"],
        ["crawl", "crawls", "crawling", "crawled"],
        ["run", "running"],
        ["create", "created", "creating"],
        ["query", "queries"],
    ]
    for group in groups:
        assert len({stem(w) for w in group}) == 1, group


def test_stemmer_leaves_short_and_special_words():
    assert stem("bus") == "bus"
    assert stem("pass") == "pass"
    assert stem("日本語") == "日本語"


def test_words_keeps_stopwords_for_hashing():
    assert words("The Cat, the HAT") == ["the", "cat", "the", "hat"]
