"""Build the knowledge base: upload the chunked library to Open WebUI, resumably.

Packs go into one of two knowledge collections by their tier in packs.yaml:
core (edited manuals and government guidance) and reference (everything
else). The assistant searches both and keeps the best passages from each, so
a large reference pack cannot crowd the core manuals out of an answer.

Progress is measured in bytes of text, not files, so a big iFixit file counts
more than a small Ready.gov one. Time remaining uses the rate over the last 30
minutes. The same numbers go to the terminal and to the dashboard.

The vector indexes are dropped before loading and built once at the end
(see pg.py), which is far faster than updating them row by row.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from . import manifest
from . import pg as pgmod
from .config import Paths
from .owui import Client, OWUIError
from .progress import RateWindow, human_bytes, render_bar, write_status

TIERS = ("core", "reference")
DEFAULT_NAMES = {"core": "Survival Core", "reference": "Survival Reference"}
DESCRIPTIONS = {
    "core": "Core references installed by SurvivalAI: survival and medical manuals "
            "and government preparedness guidance.",
    "reference": "Reference material installed by SurvivalAI: appropriate technology, "
                 "repair guides and community Q&A.",
}


def collection_names(cfg: dict) -> dict[str, str]:
    """tier -> knowledge collection name (overridable in config.env)."""
    return {t: cfg.get(f"KNOWLEDGE_{t.upper()}", DEFAULT_NAMES[t]) for t in TIERS}


def pack_tier(pack: dict) -> str:
    t = pack.get("tier", "reference")
    return t if t in TIERS else "reference"


def collect(paths: Paths, pack_ids: list[str]) -> list[tuple[str, Path, int]]:
    """(pack id, chunk file, weight in bytes) in upload order: core packs first."""
    packs = manifest.packs_by_id(manifest.load_packs())
    ordered = sorted(pack_ids, key=lambda p: TIERS.index(pack_tier(packs.get(p, {}))))
    items = []
    for pid in ordered:
        for t in sorted((paths.text / pid).glob("*.md")):
            items.append((pid, t, t.stat().st_size))
    return items


def _load_done(log_path: Path) -> dict[str, dict]:
    done = {}
    if log_path.exists():
        for line in log_path.read_text().splitlines():
            try:
                rec = json.loads(line)
                if "failed" in rec:
                    continue
                done[rec["path"]] = rec
            except (ValueError, KeyError):
                continue
    return done


def _empty_error(resp) -> bool:
    return resp.status_code == 400 and "empty" in resp.text.lower()


def _duplicate(resp) -> bool:
    return resp.status_code == 400 and "duplicate" in resp.text.lower()


def build(cfg: dict, paths: Paths, client: Client | None = None, out=sys.stderr,
          pg_run=None) -> dict:
    """Upload every chunk file not yet loaded, then rebuild the indexes.

    pg_run is the psql runner (tests pass a fake); None means the real one.
    """
    pg_run = pg_run or pgmod.psql
    pack_ids = [p for p in cfg.get("PACKS", "").split(",") if p]
    packs = manifest.packs_by_id(manifest.load_packs())
    items = collect(paths, pack_ids)
    done = _load_done(paths.upload_log)
    total = sum(w for _, _, w in items)
    done_bytes = sum(w for _, p, w in items if str(p) in done)
    files_done = sum(1 for _, p, _ in items if str(p) in done)

    c = client or Client(cfg.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000"),
                         cfg.get("OWUI_ADMIN_EMAIL", ""), cfg.get("OWUI_ADMIN_PASSWORD", ""),
                         log=lambda m: print(m, file=out))
    c.wait_ready()
    names = collection_names(cfg)
    tiers_used = {pack_tier(packs[pid]) for pid, _, _ in items if pid in packs}
    kids = {t: c.knowledge_ensure(names[t], DESCRIPTIONS[t]) for t in TIERS if t in tiers_used}
    pending = [it for it in items if str(it[1]) not in done]
    if pending:
        try:
            pgmod.drop_indexes(run=pg_run)
        except pgmod.PGError as ex:
            print(f"  could not drop indexes before loading ({ex}); continuing", file=out)

    # Open WebUI normally embeds a file once on upload and again when it is
    # added to a collection. Uploading with process=false skips the first pass;
    # if this version cannot add unprocessed files we fall back to processing.
    mode_file = paths.state / "upload_mode"
    mode = mode_file.read_text().strip() if mode_file.exists() else "auto"

    window = RateWindow()
    window.add(done_bytes)
    started = time.time()
    tty = out.isatty()
    current = ""

    def status(state: str, **extra):
        eta = window.eta(done_bytes, total)
        write_status(paths.progress_file, state=state, done_bytes=done_bytes,
                     total_bytes=total, files_done=files_done, files_total=len(items),
                     percent=round(100 * done_bytes / total, 2) if total else 100.0,
                     eta_sec=eta, rate_bps=window.rate(), current=current,
                     started=started, collections={names[t]: k for t, k in kids.items()}, **extra)
        return eta

    status("loading")
    with open(paths.upload_log, "a") as logf:
        for pid, path, weight in items:
            if str(path) in done:
                continue
            current = f"{pid}/{path.name}"
            kid = kids[pack_tier(packs[pid])]
            fid = None
            try:
                if mode in ("auto", "skip-process"):
                    fid = c.upload(path, process=False)
                    resp = c.add_file(kid, fid)
                    if _empty_error(resp):
                        c.delete_file(fid)
                        if mode == "skip-process":
                            raise OWUIError("unprocessed add rejected")
                        mode = "process"
                        mode_file.write_text(mode)
                        print("  this Open WebUI version needs files processed on upload; "
                              "switching mode", file=out)
                        fid = None
                    elif resp.ok or _duplicate(resp):
                        if mode == "auto":
                            mode = "skip-process"
                            mode_file.write_text(mode)
                    else:
                        raise OWUIError(f"add {path.name}: HTTP {resp.status_code} {resp.text[:200]}")
                if fid is None:
                    fid = c.upload(path, process=True)
                    c.wait_processed(fid)
                    resp = c.add_file(kid, fid)
                    if not (resp.ok or _duplicate(resp)):
                        raise OWUIError(f"add {path.name}: HTTP {resp.status_code} {resp.text[:200]}")
            except OWUIError as ex:
                print(f"\n  FAILED {current}: {ex}", file=out)
                logf.write(json.dumps({"path": str(path), "failed": str(ex), "ts": time.time()}) + "\n")
                logf.flush()
                # Failed files are retried on the next run (not recorded as done).
                done.pop(str(path), None)
                continue

            logf.write(json.dumps({"path": str(path), "file_id": fid, "bytes": weight,
                                   "ts": time.time()}) + "\n")
            logf.flush()
            done[str(path)] = {"file_id": fid}
            done_bytes += weight
            files_done += 1
            window.add(done_bytes)
            eta = status("loading")
            line = (render_bar(done_bytes / total if total else 1, eta) +
                    f"  {human_bytes(done_bytes)}/{human_bytes(total)}  {current[:40]}")
            if tty:
                out.write("\r" + line.ljust(120))
                out.flush()
            elif files_done % 25 == 0:
                print(line, file=out)
    if tty:
        out.write("\n")

    failed = len(items) - files_done
    current = ""
    if pending:
        status("indexing", failed=failed)
        print("Building the search indexes", file=out)
        try:
            pgmod.finalize(log=lambda m: print(m, file=out), run=pg_run)
        except pgmod.PGError as ex:
            # Searches still work without the indexes, only slower; Open WebUI
            # also recreates them on its next start.
            print(f"  index build failed: {ex}", file=out)
    status("complete" if failed == 0 else "incomplete", failed=failed)
    return {"files": len(items), "done": files_done, "failed": failed,
            "collections": {names[t]: k for t, k in kids.items()}}
