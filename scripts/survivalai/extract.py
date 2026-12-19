"""Turn the library (ZIM archives and PDFs) into context-prefixed chunks.

Open WebUI keeps a heading only on the first chunk of each section, so most
chunks would reach the model with no idea which manual, article or section
they came from. This module cuts the text itself instead: every chunk starts
with its own line such as

    # Where There Is No Doctor > Ch. 10 > Bleeding (p. 4)

and stays under MAX_CHARS. Open WebUI's markdown splitter then keeps each
chunk whole (one heading line per chunk) and its character splitter, set a
little larger than MAX_CHARS, never cuts one.

ZIM articles also carry a link to the full page in Kiwix in every chunk,
because images and diagrams are lost in the text version.

Output: <out_dir>/<pack id>-00001.md ... about 1.5 MB each, so a pack is a
manageable number of files. A finished pack has a .done file holding FORMAT;
a pack chunked by an older format is redone.
"""
from __future__ import annotations

import hashlib
import html
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

FORMAT = "chunks-v3"
MAX_CHARS = 950        # Open WebUI CHUNK_SIZE is 1000; stay safely under it
OVERLAP = 120          # tail of the previous chunk repeated when a section continues
PER_FILE = 1_500_000   # characters per output file
MIN_ARTICLE = 300      # skip stubs shorter than this

SKIP_TAGS = {"script", "style", "nav", "header", "footer", "noscript", "svg",
             "form", "button", "select", "aside", "iframe", "template"}
BLOCK_TAGS = {"p", "div", "section", "article", "br", "tr", "table", "ul", "ol",
              "dl", "dt", "dd", "blockquote", "pre", "figure", "figcaption", "main"}
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 4, "h6": 4}
MARK = "\x01"

# Language check. The embedder and reranker are English models, and many ZIMs
# (Ready.gov, Appropedia, Low-Tech Magazine) also carry translated pages. Text in
# a language the embedder does not know lands close to almost every query and
# crowds out real matches, so translated articles are skipped. On the prototype,
# translations and duplicate copies were about 45% of all chunks.
EN_WORDS = set("the of and to a in is it you that for on with as are be this your or if not can do "
               "have at by from an will was but they we there their what which when how all one so "
               "more about up out has use".split())
FOREIGN_WORDS = set(
    "de la le les des et un une du est pour que qui dans pas sur "          # French
    "el los las y del por para con una es se lo al como más "               # Spanish
    "der die das und ist nicht mit ein eine zu den von für auf "            # German
    "da em não uma com são "                                                # Portuguese
    "het een van dat niet voor zijn ook "                                   # Dutch
    "il di che della sono gli "                                             # Italian
    "mga ng sa ang na ay ito "                                              # Tagalog
    "và của các những được là có cho không trong một".split())              # Vietnamese
_NONLATIN = re.compile(r"[\u0400-\u04ff\u0590-\u06ff\u0900-\u0dff\u0e00-\u0e7f"
                       r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_LETTER = re.compile(r"[^\W\d_]", re.U)
_WORD = re.compile(r"[^\W\d_]+", re.U)


def is_english(text: str) -> bool:
    """False for text mostly in a non-Latin script, or with more common words
    of another language than of English. Lists and spec tables with few common
    words of any language count as English."""
    letters = len(_LETTER.findall(text)) or 1
    if len(_NONLATIN.findall(text)) / letters > 0.15:
        return False
    words = _WORD.findall(text.lower())
    if len(words) < 20:
        return True
    en = sum(w in EN_WORDS for w in words) / len(words)
    fo = sum(w in FOREIGN_WORDS for w in words) / len(words)
    return not (fo > 0.06 and fo > en)


# Stack Exchange and wiki page furniture that survives tag stripping.
NOISE = re.compile(
    r"^(share|improve this (answer|question)|follow|add a comment|edit|cite|report|flag|"
    r"copy link|show \d+ more comments?|\d+|answered .{0,40}|asked .{0,40}|edited .{0,40}|"
    r"modified .{0,40}|viewed .{0,40}|\[edit\])$", re.I)


# ------------------------------------------------------------------ HTML

class _Parser(HTMLParser):
    """Text with headings marked as MARK<level>MARK<text> on their own line."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif self.skip:
            return
        elif tag in HEADINGS:
            self.out.append(f"\n{MARK}{HEADINGS[tag]}{MARK}")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in BLOCK_TAGS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self._in_title = False
        elif not self.skip and (tag in HEADINGS or tag in BLOCK_TAGS):
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)


_WS = re.compile(r"\s+")


def html_to_blocks(raw: str) -> tuple[str, list[tuple[int, str]]]:
    """Return (title, [(heading level or 0, text), ...]) in page order."""
    p = _Parser()
    try:
        p.feed(raw)
        p.close()
    except Exception:
        pass
    blocks: list[tuple[int, str]] = []
    for line in "".join(p.out).split("\n"):
        level = 0
        if line.startswith(MARK):
            _, lv, line = line.split(MARK, 2)
            level = int(lv)
        text = _WS.sub(" ", line).strip()
        text = re.sub(r"\s+([,.;:!?)])", r"\1", text)
        if text and text != "-":
            blocks.append((level, text))
    return html.unescape(p.title.strip()), blocks


def keep_path(path: str, exclude: re.Pattern | None) -> bool:
    if exclude and exclude.search(path):
        return False
    low = path.lower()
    if low.endswith((".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg",
                     ".webp", ".ico", ".woff", ".woff2", ".ttf", ".json", ".xml")):
        return False
    return True


# ------------------------------------------------------------------ chunks

_HASH = re.compile(r"^\s*#+(\s|$)")
_FENCE = re.compile(r"^\s*(```|~~~)")


def clean_line(line: str) -> str:
    """Neutralize anything Open WebUI's markdown splitter would act on inside a chunk."""
    line = _WS.sub(" ", line).strip()
    if _HASH.match(line):
        line = line.lstrip("#").strip()
    if _FENCE.match(line):
        line = line.replace("```", "'''").replace("~~~", "---")
    return line


def crumb(display: str, title: str, sections: tuple[str, ...]) -> str:
    parts = [display, title] + [s for s in sections if s and s != title]
    return " > ".join(p.strip()[:70] for p in parts if p and p.strip())[:170]


def _pieces(text: str, budget: int) -> list[str]:
    """Split a paragraph longer than budget at sentence, then word, boundaries."""
    out, cur = [], ""
    for s in re.split(r"(?<=[.!?])\s+", text):
        while len(s) > budget:
            cut = s.rfind(" ", 0, budget)
            cut = cut if cut > budget // 2 else budget
            if cur:
                out.append(cur)
                cur = ""
            out.append(s[:cut])
            s = s[cut:].lstrip()
        if len(cur) + len(s) + 1 > budget:
            if cur:
                out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


class Writer:
    """Collects chunks into numbered files; keeps consecutive headings distinct
    and drops duplicate copies.

    Open WebUI merges consecutive lines with identical heading metadata, so two
    chunks in a row with the same heading would be joined into one oversized
    chunk. A repeated heading gets " (cont.)".

    Some archives hold the same page under several addresses (Ready.gov, iFixit
    guides listed in several categories). A chunk whose text matches one already
    written for the pack is skipped, so a search's candidate slots are not
    filled with copies of one passage.
    """

    def __init__(self, out_dir: Path, pack_id: str):
        self.dir, self.pid = out_dir, pack_id
        self.buf: list[str] = []
        self.size = self.files = self.chunks = self.duplicates = 0
        self.last: str | None = None
        self.seen: set[bytes] = set()
        out_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _fingerprint(body: str) -> bytes:
        lines = [x for x in body.split("\n")
                 if not x.startswith("...") and not x.startswith("Full page with images:")]
        return hashlib.blake2b("\n".join(lines).strip().encode(), digest_size=12).digest()

    def add(self, header: str, body: str) -> None:
        fp = self._fingerprint(body)
        if fp in self.seen:
            self.duplicates += 1
            return
        self.seen.add(fp)
        if header == self.last:
            header += " (cont.)"
        self.last = header
        chunk = f"# {header}\n{body}"
        self.buf.append(chunk)
        self.size += len(chunk)
        self.chunks += 1
        if self.size >= PER_FILE:
            self.flush()

    def flush(self) -> None:
        if not self.buf:
            return
        self.files += 1
        target = self.dir / f"{self.pid}-{self.files:05d}.md"
        tmp = target.with_suffix(".tmp")
        tmp.write_text("\n\n".join(self.buf) + "\n")
        tmp.replace(target)
        self.buf, self.size, self.last = [], 0, None


def emit_article(w: Writer, display: str, title: str,
                 paras: list[tuple[tuple[str, ...], str, int | None]],
                 link: str | None = None) -> None:
    """Pack paragraphs into chunks of at most MAX_CHARS, preferring section breaks.

    paras: (section path, paragraph text, page number or None).
    A small section is folded into the current chunk under a [Section] marker
    instead of producing a tiny chunk of its own.
    """
    tail_line = f"Full page with images: {link}" if link else ""
    cur: list[str] = []
    cur_sec: tuple[str, ...] = ()
    cur_page: int | None = None
    tail = ""

    def header(sec, page):
        h = crumb(display, title, sec)
        return f"{h} (p. {page})" if page else h

    def budget(sec, page):
        # "# " + header + newline, room for a " (cont.)" the Writer may add,
        # and the link line.
        return (MAX_CHARS - len(header(sec, page)) - 3 - len(" (cont.)")
                - (len(tail_line) + 1 if tail_line else 0))

    def used():
        return sum(len(x) + 1 for x in cur)

    def close():
        nonlocal cur, tail
        real = [x for x in cur if not x.startswith("...")]
        if real:
            body = "\n".join(cur).strip()
            if tail_line:
                body += "\n" + tail_line
            w.add(header(cur_sec, cur_page), body)
            text_only = [x for x in real if not (x.startswith("[") and x.endswith("]"))] or real
            t = "\n".join(text_only)[-OVERLAP:]
            sp = t.find(" ")
            tail = t[sp + 1:] if sp >= 0 else t
        cur = []

    for sec, text, page in paras:
        text = clean_line(text)
        if not text:
            continue
        b = budget(sec, page)
        if cur and sec != cur_sec:
            if used() > b * 0.5:
                close()
                tail = ""
            else:
                label = " > ".join(s for s in sec if s)[:80]
                if label:
                    cur.append(f"[{label}]")
        if not cur:
            cur_sec, cur_page = sec, page
            if tail:
                cur.append("..." + tail)
        for piece in (_pieces(text, b - 10) if len(text) > b - 10 else [text]):
            if used() + len(piece) + 1 > b:
                if any(not x.startswith("...") for x in cur):
                    close()
                    cur_sec, cur_page = sec, page
                    if tail:
                        cur.append("..." + tail)
                if used() + len(piece) + 1 > b:
                    cur = []  # the repeated tail does not fit beside this piece
            cur.append(piece)
    close()


def _start(out_dir: Path) -> bool:
    """True if the pack still needs chunking; clears partial or outdated output."""
    done = out_dir / ".done"
    if done.exists() and done.read_text().split("\n", 1)[0].strip() == FORMAT:
        return False
    if out_dir.exists():
        for f in out_dir.iterdir():
            if f.is_file():
                f.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    return True


def _finish(out_dir: Path, w: Writer, articles: int, foreign: int = 0) -> dict:
    w.flush()
    (out_dir / ".done").write_text(f"{FORMAT}\n{articles} articles\n{w.chunks} chunks\n"
                                   f"{w.duplicates} duplicate chunks skipped\n"
                                   f"{foreign} non-English articles skipped\n")
    return {"files": w.files, "articles": articles, "chunks": w.chunks,
            "duplicates": w.duplicates, "foreign": foreign}


# ------------------------------------------------------------------ ZIM

def iter_pages(zim_path: Path, exclude_regex: str | None = None):
    """Yield (path, title, raw html) for each HTML article worth reading."""
    from libzim.reader import Archive

    arc = Archive(str(zim_path))
    exclude = re.compile(exclude_regex) if exclude_regex else None
    # libzim renamed the by-index accessor across versions.
    get = getattr(arc, "get_entry_by_id", None) or getattr(arc, "_get_entry_by_id")
    for i in range(arc.entry_count):
        try:
            entry = get(i)
            if entry.is_redirect or not keep_path(entry.path, exclude):
                continue
            item = entry.get_item()
            if not item.mimetype.startswith("text/html"):
                continue
            yield entry.path, entry.title, bytes(item.content).decode("utf-8", "replace")
        except Exception as ex:  # one broken entry must not stop the run
            print(f"  skipped entry {i}: {ex}", file=sys.stderr)


def article_paras(title: str, blocks: list[tuple[int, str]]):
    """Blocks to (section path, text, None), tracking h1-h4 as the section path."""
    stack = ["", "", "", ""]
    paras, size = [], 0
    for level, text in blocks:
        if level:
            if level == 1 and text.lower() == title.lower():
                continue
            stack[level - 1] = text
            stack[level:] = [""] * (4 - level)
            continue
        if NOISE.match(text):
            continue
        paras.append((tuple(s for s in stack if s), text, None))
        size += len(text)
    return paras, size


def chunk_zim(zim_path: Path, out_dir: Path, pack_id: str, display: str, wiki_base: str,
              exclude_regex: str | None = None, log=print) -> dict:
    """Chunk a ZIM archive; resumable per pack (a finished pack is skipped)."""
    if not _start(out_dir):
        return {"files": len(list(out_dir.glob("*.md"))), "skipped": True}
    book = zim_path.name.rsplit(".", 1)[0]
    w, articles, foreign = Writer(out_dir, pack_id), 0, 0
    for path, entry_title, raw in iter_pages(zim_path, exclude_regex):
        page_title, blocks = html_to_blocks(raw)
        title = (entry_title or page_title or path).strip()
        paras, size = article_paras(title, blocks)
        if size < MIN_ARTICLE:
            continue
        if not is_english(title + "\n" + "\n".join(t for _, t, _ in paras)[:4000]):
            foreign += 1
            continue
        link = f"{wiki_base.rstrip('/')}/content/{book}/{quote(path)}"
        emit_article(w, display, title, paras, link)
        articles += 1
        if articles % 5000 == 0:
            log(f"  {display}: {articles} articles, {w.chunks} chunks")
    res = _finish(out_dir, w, articles, foreign)
    log(f"  {display}: {articles} articles, {w.chunks} chunks in {w.files} files "
        f"({foreign} non-English articles and {w.duplicates} duplicate chunks skipped)")
    return res


# ------------------------------------------------------------------ PDF

# Per-part file names of multi-file books (Where There Is No Doctor) and the
# label shown in the chunk heading. Index and contents pages are skipped: they
# are lists of page numbers that match every search and answer none.
PART_LABELS = {"fm": "Front matter", "intr": "Introduction", "int": "Introduction",
               "gp": "Green Pages (medicines)", "vocab": "Vocabulary", "gloss": "Glossary",
               "resc": "Resources", "bm": "Back matter", "info": "Information"}
SKIP_PARTS = re.compile(r"(^|[-_])(indx|index|toc|contents)$", re.I)


def pdf_blocks(path: Path):
    """Yield (page, [(line text, font size, bold, in top/bottom margin), ...]) per text block."""
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTChar, LTTextContainer, LTTextLine

    for pno, page in enumerate(extract_pages(str(path), laparams=LAParams()), 1):
        height = float(page.height or 792)
        for el in page:
            if not isinstance(el, LTTextContainer):
                continue
            blk = []
            for line in el:
                if not isinstance(line, LTTextLine):
                    continue
                text = line.get_text().strip()
                chars = [c for c in line if isinstance(c, LTChar) and c.get_text().strip()]
                if not text or not chars:
                    continue
                size = max(c.size for c in chars)
                bold = all("bold" in (c.fontname or "").lower() for c in chars)
                margin = line.y0 > height * 0.92 or line.y1 < height * 0.08
                blk.append((text, size, bold, margin))
            if blk:
                yield pno, blk


def _pdf_paras(blocks: list) -> list[tuple[tuple[str, ...], str, int]]:
    """Find chapter and section headings by font size, weight and shape."""
    sizes: Counter = Counter()
    on_pages: Counter = Counter()
    pages = set()
    for pno, blk in blocks:
        pages.add(pno)
        for t in {t for t, _, _, margin in blk if margin}:
            on_pages[t] += 1
        for t, sz, _, _ in blk:
            sizes[round(sz)] += len(t)
    body = sizes.most_common(1)[0][0] if sizes else 10
    # Running headers and footers: short lines in the top or bottom margin that
    # repeat on many pages.
    running = {t for t, c in on_pages.items() if c >= max(4, len(pages) * 0.25) and len(t) < 80}
    big = sorted({round(sz) for _, blk in blocks for _, sz, _, _ in blk if sz >= body * 1.15},
                 reverse=True)

    def heading_level(t: str, sz: float, bold: bool) -> int:
        if len(t) > 90 or len(t) < 3 or t.endswith((".", ",", ";")) or not re.search(r"[A-Za-z]{3}", t):
            return 0
        if re.match(r"^(chapter|appendix|part)\s+[\dIVXA-Z]+\b", t, re.I):
            return 1
        if sz >= body * 1.15:
            return 1 if len(big) > 1 and round(sz) >= big[0] - 1 else 2
        if bold and sz >= body * 0.98 and len(t) < 70:
            return 2
        if t.isupper() and len(t) < 60 and len(t.split()) <= 8:
            return 2
        return 0

    chapter, section, paras = "", "", []
    joinable = False  # a chapter heading with no text after it yet ("CHAPTER 6" / "WATER")
    for pno, blk in blocks:
        para: list[str] = []
        for t, sz, bold, margin in blk:
            if margin and t in running:
                continue
            lv = heading_level(t, sz, bold) if len(blk) <= 3 or t == blk[0][0] else 0
            if lv:
                if para:
                    paras.append(((chapter, section), " ".join(para), pno))
                    para = []
                name = t.title() if t.isupper() else t
                if lv == 1 and joinable and len(chapter) + len(name) < 80:
                    chapter = f"{chapter} {name}"
                elif lv == 1:
                    chapter, section = name, ""
                    joinable = True
                else:
                    section = name
                    joinable = False
                continue
            joinable = False
            if re.fullmatch(r"\d{1,4}|page \d+|[\dA-Z]-\d+", t, re.I):
                continue  # page numbers
            para.append(t)
        if para:
            text = re.sub(r"(\w)- (\w)", r"\1\2", " ".join(para))  # rejoin hyphenated words
            paras.append(((chapter, section), text, pno))
    return [((c, s), t, p) for (c, s), t, p in paras]


def part_label(stem: str) -> str:
    m = re.search(r"[-_]([a-z]+|\d+)$", stem, re.I)
    if not m:
        return stem
    part = m.group(1).lower()
    return f"Ch. {int(part)}" if part.isdigit() else PART_LABELS.get(part, stem)


def chunk_pdfs(pdfs: list[Path], out_dir: Path, pack_id: str, display: str, log=print) -> dict:
    """Chunk a pack's PDF files. A single-file pack uses chapter/section headings;
    a multi-file book also names the part (Ch. 10, Green Pages, ...)."""
    if not _start(out_dir):
        return {"files": len(list(out_dir.glob("*.md"))), "skipped": True}
    w = Writer(out_dir, pack_id)
    used = [p for p in pdfs if not SKIP_PARTS.search(p.stem)]
    for path in used:
        try:
            paras = _pdf_paras(list(pdf_blocks(path)))
        except Exception as ex:
            log(f"  could not read {path.name}: {ex}")
            continue
        title = "" if len(pdfs) == 1 else part_label(path.stem)
        emit_article(w, display, title, paras)
    res = _finish(out_dir, w, len(used))
    log(f"  {display}: {len(used)} PDF files, {w.chunks} chunks in {w.files} files")
    return res
