"""Resolve and download the model and content packs, resumably, with checksums."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import hf, kiwix, manifest
from .config import Paths
from .progress import human_bytes, render_bar

UA = "SurvivalAI-installer (+https://github.com/chivesz/survivalai)"


@dataclass
class Job:
    kind: str           # model | embedding | reranker | pdf | zim
    pack: str           # pack id, or model id
    url: str
    dest: str
    size: int = 0
    sha256: str | None = None
    sha256_url: str | None = None
    optional: bool = False


def _session():
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = UA
    return s


# ---------------------------------------------------------------- planning

def plan(cfg: dict, paths: Paths, log=print) -> list[Job]:
    models_doc = manifest.load_models()
    packs_doc = manifest.load_packs()
    s = _session()
    jobs: list[Job] = []

    model = manifest.find_model(models_doc, cfg["MODEL_ID"])
    flavors = [cfg["MODEL_FLAVOR"]]
    if cfg.get("MODEL_BOTH_FLAVORS") == "yes":
        flavors += [f for f in model["flavors"] if f not in flavors]
    for flavor in flavors:
        fl = model["flavors"][flavor]
        log(f"Resolving {model['name']} ({flavor}) on Hugging Face: {fl['repo']}")
        for f in hf.resolve(fl["repo"], fl["quant"], s):
            jobs.append(Job("model", f"{model['id']}:{flavor}", f.url,
                            str(paths.models / flavor / f.name), f.size, f.sha256))

    for kind in ("embedding", "reranker"):
        spec = models_doc[kind]
        repo, files = resolve_sources(spec, s, log)
        log(f"Resolved {kind} model {spec['id']} from {repo}")
        for f in files:
            jobs.append(Job(kind, spec["id"], f.url,
                            str(paths.models / kind / f.name), f.size, f.sha256))

    by_id = manifest.packs_by_id(packs_doc)
    for pid in [p for p in cfg.get("PACKS", "").split(",") if p]:
        pack = by_id[pid]
        src = pack["source"]
        log(f"Resolving {pack['name']}")
        if src["type"] == "pdf":
            for f in src["files"]:
                jobs.append(Job("pdf", pid, f["url"], str(paths.pdf / pid / f["name"]),
                                optional=bool(f.get("optional"))))
        elif src["type"] == "pdf_pattern":
            jobs.extend(_plan_pattern(pid, src, paths, s, log))
        elif src["type"] == "zim":
            z = kiwix.resolve(src, s, log)
            jobs.append(Job("zim", pid, z.url, str(paths.zim / z.filename), z.size,
                            sha256_url=z.sha256_url))
        else:
            raise ValueError(f"unknown source type {src['type']} in pack {pid}")
    return jobs


def resolve_sources(spec: dict, s=None, log=print) -> tuple[str, list]:
    """First (repo, files) from spec['sources'] that has a matching GGUF.

    Several repos are listed because community GGUF conversions come and go;
    the order puts the preferred precision first.
    """
    sources = spec.get("sources") or [{"repo": spec["repo"], "quant": spec["quant"]}]
    errors = []
    for src in sources:
        try:
            return src["repo"], hf.resolve(src["repo"], src["quant"], s)
        except Exception as ex:  # missing repo, no matching file, gated repo
            errors.append(f"{src['repo']}: {ex}")
            log(f"  {src['repo']}: {ex}; trying the next source")
    raise LookupError(f"no source has a GGUF for {spec['id']}: " + "; ".join(errors))


def _plan_pattern(pid: str, src: dict, paths: Paths, s, log) -> list[Job]:
    year = dt.date.today().year
    for y in range(year, year - int(src.get("years_back", 3)) - 1, -1):
        found = []
        for part in src["parts"]:
            url = src["url"].format(year=y, part=part)
            try:
                r = s.head(url, allow_redirects=True, timeout=30)
            except Exception:
                continue
            if r.status_code == 200:
                name = src["name"].format(year=y, part=part)
                found.append(Job("pdf", pid, url, str(paths.pdf / pid / name),
                                 int(r.headers.get("content-length") or 0)))
        if len(found) >= int(src.get("min_parts", 1)):
            log(f"  using the {y} edition ({len(found)} files)")
            return found
    raise LookupError(f"no edition found for {pid}")


def save_plan(jobs: list[Job], paths: Paths) -> None:
    paths.resolved_file.write_text(json.dumps([asdict(j) for j in jobs], indent=1))


def load_plan(paths: Paths) -> list[Job]:
    return [Job(**j) for j in json.loads(paths.resolved_file.read_text())]


# ---------------------------------------------------------------- downloading

def sha256_file(path: Path, chunk: int = 8 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def _expected_sha(job: Job, s) -> str | None:
    if job.sha256:
        return job.sha256.lower()
    if job.sha256_url:
        try:
            r = s.get(job.sha256_url, timeout=30)
            if r.ok and r.text.strip():
                return r.text.split()[0].lower()
        except Exception:
            pass
    return None


def fetch(job: Job, s=None, out=sys.stderr) -> bool:
    """Download one job. Returns False only for a failed optional file."""
    s = s or _session()
    dest = Path(job.dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    done_marker = dest.with_name(dest.name + ".ok")
    if dest.exists() and done_marker.exists():
        return True

    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, 6):
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with s.get(job.url, headers=headers, stream=True, timeout=60,
                       allow_redirects=True) as r:
                if r.status_code == 416:  # already complete
                    break
                if r.status_code == 404 and job.optional:
                    print(f"  skipped (not found): {job.url}", file=out)
                    return False
                r.raise_for_status()
                if have and r.status_code != 206:
                    have = 0  # server ignored Range; start over
                total = have + int(r.headers.get("content-length") or 0) or job.size
                mode = "ab" if have else "wb"
                got, t0, last = have, time.time(), 0.0
                with open(part, mode) as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        got += len(chunk)
                        now = time.time()
                        if now - last > 1 and out.isatty():
                            rate = (got - have) / max(now - t0, 1e-6)
                            frac = got / total if total else 0
                            eta = (total - got) / rate if rate and total else None
                            out.write("\r  " + render_bar(frac, eta) +
                                      f" {human_bytes(got)}/{human_bytes(total)} {dest.name[:40]}")
                            out.flush()
                            last = now
                if out.isatty():
                    out.write("\n")
            break
        except Exception as ex:
            if attempt == 5:
                if job.optional:
                    print(f"  skipped after errors: {job.url} ({ex})", file=out)
                    return False
                raise
            wait = 5 * attempt
            print(f"  download error ({ex}); retrying in {wait}s", file=out)
            time.sleep(wait)

    want = _expected_sha(job, s)
    if want:
        print(f"  verifying checksum of {dest.name}", file=out)
        got = sha256_file(part)
        if got != want:
            part.unlink(missing_ok=True)
            raise RuntimeError(f"checksum mismatch for {dest.name}: expected {want}, got {got}")
    os.replace(part, dest)
    done_marker.write_text(want or "unverified")
    return True


def run(paths: Paths, only: set[str] | None = None, out=sys.stderr) -> None:
    jobs = load_plan(paths)
    if only:
        jobs = [j for j in jobs if j.kind in only]
    s = _session()
    total = sum(j.size for j in jobs)
    print(f"Downloading {len(jobs)} files ({human_bytes(total)} known size)", file=out)
    for i, j in enumerate(jobs, 1):
        print(f"[{i}/{len(jobs)}] {Path(j.dest).name}", file=out)
        fetch(j, s, out)
