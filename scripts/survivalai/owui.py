"""Minimal Open WebUI API client.

Signs in again automatically when the token expires mid-run (a 401), which
stalled the prototype's uploads.
"""
from __future__ import annotations

import time
from pathlib import Path


class OWUIError(RuntimeError):
    pass


class Client:
    def __init__(self, base: str, email: str = "", password: str = "",
                 name: str = "SurvivalAI Admin", session=None, log=print):
        import requests
        self.base = base.rstrip("/")
        self.email = email
        self.password = password
        self.name = name
        self.s = session or requests.Session()
        self.token: str | None = None
        self.log = log

    # ------------------------------------------------------------ plumbing
    def wait_ready(self, timeout: float = 600) -> None:
        end = time.time() + timeout
        while time.time() < end:
            try:
                r = self.s.get(f"{self.base}/health", timeout=10)
                if r.ok:
                    return
            except Exception:
                pass
            time.sleep(3)
        raise OWUIError(f"Open WebUI did not become ready at {self.base}")

    def signin(self) -> str:
        body = {"email": self.email, "password": self.password}
        r = self.s.post(f"{self.base}/api/v1/auths/signin", json=body, timeout=60)
        if r.status_code in (400, 401, 403) and self.email and self.password:
            # Fresh install with login enabled: the first account becomes admin.
            r2 = self.s.post(f"{self.base}/api/v1/auths/signup",
                             json={**body, "name": self.name}, timeout=60)
            if r2.ok:
                r = r2
        if not r.ok:
            raise OWUIError(f"sign-in failed: HTTP {r.status_code} {r.text[:200]}")
        tok = r.json().get("token")
        if not tok:
            raise OWUIError("sign-in returned no token")
        self.token = tok
        return tok

    def req(self, method: str, path: str, *, retries: int = 6, timeout: float = 300, **kw):
        if self.token is None:
            self.signin()
        for attempt in range(1, retries + 1):
            headers = kw.pop("headers", {}) or {}
            headers["Authorization"] = f"Bearer {self.token}"
            headers.setdefault("Accept", "application/json")
            try:
                r = self.s.request(method, f"{self.base}{path}", headers=headers,
                                   timeout=timeout, **kw)
            except Exception as ex:
                if attempt == retries:
                    raise
                self.log(f"  connection error ({ex}); retry {attempt}")
                time.sleep(min(60, 5 * attempt))
                self._rewind(kw)
                continue
            if r.status_code == 401:
                self.log("  token rejected; signing in again")
                self.signin()
                self._rewind(kw)
                continue
            if r.status_code >= 500 and attempt < retries:
                self.log(f"  server error {r.status_code}; retry {attempt}")
                time.sleep(min(60, 5 * attempt))
                self._rewind(kw)
                continue
            return r
        raise OWUIError(f"{method} {path} failed after {retries} attempts")

    @staticmethod
    def _rewind(kw):
        files = kw.get("files")
        if files:
            for v in files.values():
                fh = v[1] if isinstance(v, tuple) else v
                if hasattr(fh, "seek"):
                    fh.seek(0)

    def json(self, method: str, path: str, **kw):
        r = self.req(method, path, **kw)
        if not r.ok:
            raise OWUIError(f"{method} {path}: HTTP {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    # ------------------------------------------------------------ knowledge
    def knowledge_list(self) -> list[dict]:
        d = self.json("GET", "/api/v1/knowledge/")
        if isinstance(d, dict):
            d = d.get("items") or d.get("data") or []
        return d or []

    def knowledge_ensure(self, name: str, description: str) -> str:
        for k in self.knowledge_list():
            if k.get("name") == name:
                return k["id"]
        d = self.json("POST", "/api/v1/knowledge/create",
                      json={"name": name, "description": description})
        return d["id"]

    def knowledge_get(self, kid: str) -> dict:
        return self.json("GET", f"/api/v1/knowledge/{kid}")

    def upload(self, path: Path, process: bool = True) -> str:
        q = "?process=true" if process else "?process=false"
        with open(path, "rb") as fh:
            r = self.req("POST", f"/api/v1/files/{q}",
                         files={"file": (path.name, fh)}, timeout=900)
        if not r.ok:
            raise OWUIError(f"upload {path.name}: HTTP {r.status_code} {r.text[:300]}")
        return r.json()["id"]

    def wait_processed(self, fid: str, timeout: float = 3600) -> None:
        end = time.time() + timeout
        delay = 1.0
        while time.time() < end:
            r = self.req("GET", f"/api/v1/files/{fid}/process/status")
            if r.status_code == 404:
                return  # older versions have no status endpoint
            if r.ok:
                st = (r.json() or {}).get("status")
                if st == "completed":
                    return
                if st == "failed":
                    raise OWUIError(f"processing failed: {r.json().get('error')}")
            time.sleep(delay)
            delay = min(delay * 1.5, 10)
        raise OWUIError(f"file {fid} still processing after {timeout}s")

    def add_file(self, kid: str, fid: str):
        """Returns the response so callers can inspect duplicate/empty errors."""
        return self.req("POST", f"/api/v1/knowledge/{kid}/file/add",
                        json={"file_id": fid}, timeout=3600)

    def delete_file(self, fid: str) -> None:
        self.req("DELETE", f"/api/v1/files/{fid}")

    # ------------------------------------------------------------ retrieval settings
    # Open WebUI reads its RAG_* environment variables only to seed settings it
    # has not stored yet; after the first start the stored values win. Applying
    # them through the API keeps an existing install in step with this repo.
    def retrieval_config(self) -> dict:
        return self.json("GET", "/api/v1/retrieval/config") or {}

    def retrieval_config_update(self, **values) -> dict:
        self.json("POST", "/api/v1/retrieval/config/update", json=values)
        now = self.retrieval_config()
        return {k: now.get(k) for k in values}

    def embedding_config(self) -> dict:
        return self.json("GET", "/api/v1/retrieval/embedding") or {}

    def embedding_config_update(self, **values) -> dict:
        """Change some embedding settings, keeping the rest as they are."""
        cur = self.embedding_config()
        body = {k: cur.get(k) for k in (
            "RAG_EMBEDDING_ENGINE", "RAG_EMBEDDING_MODEL", "RAG_EMBEDDING_BATCH_SIZE",
            "RAG_EMBEDDING_QUERY_PREFIX", "RAG_EMBEDDING_CONTENT_PREFIX", "ENABLE_ASYNC_EMBEDDING",
            "RAG_EMBEDDING_CONCURRENT_REQUESTS", "openai_config", "ollama_config",
            "azure_openai_config") if k in cur}
        body.update(values)
        self.json("POST", "/api/v1/retrieval/embedding/update", json=body, timeout=900)
        now = self.embedding_config()
        return {k: now.get(k) for k in values}

    def query_collections(self, collection_ids: list[str], query: str) -> dict:
        """Retrieval only (no model): what the assistant would be given for a question."""
        return self.json("POST", "/api/v1/retrieval/query/collection",
                         json={"collection_names": collection_ids, "query": query}, timeout=600)

    # ------------------------------------------------------------ models
    def models(self) -> list[dict]:
        d = self.json("GET", "/api/models")
        return d.get("data", []) if isinstance(d, dict) else d

    def model_get(self, mid: str) -> dict | None:
        r = self.req("GET", f"/api/v1/models/model?id={mid}")
        return r.json() if r.ok and r.content else None

    def model_upsert(self, body: dict) -> None:
        if self.model_get(body["id"]):
            self.json("POST", f"/api/v1/models/model/update?id={body['id']}", json=body)
        else:
            self.json("POST", "/api/v1/models/create", json=body)

    def set_default_model(self, mid: str, order: list[str] | None = None) -> bool:
        r = self.req("POST", "/api/v1/configs/models",
                     json={"DEFAULT_MODELS": mid, "MODEL_ORDER_LIST": order or []})
        return r.ok

    def chat(self, model: str, prompt: str, files: list | None = None,
             timeout: float = 900, max_tokens: int | None = None) -> dict:
        body = {"model": model, "stream": False,
                "messages": [{"role": "user", "content": prompt}]}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if files:
            body["files"] = files
        return self.json("POST", "/api/chat/completions", json=body, timeout=timeout)
