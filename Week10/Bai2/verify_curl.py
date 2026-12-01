"""Chạy server HTTPS tạm và dùng curl thật; không in token/password vào báo cáo."""

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import jwt
from argon2 import PasswordHasher
from werkzeug.serving import WSGIRequestHandler, make_server

from app import create_app, database, initialize_database


class QuietHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        pass


def main():
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        raise RuntimeError("Cần cài curl trước khi chạy.")
    lines = ["Bai2 - curl verification", "UTC: " + datetime.now(timezone.utc).isoformat(),
             "TLS self-signed certificate; curl --insecure ONLY for this localhost demo.",
             "JWT/password values are redacted; temporary database and random secrets."]

    def record(text):
        lines.append(text)
        print(text)

    with tempfile.TemporaryDirectory(prefix="bai2-") as folder:
        secret, password = secrets.token_hex(32), secrets.token_urlsafe(24)
        app = create_app({"JWT_SECRET": secret, "DATABASE_PATH": str(Path(folder) / "demo.db"),
                          "LOGIN_LIMIT": "5/minute", "WRITE_LIMIT": "3/minute"})
        with app.app_context():
            initialize_database()
            db = database()
            password_hash = PasswordHasher().hash(password)
            with db:
                for uid in ("alice", "bob"):
                    db.execute("INSERT INTO users VALUES (?, ?, ?)", (uid, uid + "@example.com", password_hash))

        env = dict(os.environ)
        env.pop("JWT_SECRET", None)
        missing = subprocess.run([sys.executable, "-X", "utf8", "-c", "from app import create_app; create_app()"],
                                 cwd=Path(__file__).parent, env=env, capture_output=True, text=True, encoding="utf-8")
        assert missing.returncode != 0 and "JWT_SECRET" in missing.stderr
        record("[1 Secrets] Without JWT_SECRET: startup rejected (PASS). No default signing key.")

        secure = make_server("127.0.0.1", 0, app, ssl_context="adhoc", request_handler=QuietHandler)
        plain = make_server("127.0.0.1", 0, app, request_handler=QuietHandler)
        for server in (secure, plain):
            threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"https://127.0.0.1:{secure.server_port}"

        def request(label, method, path, expected, token=None, body=None, raw=None, url=None, headers=None):
            # --disable ngăn cấu hình ~/.curlrc thay đổi kết quả kiểm chứng.
            command = [curl, "--disable", "--insecure", "--silent", "--show-error", "--max-time", "10",
                       "--include", "--request", method, url or base + path]
            if token:
                command += ["-H", "Authorization: Bearer " + token]
            for header in headers or []:
                command += ["-H", header]
            data = None
            if body is not None or raw is not None:
                data = json.dumps(body) if raw is None else raw
                command += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
            result = subprocess.run(command, input=data, capture_output=True, text=True, encoding="utf-8")
            if result.returncode:
                raise RuntimeError(result.stderr)
            head, _, payload = result.stdout.replace("\r\n", "\n").partition("\n\n")
            status = int(head.splitlines()[0].split()[1])
            assert status == expected, f"{label}: expected {expected}, got {status}: {payload}"
            record(f"{label}: {method} {path} -> HTTP {status} (PASS)")
            for header in head.splitlines()[1:]:
                if header.lower().startswith(("strict-transport-security:", "content-security-policy:",
                    "x-frame-options:", "x-content-type-options:", "retry-after:", "location:", "cache-control:")):
                    record("  " + header)
            parsed = json.loads(payload) if payload and "application/json" in head else None
            if parsed is not None:
                safe = dict(parsed)
                if "access_token" in safe:
                    safe["access_token"] = "<redacted>"
                record("  " + json.dumps(safe, ensure_ascii=False))
            return parsed, head

        try:
            _, redirect = request("[2 Headers] HTTP redirected", "GET", "/healthz", 302,
                                  url=f"http://127.0.0.1:{plain.server_port}/healthz")
            assert "Location: https://" in redirect
            _, headers = request("[2 Headers] HTTPS", "GET", "/healthz", 200)
            assert "Strict-Transport-Security:" in headers and "X-Content-Type-Options: nosniff" in headers
            assert "Content-Security-Policy: default-src 'none'" in headers
            alice, _ = request("Login Alice", "POST", "/auth/login", 200,
                               body={"email": "alice@example.com", "password": password})
            bob, _ = request("Login Bob", "POST", "/auth/login", 200,
                             body={"email": "bob@example.com", "password": password})
            token = alice["access_token"]
            request("[4 JWT] Missing", "GET", "/posts", 401)
            request("[4 JWT] Malformed", "GET", "/posts", 401, token="invalid.jwt.token")
            claims = jwt.decode(token, secret, algorithms=["HS256"], audience="social-api", issuer="social-auth")
            expired = jwt.encode({**claims, "exp": int(time.time()) - 1}, secret, algorithm="HS256")
            request("[4 JWT] Expired", "GET", "/posts", 401, token=expired)
            forged = jwt.encode(claims, secrets.token_hex(32), algorithm="HS256")
            request("[4 JWT] Wrong signature", "GET", "/posts", 401, token=forged)
            request("[4 JWT] Valid", "GET", "/posts", 200, token=token)
            request("Validation: wrong type", "POST", "/posts", 400, token=token,
                    body={"content": 123, "visibility": "private"})
            request("Validation: mass assignment", "POST", "/posts", 400, token=token,
                    body={"content": "x", "visibility": "private", "owner_id": "bob"})
            created, _ = request("CRUD create / parameterized SQL", "POST", "/posts", 201, token=token,
                                 body={"content": "Robert'); DROP TABLE posts; --", "visibility": "private"})
            path = f"/posts/{created['id']}"
            request("Object authz: Bob cannot read Alice private post", "GET", path, 404, token=bob["access_token"])
            request("CRUD read", "GET", path, 200, token=token)
            request("CRUD update", "PATCH", path, 200, token=token, body={"content": "Updated safely"})
            request("CRUD delete", "DELETE", path, 204, token=token)
            request("CRUD read deleted", "GET", path, 404, token=token)
            _, limited = request("[3 Rate limit] Alice POST #4", "POST", "/posts", 429, token=token,
                                 body={"content": "limited", "visibility": "public"})
            assert "Retry-After:" in limited
            request("[3 Rate limit] Bob has independent quota", "POST", "/posts", 201, token=bob["access_token"],
                    body={"content": "Bob post", "visibility": "private"})
            # Hai login thành công đã dùng 2/5 quota; 3 sai -> 401, lần tiếp theo -> 429.
            for index in range(3):
                request(f"Login brute force #{index + 1}", "POST", "/auth/login", 401,
                        body={"email": "alice@example.com", "password": "wrong"})
            request("[3 Rate limit] Spoof X-Forwarded-For cannot bypass IP quota", "POST", "/auth/login", 429,
                    body={"email": "alice@example.com", "password": "wrong"}, headers=["X-Forwarded-For: 10.0.0.99"])
            record("PASS: 4 protection layers + validation + CRUD + object authorization.")
        finally:
            secure.shutdown()
            plain.shutdown()
            secure.server_close()
            plain.server_close()
    report = Path(__file__).parent / "evidence" / "curl-results.txt"
    report.parent.mkdir(exist_ok=True)
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved: {report}")


if __name__ == "__main__":
    main()
