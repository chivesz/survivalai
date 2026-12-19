"""Command-line entry point used by the installer and the `survivalai` command.

    python -m survivalai <command> [options]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config as cfgmod
from . import manifest
from .config import Paths


def _cfg_paths():
    cfg = cfgmod.load()
    return cfg, Paths(cfg)


def cmd_options(a):
    """Model options for given hardware, as JSON (for the installer)."""
    hw = manifest.Hardware(a.backend, a.vram, a.ram)
    doc = manifest.load_models()
    rec = manifest.recommended(doc, hw)
    out = []
    for o in manifest.options(doc, hw):
        out.append({
            "id": o.model["id"], "name": o.model["name"], "family": o.model["family"],
            "approx_gb": o.model["approx_gb"], "fits": o.fits, "reason": o.reason,
            "flavors": o.flavors, "tier": o.tier,
            "recommended": bool(rec and rec.model["id"] == o.model["id"]),
        })
    print(json.dumps(out))


def cmd_presets(a):
    doc = manifest.load_packs()
    out = {"default": doc.get("default_preset", "standard"), "presets": [], "packs": []}
    for key, p in doc["presets"].items():
        est = manifest.estimate_disk_gb(doc, p["packs"], a.model_gb)
        out["presets"].append({"id": key, "name": p["name"], "description": p["description"],
                               "packs": p["packs"], "estimate": est})
    for p in doc["packs"]:
        out["packs"].append({"id": p["id"], "name": p["name"], "category": p["category"],
                             "download_mb": p["download_mb"], "license": p["license"]})
    print(json.dumps(out))


def cmd_estimate(a):
    doc = manifest.load_packs()
    print(json.dumps(manifest.estimate_disk_gb(doc, a.packs.split(","), a.model_gb)))


def cmd_resolve(a):
    from . import download
    cfg, paths = _cfg_paths()
    paths.ensure()
    jobs = download.plan(cfg, paths, log=lambda m: print(m, file=sys.stderr))
    download.save_plan(jobs, paths)
    total = sum(j.size for j in jobs)
    print(json.dumps({"files": len(jobs), "known_bytes": total}))


def cmd_download(a):
    from . import download
    cfg, paths = _cfg_paths()
    download.run(paths, set(a.only.split(",")) if a.only else None)


def cmd_model_files(a):
    """flavor -> first GGUF path, plus the embedding and reranker models, from the resolved plan."""
    from . import download
    cfg, paths = _cfg_paths()
    out = {}
    for j in download.load_plan(paths):
        key = j.pack.split(":", 1)[1] if j.kind == "model" else (j.kind if j.kind in ("embedding", "reranker") else None)
        if key and key not in out:
            out[key] = j.dest  # shards are listed in order; the first one wins
    print(json.dumps(out))


def cmd_render(a):
    from . import render
    cfg, paths = _cfg_paths()
    files = json.loads(a.model_files) if a.model_files else None
    if files:
        for kind, key in (("embedding", "EMBED_MODEL_PATH"), ("reranker", "RERANK_MODEL_PATH")):
            if kind in files and not cfg.get(key):
                cfg[key] = files[kind]
        files = {k: v for k, v in files.items() if k not in ("embedding", "reranker")}
    for p in render.write_all(cfg, paths, files):
        print(p, file=sys.stderr)


def cmd_extract(a):
    """Turn every installed pack (ZIM or PDF) into context-prefixed chunk files."""
    from . import extract
    from .render import urls
    cfg, paths = _cfg_paths()
    packs = manifest.packs_by_id(manifest.load_packs())
    wiki = urls(cfg)["wiki"]
    plan = json.loads(paths.resolved_file.read_text())
    zims = {j["pack"]: Path(j["dest"]) for j in plan if j["kind"] == "zim"}
    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    for pid in [p for p in cfg.get("PACKS", "").split(",") if p]:
        pack = packs[pid]
        out = paths.text / pid
        if pid in zims:
            print(f"Chunking {pack['name']}", file=sys.stderr)
            extract.chunk_zim(zims[pid], out, pid, pack["name"], wiki,
                              pack["source"].get("exclude_path_regex"), log=log)
        else:
            pdfs = sorted((paths.pdf / pid).glob("*.pdf"))
            if pdfs:
                print(f"Chunking {pack['name']} ({len(pdfs)} PDF files)", file=sys.stderr)
                extract.chunk_pdfs(pdfs, out, pid, pack["name"], log=log)


def cmd_build_db(a):
    from . import upload
    cfg, paths = _cfg_paths()
    res = upload.build(cfg, paths)
    print(json.dumps(res))
    if res["failed"]:
        sys.exit(3)


def cmd_assistant(a):
    from . import assistant
    cfg, _ = _cfg_paths()
    assistant.setup(cfg)


def cmd_selftest(a):
    from . import assistant
    cfg, _ = _cfg_paths()
    sys.exit(0 if assistant.selftest(cfg) else 4)


def cmd_eval(a):
    from . import evaluate
    cfg, paths = _cfg_paths()
    res = evaluate.run(cfg, paths, mode="full" if a.full else "retrieval",
                       model=a.model, tag=a.tag, quick=a.quick)
    sys.exit(0 if res.get("ok", True) else 5)


def cmd_reset_db(a):
    """Delete the knowledge collections and the upload log so the next build starts fresh."""
    import shutil
    from . import pg
    from .owui import Client
    from .upload import collection_names
    cfg, paths = _cfg_paths()
    c = Client(cfg.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000"),
               cfg.get("OWUI_ADMIN_EMAIL", ""), cfg.get("OWUI_ADMIN_PASSWORD", ""),
               log=lambda m: print(m, file=sys.stderr))
    c.wait_ready()
    names = set(collection_names(cfg).values())
    for k in c.knowledge_list():
        if k.get("name") in names:
            c.req("DELETE", f"/api/v1/knowledge/{k['id']}/delete")
            print(f"deleted knowledge collection {k['name']} ({k['id']})", file=sys.stderr)
    # Leftover rows from interrupted builds (per-file copies) go too.
    try:
        pg.psql("DELETE FROM document_chunk WHERE collection_name LIKE 'file-%'")
    except pg.PGError as ex:
        print(f"  could not clean per-file rows: {ex}", file=sys.stderr)
    for f in (paths.upload_log, paths.progress_file, paths.state / "upload_mode"):
        f.unlink(missing_ok=True)
    if a.text:
        shutil.rmtree(paths.text, ignore_errors=True)
        paths.text.mkdir(parents=True, exist_ok=True)


def cmd_prune_zims(a):
    """Remove ZIM files that are no longer in the resolved plan (superseded versions)."""
    cfg, paths = _cfg_paths()
    plan = json.loads(paths.resolved_file.read_text())
    keep = {Path(j["dest"]).name for j in plan if j["kind"] == "zim"}
    for z in paths.zim.glob("*.zim"):
        if z.name not in keep:
            print(f"removing superseded {z.name}", file=sys.stderr)
            z.unlink()
            z.with_name(z.name + ".ok").unlink(missing_ok=True)


def cmd_progress(a):
    from .progress import human_bytes, human_duration, read_status
    _, paths = _cfg_paths()
    s = read_status(paths.progress_file)
    if not s:
        print("No database build has run yet.")
        return
    print(f"State: {s.get('state')}  {s.get('percent', 0):.1f}%  "
          f"{human_bytes(s.get('done_bytes'))} of {human_bytes(s.get('total_bytes'))}  "
          f"files {s.get('files_done')}/{s.get('files_total')}  "
          f"time left {human_duration(s.get('eta_sec'))}")


def cmd_stats_serve(a):
    from . import stats
    stats.serve(a.port)


def cmd_urls(a):
    from . import render
    cfg, _ = _cfg_paths()
    print(json.dumps(render.urls(cfg)))


def cmd_model_names(a):
    from . import render
    cfg, _ = _cfg_paths()
    print(json.dumps(render.model_names(cfg)))


def main(argv=None):
    p = argparse.ArgumentParser(prog="survivalai")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("options"); s.set_defaults(f=cmd_options)
    s.add_argument("--backend", required=True, choices=["nvidia", "amd", "cpu"])
    s.add_argument("--vram", type=float, default=0)
    s.add_argument("--ram", type=float, required=True)

    s = sub.add_parser("presets"); s.set_defaults(f=cmd_presets)
    s.add_argument("--model-gb", type=float, default=0)

    s = sub.add_parser("estimate"); s.set_defaults(f=cmd_estimate)
    s.add_argument("--packs", required=True)
    s.add_argument("--model-gb", type=float, default=0)

    sub.add_parser("resolve").set_defaults(f=cmd_resolve)
    s = sub.add_parser("download"); s.set_defaults(f=cmd_download)
    s.add_argument("--only", help="comma list of kinds: model,embedding,reranker,pdf,zim")
    sub.add_parser("model-files").set_defaults(f=cmd_model_files)
    s = sub.add_parser("render"); s.set_defaults(f=cmd_render)
    s.add_argument("--model-files", help="JSON from model-files")
    sub.add_parser("extract").set_defaults(f=cmd_extract)
    sub.add_parser("build-db").set_defaults(f=cmd_build_db)
    sub.add_parser("assistant").set_defaults(f=cmd_assistant)
    sub.add_parser("selftest").set_defaults(f=cmd_selftest)
    s = sub.add_parser("eval", help="score retrieval (and optionally answers) on the test questions")
    s.set_defaults(f=cmd_eval)
    s.add_argument("--full", action="store_true", help="ask the model too (slow: about a minute per question)")
    s.add_argument("--quick", action="store_true", help="a short subset, as used by the self-test")
    s.add_argument("--model", default="survival-assistant")
    s.add_argument("--tag", default="", help="name for the results file")
    sub.add_parser("progress").set_defaults(f=cmd_progress)
    s = sub.add_parser("reset-db"); s.set_defaults(f=cmd_reset_db)
    s.add_argument("--text", action="store_true", help="also delete extracted text")
    sub.add_parser("prune-zims").set_defaults(f=cmd_prune_zims)
    s = sub.add_parser("stats-serve"); s.set_defaults(f=cmd_stats_serve)
    s.add_argument("--port", type=int)
    sub.add_parser("urls").set_defaults(f=cmd_urls)
    sub.add_parser("model-names").set_defaults(f=cmd_model_names)

    a = p.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    main()
