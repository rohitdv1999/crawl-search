"""A local test site served from tests/fixtures/site, so no test touches the internet."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from aiohttp import web

SITE_ROOT = Path(__file__).parent / "fixtures" / "site"


@dataclass
class Site:
    base: str
    requests: list[tuple[float, str]] = field(default_factory=list)

    def url(self, path: str = "/") -> str:
        return self.base + path

    def paths(self) -> list[str]:
        return [p for _, p in self.requests]


@pytest.fixture
def site():
    ready = threading.Event()
    state: dict = {}

    def serve() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        release = asyncio.Event()  # held back until teardown so /slow.html really is slow
        requests: list[tuple[float, str]] = []

        async def handle(request: web.Request) -> web.StreamResponse:
            requests.append((time.monotonic(), request.path))
            if request.path == "/slow.html":
                await release.wait()
            rel = request.path.lstrip("/") or "index.html"
            target = (SITE_ROOT / rel).resolve()
            if SITE_ROOT.resolve() not in target.parents or not target.is_file():
                raise web.HTTPNotFound()
            ctype = "text/plain" if target.suffix == ".txt" else "text/html"
            return web.Response(text=target.read_text(), content_type=ctype)

        async def start():
            app = web.Application()
            app.router.add_get("/{tail:.*}", handle)
            runner = web.AppRunner(app)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            return runner, runner.addresses[0][1]

        runner, port = loop.run_until_complete(start())
        state.update(loop=loop, release=release, requests=requests, port=port)
        ready.set()
        loop.run_forever()
        loop.run_until_complete(runner.cleanup())
        loop.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert ready.wait(10), "test server did not start"
    yield Site(f"http://127.0.0.1:{state['port']}", state["requests"])
    state["loop"].call_soon_threadsafe(state["release"].set)
    state["loop"].call_soon_threadsafe(state["loop"].stop)
    thread.join(10)
