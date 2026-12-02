"""HTML to (title, text, links) using only the standard library parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser

from .urlnorm import normalize_url

_SKIP = {"script", "style", "noscript", "template", "svg"}


@dataclass
class ParsedPage:
    title: str = ""
    text: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)  # (normalized url, anchor text)
    noindex: bool = False
    nofollow: bool = False


class _Extractor(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.page = ParsedPage()
        self._skip_depth = 0
        self._in_title = False
        self._title: list[str] = []
        self._text: list[str] = []
        self._anchor_href: str | None = None
        self._anchor_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "base" and a.get("href"):
            self.base = normalize_url(a["href"], self.base) or self.base
        elif tag == "meta" and (a.get("name") or "").lower() == "robots":
            directives = {d.strip() for d in (a.get("content") or "").lower().split(",")}
            self.page.noindex |= "noindex" in directives or "none" in directives
            self.page.nofollow |= "nofollow" in directives or "none" in directives
        elif tag == "title":
            self._in_title = True
        elif tag == "a" and a.get("href"):
            self._anchor_href = a["href"]
            self._anchor_text = []
        if tag in _SKIP:
            self._skip_depth += 1
        self._text.append(" ")  # tags separate words even without whitespace

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "a" and self._anchor_href is not None:
            url = normalize_url(self._anchor_href, self.base)
            if url:
                self.page.links.append((url, " ".join("".join(self._anchor_text).split())))
            self._anchor_href = None
        if tag in _SKIP and self._skip_depth:
            self._skip_depth -= 1
        self._text.append(" ")

    def handle_data(self, data):
        if self._in_title:
            self._title.append(data)
            return
        if self._skip_depth:
            return
        self._text.append(data)
        if self._anchor_href is not None:
            self._anchor_text.append(data)


def parse_html(html: str, base_url: str) -> ParsedPage:
    parser = _Extractor(base_url)
    parser.feed(html)
    parser.close()
    page = parser.page
    page.title = " ".join("".join(parser._title).split())
    page.text = " ".join("".join(parser._text).split())
    return page
