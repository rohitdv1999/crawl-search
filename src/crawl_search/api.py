"""FastAPI front end: GET /search and GET /stats."""

from __future__ import annotations

import os
from dataclasses import asdict

from fastapi import FastAPI, Query

from .index import Index
from .ranking import Searcher

DEFAULT_DB = "crawl_search.db"


def create_app(db_path: str | None = None) -> FastAPI:
    path = db_path or os.environ.get("CRAWL_SEARCH_DB", DEFAULT_DB)
    app = FastAPI(title="crawl-search", version="0.1.0")

    # One short-lived connection per request: sqlite3 connections are not shared
    # across the threadpool FastAPI runs sync endpoints on.
    @app.get("/search")
    def search(
        q: str = Query(..., min_length=1, description='Use "double quotes" for phrases'),
        page: int = Query(1, ge=1),
        per_page: int = Query(10, ge=1, le=50),
    ):
        index = Index(path)
        try:
            result = Searcher(index).search(q, page=page, per_page=per_page)
        finally:
            index.close()
        return asdict(result)

    @app.get("/stats")
    def stats():
        index = Index(path)
        try:
            return index.stats()
        finally:
            index.close()

    return app


app = create_app()
