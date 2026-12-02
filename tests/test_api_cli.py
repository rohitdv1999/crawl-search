import pytest
from fastapi.testclient import TestClient

from crawl_search.api import create_app
from crawl_search.cli import main
from crawl_search.index import Index


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "t.db"
    index = Index(path)
    for i in range(12):
        index.add_document(f"http://x/{i}", f"Page {i}", "alpha beta " + "pad " * i)
    index.add_document("http://x/other", "Other", "gamma only")
    index.close()
    return str(path)


def test_search_endpoint(db):
    client = TestClient(create_app(db))
    r = client.get("/search", params={"q": "alpha", "per_page": 5})
    body = r.json()
    assert r.status_code == 200
    assert body["total"] == 12 and len(body["hits"]) == 5
    assert body["hits"][0]["url"] == "http://x/0"
    assert "<mark>alpha</mark>" in body["hits"][0]["snippet"]
    page3 = client.get("/search", params={"q": "alpha", "per_page": 5, "page": 3}).json()
    assert len(page3["hits"]) == 2


def test_search_endpoint_validation(db):
    client = TestClient(create_app(db))
    assert client.get("/search").status_code == 422
    assert client.get("/search", params={"q": "a", "page": 0}).status_code == 422
    assert client.get("/search", params={"q": "zzz"}).json()["hits"] == []


def test_stats_endpoint(db):
    stats = TestClient(create_app(db)).get("/stats").json()
    assert stats["documents"] == 13
    assert stats["terms"] >= 3 and stats["db_bytes"] > 0


def test_cli_search_and_stats(db, capsys):
    assert main(["--db", db, "search", "gamma"]) == 0
    out = capsys.readouterr().out
    assert "http://x/other" in out and "1 results" in out
    assert main(["--db", db, "search", "nothingmatches"]) == 1
    assert main(["--db", db, "stats"]) == 0
    assert "documents" in capsys.readouterr().out


def test_cli_crawl(site, tmp_path, capsys):
    db = str(tmp_path / "c.db")
    code = main(
        [
            "--db",
            db,
            "crawl",
            site.url("/"),
            "--max-pages",
            "3",
            "--delay",
            "0.01",
            "--timeout",
            "1",
            "--retries",
            "0",
        ]
    )
    assert code == 0
    assert "indexed" in capsys.readouterr().out
    assert main(["--db", db, "search", "crawler"]) == 0
