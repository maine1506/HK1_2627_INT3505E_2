"""API minh họa RED; các endpoint slow/failure chỉ phục vụ bài thực hành."""

import time

from flask import Flask, jsonify
from prometheus_client import CollectorRegistry
from prometheus_flask_exporter import PrometheusMetrics


def create_app():
    app = Flask(__name__)
    # Group theo endpoint, tránh tạo series mới cho mỗi ID/URL đầu vào.
    metrics = PrometheusMetrics(app, group_by="endpoint", registry=CollectorRegistry(),
                                excluded_paths=[r"^/healthz$", r"^/metrics$"])
    metrics.info("app_info", "Application information", version="week10-bai3")

    @app.get("/api/hello")
    def hello():
        return jsonify(message="Hello SOA", service="bai3-api")

    @app.get("/api/demo/slow")
    def slow():
        time.sleep(0.12)
        return jsonify(message="Synthetic slow request")

    @app.get("/api/demo/failure")
    def failure():
        return jsonify(error="synthetic_failure", message="Intentional 503 for monitoring demo"), 503

    @app.get("/healthz")
    @metrics.do_not_track()
    def health():
        return jsonify(status="ok")

    return app


app = create_app()
