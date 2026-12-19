"""Resolve GGUF files on Hugging Face from a repo and a quant pattern.

Uses the public tree API, which returns file sizes and the LFS sha256 for each
file, so downloads can be verified without hard-coding checksums.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

HF = "https://huggingface.co"
_SHARD = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)


@dataclass
class HFFile:
    repo: str
    path: str
    size: int
    sha256: str | None

    @property
    def url(self) -> str:
        return f"{HF}/{self.repo}/resolve/main/{self.path}"

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


def list_tree(repo: str, session=None) -> list[dict]:
    import requests
    s = session or requests.Session()
    url = f"{HF}/api/models/{repo}/tree/main?recursive=1"
    items: list[dict] = []
    while url:
        r = s.get(url, timeout=60)
        if r.status_code == 404:
            raise LookupError(f"Hugging Face repo not found: {repo}")
        r.raise_for_status()
        items.extend(r.json())
        url = r.links.get("next", {}).get("url")
    return items


def _quant_regex(pattern: str) -> re.Pattern:
    esc = re.escape(pattern)
    # A plain "Q4_K_M" must not pick up Unsloth's "UD-Q4_K_M" dynamic quants
    # unless asked for, so the two can be listed in order of preference.
    guard = "" if pattern.upper().startswith("UD-") else r"(?<!UD-)"
    return re.compile(rf"(?<![A-Za-z0-9]){guard}{esc}(?![A-Za-z0-9])", re.I)


def _group_key(path: str) -> str:
    return _SHARD.sub(".gguf", path)


def pick(items: list[dict], repo: str, quants: list[str]) -> list[HFFile]:
    """Return the GGUF file(s) for the first quant pattern that matches.

    Split models come back as all their shards in order; the first one is the
    file llama.cpp is pointed at.
    """
    ggufs = [
        it for it in items
        if it.get("type", "file") == "file"
        and it["path"].lower().endswith(".gguf")
        and "mmproj" not in it["path"].lower()
        and "imatrix" not in it["path"].lower()
    ]
    for q in quants:
        rx = _quant_regex(q)
        hits = [it for it in ggufs if rx.search(it["path"])]
        if not hits:
            continue
        groups: dict[str, list[dict]] = {}
        for it in hits:
            groups.setdefault(_group_key(it["path"]), []).append(it)
        key = sorted(groups)[0]
        files = sorted(groups[key], key=lambda it: it["path"])
        return [
            HFFile(repo=repo, path=it["path"],
                   size=int((it.get("lfs") or {}).get("size") or it.get("size") or 0),
                   sha256=(it.get("lfs") or {}).get("oid"))
            for it in files
        ]
    raise LookupError(f"no GGUF in {repo} matches any of {quants}")


def resolve(repo: str, quants: list[str], session=None) -> list[HFFile]:
    return pick(list_tree(repo, session), repo, quants)
