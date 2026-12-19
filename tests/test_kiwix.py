from survivalai import kiwix

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/"
      xmlns:opds="https://specs.opds.io/opds-1.2">
  <id>x</id>
  <entry>
    <id>urn:uuid:1</id>
    <title>Appropedia</title>
    <updated>2025-11-28T00:00:00Z</updated>
    <name>appropedia_en_all_maxi</name>
    <flavour>maxi</flavour>
    <language>eng</language>
    <link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim"
          length="519449600"
          href="https://download.kiwix.org/zim/other/appropedia_en_all_maxi_2025-11.zim.meta4"/>
  </entry>
  <entry>
    <id>urn:uuid:2</id>
    <title>Appropedia</title>
    <updated>2026-02-26T00:00:00Z</updated>
    <name>appropedia_en_all_maxi</name>
    <language>eng</language>
    <link rel="http://opds-spec.org/image/thumbnail" href="/catalog/v2/illustration/2/?size=48" type="image/png"/>
    <link rel="http://opds-spec.org/acquisition/open-access" type="application/x-zim"
          length="581632000"
          href="https://download.kiwix.org/zim/other/appropedia_en_all_maxi_2026-02.zim.meta4"/>
  </entry>
</feed>"""


def test_parse_feed_newest_and_direct_url():
    entries = kiwix.parse_feed(FEED)
    assert len(entries) == 2
    newest = max(entries, key=lambda e: e.updated)
    assert newest.url == "https://download.kiwix.org/zim/other/appropedia_en_all_maxi_2026-02.zim"
    assert newest.size == 581632000
    assert newest.filename == "appropedia_en_all_maxi_2026-02.zim"
    assert newest.sha256_url.endswith(".zim.sha256")
    assert newest.name == "appropedia_en_all_maxi"


LISTING = """<a href="ifixit_de_all_2026-03.zim">x</a>
<a href="ifixit_en_all_2025-06.zim">x</a>
<a href="ifixit_en_all_2025-12.zim">x</a>
<a href="ifixit_en_all_2025-12.zim.torrent">x</a>"""


def test_parse_listing_picks_newest_exact_name():
    e = kiwix.parse_listing(LISTING, "ifixit_en_all", "https://download.kiwix.org/zim/ifixit/")
    assert e.url == "https://download.kiwix.org/zim/ifixit/ifixit_en_all_2025-12.zim"
    assert kiwix.parse_listing(LISTING, "ifixit_fr_all", "x") is None


class FakeResp:
    def __init__(self, text, ok=True):
        self.text, self.ok = text, ok


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, timeout=None):
        self.calls.append(url)
        for key, val in self.routes.items():
            if key in url:
                return FakeResp(val)
        return FakeResp("", ok=False)


def test_resolve_falls_back_to_directory_listing():
    s = FakeSession({"download.kiwix.org/zim/ifixit/": LISTING,
                     "catalog": "<feed xmlns='http://www.w3.org/2005/Atom'></feed>"})
    e = kiwix.resolve({"names": ["ifixit_en_all"], "query": "ifixit", "dir": "ifixit"}, s, log=lambda m: None)
    assert e.filename == "ifixit_en_all_2025-12.zim"


def test_resolve_by_name():
    s = FakeSession({"name=appropedia": FEED})
    e = kiwix.resolve({"names": ["appropedia_en_all_maxi"]}, s, log=lambda m: None)
    assert e.updated.startswith("2026-02")
