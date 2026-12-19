import json
import sqlite3

from survivalai import pg, stats
from survivalai.progress import write_status


def _collector(paths, store):
    c = stats.Collector.__new__(stats.Collector)
    c.cfg, c.paths = {}, paths
    c._db_cache, c._store_cache = (0.0, {}), (0.0, "unknown", {})
    c.vector_store = lambda: store
    return c


def _webui_db(paths, rows):
    paths.openwebui.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(paths.openwebui / "webui.db")
    con.execute("CREATE TABLE knowledge (id TEXT, name TEXT)")
    con.executemany("INSERT INTO knowledge VALUES (?, ?)", rows)
    con.commit()
    con.close()


def test_card_follows_pgvector_and_lists_collections_with_chunks(paths, monkeypatch):
    _webui_db(paths, [("k1", "Survival Core"), ("k2", "Survival Reference"), ("k3", "Old library")])
    monkeypatch.setattr(pg, "counts", lambda ids: ({"k1": 18521, "k2": 1300000, "k3": 0}, 9000))
    write_status(paths.progress_file, state="complete", files_done=567, files_total=567)
    d = _collector(paths, "pgvector").database()
    assert d["store"] == "pgvector" and d["state"] == "ready"
    assert d["collections"] == [{"name": "Survival Core", "chunks": 18521},
                                {"name": "Survival Reference", "chunks": 1300000}]
    assert d["chunks"] == 1318521 and d["size_mb"] == 9000


def test_card_reports_indexing_and_unsupported_store(paths, monkeypatch):
    _webui_db(paths, [("k1", "Survival Core")])
    monkeypatch.setattr(pg, "counts", lambda ids: ({"k1": 10}, 1))
    write_status(paths.progress_file, state="indexing", files_done=5, files_total=5)
    assert _collector(paths, "pgvector").database()["state"] == "indexing"
    d = _collector(paths, "qdrant").database()
    assert d["state"] == "unsupported" and d["chunks"] is None


def test_vector_store_reads_container_env(monkeypatch, paths):
    c = stats.Collector.__new__(stats.Collector)
    env = json.dumps(["PATH=/usr/bin", "VECTOR_DB=pgvector"])
    monkeypatch.setattr(stats, "_run", lambda cmd, timeout=5: env)
    assert c.vector_store() == "pgvector"
    monkeypatch.setattr(stats, "_run", lambda cmd, timeout=5: json.dumps(["PATH=/usr/bin"]))
    assert c.vector_store() == "chroma"      # Open WebUI's default when unset
    monkeypatch.setattr(stats, "_run", lambda cmd, timeout=5: "")
    assert c.vector_store() == "unknown"
