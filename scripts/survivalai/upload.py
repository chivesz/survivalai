"""Build the knowledge base: upload the library to Open WebUI, resumably.

Progress is measured in bytes of text, not files, so a 4 MB iFixit bundle
counts more than a 20 KB Ready.gov one. Time remaining uses the rate over the
last 30 minutes. The same numbers go to the terminal and to the dashboard.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from . import manifest
from .config import Paths
from .owui import Client, OWUIError
from .progress import RateWindow, human_bytes, render_bar, write_status

KNOWLEDGE_NAME = "Survival Library"
KNOWLEDGE_DESC = ("Offline survival, medical, repair and farming references "
                  "installed by SurvivalAI.")


def collect(paths: Paths, pack_ids: list[str]) -> list[tuple[str, Path, int]]:
    """(pack id, file, weight in bytes of text) in upload order."""
    packs = manifest.packs_by_id(manifest.load_packs())
    items = []
    for pid in pack_ids:
        pdfs = sorted((paths.pdf / pid).glob("*.pdf"))
        if pdfs:
            # PDF size says little about its text; spread the pack's measured
            # text size over its files instead.
            w = max(1, int(packs[pid]["text_mb"] * 1024 * 1024 / len(pdfs)))
            items += [(pid, p, w) for p in pdfs]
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


def build(cfg: dict, paths: Paths, client: Client | None = None, out=sys.stderr) -> dict:
    pack_ids = [p for p in cfg.get("PACKS", "").split(",") if p]
    items = collect(paths, pack_ids)
    done = _load_done(paths.upload_log)
    total = sum(w for _, _, w in items)
    done_bytes = sum(w for _, p, w in items if str(p) in done)
    files_done = sum(1 for _, p, _ in items if str(p) in done)

    c = client or Client(cfg.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000"),
                         cfg.get("OWUI_ADMIN_EMAIL", ""), cfg.get("OWUI_ADMIN_PASSWORD", ""),
                         log=lambda m: print(m, file=out))
    c.wait_ready()
    kid = c.knowledge_ensure(KNOWLEDGE_NAME, KNOWLEDGE_DESC)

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
                     started=started, knowledge_id=kid, **extra)
        return eta

    status("loading")
    with open(paths.upload_log, "a") as logf:
        for pid, path, weight in items:
            if str(path) in done:
                continue
            current = f"{pid}/{path.name}"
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
    status("complete" if failed == 0 else "incomplete", failed=failed)
    return {"files": len(items), "done": files_done, "failed": failed, "knowledge_id": kid}
