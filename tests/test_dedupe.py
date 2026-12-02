from crawl_search.dedupe import Deduper, content_hash, hamming, simhash

BASE = " ".join(f"word{i % 40} topic{i % 17}" for i in range(400))


def test_content_hash_ignores_case_and_whitespace():
    assert content_hash("Hello,   World!\n") == content_hash("hello world")
    assert content_hash("hello world") != content_hash("hello there")


def test_simhash_near_and_far():
    near = BASE + " one extra sentence about something"
    far = " ".join(f"other{i % 53} subject{i % 29}" for i in range(400))
    assert hamming(simhash(BASE), simhash(near)) <= 3
    assert hamming(simhash(BASE), simhash(far)) > 10


def test_deduper_exact_and_near():
    d = Deduper(near_distance=3)
    d.add("http://a/", content_hash(BASE), simhash(BASE))
    assert d.check("http://b/", content_hash(BASE), simhash(BASE)) == ("exact", "http://a/")
    near = BASE + " one extra sentence about something"
    assert d.check("http://c/", content_hash(near), simhash(near)) == ("near", "http://a/")
    other = " ".join(f"other{i % 53} subject{i % 29}" for i in range(400))
    assert d.check("http://d/", content_hash(other), simhash(other)) == (None, None)


def test_near_dup_can_be_disabled():
    d = Deduper(near_distance=None)
    d.add("http://a/", content_hash(BASE), simhash(BASE))
    near = BASE + " one extra sentence about something"
    assert d.check("http://c/", content_hash(near), simhash(near)) == (None, None)
