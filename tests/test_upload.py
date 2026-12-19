import io
import json

import pytest

from survivalai import assistant, upload
from survivalai.owui import Client

from .fake_servers import FakeOWUI


@pytest.fixture
def library(paths):
    (paths.pdf / "fm21-76").mkdir(parents=True)
    (paths.pdf / "fm21-76" / "FM-21-76-Survival.pdf").write_bytes(b"%PDF-1.4 fake")
    t = paths.text / "appropedia"
    t.mkdir(parents=True)
    for i in range(1, 6):
        (t / f"appropedia-{i:05d}.md").write_text("x" * (1000 * i))
    return paths


def _client(srv):
    return Client(srv.url, log=lambda m: None)


def _run(cfg, paths, srv):
    return upload.build(cfg, paths, client=_client(srv), out=io.StringIO())


def test_build_skips_double_embedding_when_supported(base_cfg, library):
    srv = FakeOWUI(strict_add=False)
    try:
        res = _run(base_cfg, library, srv)
        assert res == {"files": 6, "done": 6, "failed": 0, "knowledge_id": res["knowledge_id"]}
        assert (library.state / "upload_mode").read_text() == "skip-process"
        assert not any(f["processed"] for f in srv.files.values())
        prog = json.loads(library.progress_file.read_text())
        assert prog["state"] == "complete" and prog["percent"] == 100.0
        assert len(srv.knowledge) == 1
    finally:
        srv.close()


def test_build_falls_back_when_unprocessed_add_rejected(base_cfg, library):
    srv = FakeOWUI(strict_add=True)
    try:
        res = _run(base_cfg, library, srv)
        assert res["done"] == 6 and res["failed"] == 0
        assert (library.state / "upload_mode").read_text() == "process"
        kid = res["knowledge_id"]
        assert len(srv.knowledge[kid]["files"]) == 6
        # the rejected unprocessed upload was cleaned up
        assert all(f["processed"] for f in srv.files.values())
    finally:
        srv.close()


def test_token_expiry_is_handled(base_cfg, library):
    srv = FakeOWUI(expire_every=5)
    try:
        res = _run(base_cfg, library, srv)
        assert res["done"] == 6
        assert srv.signins > 1
    finally:
        srv.close()


def test_resume_and_retry_failed(base_cfg, library):
    srv = FakeOWUI(fail_names={"appropedia-00003.md"})
    try:
        res = _run(base_cfg, library, srv)
        assert res["done"] == 5 and res["failed"] == 1
        assert json.loads(library.progress_file.read_text())["state"] == "incomplete"
        srv.fail_names.clear()
        uploads_before = len(srv.files)
        res = _run(base_cfg, library, srv)
        assert res["done"] == 6 and res["failed"] == 0
        assert len(srv.files) == uploads_before + 1   # only the failed file again
    finally:
        srv.close()


def test_progress_weights_by_bytes(base_cfg, library):
    items = upload.collect(library, ["fm21-76", "appropedia"])
    weights = {p.name: w for _, p, w in items}
    assert weights["appropedia-00005.md"] == 5000
    # the PDF carries the pack's measured text size (2 MB), not its file size
    assert weights["FM-21-76-Survival.pdf"] == 2 * 1024 * 1024


def test_assistant_setup_and_selftest(base_cfg, library):
    srv = FakeOWUI()
    try:
        base_cfg["OWUI_INTERNAL_URL"] = srv.url
        _run(base_cfg, library, srv)
        assert assistant.setup(base_cfg, out=io.StringIO()) == "survival-assistant"
        m = srv.models["survival-assistant"]
        assert m["base_model_id"] == "Qwen4-35B-A3B Default - Uncensored"
        assert m["params"]["function_calling"] == "default"
        assert m["meta"]["knowledge"][0]["name"] == upload.KNOWLEDGE_NAME
        assert srv.default_models == "survival-assistant"
        # second run updates instead of failing on a duplicate
        assistant.setup(base_cfg, out=io.StringIO())
        assert assistant.selftest(base_cfg, out=io.StringIO()) is True
    finally:
        srv.close()
