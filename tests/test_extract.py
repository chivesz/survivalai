import re

import pytest

from survivalai import extract

HTML = """<html><head><title>Solar still</title><style>.x{}</style></head>
<body><nav>Menu Home About</nav>
<h1>Solar still</h1>
<p>A solar still uses the sun to <b>evaporate</b> water &amp; collect it.</p>
<ul><li>Dig a hole</li><li>Cover with plastic</li></ul>
<script>alert(1)</script>
<footer>Copyright</footer></body></html>"""


def test_html_to_text():
    title, text = extract.html_to_text(HTML)
    assert title == "Solar still"
    assert "# Solar still" in text
    assert "evaporate water & collect it" in text
    assert "- Dig a hole" in text and "- Cover with plastic" in text
    for junk in ("Menu", "alert", "Copyright", ".x{}"):
        assert junk not in text


APPROPEDIA = re.compile(r'/(?:[a-z]{2,3}|[a-z]{2}-[a-z]{2,4}|zh-han[st])$')


@pytest.mark.parametrize("path,keep", [
    ("Solar_still", True),
    ("Solar_still/es", False),
    ("Solar_still/pt-br", False),
    ("Solar_still/zh-hans", False),
    ("Water/Filtration_methods", True),   # real subpage, not a language code
    ("style.css", False),
    ("images/x.png", False),
])
def test_keep_path(path, keep):
    assert extract.keep_path(path, APPROPEDIA) is keep


def _make_zim(path):
    libzim = pytest.importorskip("libzim.writer")
    Creator, Item, StringProvider, Hint = (libzim.Creator, libzim.Item,
                                           libzim.StringProvider, libzim.Hint)

    class Page(Item):
        def __init__(self, p, title, body, mime="text/html"):
            super().__init__()
            self.p, self.t, self.b, self.m = p, title, body, mime

        def get_path(self): return self.p
        def get_title(self): return self.t
        def get_mimetype(self): return self.m
        def get_contentprovider(self): return StringProvider(self.b)
        def get_hints(self): return {Hint.FRONT_ARTICLE: True}

    long_text = "Boil water for at least one minute to kill germs. " * 10
    with Creator(str(path)).config_indexing(False, "eng") as c:
        c.set_mainpath("Water")
        for i in range(5):
            c.add_item(Page(f"Water_{i}", f"Water {i}", f"<h1>Water {i}</h1><p>{long_text}</p>"))
        c.add_item(Page("Water_0/es", "Agua", f"<p>{long_text}</p>"))
        c.add_item(Page("Stub", "Stub", "<p>too short</p>"))
        c.add_item(Page("main.css", "css", "body{}", "text/css"))
        c.add_metadata("Title", "Test")
        c.add_metadata("Language", "eng")


def test_bundle_from_real_zim(tmp_path):
    zim = tmp_path / "test_en_all_2026-01.zim"
    _make_zim(zim)
    out = tmp_path / "text" / "test"
    res = extract.bundle(zim, out, "Test Pack", "https://survivalai-wiki.local",
                         APPROPEDIA.pattern, per_file=2, log=lambda m: None)
    assert res["articles"] == 5          # translation, stub and CSS skipped
    files = sorted(out.glob("*.md"))
    assert len(files) == 3               # 2 + 2 + 1
    body = files[0].read_text()
    assert "From: Test Pack" in body
    assert "https://survivalai-wiki.local/content/test_en_all_2026-01/Water_" in body
    # resumable: second run is a no-op
    assert extract.bundle(zim, out, "Test Pack", "x", per_file=2, log=lambda m: None)["skipped"]
