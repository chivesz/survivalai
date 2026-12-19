"""Find the newest version of a ZIM archive.

Order of attempts:
  1. Kiwix OPDS catalog, filtered by exact book name
  2. Kiwix OPDS catalog, free-text search
  3. download.kiwix.org directory listing (name_YYYY-MM.zim)
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlencode

CATALOG = "https://library.kiwix.org/catalog/v2/entries"
DOWNLOAD = "https://download.kiwix.org/zim"
ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass
class ZimEntry:
    name: str
    url: str
    size: int
    updated: str
    language: str = ""
    title: str = ""

    @property
    def filename(self) -> str:
        return self.url.rsplit("/", 1)[-1]

    @property
    def sha256_url(self) -> str:
        return self.url + ".sha256"


def _text(el, tag: str) -> str:
    # Catalog elements are in the Atom namespace, but be tolerant of feeds
    # that use none.
    found = el.find(ATOM + tag)
    if found is None:
        found = el.find(tag)
    return (found.text or "").strip() if found is not None else ""


def parse_feed(xml_text: str) -> list[ZimEntry]:
    root = ET.fromstring(xml_text)
    entries = root.findall(ATOM + "entry") or root.findall("entry")
    out = []
    for e in entries:
        url, size = "", 0
        for link in list(e.findall(ATOM + "link")) + list(e.findall("link")):
            if link.get("type") == "application/x-zim" or "acquisition" in (link.get("rel") or ""):
                href = link.get("href") or ""
                if href.endswith(".zim.meta4") or href.endswith(".zim"):
                    url = href[:-len(".meta4")] if href.endswith(".meta4") else href
                    size = int(link.get("length") or 0)
                    break
        if not url:
            continue
        out.append(ZimEntry(
            name=_text(e, "name"),
            url=url,
            size=size,
            updated=_text(e, "updated"),
            language=_text(e, "language"),
            title=_text(e, "title"),
        ))
    return out


_DIR_LINK = re.compile(r'href="([^"/?]+?)_(\d{4}-\d{2})\.zim"')


def parse_listing(html: str, name: str, base_url: str) -> ZimEntry | None:
    best = None
    for fname, date in _DIR_LINK.findall(html):
        if fname != name:
            continue
        if best is None or date > best[1]:
            best = (fname, date)
    if not best:
        return None
    url = f"{base_url.rstrip('/')}/{best[0]}_{best[1]}.zim"
    return ZimEntry(name=name, url=url, size=0, updated=best[1])


def _newest(entries: list[ZimEntry]) -> ZimEntry | None:
    return max(entries, key=lambda e: e.updated) if entries else None


def resolve(source: dict, session=None, log=print) -> ZimEntry:
    import requests
    s = session or requests.Session()
    names = source.get("names") or []

    for name in names:
        try:
            r = s.get(f"{CATALOG}?{urlencode({'name': name, 'count': 20})}", timeout=60)
            if r.ok:
                hit = _newest([e for e in parse_feed(r.text) if e.name == name])
                if hit:
                    return hit
        except Exception as ex:  # network hiccup: try the next method
            log(f"  catalog lookup for {name} failed: {ex}")

    query = source.get("query")
    if query:
        try:
            r = s.get(f"{CATALOG}?{urlencode({'q': query, 'lang': 'eng', 'count': 50})}", timeout=60)
            if r.ok:
                entries = parse_feed(r.text)
                for name in names:
                    hit = _newest([e for e in entries if e.name == name])
                    if hit:
                        return hit
                words = [w for w in re.split(r"\W+", query.lower()) if w]
                loose = [e for e in entries
                         if all(w in (e.name + " " + e.title).lower() for w in words)]
                hit = _newest(loose)
                if hit:
                    log(f"  matched '{query}' to catalog entry {hit.name}")
                    return hit
        except Exception as ex:
            log(f"  catalog search for '{query}' failed: {ex}")

    d = source.get("dir")
    if d:
        base = f"{DOWNLOAD}/{d}/"
        try:
            r = s.get(base, timeout=60)
            if r.ok:
                for name in names:
                    hit = parse_listing(r.text, name, base)
                    if hit:
                        return hit
        except Exception as ex:
            log(f"  directory listing {base} failed: {ex}")

    raise LookupError(f"could not find a ZIM for {names or query}")
