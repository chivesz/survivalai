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


def test_resolve_sources_falls_back_in_order(monkeypatch):
    from survivalai import hf
    tried = []

    def fake_resolve(repo, quants, s=None):
        tried.append(repo)
        if repo == "first/missing":
            raise LookupError("Hugging Face repo not found: first/missing")
        if repo == "second/no-f16":
            raise LookupError("no GGUF in second/no-f16 matches any of ['f16']")
        return [hf.HFFile(repo, "x-q8_0.gguf", 1, None)]

    monkeypatch.setattr(hf, "resolve", fake_resolve)
    spec = {"id": "emb", "sources": [{"repo": "first/missing", "quant": ["f16"]},
                                     {"repo": "second/no-f16", "quant": ["f16"]},
                                     {"repo": "third/ok", "quant": ["q8_0"]}]}
    repo, files = download.resolve_sources(spec, log=lambda m: None)
    assert repo == "third/ok" and files[0].name == "x-q8_0.gguf"
    assert tried == ["first/missing", "second/no-f16", "third/ok"]
    monkeypatch.setattr(hf, "resolve", lambda *a, **k: (_ for _ in ()).throw(LookupError("nope")))
    with pytest.raises(LookupError, match="no source has a GGUF for emb"):
        download.resolve_sources(spec, log=lambda m: None)
