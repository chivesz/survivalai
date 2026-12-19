import io
import json

import pytest

from survivalai import assistant, upload
from survivalai.owui import Client

from .fake_servers import FakeOWUI


class FakePG:
    """Records the SQL the uploader sends instead of running psql."""

    def __init__(self, table=True):
        self.sql: list[str] = []
        self.table = table

    def __call__(self, *statements):
        self.sql.extend(statements)
        s = statements[0]
        if "to_regclass" in s:
            return "t\n" if self.table else "f\n"
        if "DELETE" in s:
            return "7\n"
        return ""

    def has(self, fragment):
        return any(fragment in s for s in self.sql)


@pytest.fixture
def library(paths, base_cfg):
    base_cfg["PACKS"] = "fm21-76,appropedia"
    t = paths.text / "fm21-76"
    t.mkdir(parents=True)
    (t / "fm21-76-00001.md").write_text("# FM 21-76 Survival > Chapter 6\nBoil water.\n")
    t = paths.text / "appropedia"
    t.mkdir(parents=True)
    for i in range(1, 6):
        (t / f"appropedia-{i:05d}.md").write_text("x" * (1000 * i))
    return paths


def _client(srv):
    return Client(srv.url, log=lambda m: None)


def _run(cfg, paths, srv, pg=None):
    return upload.build(cfg, paths, client=_client(srv), out=io.StringIO(), pg_run=pg or FakePG())


def _names(srv, kid):
    return {srv.files[f]["name"] for f in srv.knowledge[kid]["files"]}


def test_packs_go_to_their_tier_collection(base_cfg, library):
    srv, pg = FakeOWUI(), FakePG()
    try:
        res = _run(base_cfg, library, srv, pg)
        assert res["done"] == 6 and res["failed"] == 0
        cols = res["collections"]
        assert set(cols) == {"Survival Core", "Survival Reference"}
        assert _names(srv, cols["Survival Core"]) == {"fm21-76-00001.md"}
        assert len(_names(srv, cols["Survival Reference"])) == 5
        prog = json.loads(library.progress_file.read_text())
        assert prog["state"] == "complete" and prog["collections"] == cols
    finally:
        srv.close()


def test_indexes_dropped_before_and_rebuilt_after(base_cfg, library):
    srv, pg = FakeOWUI(), FakePG()
    try:
        _run(base_cfg, library, srv, pg)
        drop = next(i for i, s in enumerate(pg.sql) if s.startswith("DROP INDEX"))
        delete = next(i for i, s in enumerate(pg.sql) if "collection_name LIKE 'file-%'" in s)
        hnsw = next(i for i, s in enumerate(pg.sql) if "USING hnsw (vector halfvec_cosine_ops)" in s)
        assert drop < delete < hnsw
        assert pg.has("VACUUM ANALYZE document_chunk") and pg.has("USING GIN")
        # nothing new to load: the indexes are left alone
        pg2 = FakePG()
        _run(base_cfg, library, srv, pg2)
        assert pg2.sql == []
    finally:
        srv.close()


def test_collection_names_can_be_overridden(base_cfg, library):
    base_cfg.update(KNOWLEDGE_CORE="Manuals", KNOWLEDGE_REFERENCE="Extras")
    srv = FakeOWUI()
    try:
        assert set(_run(base_cfg, library, srv)["collections"]) == {"Manuals", "Extras"}
    finally:
        srv.close()


def test_build_skips_double_embedding_when_supported(base_cfg, library):
    srv = FakeOWUI(strict_add=False)
    try:
        _run(base_cfg, library, srv)
        assert (library.state / "upload_mode").read_text() == "skip-process"
        assert not any(f["processed"] for f in srv.files.values())
    finally:
        srv.close()


def test_build_falls_back_when_unprocessed_add_rejected(base_cfg, library):
    srv = FakeOWUI(strict_add=True)
    try:
        res = _run(base_cfg, library, srv)
        assert res["done"] == 6 and res["failed"] == 0
        assert (library.state / "upload_mode").read_text() == "process"
        assert all(f["processed"] for f in srv.files.values())
    finally:
        srv.close()


def test_token_expiry_is_handled(base_cfg, library):
    srv = FakeOWUI(expire_every=5)
    try:
        assert _run(base_cfg, library, srv)["done"] == 6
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


def test_progress_weights_by_bytes_core_first(base_cfg, library):
    items = upload.collect(library, ["appropedia", "fm21-76"])
    assert items[0][0] == "fm21-76"                  # core packs load first
    weights = {p.name: w for _, p, w in items}
    assert weights["appropedia-00005.md"] == 5000


def test_assistant_and_medic_setup(base_cfg, library):
    srv = FakeOWUI()
    try:
        base_cfg["OWUI_INTERNAL_URL"] = srv.url
        _run(base_cfg, library, srv)
        assert assistant.setup(base_cfg, out=io.StringIO()) == "survival-assistant"
        a, m = srv.models["survival-assistant"], srv.models["survival-medic"]
        for mod in (a, m):
            assert mod["base_model_id"] == "Qwen4-35B-A3B Default - Uncensored"
            # attached knowledge is only searched automatically in legacy mode
            assert mod["params"]["function_calling"] == "legacy"
            assert mod["params"]["temperature"] == 0.3
        assert [k["name"] for k in a["meta"]["knowledge"]] == ["Survival Core", "Survival Reference"]
        assert [k["name"] for k in m["meta"]["knowledge"]] == ["Survival Core"]
        assert "US Army FM 21-76 Survival Manual" in a["params"]["system"]
        assert "Appropedia" in a["params"]["system"] and "Appropedia" not in m["params"]["system"]
        assert srv.default_models == "survival-assistant"
        assert srv.model_order[:2] == ["survival-assistant", "survival-medic"]
        # retrieval settings applied through the API
        r = srv.retrieval
        assert r["ENABLE_RAG_HYBRID_SEARCH"] is True and r["TOP_K"] == 12 and r["TOP_K_RERANKER"] == 6
        assert r["RAG_RERANKING_ENGINE"] == "external"
        assert r["RAG_EXTERNAL_RERANKER_URL"] == "http://reranker:8082/v1/rerank"
        e = srv.embedding
        assert e["RAG_EMBEDDING_MODEL"] == "snowflake-arctic-embed-m-v1.5"
        assert e["RAG_EMBEDDING_QUERY_PREFIX"].endswith("passages: ")
        assert e["RAG_EMBEDDING_BATCH_SIZE"] == 64         # untouched settings kept
        # second run updates instead of failing on a duplicate
        assistant.setup(base_cfg, out=io.StringIO())
        assert assistant.selftest(base_cfg, out=io.StringIO()) is True
    finally:
        srv.close()


def test_no_medic_without_core_packs(base_cfg, library):
    base_cfg["PACKS"] = "appropedia"
    srv = FakeOWUI()
    try:
        base_cfg["OWUI_INTERNAL_URL"] = srv.url
        _run(base_cfg, library, srv)
        assistant.setup(base_cfg, out=io.StringIO())
        assert "survival-medic" not in srv.models
        assert [k["name"] for k in srv.models["survival-assistant"]["meta"]["knowledge"]] == [
            "Survival Reference"]
    finally:
        srv.close()
