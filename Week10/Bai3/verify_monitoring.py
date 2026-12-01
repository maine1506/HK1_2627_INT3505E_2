"""Traffic thật -> Prometheus thật -> alert firing/recovery -> Grafana PNG thật."""

import json
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


API = "http://127.0.0.1:5003"
PROM = "http://127.0.0.1:9093"
GRAFANA = "http://127.0.0.1:3003"
ROOT = Path(__file__).parent
EVIDENCE = ROOT / "evidence"


def read(url, timeout=15):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read()


def json_get(url):
    return json.loads(read(url))


def query(expression):
    data = json_get(PROM + "/api/v1/query?" + urllib.parse.urlencode({"query": expression}))
    assert data["status"] == "success", data
    return data["data"]["result"]


def wait_ready():
    for attempt in range(60):
        try:
            read(API + "/healthz")
            read(PROM + "/-/ready")
            read(GRAFANA + "/api/health")
            dashboard = json_get(GRAFANA + "/api/dashboards/uid/flask-red")
            assert len(dashboard["dashboard"]["panels"]) == 4
            return
        except (OSError, ValueError, AssertionError):
            if attempt % 5 == 0:
                print("Waiting for API, Prometheus, Grafana and provisioned dashboard...", flush=True)
            time.sleep(2)
    raise RuntimeError("Monitoring stack not ready. Run docker compose logs.")


def alerts():
    rules = json_get(PROM + "/api/v1/rules")["data"]["groups"]
    return [rule for group in rules for rule in group["rules"] if rule.get("name") == "FlaskHighErrorRatio"]


def export_png(filename):
    params = urllib.parse.urlencode({"orgId": 1, "from": "now-5m", "to": "now", "width": 1600,
                                     "height": 1000, "tz": "Asia/Bangkok", "kiosk": "true", "timeout": 90})
    png = read(GRAFANA + "/render/d/flask-red/flask-red?" + params, timeout=110)
    assert png.startswith(b"\x89PNG\r\n\x1a\n"), "Grafana response is not a PNG"
    (EVIDENCE / filename).write_bytes(png)
    print("Exported Grafana PNG: " + filename, flush=True)


def main():
    EVIDENCE.mkdir(exist_ok=True)
    wait_ready()
    try:
        read(API + "/metrics")
    except urllib.error.HTTPError as exc:
        assert exc.code == 404
    else:
        raise AssertionError("Gateway must block /metrics")
    targets = json_get(PROM + "/api/v1/targets")["data"]["activeTargets"]
    assert any(t["labels"]["job"] == "flask-api" and t["health"] == "up" for t in targets), targets
    report = {"started_at": datetime.now(timezone.utc).isoformat(), "targets": targets,
              "metrics_public_status": 404, "phases": [], "traffic": {}}
    stop = threading.Event()
    failing = threading.Event()
    counts = Counter()

    def traffic():
        index = 0
        while not stop.is_set():
            # 20% slow, 10% failures during incident, remaining requests fast.
            path = "/api/demo/slow" if index % 10 in (7, 8) else "/api/hello"
            if failing.is_set() and index % 10 == 9:
                path = "/api/demo/failure"
            try:
                with urllib.request.urlopen(API + path, timeout=5) as response:
                    response.read()
                    counts[str(response.status)] += 1
            except urllib.error.HTTPError as exc:
                counts[str(exc.code)] += 1
                exc.read()
            except OSError:
                counts["network_error"] += 1
            index += 1
            stop.wait(0.04)

    def run_phase(name, seconds):
        print(f"Phase: {name}, generating requests for {seconds}s...", flush=True)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            time.sleep(min(5, max(0, deadline - time.monotonic())))
            state = alerts()
            print(f"  {name}: requests={sum(counts.values())}, alert={state[0]['state'] if state else 'missing'}", flush=True)
        report["phases"].append({"name": name, "at": datetime.now(timezone.utc).isoformat(), "rules": alerts()})

    thread = threading.Thread(target=traffic, daemon=True)
    thread.start()
    try:
        run_phase("healthy", 35)
        failing.set()
        run_phase("incident", 80)
        assert alerts()[0]["state"] == "firing", alerts()
        dashboard = json_get(GRAFANA + "/api/dashboards/uid/flask-red")["dashboard"]
        report["panels"] = []
        for panel in dashboard["panels"]:
            result = query(panel["targets"][0]["expr"])
            assert result and all(math.isfinite(float(item["value"][1])) for item in result), (panel["title"], result)
            report["panels"].append({"title": panel["title"], "expression": panel["targets"][0]["expr"], "result": result})
        (EVIDENCE / "alert-firing.json").write_text(json.dumps(alerts(), indent=2), encoding="utf-8")
        export_png("dashboard.png")
        failing.clear()
        run_phase("recovery", 75)
        assert alerts()[0]["state"] == "inactive", alerts()
        export_png("dashboard-recovered.png")
        assert counts["503"] > 0 and counts["200"] > 0 and counts["network_error"] == 0, counts
        report["traffic"] = dict(counts)
        report["completed_at"] = datetime.now(timezone.utc).isoformat()
        report["result"] = "PASS: scrape UP; 4 panel queries finite; alert fired and recovered; PNG exported by Grafana."
        (EVIDENCE / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(report["result"], flush=True)
    finally:
        stop.set()
        thread.join(timeout=10)


if __name__ == "__main__":
    main()
