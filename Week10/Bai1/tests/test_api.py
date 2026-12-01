"""Kiểm tra contract HTTP trước khi build image."""

import pytest

from app import create_app


@pytest.fixture
def client():
    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client()


def test_hello(client):
    response = client.get("/api/hello")
    assert response.status_code == 200
    assert response.json == {"message": "Xin chào từ Flask API!"}


def test_health(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json == {"status": "ok"}


def test_version(client, monkeypatch):
    monkeypatch.setenv("APP_VERSION", "a" * 40)
    assert client.get("/api/version").json == {"version": "a" * 40}


def test_unknown_route(client):
    assert client.get("/missing").status_code == 404


def test_unsupported_method(client):
    assert client.post("/api/hello").status_code == 405
