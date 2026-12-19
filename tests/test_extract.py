import re
import zlib

import pytest

from survivalai import extract

HTML = """<html><head><title>Solar still</title><style>.x{}</style></head>
<body><nav>Menu Home About</nav>
<h1>Solar still</h1>
<p>A solar still uses the sun to <b>evaporate</b> water &amp; collect it.</p>
<h2>Building one</h2>
<ul><li>Dig a hole</li><li>Cover with plastic</li></ul>
<h3>Materials</h3><p>Plastic sheet, a container, a stone.</p>
<script>alert(1)</script>
<footer>Copyright</footer></body></html>"""


def test_html_to_blocks_keeps_headings_and_drops_furniture():
    title, blocks = extract.html_to_blocks(HTML)
    assert title == "Solar still"
    assert (1, "Solar still") in blocks
    assert (2, "Building one") in blocks and (3, "Materials") in blocks
    assert (0, "A solar still uses the sun to evaporate water & collect it.") in blocks
    assert (0, "- Dig a hole") in blocks
    text = " ".join(t for _, t in blocks)
    for junk in ("Menu", "alert", "Copyright", ".x{}"):
        assert junk not in text


def test_article_paras_track_section_path():
    title, blocks = extract.html_to_blocks(HTML)
    paras, size = extract.article_paras(title, blocks)
    secs = {t: s for s, t, _ in paras}
    assert secs["A solar still uses the sun to evaporate water & collect it."] == ()
    assert secs["- Dig a hole"] == ("Building one",)
    assert secs["Plastic sheet, a container, a stone."] == ("Building one", "Materials")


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


# ---------------------------------------------------------------- Open WebUI's splitter
# A port of Open WebUI's MarkdownHeaderTextSplitter (strip_headers=False, as it
# is called for knowledge files) so the tests prove each chunk survives intact.

def owui_markdown_split(text: str) -> list[str]:
    seps = [("######", 6), ("#####", 5), ("####", 4), ("###", 3), ("##", 2), ("#", 1)]
    lines_meta, cur, cur_meta, stack, init = [], [], {}, [], {}
    fence = ""

    def flush():
        if cur:
            lines_meta.append({"content": "\n".join(cur), "metadata": dict(cur_meta)})
            cur.clear()

    for line in text.split("\n"):
        s = "".join(filter(str.isprintable, line.strip()))
        if not fence:
            if s.startswith("```") and s.count("```") == 1:
                fence = "```"
            elif s.startswith("~~~"):
                fence = "~~~"
        elif s.startswith(fence):
            fence = ""
        if fence:
            cur.append(s)
            continue
        for sep, lvl in seps:
            if s.startswith(sep) and (len(s) == len(sep) or s[len(sep)] == " "):
                while stack and stack[-1][0] >= lvl:
                    init.pop(stack.pop()[1], None)
                name = f"H{lvl}"
                stack.append((lvl, name))
                init[name] = s[len(sep):].strip()
                flush()
                cur.append(s)
                break
        else:
            if s:
                cur.append(s)
            else:
                flush()
        cur_meta = dict(init)
    flush()
    chunks = []
    for ln in lines_meta:
        if chunks and chunks[-1]["metadata"] == ln["metadata"]:
            chunks[-1]["contents"].append(ln["content"])
        elif (chunks and len(chunks[-1]["metadata"]) < len(ln["metadata"])
              and chunks[-1]["contents"][-1].split("\n")[-1].startswith("#")):
            chunks[-1]["contents"].append(ln["content"])
            chunks[-1]["metadata"] = ln["metadata"]
        else:
            chunks.append({"contents": [ln["content"]], "metadata": ln["metadata"]})
    return ["\n\n".join(c["contents"]) for c in chunks]


def _written_chunks(out_dir):
    text = "".join(f.read_text() for f in sorted(out_dir.glob("*.md")))
    return [c for c in text.strip().split("\n\n") if c], text


def test_emit_article_chunks_are_whole_and_prefixed(tmp_path):
    w = extract.Writer(tmp_path, "test")
    long_para = ("Press firmly on the wound with a clean cloth. " * 60).strip()
    paras = [
        ((), "Intro paragraph about wounds.", None),
        (("Bleeding",), long_para, None),
        (("Bleeding", "Tourniquets"), "# not a heading inside text", None),
        (("Bleeding", "Tourniquets"), "```python fenced text that must not open a fence", None),
        (("Burns",), "Cool the burn with clean water for twenty minutes.", None),
    ]
    extract.emit_article(w, "Where There Is No Doctor", "Ch. 10", paras, link="http://wiki/content/x/Y")
    w.flush()
    chunks, raw = _written_chunks(tmp_path)
    assert len(chunks) >= 4                              # the long paragraph was split
    for c in chunks:
        assert c.startswith("# Where There Is No Doctor > Ch. 10")
        assert len(c) <= extract.MAX_CHARS
        assert c.endswith("Full page with images: http://wiki/content/x/Y")
        assert "\n#" not in c and "```" not in c         # nothing for the splitter to act on
    headers = [c.split("\n", 1)[0] for c in chunks]
    assert all(a != b for a, b in zip(headers, headers[1:]))
    # Open WebUI's own splitter yields exactly these chunks, unchanged.
    assert owui_markdown_split(raw) == chunks
    # Continuation chunks repeat the end of the previous one for context.
    assert any(c.split("\n")[1].startswith("...") for c in chunks[1:])


def test_small_sections_fold_into_one_chunk(tmp_path):
    w = extract.Writer(tmp_path, "t")
    paras = [(("A",), "Short a.", None), (("B",), "Short b.", None), (("C",), "Short c.", None)]
    extract.emit_article(w, "Pack", "Title", paras)
    w.flush()
    chunks, _ = _written_chunks(tmp_path)
    assert len(chunks) == 1
    assert "[B]" in chunks[0] and "[C]" in chunks[0]


def test_pages_show_in_pdf_headings(tmp_path):
    w = extract.Writer(tmp_path, "fm")
    extract.emit_article(w, "FM 21-76", "", [(("Chapter 1", "Size Up"), "Look around.", 4)])
    w.flush()
    chunks, _ = _written_chunks(tmp_path)
    assert chunks[0].startswith("# FM 21-76 > Chapter 1 > Size Up (p. 4)\n")


@pytest.mark.parametrize("stem,label", [
    ("WTND-2025-10", "Ch. 10"), ("WTND-2025-gp", "Green Pages (medicines)"),
    ("WTND-2025-intr", "Introduction"), ("FM-21-76-Survival", "FM-21-76-Survival"),
])
def test_part_label(stem, label):
    assert extract.part_label(stem) == label


# ---------------------------------------------------------------- real ZIM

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

    def text(i, part):
        return f"Boil water source {i} ({part}) for at least one minute to kill germs. " * 10

    with Creator(str(path)).config_indexing(False, "eng") as c:
        c.set_mainpath("Water_0")
        for i in range(5):
            c.add_item(Page(f"Water_{i}", f"Water {i}",
                            f"<h1>Water {i}</h1><p>{text(i, 'intro')}</p>"
                            f"<h2>Storage</h2><p>{text(i, 'storage')}</p>"))
        c.add_item(Page("Water_0/es", "Agua", f"<p>{text(9, 'es')}</p>"))
        c.add_item(Page("Stub", "Stub", "<p>too short</p>"))
        c.add_item(Page("main.css", "css", "body{}", "text/css"))
        c.add_metadata("Title", "Test")
        c.add_metadata("Language", "eng")


def test_chunk_zim_from_real_archive(tmp_path):
    zim = tmp_path / "test_en_all_2026-01.zim"
    _make_zim(zim)
    out = tmp_path / "text" / "test"
    res = extract.chunk_zim(zim, out, "test", "Test Pack", "https://survivalai-wiki.local",
                            APPROPEDIA.pattern, log=lambda m: None)
    assert res["articles"] == 5          # translation, stub and CSS skipped
    chunks, raw = _written_chunks(out)
    assert all(c.startswith("# Test Pack > Water ") for c in chunks)
    assert any("# Test Pack > Water 0 > Storage" in c for c in chunks)
    assert "https://survivalai-wiki.local/content/test_en_all_2026-01/Water_" in raw
    assert owui_markdown_split(raw) == chunks
    assert [f.name for f in out.glob("*.md")] == ["test-00001.md"]
    # resumable: a finished pack is skipped
    assert extract.chunk_zim(zim, out, "test", "Test Pack", "x", log=lambda m: None)["skipped"]
    # an older chunk format is redone
    (out / ".done").write_text("bundles-v1\n")
    assert "skipped" not in extract.chunk_zim(zim, out, "test", "Test Pack", "x", log=lambda m: None)


# ---------------------------------------------------------------- real PDF

def _make_pdf(path, pages):
    """Minimal valid PDF; pages are lists of (font, size, y, text). F1 regular, F2 bold."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", None,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>"]
    kids = []
    for lines in pages:
        ops = "".join(f"BT /{f} {s} Tf 72 {y} Td ({t}) Tj ET\n" for f, s, y, t in lines).encode()
        objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(zlib.compress(ops))
                    + zlib.compress(ops) + b"\nendstream")
        content = len(objs)
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>" % content)
        kids.append(len(objs))
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


def test_chunk_pdfs_finds_chapters_and_sections(tmp_path):
    pytest.importorskip("pdfminer")
    body = "Boil clear water for one minute before drinking it."
    pages = []
    for n in range(1, 6):
        lines = [("F1", 9, 770, "US Army Survival Manual")]          # running header
        if n == 1:
            lines += [("F2", 20, 700, "CHAPTER 6"), ("F2", 20, 676, "WATER PROCUREMENT")]
        lines += [("F2", 12, 640, f"Section {n} Methods"), ("F1", 10, 620, body),
                  ("F1", 10, 606, body), ("F1", 10, 40, str(n))]      # page number
        pages.append(lines)
    pdf = tmp_path / "pdf" / "FM-21-76-Survival.pdf"
    pdf.parent.mkdir()
    _make_pdf(pdf, pages)
    out = tmp_path / "text" / "fm21-76"
    res = extract.chunk_pdfs([pdf], out, "fm21-76", "FM 21-76 Survival", log=lambda m: None)
    assert res["chunks"] >= 1
    chunks, raw = _written_chunks(out)
    assert "US Army Survival Manual" not in raw                     # running header dropped
    assert any(c.startswith("# FM 21-76 Survival > Chapter 6") for c in chunks)
    assert "Section 3 Methods" in raw and "(p. " in raw
    assert owui_markdown_split(raw) == chunks


def test_chunk_pdfs_skips_index_and_contents(tmp_path):
    pytest.importorskip("pdfminer")
    d = tmp_path / "pdf"
    d.mkdir()
    for part in ("10", "indx", "toc"):
        _make_pdf(d / f"WTND-2025-{part}.pdf", [[("F1", 10, 700, "Clean the wound with boiled water.")]])
    out = tmp_path / "text" / "wtnd"
    res = extract.chunk_pdfs(sorted(d.glob("*.pdf")), out, "wtnd", "Where There Is No Doctor",
                             log=lambda m: None)
    assert res["articles"] == 1
    chunks, _ = _written_chunks(out)
    assert chunks[0].startswith("# Where There Is No Doctor > Ch. 10")


# ---------------------------------------------------------------- language and duplicates

@pytest.mark.parametrize("text,english", [
    ("Boil the water for one minute and let it cool before you drink it. " * 3, True),
    ("Brand Name: Kenmore | Model Number: 596.6115 | Refrigerator Style: Bottom Freezer | "
     "Defrost Type: Automatic | Capacity: 18 cu ft | Width: 30 in | Height: 66 in | Color: White", True),
    ("Mantenga los refrigeradores y congeladores cerrados. Utilice un generador, pero sólo al aire "
     "libre y lejos de las ventanas. No utilice estufas para calentar la casa y siga las instrucciones.", False),
    ("Si vous êtes sous avertissement d'inondation, trouvez un abri sûr tout de suite et ne marchez "
     "pas dans les eaux de crue. Restez à l'écart des ponts sur les eaux qui coulent vite pour la sécurité.", False),
    ("Подготовьтесь сейчас: составьте план экстренной связи и соберите набор на случай чрезвычайной ситуации.", False),
    ("Ang ilan sa mga mapagkukunang ito ay maaaring makukuha lamang sa Ingles at ang mga plano ay para sa "
     "mga lokasyon ng tahanan at trabaho ng pamilya sa panahon ng bagyo ng mga tao na nasa lugar.", False),
])
def test_is_english(text, english):
    assert extract.is_english(text) is english


def test_duplicate_chunks_are_skipped(tmp_path):
    w = extract.Writer(tmp_path, "t")
    body = "Keep refrigerator doors closed during a power outage."
    extract.emit_article(w, "Ready.gov", "Power Outages", [((), body, None)], link="http://w/a")
    extract.emit_article(w, "Ready.gov", "Power Outages (copy)", [((), body, None)], link="http://w/b")
    w.flush()
    chunks, _ = _written_chunks(tmp_path)
    assert len(chunks) == 1 and w.duplicates == 1


def test_chunk_zim_skips_translations(tmp_path):
    libzim = pytest.importorskip("libzim.writer")

    class Page(libzim.Item):
        def __init__(self, p, title, body):
            super().__init__()
            self.p, self.t, self.b = p, title, body
        def get_path(self): return self.p
        def get_title(self): return self.t
        def get_mimetype(self): return "text/html"
        def get_contentprovider(self): return libzim.StringProvider(self.b)
        def get_hints(self): return {libzim.Hint.FRONT_ARTICLE: True}

    en = "<p>" + "Keep refrigerator and freezer doors closed to keep food cold. " * 8 + "</p>"
    es = "<p>" + "Mantenga los refrigeradores y congeladores cerrados para que la comida esté fría. " * 8 + "</p>"
    zim = tmp_path / "ready.gov_en_all_2026-10.zim"
    with libzim.Creator(str(zim)).config_indexing(False, "eng") as c:
        c.set_mainpath("outages")
        c.add_item(Page("outages", "Power Outages", en))
        c.add_item(Page("outages-copy", "Power Outages", en))          # same page, second address
        c.add_item(Page("apagones", "Apagones", es))
        c.add_metadata("Title", "Ready")
        c.add_metadata("Language", "eng")
    res = extract.chunk_zim(zim, tmp_path / "out", "readygov", "Ready.gov", "https://w", log=lambda m: None)
    assert res["foreign"] == 1 and res["duplicates"] >= 1
    chunks, raw = _written_chunks(tmp_path / "out")
    assert "Mantenga" not in raw and len(chunks) == res["chunks"]
