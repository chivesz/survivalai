"""Turn ZIM archives into plain-text bundles for the knowledge base.

Each bundle holds about 100 articles, which keeps the knowledge base to a
manageable number of files. Every article keeps a link to its full page in
Kiwix, because images and diagrams are lost in the text version.
"""
from __future__ import annotations

import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

SKIP_TAGS = {"script", "style", "nav", "header", "footer", "noscript", "svg",
             "form", "button", "select", "aside", "iframe", "template"}
BLOCK_TAGS = {"p", "div", "section", "article", "br", "tr", "table", "ul", "ol",
              "dl", "dt", "dd", "blockquote", "pre", "figure", "figcaption", "main"}
HEADINGS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####", "h5": "#####", "h6": "######"}
MIN_CHARS = 200


class _TextParser(HTMLParser):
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
            self.out.append("\n\n" + HEADINGS[tag] + " ")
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


_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n\s*\n\s*\n+")


def html_to_text(raw: str) -> tuple[str, str]:
    """Return (title, text)."""
    p = _TextParser()
    try:
        p.feed(raw)
        p.close()
    except Exception:
        pass
    text = "".join(p.out)
    text = "\n".join(_WS.sub(" ", line).strip() for line in text.splitlines())
    text = _NL.sub("\n\n", text).strip()
    return html.unescape(p.title.strip()), text


def keep_path(path: str, exclude: re.Pattern | None) -> bool:
    if exclude and exclude.search(path):
        return False
    low = path.lower()
    if low.endswith((".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg",
                     ".webp", ".ico", ".woff", ".woff2", ".ttf", ".json", ".xml")):
        return False
    return True


def iter_articles(zim_path: Path, exclude_regex: str | None = None):
    """Yield (path, title, text) for each HTML article worth keeping."""
    from libzim.reader import Archive

    arc = Archive(str(zim_path))
    exclude = re.compile(exclude_regex) if exclude_regex else None
    # libzim renamed the by-index accessor across versions.
    get = getattr(arc, "get_entry_by_id", None) or getattr(arc, "_get_entry_by_id")
    count = arc.entry_count
    for i in range(count):
        try:
            entry = get(i)
            if entry.is_redirect:
                continue
            path = entry.path
            if not keep_path(path, exclude):
                continue
            item = entry.get_item()
            if not item.mimetype.startswith("text/html"):
                continue
            title, text = html_to_text(bytes(item.content).decode("utf-8", "replace"))
            if len(text) < MIN_CHARS:
                continue
            yield path, (entry.title or title or path), text
        except Exception as ex:  # one broken entry must not stop the run
            print(f"  skipped entry {i}: {ex}", file=sys.stderr)


def bundle(zim_path: Path, out_dir: Path, pack_name: str, wiki_base: str,
           exclude_regex: str | None = None, per_file: int = 100,
           log=print) -> dict:
    """Write text bundles; resumable (finished bundles are kept)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    done = out_dir / ".done"
    if done.exists():
        n = len(list(out_dir.glob("*.md")))
        return {"files": n, "skipped": True}

    book = zim_path.name.rsplit(".", 1)[0]
    buf: list[str] = []
    idx = articles = 0

    def flush():
        nonlocal buf, idx
        if not buf:
            return
        idx += 1
        target = out_dir / f"{out_dir.name}-{idx:05d}.md"
        if not target.exists():
            tmp = target.with_suffix(".tmp")
            tmp.write_text("\n\n---\n\n".join(buf) + "\n")
            tmp.replace(target)
        buf = []

    for path, title, text in iter_articles(zim_path, exclude_regex):
        link = f"{wiki_base.rstrip('/')}/content/{book}/{quote(path)}"
        buf.append(f"# {title}\n\nFrom: {pack_name}\nFull page with images: {link}\n\n{text}")
        articles += 1
        if len(buf) >= per_file:
            flush()
            if idx % 20 == 0:
                log(f"  {pack_name}: {articles} articles, {idx} files")
    flush()
    done.write_text(f"{articles}\n")
    log(f"  {pack_name}: {articles} articles in {idx} files")
    return {"files": idx, "articles": articles}
