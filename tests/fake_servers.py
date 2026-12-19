"""Small local HTTP servers standing in for Open WebUI and a download host."""
from __future__ import annotations

import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeOWUI:
    """Enough of Open WebUI's API for the uploader and assistant.

    strict_add=True mimics versions that refuse to add unprocessed files
    ("content provided is empty"); expire_every=N rejects every Nth request
    with 401 until the client signs in again.
    """

    def __init__(self, strict_add=False, expire_every=0, fail_names=()):
        self.strict_add = strict_add
        self.expire_every = expire_every
        self.fail_names = set(fail_names)
        self.tokens: set[str] = set()
        self.knowledge: dict[str, dict] = {}
        self.files: dict[str, dict] = {}
        self.models: dict[str, dict] = {}
        self.signins = 0
        self.requests = 0
        self.default_models = None
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj=None):
                body = json.dumps(obj).encode() if obj is not None else b""
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _auth(self):
                outer.requests += 1
                tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                if tok not in outer.tokens:
                    return False
                if outer.expire_every and outer.requests % outer.expire_every == 0:
                    outer.tokens.discard(tok)
                    return False
                return True

            def do_GET(self):
                if self.path == "/health":
                    return self._send(200, {"status": True})
                if not self._auth():
                    return self._send(401, {"detail": "Not authenticated"})
                if self.path == "/api/v1/knowledge/":
                    return self._send(200, list(outer.knowledge.values()))
                m = re.match(r"/api/v1/knowledge/([\w-]+)$", self.path)
                if m:
                    return self._send(200, outer.knowledge[m.group(1)])
                m = re.match(r"/api/v1/files/([\w-]+)/process/status", self.path)
                if m:
                    return self._send(200, {"status": outer.files[m.group(1)]["status"]})
                if self.path == "/api/models":
                    return self._send(200, {"data": [{"id": "Qwen4-35B-A3B Default - Uncensored"}]})
                m = re.match(r"/api/v1/models/model\?id=(.+)$", self.path)
                if m:
                    mod = outer.models.get(m.group(1))
                    return self._send(200, mod) if mod else self._send(401 if False else 404, {"detail": "nf"})
                return self._send(404, {"detail": "no route"})

            def do_DELETE(self):
                if not self._auth():
                    return self._send(401, {})
                m = re.match(r"/api/v1/files/([\w-]+)$", self.path)
                if m:
                    outer.files.pop(m.group(1), None)
                    return self._send(200, {})
                m = re.match(r"/api/v1/knowledge/([\w-]+)/delete$", self.path)
                if m:
                    outer.knowledge.pop(m.group(1), None)
                    return self._send(200, True)
                return self._send(404, {})

            def do_POST(self):
                raw = self._body()
                if self.path == "/api/v1/auths/signin":
                    outer.signins += 1
                    tok = uuid.uuid4().hex
                    outer.tokens.add(tok)
                    return self._send(200, {"token": tok})
                if not self._auth():
                    return self._send(401, {"detail": "Not authenticated"})
                if self.path == "/api/v1/knowledge/create":
                    d = json.loads(raw)
                    kid = uuid.uuid4().hex
                    outer.knowledge[kid] = {"id": kid, "name": d["name"],
                                            "description": d.get("description"), "files": []}
                    return self._send(200, outer.knowledge[kid])
                if self.path.startswith("/api/v1/files/"):
                    name = re.search(rb'filename="([^"]+)"', raw).group(1).decode()
                    process = "process=true" in self.path
                    fid = uuid.uuid4().hex
                    outer.files[fid] = {"name": name, "status": "completed" if process else "pending",
                                        "processed": process}
                    return self._send(200, {"id": fid})
                m = re.match(r"/api/v1/knowledge/([\w-]+)/file/add", self.path)
                if m:
                    fid = json.loads(raw)["file_id"]
                    f = outer.files[fid]
                    if f["name"] in outer.fail_names:
                        return self._send(400, {"detail": "Something broke"})
                    if outer.strict_add and not f["processed"]:
                        return self._send(400, {"detail": "The content provided is empty. Please ensure..."})
                    outer.knowledge[m.group(1)]["files"].append(fid)
                    return self._send(200, outer.knowledge[m.group(1)])
                if self.path == "/api/v1/models/create":
                    d = json.loads(raw)
                    outer.models[d["id"]] = d
                    return self._send(200, d)
                m = re.match(r"/api/v1/models/model/update\?id=(.+)$", self.path)
                if m:
                    outer.models[m.group(1)] = json.loads(raw)
                    return self._send(200, {})
                if self.path == "/api/v1/configs/models":
                    outer.default_models = json.loads(raw)["DEFAULT_MODELS"]
                    return self._send(200, {})
                if self.path == "/api/chat/completions":
                    return self._send(200, {
                        "choices": [{"message": {"content": "Boil for one minute (FM 21-76)."}}],
                        "sources": [{"metadata": [{"name": "FM-21-76-Survival.pdf"}]}]})
                return self._send(404, {"detail": "no route"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


class FakeFiles:
    """Static file server with Range support and an optional mid-stream drop."""

    def __init__(self, files: dict[str, bytes], drop_after: int | None = None):
        self.files = files
        self.drop_after = drop_after
        self.dropped = False
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _head(self, code, length, extra=None):
                self.send_response(code)
                self.send_header("Content-Length", str(length))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()

            def do_HEAD(self):
                data = outer.files.get(self.path)
                if data is None:
                    return self._head(404, 0)
                self._head(200, len(data))

            def do_GET(self):
                data = outer.files.get(self.path)
                if data is None:
                    return self._head(404, 0)
                start = 0
                rng = self.headers.get("Range")
                if rng:
                    start = int(re.match(r"bytes=(\d+)-", rng).group(1))
                    if start >= len(data):
                        return self._head(416, 0)
                    self._head(206, len(data) - start,
                               {"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"})
                else:
                    self._head(200, len(data))
                body = data[start:]
                if outer.drop_after and not outer.dropped and not rng:
                    outer.dropped = True
                    self.wfile.write(body[:outer.drop_after])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
