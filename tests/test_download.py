import hashlib
import io

import pytest

from survivalai import download
from survivalai.download import Job

from .fake_servers import FakeFiles

DATA = bytes(range(256)) * 4096  # 1 MiB


@pytest.fixture
def srv():
    s = FakeFiles({"/model.gguf": DATA, "/a.zim": DATA, "/a.zim.sha256":
                   f"{hashlib.sha256(DATA).hexdigest()}  a.zim\n".encode()})
    yield s
    s.close()


def test_fetch_verifies_lfs_sha(tmp_path, srv):
    j = Job("model", "m", f"{srv.url}/model.gguf", str(tmp_path / "m" / "model.gguf"),
            len(DATA), hashlib.sha256(DATA).hexdigest())
    assert download.fetch(j, out=io.StringIO())
    assert (tmp_path / "m" / "model.gguf").read_bytes() == DATA
    assert (tmp_path / "m" / "model.gguf.ok").exists()
    # second call is a no-op
    assert download.fetch(j, out=io.StringIO())


def test_fetch_uses_sha256_url_and_rejects_mismatch(tmp_path, srv):
    good = Job("zim", "z", f"{srv.url}/a.zim", str(tmp_path / "a.zim"),
               sha256_url=f"{srv.url}/a.zim.sha256")
    assert download.fetch(good, out=io.StringIO())
    bad = Job("model", "m", f"{srv.url}/model.gguf", str(tmp_path / "b.gguf"), sha256="0" * 64)
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        download.fetch(bad, out=io.StringIO())
    assert not (tmp_path / "b.gguf").exists()


def test_fetch_resumes_partial_file(tmp_path, srv):
    dest = tmp_path / "model.gguf"
    (tmp_path / "model.gguf.part").write_bytes(DATA[:300_000])
    j = Job("model", "m", f"{srv.url}/model.gguf", str(dest), len(DATA),
            hashlib.sha256(DATA).hexdigest())
    assert download.fetch(j, out=io.StringIO())
    assert dest.read_bytes() == DATA


def test_optional_404_is_skipped(tmp_path, srv):
    j = Job("pdf", "p", f"{srv.url}/missing.pdf", str(tmp_path / "x.pdf"), optional=True)
    assert download.fetch(j, out=io.StringIO()) is False


def test_pdf_pattern_picks_newest_complete_edition(tmp_path, paths, monkeypatch):
    import datetime as dt
    year = dt.date.today().year
    files = {f"/b_{year - 1}_{p}.pdf": b"x" for p in ("fm", "01", "02")}
    files[f"/b_{year}_fm.pdf"] = b"x"  # only one part this year: incomplete edition
    s = FakeFiles(files)
    try:
        import requests
        src = {"url": s.url + "/b_{year}_{part}.pdf", "name": "B-{year}-{part}.pdf",
               "years_back": 2, "parts": ["fm", "01", "02", "03"], "min_parts": 2}
        jobs = download._plan_pattern("wtnd", src, paths, requests.Session(), log=lambda m: None)
        assert [j.url.rsplit("/", 1)[1] for j in jobs] == [
            f"b_{year - 1}_fm.pdf", f"b_{year - 1}_01.pdf", f"b_{year - 1}_02.pdf"]
    finally:
        s.close()
