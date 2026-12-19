"""Runtime paths and the /etc/survivalai/config.env file.

config.env is a plain KEY=VALUE file so bash can `source` it and Python can
read it without extra dependencies.
"""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path

CONFIG_FILE = Path(os.environ.get("SURVIVALAI_CONFIG", "/etc/survivalai/config.env"))
REPO_DIR = Path(__file__).resolve().parents[2]
MANIFEST_DIR = REPO_DIR / "manifest"

_LINE = re.compile(r"^\s*([A-Z][A-Z0-9_]*)=(.*)$")


def load(path: Path | None = None) -> dict[str, str]:
    path = path or CONFIG_FILE
    cfg: dict[str, str] = {}
    if not path.exists():
        return cfg
    for raw in path.read_text().splitlines():
        m = _LINE.match(raw)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        try:
            parts = shlex.split(val, posix=True)
            val = parts[0] if parts else ""
        except ValueError:
            val = val.strip("'\"")
        cfg[key] = val
    return cfg


def save(cfg: dict[str, str], path: Path | None = None) -> None:
    path = path or CONFIG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# SurvivalAI configuration. Written by the installer; safe to edit."]
    for k in sorted(cfg):
        lines.append(f"{k}={shlex.quote(str(cfg[k]))}")
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


class Paths:
    """Standard locations, overridable through config for testing."""

    def __init__(self, cfg: dict[str, str] | None = None):
        cfg = cfg or {}
        self.data = Path(cfg.get("DATA_DIR", "/srv/survivalai"))
        self.logs = Path(cfg.get("LOG_DIR", "/var/log/survivalai"))
        self.state = Path(cfg.get("STATE_DIR", "/var/lib/survivalai"))
        self.models = self.data / "models"
        self.zim = self.data / "zim"
        self.pdf = self.data / "pdf"
        self.text = self.data / "text"
        self.caddy = self.data / "caddy"
        self.openwebui = self.data / "open-webui"
        self.run = self.data / "run"  # generated compose .env, Caddyfile, models.ini

    @property
    def progress_file(self) -> Path:
        return self.state / "db_progress.json"

    @property
    def upload_log(self) -> Path:
        return self.state / "uploaded.jsonl"

    @property
    def resolved_file(self) -> Path:
        return self.state / "resolved.json"

    def ensure(self) -> None:
        for p in (self.data, self.logs, self.state, self.models, self.zim,
                  self.pdf, self.text, self.caddy, self.openwebui, self.run):
            p.mkdir(parents=True, exist_ok=True)
