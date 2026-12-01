from prometheus_client.parser import text_string_to_metric_families

from app import create_app


def test_exporter_records_status_and_latency_without_health_noise():
    client = create_app().test_client()
    assert client.get("/api/hello").status_code == 200
    assert client.get("/api/demo/failure").status_code == 503
    assert client.get("/api/demo/slow").status_code == 200
    client.get("/healthz")
    response = client.get("/metrics")
    assert response.status_code == 200
    samples = [sample for family in text_string_to_metric_families(response.text) for sample in family.samples]
    counts = [sample for sample in samples if sample.name == "flask_http_request_duration_seconds_count"]
    assert sum(sample.value for sample in counts) == 3
    assert any(sample.labels["status"] == "503" and sample.value == 1 for sample in counts)
    assert {sample.labels["endpoint"] for sample in counts} == {"hello", "failure", "slow"}
    assert any(sample.name == "flask_http_request_duration_seconds_bucket" for sample in samples)
