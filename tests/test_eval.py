import io
import json

from survivalai import evaluate, manifest
from survivalai.owui import Client

from .fake_servers import FakeOWUI


def test_pack_of_reads_chunk_file_names():
    assert evaluate.pack_of({"name": "fm21-76-00001.md"}) == "fm21-76"
    assert evaluate.pack_of({"name": "gardening-se-00042.md"}) == "gardening-se"
    assert evaluate.pack_of({"source": "something.pdf"}) == "?"
    assert evaluate.pack_of(None) == "?"


def test_keyword_groups():
    assert evaluate.keywords_match("Use a Solar Still at night", ["solar still|belowground still"])
    assert evaluate.keywords_match("tomato leaves turn yellow", ["tomato", "yellow"])
    assert not evaluate.keywords_match("tomato leaves", ["tomato", "yellow"])


def test_questions_reference_real_packs():
    packs = set(manifest.packs_by_id(manifest.load_packs()))
    qs = evaluate.load_questions()
    assert len({q["id"] for q in qs}) == len(qs) == 30
    for q in qs:
        assert set(q["packs"]) <= packs, q["id"]
        assert bool(q["packs"]) == bool(q["keywords"]), q["id"]
    assert any(q.get("quick") for q in qs)


def test_select_skips_questions_for_missing_packs():
    qs = evaluate.load_questions()
    sel = evaluate.select(qs, {"fm21-76"}, quick=False)
    assert all(not q["packs"] or "fm21-76" in q["packs"] for q in sel)
    assert any(not q["packs"] for q in sel)       # outside-the-library questions kept


def test_retrieval_run_scores_and_saves(base_cfg, paths):
    base_cfg["PACKS"] = "fm21-76,readygov"
    srv = FakeOWUI(corpus=[
        ("# FM 21-76 Survival > Chapter 1\nS - Size up the situation, the acronym SURVIVAL.",
         "fm21-76-00001.md", None),
        ("# Ready.gov > Water\nStore one gallon of water per person per day.",
         "readygov-00001.md", None),
    ])
    try:
        c = Client(srv.url, log=lambda m: None)
        for name in ("Survival Core", "Survival Reference"):
            c.knowledge_ensure(name, "")
        qs = [q for q in evaluate.load_questions() if q["id"] in ("q07", "q14", "q12", "q28")]
        s = evaluate.run(base_cfg, paths, client=c, out=io.StringIO(), questions=qs, tag="t")
        assert s["answerable"] == 3 and s["hits"] == 2      # bow-and-drill not in this corpus
        saved = json.loads((paths.state / "eval" / "results-t-retrieval.json").read_text())
        assert {r["id"] for r in saved["results"]} == {"q07", "q14", "q12"}
    finally:
        srv.close()


def test_full_run_counts_citations(base_cfg, paths):
    base_cfg["PACKS"] = "fm21-76"
    srv = FakeOWUI()
    try:
        c = Client(srv.url, log=lambda m: None)
        c.knowledge_ensure("Survival Core", "")
        qs = [{"id": "x", "q": "How long do I boil water?", "packs": ["fm21-76"], "keywords": ["boil"]}]
        s = evaluate.run(base_cfg, paths, mode="full", client=c, out=io.StringIO(), questions=qs)
        assert s["hits"] == 1 and s["cited"] == 1
        assert srv.chats[0]["max_tokens"] == 2000
    finally:
        srv.close()
