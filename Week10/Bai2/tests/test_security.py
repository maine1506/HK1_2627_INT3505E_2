import secrets
import time

import jwt
import pytest
from argon2 import PasswordHasher

from app import create_app, database, initialize_database


@pytest.fixture
def app(tmp_path):
    application = create_app({"TESTING": True, "JWT_SECRET": secrets.token_hex(32),
                              "DATABASE_PATH": str(tmp_path / "test.db"), "WRITE_LIMIT": "3/minute"})
    with application.app_context():
        initialize_database()
        db = database()
        with db:
            db.execute("INSERT INTO users VALUES (?, ?, ?)", ("alice", "alice@example.com", PasswordHasher().hash("test-password")))
            db.execute("INSERT INTO users VALUES (?, ?, ?)", ("bob", "bob@example.com", PasswordHasher().hash("test-password")))
    return application


def token(app, sub="alice", **overrides):
    claims = {"sub": sub, "iat": int(time.time()), "exp": int(time.time()) + 900,
              "iss": "social-auth", "aud": "social-api", "jti": secrets.token_hex(16),
              "type": "access", "scopes": ["posts:read", "posts:write"]}
    claims.update(overrides)
    return jwt.encode(claims, app.config["JWT_SECRET"], algorithm="HS256")


def call(app, method, path, bearer=None, **kwargs):
    headers = kwargs.pop("headers", {})
    if bearer:
        headers["Authorization"] = "Bearer " + bearer
    return app.test_client().open(path, method=method, base_url="https://localhost", headers=headers, **kwargs)


def test_secret_required(monkeypatch, tmp_path):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        create_app({"DATABASE_PATH": str(tmp_path / "x.db")})
    with pytest.raises(RuntimeError):
        create_app({"JWT_SECRET": "short"})


def test_https_headers(app):
    response = app.test_client().get("/healthz", base_url="http://localhost")
    assert response.status_code == 302
    assert response.headers["Location"].startswith("https://")
    secure = call(app, "GET", "/healthz")
    assert "max-age=31536000" in secure.headers["Strict-Transport-Security"]
    assert secure.headers["Content-Security-Policy"] == "default-src 'none'"
    assert secure.headers["X-Frame-Options"] == "DENY"
    assert secure.headers["X-Content-Type-Options"] == "nosniff"
    assert secure.headers["Cache-Control"] == "no-store"


def test_login(app):
    valid = call(app, "POST", "/auth/login", json={"email": "alice@example.com", "password": "test-password"})
    assert valid.status_code == 200
    assert call(app, "GET", "/posts", valid.json["access_token"]).status_code == 200
    wrong_password = call(app, "POST", "/auth/login", json={"email": "alice@example.com", "password": "wrong"})
    unknown_user = call(app, "POST", "/auth/login", json={"email": "unknown@example.com", "password": "wrong"})
    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.json == unknown_user.json


@pytest.mark.parametrize("overrides", [{"exp": 1}, {"aud": "other"}, {"iss": "other"},
                                           {"type": "refresh"}, {"sub": "unknown"}, {"scopes": "posts:read"}])
def test_invalid_claims(app, overrides):
    assert call(app, "GET", "/posts", token(app, **overrides)).status_code == 401


def test_missing_and_forged_token(app):
    assert call(app, "GET", "/posts").status_code == 401
    forged = jwt.encode({"sub": "alice", "exp": int(time.time()) + 900}, secrets.token_hex(32), algorithm="HS256")
    assert call(app, "GET", "/posts", forged).status_code == 401
    no_exp = jwt.encode({"sub": "alice"}, app.config["JWT_SECRET"], algorithm="HS256")
    assert call(app, "GET", "/posts", no_exp).status_code == 401
    unsigned = jwt.encode({"sub": "alice"}, "", algorithm="none")
    assert call(app, "GET", "/posts", unsigned).status_code == 401


def test_scope(app):
    assert call(app, "GET", "/posts", token(app, scopes=[])).status_code == 403


@pytest.mark.parametrize("body", [[], None, {}, {"content": " ", "visibility": "private"},
    {"content": 1, "visibility": "private"}, {"content": "x", "visibility": "invalid"},
    {"content": "x" * 2001, "visibility": "public"},
    {"content": "x", "visibility": "private", "owner_id": "bob"}])
def test_validation(app, body):
    import json
    response = call(app, "POST", "/posts", token(app), data=json.dumps(body), content_type="application/json")
    assert response.status_code == 400


def test_invalid_json_media_type_and_body_size(app):
    bearer = token(app)
    assert call(app, "POST", "/posts", bearer, data="{", content_type="application/json").status_code == 400
    assert call(app, "POST", "/posts", bearer, data="text").status_code == 415
    assert call(app, "POST", "/posts", bearer, data="x" * 17000, content_type="application/json").status_code == 413


def test_crud_and_object_authorization(app):
    alice, bob = token(app), token(app, "bob")
    content = "Robert'); DROP TABLE posts; --"
    created = call(app, "POST", "/posts", alice, json={"content": content, "visibility": "private"})
    assert created.status_code == 201
    path = created.headers["Location"]
    assert call(app, "GET", path, alice).json["content"] == content
    assert call(app, "GET", path, bob).status_code == 404
    assert call(app, "GET", "/posts", bob).json == {"items": []}
    assert call(app, "PATCH", path, bob, json={"content": "hacked"}).status_code == 404
    assert call(app, "DELETE", path, bob).status_code == 404
    assert call(app, "PATCH", path, alice, json={"visibility": "public"}).status_code == 200
    assert call(app, "GET", path, bob).status_code == 200
    assert call(app, "DELETE", path, alice).status_code == 204
    assert call(app, "GET", path, alice).status_code == 404


def test_write_limit_by_verified_user(app):
    for _ in range(3):
        assert call(app, "POST", "/posts", token(app), json={"content": "x", "visibility": "private"}).status_code == 201
    # Token mới của cùng user vẫn dùng chung quota.
    blocked = call(app, "POST", "/posts", token(app), json={"content": "x", "visibility": "private"})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 0
    assert call(app, "POST", "/posts", token(app, "bob"), json={"content": "x", "visibility": "private"}).status_code == 201


def test_login_limit_ignores_spoofed_forwarded_ip(app):
    for index in range(5):
        assert call(app, "POST", "/auth/login", json={"email": "alice@example.com", "password": "wrong"},
                    headers={"X-Forwarded-For": f"10.0.0.{index}"}).status_code == 401
    blocked = call(app, "POST", "/auth/login", json={"email": "alice@example.com", "password": "wrong"},
                   headers={"X-Forwarded-For": "10.0.0.99"})
    assert blocked.status_code == 429
