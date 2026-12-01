"""Bài 2: triển khai thiết kế auth/posts Buổi 6 với các lớp bảo vệ Buổi 10."""

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from uuid import uuid4

import click
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from flask import Flask, current_app, g, jsonify, request
from flask.cli import with_appcontext
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from jsonschema import Draft202012Validator, FormatChecker
from werkzeug.exceptions import HTTPException


LOGIN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["email", "password"],
    "properties": {
        "email": {"type": "string", "format": "email", "maxLength": 254},
        "password": {"type": "string", "minLength": 1, "maxLength": 128},
    },
}
POST_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["content", "visibility"],
    "properties": {
        "content": {"type": "string", "minLength": 1, "maxLength": 2000, "pattern": r"\S"},
        "visibility": {"type": "string", "enum": ["public", "private"]},
    },
}
PATCH_SCHEMA = {**POST_SCHEMA, "required": [], "minProperties": 1}
SCOPES = ["posts:read", "posts:write"]


def database():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE_PATH"], timeout=10)
        g.db.row_factory = sqlite3.Row
    return g.db


def error(code, status, message):
    return jsonify(error=code, message=message), status


def body_for(schema):
    if not request.is_json:
        from werkzeug.exceptions import UnsupportedMediaType
        raise UnsupportedMediaType("Cần gửi application/json.")
    body = request.get_json()
    if not Draft202012Validator(schema, format_checker=FormatChecker()).is_valid(body):
        from werkzeug.exceptions import BadRequest
        raise BadRequest("JSON không đúng schema hoặc chứa trường không được phép.")
    return body


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        JWT_SECRET=os.environ.get("JWT_SECRET"),
        DATABASE_PATH=os.environ.get("DATABASE_PATH", str(Path(app.instance_path) / "posts.db")),
        RATELIMIT_STORAGE_URI=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
        LOGIN_LIMIT="5/minute", WRITE_LIMIT="10/minute", READ_LIMIT="60/minute",
        MAX_CONTENT_LENGTH=16 * 1024, DEBUG=False,
    )
    if config:
        app.config.update(config)
    secret = app.config["JWT_SECRET"]
    if not isinstance(secret, str) or len(secret.encode()) < 32:
        raise RuntimeError("JWT_SECRET phải được cấp qua môi trường, tối thiểu 32 byte ngẫu nhiên.")
    app.json.ensure_ascii = False
    Path(app.config["DATABASE_PATH"]).parent.mkdir(parents=True, exist_ok=True)
    hasher = PasswordHasher()
    dummy_hash = hasher.hash(uuid4().hex)

    # Không cài ProxyFix: client không được tự khai IP qua X-Forwarded-For.
    Talisman(app, force_https=True, frame_options="DENY", strict_transport_security_max_age=31536000,
             content_security_policy={"default-src": "'none'"})

    # Xác thực trước khi Limiter chọn bucket theo danh tính.
    @app.before_request
    def authenticate():
        if not request.path.startswith("/posts"):
            return None
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return error("missing_token", 401, "Cần gửi Bearer token.")
        try:
            claims = jwt.decode(
                header[7:], secret, algorithms=["HS256"], issuer="social-auth",
                audience="social-api", options={"require": ["sub", "exp", "iat", "jti", "iss", "aud", "type", "scopes"]},
            )
            if claims["type"] != "access" or not isinstance(claims["scopes"], list):
                raise jwt.InvalidTokenError()
            if not all(isinstance(scope, str) for scope in claims["scopes"]):
                raise jwt.InvalidTokenError()
            user = database().execute("SELECT id FROM users WHERE id = ?", (claims["sub"],)).fetchone()
            if user is None:
                raise jwt.InvalidTokenError()
            g.user_id, g.scopes = str(user["id"]), claims["scopes"]
        except jwt.PyJWTError:
            return error("invalid_token", 401, "Token không hợp lệ hoặc hết hạn.")
        return None

    limiter = Limiter(
        lambda: "user:" + g.user_id if hasattr(g, "user_id") else "ip:" + get_remote_address(),
        app=app, default_limits=["200/hour"], headers_enabled=True,
    )
    app.extensions["bai2_limiter"] = limiter

    @app.teardown_appcontext
    def close_database(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.after_request
    def sensitive_headers(response):
        response.headers["Cache-Control"] = "no-store"
        if response.status_code == 401:
            response.headers["WWW-Authenticate"] = 'Bearer realm="social"'
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc):
        codes = {400: "invalid_request", 413: "payload_too_large", 415: "unsupported_media_type", 429: "rate_limited"}
        return error(codes.get(exc.code, "http_error"), exc.code, exc.description)

    @app.errorhandler(500)
    def internal_error(_exc):
        return error("internal_error", 500, "Có lỗi hệ thống.")

    def require_scope(scope):
        def decorate(handler):
            @wraps(handler)
            def wrapped(*args, **kwargs):
                if scope not in g.scopes:
                    return error("insufficient_scope", 403, "Không đủ quyền.")
                return handler(*args, **kwargs)
            return wrapped
        return decorate

    def visible_post(post_id, write=False):
        row = database().execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        if row is None or (row["owner_id"] != g.user_id and (write or row["visibility"] == "private")):
            return None
        return dict(row)

    @app.get("/healthz")
    def health():
        return jsonify(status="ok")

    @app.post("/auth/login")
    @limiter.limit(lambda: app.config["LOGIN_LIMIT"], key_func=get_remote_address)
    def login():
        body = body_for(LOGIN_SCHEMA)
        user = database().execute("SELECT * FROM users WHERE email = ?", (body["email"],)).fetchone()
        try:
            hasher.verify(user["password_hash"] if user else dummy_hash, body["password"])
        except VerificationError:
            return error("invalid_credentials", 401, "Email hoặc mật khẩu không hợp lệ.")
        if user is None:
            return error("invalid_credentials", 401, "Email hoặc mật khẩu không hợp lệ.")
        now = datetime.now(timezone.utc)
        token = jwt.encode({
            "sub": str(user["id"]), "iat": now, "exp": now + timedelta(minutes=15),
            "iss": "social-auth", "aud": "social-api", "type": "access",
            "jti": uuid4().hex, "scopes": SCOPES,
        }, secret, algorithm="HS256")
        return jsonify(access_token=token, token_type="Bearer", expires_in=900, scope=" ".join(SCOPES))

    @app.get("/posts")
    @limiter.limit(lambda: app.config["READ_LIMIT"])
    @require_scope("posts:read")
    def list_posts():
        rows = database().execute(
            "SELECT * FROM posts WHERE owner_id = ? OR visibility = 'public' ORDER BY id DESC LIMIT 100",
            (g.user_id,),
        ).fetchall()
        return jsonify(items=[dict(row) for row in rows])

    @app.post("/posts")
    @limiter.limit(lambda: app.config["WRITE_LIMIT"])
    @require_scope("posts:write")
    def create_post():
        body = body_for(POST_SCHEMA)
        db = database()
        with db:
            cursor = db.execute(
                "INSERT INTO posts (owner_id, content, visibility, created_at) VALUES (?, ?, ?, ?)",
                (g.user_id, body["content"], body["visibility"], datetime.now(timezone.utc).isoformat()),
            )
        response = jsonify(visible_post(cursor.lastrowid))
        response.status_code = 201
        response.headers["Location"] = f"/posts/{cursor.lastrowid}"
        return response

    @app.get("/posts/<int:post_id>")
    @limiter.limit(lambda: app.config["READ_LIMIT"])
    @require_scope("posts:read")
    def get_post(post_id):
        post = visible_post(post_id)
        return jsonify(post) if post else error("not_found", 404, "Không tìm thấy bài viết.")

    @app.patch("/posts/<int:post_id>")
    @limiter.limit(lambda: app.config["WRITE_LIMIT"])
    @require_scope("posts:write")
    def update_post(post_id):
        post = visible_post(post_id, write=True)
        if post is None:
            return error("not_found", 404, "Không tìm thấy bài viết.")
        post.update(body_for(PATCH_SCHEMA))
        db = database()
        with db:
            db.execute("UPDATE posts SET content = ?, visibility = ? WHERE id = ? AND owner_id = ?",
                       (post["content"], post["visibility"], post_id, g.user_id))
        return jsonify(visible_post(post_id))

    @app.delete("/posts/<int:post_id>")
    @limiter.limit(lambda: app.config["WRITE_LIMIT"])
    @require_scope("posts:write")
    def delete_post(post_id):
        if visible_post(post_id, write=True) is None:
            return error("not_found", 404, "Không tìm thấy bài viết.")
        db = database()
        with db:
            db.execute("DELETE FROM posts WHERE id = ? AND owner_id = ?", (post_id, g.user_id))
        return "", 204

    @click.command("init-db")
    @with_appcontext
    def init_db():
        initialize_database()
        click.echo("Database initialized.")

    @click.command("create-user")
    @click.option("--email", required=True)
    @click.password_option(confirmation_prompt=True)
    @with_appcontext
    def create_user(email, password):
        if not Draft202012Validator(LOGIN_SCHEMA, format_checker=FormatChecker()).is_valid({"email": email, "password": password}):
            raise click.ClickException("Email hoặc mật khẩu không đúng schema.")
        db = database()
        try:
            with db:
                db.execute("INSERT INTO users (id, email, password_hash) VALUES (?, ?, ?)",
                           (uuid4().hex, email, hasher.hash(password)))
        except sqlite3.IntegrityError:
            raise click.ClickException("Email đã tồn tại.") from None
        click.echo("User created.")

    app.cli.add_command(init_db)
    app.cli.add_command(create_user)
    return app


def initialize_database():
    db = database()
    with db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL,
                content TEXT NOT NULL, visibility TEXT NOT NULL CHECK(visibility IN ('public', 'private')),
                created_at TEXT NOT NULL
            );
        """)
