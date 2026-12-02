import pytest

from crawl_search.urlnorm import host_of, normalize_url


@pytest.mark.parametrize(
    ("raw", "base", "expected"),
    [
        ("HTTP://Example.COM/Path", None, "http://example.com/Path"),
        ("http://example.com", None, "http://example.com/"),
        ("http://example.com/a#section", None, "http://example.com/a"),
        ("http://example.com:80/a", None, "http://example.com/a"),
        ("https://example.com:443/a", None, "https://example.com/a"),
        ("http://example.com:8080/a", None, "http://example.com:8080/a"),
        ("http://example.com/a?b=2&a=1", None, "http://example.com/a?a=1&b=2"),
        ("http://example.com/a?", None, "http://example.com/a"),
        ("../x.html", "http://example.com/a/b/c.html", "http://example.com/a/x.html"),
        ("/root", "http://example.com/a/b", "http://example.com/root"),
        ("//cdn.example.com/lib.js", "https://example.com/", "https://cdn.example.com/lib.js"),
        ("  http://example.com/trim  ", None, "http://example.com/trim"),
        ("#top", "http://example.com/a?x=1", "http://example.com/a?x=1"),
    ],
)
def test_normalize(raw, base, expected):
    assert normalize_url(raw, base) == expected


@pytest.mark.parametrize(
    "raw",
    ["mailto:someone", "javascript:void(0)", "ftp://example.com/f", "", "http://"],
)
def test_rejects_non_crawlable(raw):
    assert normalize_url(raw, "http://example.com/") is None


def test_equivalent_spellings_collapse():
    variants = [
        "http://Example.com:80/a?x=1&y=2#top",
        "http://example.com/a?y=2&x=1",
        "HTTP://EXAMPLE.COM/a?x=1&y=2",
    ]
    assert len({normalize_url(v) for v in variants}) == 1


def test_host_of():
    assert host_of("http://example.com:8080/a") == "example.com:8080"
