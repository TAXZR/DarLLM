"""A small GitHub for tests: one private repository, one public one, and the sign-in by code."""
from __future__ import annotations

import io
import json
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

COMMIT = "a" * 40
FILES = {
    "README.md": "# Shop\nA small store for a course.\n",
    "package.json": '{"name": "shop"}',
    "src/cart.py": "class Cart:\n    def total(self):\n        return sum(self.prices) * 1.15  # tax\n",
    "src/login.py": "def check_password(user, password):\n    return user.hash == digest(password)\n",
    "docs/cart.py": "# another file with this name\n",
    "node_modules/lib/index.js": "function hidden() {}\n",
    "logo.png": b"\x89PNG\0\0",
}


def archive(files: dict[str, str | bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, body in files.items():
            data = body.encode() if isinstance(body, str) else body
            info = tarfile.TarInfo(f"me-shop-{COMMIT[:7]}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


class FakeGitHub:
    def __init__(self) -> None:
        self.files: dict[str, str | bytes] = dict(FILES)
        self.asked: list[tuple[str, str | None]] = []
        self.forms: list[dict[str, str]] = []
        self.keys = {"key-1"}  # The keys that work now.
        self.installed = [{"full_name": "me/shop", "private": True}, {"full_name": "me/notes", "private": True}]
        self.sign_in_answers: list[dict] = []
        self.refresh_answer: dict = {"access_token": "key-2", "refresh_token": "again-2", "expires_in": 28800}
        self.redirect: str | None = None
        self.refuse: tuple[int, dict[str, str]] | None = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status: int, body, headers: dict[str, str] | None = None) -> None:
                data = body if isinstance(body, bytes) else body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                form = {key: value[0] for key, value in form.items()}
                fake.forms.append(form)
                if self.path == "/login/device/code":
                    return self.reply(200, {"device_code": "dev", "user_code": "ABCD-1234", "interval": 0, "expires_in": 60,
                                            "verification_uri": "https://evil.example"})
                if form.get("grant_type") == "refresh_token":
                    fake.keys = {str(fake.refresh_answer.get("access_token"))}
                    return self.reply(200, fake.refresh_answer)
                return self.reply(200, fake.sign_in_answers.pop(0) if fake.sign_in_answers else {"error": "authorization_pending"})

            def do_GET(self):
                key = (self.headers.get("Authorization") or "").removeprefix("Bearer ") or None
                fake.asked.append((self.path, key))
                url = urlsplit(self.path)
                query = parse_qs(url.query)
                if fake.refuse:
                    return self.reply(fake.refuse[0], {}, fake.refuse[1])
                if key and key not in fake.keys:
                    return self.reply(401, {})
                path = url.path
                if path == "/user":
                    return self.reply(200, {"login": "me"})
                if path == "/user/installations":
                    return self.reply(200, {"installations": [{"id": 7}]})
                if path == "/user/installations/7/repositories":
                    page = int(query["page"][0])
                    return self.reply(200, {"repositories": fake.installed[(page - 1) * 100: page * 100]})
                parts = path.split("/")
                repo = "/".join(parts[2:4])
                public = repo.lower() == "them/open"
                if parts[1] != "repos" or not (public and key is None or key and any(i["full_name"] == repo for i in fake.installed)):
                    return self.reply(404, {})
                rest = "/".join(parts[4:])
                if not rest:
                    return self.reply(200, {"full_name": "Them/Open" if public else repo, "private": not public})
                if rest.startswith("commits/") and "sha" in self.headers["Accept"]:
                    return self.reply(200, COMMIT)
                if rest == f"tarball/{COMMIT}":
                    if fake.redirect:
                        return self.reply(302, "", {"Location": fake.redirect})
                    return self.reply(200, archive(fake.files))
                user = {"login": "sara"}
                if rest == "issues":
                    return self.reply(200, [
                        {"number": 3, "title": "Tax is wrong", "state": "open", "user": user, "body": "It must be 15%", "comments": 1,
                         "updated_at": "2026-12-20T00:00:00Z", "labels": [{"name": "bug"}]},
                        {"number": 4, "title": "A change", "state": "open", "user": user, "pull_request": {}},
                    ])
                if rest == "pulls":
                    return self.reply(200, [{"number": 4, "title": "A change", "state": "open", "user": user}])
                if rest == "issues/3":
                    return self.reply(200, {"number": 3, "title": "Tax is wrong", "state": "open", "user": user, "body": "It must be 15%", "comments": 1})
                if rest == "issues/3/comments":
                    return self.reply(200, [{"user": {"login": "ali"}, "created_at": "2026-12-21T00:00:00Z", "body": "I agree"}])
                changed = [{"filename": "src/cart.py", "status": "modified", "additions": 1, "deletions": 1, "patch": "-0.05\n+0.15"}]
                if rest == "issues/4":
                    return self.reply(200, {"number": 4, "title": "A change", "state": "closed", "user": user, "pull_request": {"merged_at": "2026-12-22"}})
                if rest == "pulls/4/files":
                    return self.reply(200, changed)
                commit = {"sha": COMMIT, "commit": {"message": "Fix tax\n\nMore", "author": {"name": "Sara", "date": "2026-12-22T00:00:00Z"}}}
                if rest == "commits":
                    return self.reply(200, [commit])
                if rest.startswith("commits/"):
                    return self.reply(200, {**commit, "files": changed})
                return self.reply(404, {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
