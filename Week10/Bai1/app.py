"""Flask API dùng cho bài tập Docker và GitHub Actions."""

import os

from flask import Flask, jsonify


def create_app():
    app = Flask(__name__)
    app.json.ensure_ascii = False

    @app.get("/api/hello")
    def hello():
        return jsonify(message="Xin chào từ Flask API!")

    @app.get("/healthz")
    def health():
        return jsonify(status="ok")

    @app.get("/api/version")
    def version():
        return jsonify(version=os.environ.get("APP_VERSION", "development"))

    return app


app = create_app()
