from crawl_search.parser import parse_html

HTML = """
<html><head><title> My  Page </title><script>var hidden = 1;</script></head>
<body><base href="http://example.com/docs/">
<p>Hello<b>World</b></p>
<a href="a.html">First <i>link</i></a> <a href="/b.html#x">Second</a>
<a href="mailto:someone">mail</a>
<style>p { color: red }</style>
</body></html>
"""


def test_title_text_links():
    page = parse_html(HTML, "http://example.com/")
    assert page.title == "My Page"
    assert "Hello World" in page.text  # tags separate words
    assert "hidden" not in page.text and "color" not in page.text
    assert page.links == [
        ("http://example.com/docs/a.html", "First link"),
        ("http://example.com/b.html", "Second"),
    ]


def test_meta_robots():
    page = parse_html('<meta name="robots" content="NoIndex, nofollow">', "http://e.com/")
    assert page.noindex and page.nofollow
    assert not parse_html("<p>x</p>", "http://e.com/").noindex
