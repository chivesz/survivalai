"""Dashboard server: serves the homepage and a JSON stats endpoint.

Runs on the host (not in a container) so it can read GPU counters, process
memory and the database files directly. Listens on localhost only; Caddy
publishes it.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config as cfgmod
from . import render
from .config import REPO_DIR, Paths
from .progress import read_status

HOMEPAGE = REPO_DIR / "homepage"


def _run(cmd: list[str], timeout: float = 5) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _read(path: str | Path, default: str = "") -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


# ------------------------------------------------------------------ hardware

def detect_hardware() -> dict:
    """Hardware names, read once at service start (i.e. each boot)."""
    cpu = ""
    for line in _read("/proc/cpuinfo").splitlines():
        if line.startswith("model name"):
            cpu = line.split(":", 1)[1].strip()
            break
    threads = os.cpu_count() or 0
    mem_kb = 0
    m = re.search(r"MemTotal:\s+(\d+)", _read("/proc/meminfo"))
    if m:
        mem_kb = int(m.group(1))
    gpu = {"vendor": "none", "name": ""}
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if out.strip():
        name, total = [x.strip() for x in out.splitlines()[0].split(",")[:2]]
        gpu = {"vendor": "nvidia", "name": name, "vram_mb": int(float(total))}
    else:
        card = _amd_card()
        if card:
            name = _read(card / "product_name") or _lspci_gpu_name() or "AMD GPU"
            gpu = {"vendor": "amd", "name": name,
                   "vram_mb": int(_read(card / "mem_info_vram_total", "0")) // (1 << 20)}
    return {"cpu": cpu, "threads": threads, "ram_mb": mem_kb // 1024, "gpu": gpu,
            "detected_at": time.time()}


def _amd_card() -> Path | None:
    for dev in sorted(Path("/sys/class/drm").glob("card*/device")):
        if _read(dev / "vendor") == "0x1002" and (dev / "mem_info_vram_total").exists():
            return dev
    return None


def _lspci_gpu_name() -> str:
    for line in _run(["lspci"]).splitlines():
        if re.search(r"VGA|3D|Display", line) and re.search(r"AMD|ATI", line):
            return line.split(":", 2)[-1].strip()
    return ""


# ------------------------------------------------------------------ live stats

class Collector:
    def __init__(self, cfg: dict, paths: Paths):
        self.cfg = cfg
        self.paths = paths
        self.hw = detect_hardware()
        (paths.state / "hardware.json").write_text(json.dumps(self.hw))
        self._cpu_prev = self._cpu_times()
        self._db_cache: tuple[float, dict] = (0.0, {})
        self._store_cache: tuple[float, str, dict] = (0.0, "unknown", {})
        self._lock = threading.Lock()

    @staticmethod
    def _cpu_times() -> tuple[int, int]:
        parts = _read("/proc/stat").splitlines()[0].split()[1:]
        vals = [int(x) for x in parts]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return sum(vals), idle

    def cpu(self) -> dict:
        with self._lock:
            total, idle = self._cpu_times()
            pt, pi = self._cpu_prev
            self._cpu_prev = (total, idle)
        dt = total - pt
        pct = 100.0 * (1 - (idle - pi) / dt) if dt > 0 else 0.0
        load = _read("/proc/loadavg").split()[:3]
        return {"name": self.hw["cpu"], "threads": self.hw["threads"],
                "percent": round(pct, 1), "load": load}

    def gpu(self) -> dict:
        g = dict(self.hw["gpu"])
        if g["vendor"] == "nvidia":
            out = _run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,"
                        "temperature.gpu,power.draw", "--format=csv,noheader,nounits"])
            if out.strip():
                f = [x.strip() for x in out.splitlines()[0].split(",")]
                g.update(util=_num(f[0]), vram_used_mb=_num(f[1]), vram_mb=_num(f[2]),
                         temp_c=_num(f[3]), power_w=_num(f[4]))
        elif g["vendor"] == "amd":
            card = _amd_card()
            if card:
                g.update(util=_num(_read(card / "gpu_busy_percent")),
                         vram_used_mb=int(_read(card / "mem_info_vram_used", "0")) // (1 << 20))
                temps = list(card.glob("hwmon/hwmon*/temp1_input"))
                if temps:
                    g["temp_c"] = int(_read(temps[0], "0")) / 1000
        return g

    def memory(self) -> dict:
        info = {}
        for line in _read("/proc/meminfo").splitlines():
            k, _, v = line.partition(":")
            info[k] = int(v.split()[0]) if v.split() else 0
        total = info.get("MemTotal", 0)
        avail = info.get("MemAvailable", 0)
        used = total - avail
        model_kb = 0
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            if _read(f"/proc/{pid}/comm") != "llama-server":
                continue
            cmd = _read(f"/proc/{pid}/cmdline").replace("\0", " ")
            if "--embedding" in cmd:
                continue
            m = re.search(r"VmRSS:\s+(\d+)", _read(f"/proc/{pid}/status"))
            if m:
                model_kb += int(m.group(1))
        # mmap'd model weights show up as page cache, so RSS is the honest figure.
        model_kb = min(model_kb, used)
        return {"total_mb": total // 1024, "used_mb": used // 1024,
                "model_mb": model_kb // 1024, "programs_mb": (used - model_kb) // 1024}

    def disk(self) -> dict:
        try:
            u = shutil.disk_usage(self.paths.data)
        except OSError:
            u = shutil.disk_usage("/")
        return {"total_gb": round(u.total / 2**30, 1), "used_gb": round(u.used / 2**30, 1),
                "free_gb": round(u.free / 2**30, 1)}

    # The database card follows whatever vector store the running Open WebUI
    # container is set to use (VECTOR_DB), and lists the knowledge collections
    # that actually hold chunks there. Nothing is looked up by a fixed name, so
    # renamed or added collections stay accurate. Store and collections are
    # checked every 60 s; chunk counts every 30 s.
    def vector_store(self) -> str:
        out = _run(["docker", "inspect", "survivalai-open-webui", "--format",
                    "{{json .Config.Env}}"], timeout=10)
        try:
            env = dict(e.split("=", 1) for e in json.loads(out) if "=" in e)
        except ValueError:
            return "unknown"
        return (env.get("VECTOR_DB") or "chroma").strip().lower()

    def knowledge_collections(self) -> dict[str, str]:
        """id -> name, from Open WebUI's own database (read-only)."""
        db = self.paths.openwebui / "webui.db"
        if not db.exists():
            return {}
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
            rows = con.execute("SELECT id, name FROM knowledge").fetchall()
            con.close()
            return dict(rows)
        except sqlite3.Error:
            return {}

    def database(self) -> dict:
        from . import pg
        now = time.time()
        cached_at, cached = self._db_cache
        if now - cached_at < 30:
            base = cached
        else:
            if now - self._store_cache[0] > 60:
                self._store_cache = (now, self.vector_store(), self.knowledge_collections())
            _, store, names = self._store_cache
            base = {"store": store, "collections": [], "chunks": None, "size_mb": None}
            if store == "pgvector":
                try:
                    counts, size = pg.counts(list(names))
                    base["collections"] = [{"name": names[i], "chunks": n}
                                           for i, n in counts.items() if n and i in names]
                    base["collections"].sort(key=lambda c: c["name"])
                    base["chunks"] = sum(c["chunks"] for c in base["collections"])
                    base["size_mb"] = size
                except pg.PGError:
                    pass
            self._db_cache = (now, base)
        prog = read_status(self.paths.progress_file)
        if base.get("store") not in ("pgvector", "unknown"):
            state = "unsupported"
        else:
            state = prog.get("state", "empty" if not base.get("chunks") else "ready")
            if state == "complete":
                state = "ready"
        return {**base, "state": state, "documents": prog.get("files_done"),
                "documents_total": prog.get("files_total"), "percent": prog.get("percent"),
                "eta_sec": prog.get("eta_sec"), "current": prog.get("current"),
                "stale": bool(prog) and state == "loading" and now - prog.get("updated", now) > 900}

    def model(self) -> dict:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{render.PORTS['llama']}/models", timeout=3) as r:
                data = json.loads(r.read()).get("data", [])
        except Exception:
            return {"state": "stopped", "loaded": None}
        loaded = [m.get("id") for m in data
                  if str((m.get("status") or {}).get("value", "")).lower() == "loaded"]
        return {"state": "running", "loaded": loaded[0] if loaded else None,
                "available": [m.get("id") for m in data]}

    def tasks(self) -> dict:
        running = _read(self.paths.state / "current_task")
        timers = []
        for line in _run(["systemctl", "list-timers", "--all", "--no-legend",
                          "--no-pager", "survivalai-*"]).splitlines():
            m = re.search(r"(survivalai-[\w.-]+)\.timer", line)
            if m:
                nxt = line.split(m.group(0))[0].strip()
                timers.append({"name": m.group(1), "next": nxt.split("  ")[0]})
        return {"running": running or None, "timers": timers}

    def snapshot(self) -> dict:
        return {"time": time.time(), "cpu": self.cpu(), "gpu": self.gpu(),
                "memory": self.memory(), "disk": self.disk(), "database": self.database(),
                "model": self.model(), "tasks": self.tasks()}


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def site_config(cfg: dict) -> dict:
    """Title and buttons. Override with /etc/survivalai/homepage.json."""
    u = render.urls(cfg)
    conf = {
        "title": cfg.get("TITLE", "SurvivalAI"),
        "buttons": [
            {"label": "Survival Assistant", "url": u["chat"],
             "description": "Chat with the library (Open WebUI)"},
            {"label": "Library", "url": u["wiki"],
             "description": "Full offline pages with images (Kiwix)"},
            {"label": "Model chat", "url": u["llm"],
             "description": "Plain chat with the model (llama.cpp)"},
        ],
        "https": cfg.get("HTTPS", "yes") == "yes",
        "cert_url": "/survivalai-root.crt",
    }
    override = Path(os.environ.get("SURVIVALAI_HOMEPAGE", "/etc/survivalai/homepage.json"))
    if override.exists():
        try:
            conf.update(json.loads(override.read_text()))
        except ValueError:
            pass
    return conf


def serve(port: int | None = None) -> None:
    cfg = cfgmod.load()
    paths = Paths(cfg)
    paths.state.mkdir(parents=True, exist_ok=True)
    col = Collector(cfg, paths)
    site = site_config(cfg)

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(HOMEPAGE), **kw)

        def log_message(self, *a):
            pass

        def _json(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.startswith("/api/stats"):
                return self._json(col.snapshot())
            if self.path.startswith("/api/config"):
                return self._json({**site, "hardware": col.hw})
            return super().do_GET()

    port = port or render.PORTS["home"]
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
