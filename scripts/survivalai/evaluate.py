"""Score the Survival Assistant on the test questions in manifest/eval.yaml.

retrieval mode (default, fast): asks Open WebUI's search directly, with the
same collections and settings the assistant uses, and checks whether a
matching passage comes back and how high it ranks.

full mode (slow, about a minute per question on modest hardware): asks the
model through the chat API, so query rewriting, retrieval, reranking and the
answer are all included. Also checks that answers cite the library and that
questions outside the library are flagged as such.

Results are saved under the state directory (eval/) for comparing runs.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import yaml

from .config import MANIFEST_DIR, Paths
from .owui import Client, OWUIError
from .upload import collection_names

REFUSAL = re.compile(
    r"(not (in|from|covered|found|contained)|n[o']t (cover|contain|include|mention|address)|"
    r"no (information|relevant|mention)|isn'?t (in|covered|mentioned)|outside (the|my)|"
    r"library (does|doesn)|sources (do|don))", re.I)
CHUNK_FILE = re.compile(r"^([a-z0-9][a-z0-9.-]*?)-\d{5}\.md$")


def load_questions(path: Path | None = None) -> list[dict]:
    return yaml.safe_load((path or MANIFEST_DIR / "eval.yaml").read_text())["questions"]


def pack_of(meta: dict | None) -> str:
    """Pack id from a passage's file name (chunk files are <pack id>-00001.md)."""
    name = str((meta or {}).get("name") or (meta or {}).get("source") or "")
    m = CHUNK_FILE.match(Path(name).name)
    return m.group(1) if m else "?"


def keywords_match(text: str, groups: list[str]) -> bool:
    t = (text or "").lower()
    return all(any(alt.lower() in t for alt in g.split("|")) for g in groups)


def hit_rank(q: dict, passages: list[tuple[str, dict]]) -> int | None:
    if not q["packs"]:
        return None
    for i, (text, meta) in enumerate(passages, 1):
        if pack_of(meta) in q["packs"] and keywords_match(text, q["keywords"]):
            return i
    return None


def select(questions: list[dict], installed: set[str], quick: bool) -> list[dict]:
    out = []
    for q in questions:
        if quick and not q.get("quick"):
            continue
        if q["packs"] and not (set(q["packs"]) & installed):
            continue
        out.append(q)
    return out


def summarize(results: list[dict], mode: str) -> dict:
    ans = [r for r in results if r["answerable"]]
    out_of_lib = [r for r in results if not r["answerable"]]
    hits = [r for r in ans if r["hit_rank"]]
    s = {
        "answerable": len(ans),
        "hits": len(hits),
        "hit_rate": round(len(hits) / len(ans), 3) if ans else None,
        "mrr": round(sum(1 / r["hit_rank"] for r in hits) / len(ans), 3) if ans else None,
        "avg_secs": round(sum(r["secs"] for r in results) / len(results), 1) if results else None,
    }
    if mode == "full":
        s["cited"] = sum(r.get("cites", False) for r in ans)
        s["outside_flagged"] = sum(r.get("refused", False) for r in out_of_lib)
        s["outside_total"] = len(out_of_lib)
    return s


def _passages_from_query(res: dict) -> list[tuple[str, dict]]:
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    return list(zip(docs, metas))


def _passages_from_chat(res: dict) -> list[tuple[str, dict]]:
    out = []
    for s in res.get("sources") or []:
        out += list(zip(s.get("document") or [], s.get("metadata") or []))
    return out


def run(cfg: dict, paths: Paths, mode: str = "retrieval", model: str = "survival-assistant",
        tag: str = "", quick: bool = False, client: Client | None = None,
        out=sys.stderr, questions: list[dict] | None = None) -> dict:
    c = client or Client(cfg.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000"),
                         cfg.get("OWUI_ADMIN_EMAIL", ""), cfg.get("OWUI_ADMIN_PASSWORD", ""),
                         log=lambda m: print(m, file=out))
    c.wait_ready()
    installed = {p for p in cfg.get("PACKS", "").split(",") if p}
    qs = select(questions or load_questions(), installed, quick)
    if mode == "retrieval":
        qs = [q for q in qs if q["packs"]]  # outside-the-library questions need the model
    wanted = set(collection_names(cfg).values())
    ids = [k["id"] for k in c.knowledge_list() if k.get("name") in wanted]
    if not ids:
        print("No library collections found; build the database first.", file=out)
        return {"ok": False}

    results = []
    for q in qs:
        t0 = time.time()
        rec = {"id": q["id"], "q": q["q"], "answerable": bool(q["packs"])}
        try:
            if mode == "retrieval":
                passages = _passages_from_query(c.query_collections(ids, q["q"]))
            else:
                res = c.chat(model, q["q"], max_tokens=2000, timeout=1800)
                passages = _passages_from_chat(res)
                answer = (res.get("choices") or [{}])[0].get("message", {}).get("content", "")
                answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S)
                rec.update(answer=answer, cites=bool(re.search(r"\[\d+", answer)),
                           refused=bool(REFUSAL.search(answer)))
        except OWUIError as ex:
            passages = []
            rec["error"] = str(ex)[:300]
        rec["secs"] = round(time.time() - t0, 1)
        rec["packs"] = [pack_of(m) for _, m in passages]
        rec["hit_rank"] = hit_rank(q, passages)
        results.append(rec)
        extra = f" cites={rec.get('cites')} flagged={rec.get('refused')}" if mode == "full" else ""
        print(f"  {q['id']} hit={rec['hit_rank']} {rec['secs']}s{extra}", file=out)

    s = summarize(results, mode)
    print(f"\nRetrieval: {s['hits']}/{s['answerable']} questions found a matching passage "
          f"(MRR {s['mrr']}), {s['avg_secs']} s per question", file=out)
    if mode == "full":
        print(f"Answers citing the library: {s['cited']}/{s['answerable']}; "
              f"outside-the-library questions flagged: {s['outside_flagged']}/{s['outside_total']}",
              file=out)
    d = paths.state / "eval"
    d.mkdir(parents=True, exist_ok=True)
    name = f"results-{tag or time.strftime('%Y%m%d-%H%M%S')}-{mode}.json"
    (d / name).write_text(json.dumps({"summary": s, "results": results}, indent=1))
    print(f"Saved {d / name}", file=out)
    s["ok"] = s["hit_rate"] is None or s["hit_rate"] >= 0.6
    return s
