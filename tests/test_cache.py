from crawl_search.cache import TTLCache


def test_lru_eviction():
    cache = TTLCache(maxsize=2, ttl=100)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")  # a is now the most recent
    cache.put("c", 3)
    assert cache.get("b") is None
    assert cache.get("a") == 1 and cache.get("c") == 3


def test_ttl_expiry():
    now = [0.0]
    cache = TTLCache(maxsize=4, ttl=10, clock=lambda: now[0])
    cache.put("a", 1)
    now[0] = 9.9
    assert cache.get("a") == 1
    now[0] = 10.1
    assert cache.get("a") is None
    assert len(cache) == 0
