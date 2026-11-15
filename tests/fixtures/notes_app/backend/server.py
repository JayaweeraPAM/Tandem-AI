"""Notes API. Standard library only. Listens on $PORT. Serves ../frontend at /."""
import hashlib
import json
import mimetypes
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
USERS = {}      # email -> {"id", "email", "salt", "hash"}
TOKENS = {}     # token -> user id
NOTES = {}      # note id -> {"id", "user", "title", "body"}
SEQ = {"user": 0, "note": 0}


def hash_password(password, salt):
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def send_json(self, status, payload=None):
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            data = json.loads(self.rfile.read(length))
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def user_id(self):
        auth = self.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            return TOKENS.get(auth[7:].strip())
        return None

    def serve_static(self):
        rel = self.path.split("?", 1)[0].lstrip("/") or "index.html"
        target = (FRONTEND / rel).resolve()
        if FRONTEND.resolve() not in target.parents or not target.is_file():
            return self.send_json(404, {"error": "not found"})
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(str(target))[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self.send_json(200, {"status": "ok"})
        if path == "/notes":
            uid = self.user_id()
            if uid is None:
                return self.send_json(401, {"error": "unauthorized"})
            notes = [{"id": n["id"], "title": n["title"], "body": n["body"]}
                     for n in NOTES.values() if n["user"] == uid]
            return self.send_json(200, notes)
        return self.serve_static()

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        data = self.read_json()
        if path == "/signup":
            email, password = str(data.get("email") or "").strip().lower(), str(data.get("password") or "")
            if "@" not in email or not password:
                return self.send_json(400, {"error": "email and password are required"})
            if email in USERS:
                return self.send_json(409, {"error": "email already registered"})
            SEQ["user"] += 1
            salt = secrets.token_hex(8)
            USERS[email] = {"id": SEQ["user"], "email": email, "salt": salt,
                            "hash": hash_password(password, salt)}
            return self.send_json(201, {"id": SEQ["user"], "email": email})
        if path == "/login":
            email, password = str(data.get("email") or "").strip().lower(), str(data.get("password") or "")
            user = USERS.get(email)
            if not user or user["hash"] != hash_password(password, user["salt"]):
                return self.send_json(401, {"error": "invalid email or password"})
            token = secrets.token_hex(16)
            TOKENS[token] = user["id"]
            return self.send_json(200, {"token": token})
        if path == "/notes":
            uid = self.user_id()
            if uid is None:
                return self.send_json(401, {"error": "unauthorized"})
            title = str(data.get("title") or "").strip()
            if not title:
                return self.send_json(400, {"error": "title is required"})
            SEQ["note"] += 1
            note = {"id": SEQ["note"], "user": uid, "title": title, "body": str(data.get("body") or "")}
            NOTES[note["id"]] = note
            return self.send_json(201, {"id": note["id"], "title": note["title"], "body": note["body"]})
        return self.send_json(404, {"error": "not found"})

    def do_DELETE(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/notes/"):
            uid = self.user_id()
            if uid is None:
                return self.send_json(401, {"error": "unauthorized"})
            raw = path[len("/notes/"):]
            note = NOTES.get(int(raw)) if raw.isdigit() else None
            if not note or note["user"] != uid:
                return self.send_json(404, {"error": "note not found"})
            del NOTES[note["id"]]
            return self.send_json(204)
        return self.send_json(404, {"error": "not found"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT") or 8000)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"notes api listening on {port}", flush=True)
    server.serve_forever()
