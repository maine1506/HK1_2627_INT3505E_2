# Week10 – Bài 3: Prometheus + Grafana cho Flask API

## Chạy nhanh (PowerShell, từ gốc repo)

```powershell
Set-Location Week10/Bai3
..\..\.venv\Scripts\python.exe setup_env.py
docker compose up -d --build
..\..\.venv\Scripts\python.exe -X utf8 verify_monitoring.py
```

`setup_env.py` chỉ dùng thư viện chuẩn Python để tạo `.env` chứa mật khẩu Grafana và token renderer ngẫu nhiên, được Git ignore. Lần đầu cần tải image có Chromium để xuất PNG. Script kiểm chứng trên máy host chỉ dùng thư viện chuẩn, không cần cài các package của API.

Mở:

- [Grafana dashboard](http://localhost:3003/d/flask-red/flask-red): quyền Viewer local không cần login.
- [Prometheus targets](http://localhost:9093/targets): job `flask-api` phải **UP**.
- [Prometheus alerts](http://localhost:9093/alerts): rule `FlaskHighErrorRatio`.
- [Flask API](http://localhost:5003/api/hello).

Các cổng chỉ bind `127.0.0.1`, không mở ra mạng LAN. API container không publish cổng; gateway chặn `/metrics` từ bên ngoài. Prometheus truy cập trực tiếp `http://api:8000/metrics` trong mạng Docker. `/healthz` và `/metrics` không tính vào số request ứng dụng.

## Kiến trúc

```mermaid
flowchart LR
    T[Traffic script] --> N[Gateway localhost:5003]
    N --> A[Flask + exporter :8000]
    P[Prometheus localhost:9093] -->|scrape /metrics mỗi 5s| A
    G[Grafana localhost:3003] -->|PromQL| P
    G --> R[Image renderer]
    R -->|đọc dashboard nội bộ| G
    R --> PNG[PNG dashboard]
```

`prometheus_flask_exporter` tạo histogram `flask_http_request_duration_seconds` có các label `method`, `endpoint`, `status`. Group theo tên endpoint để tránh cardinality theo ID tùy ý. Gunicorn chạy **1 worker / 4 thread** để tất cả metrics nằm trong cùng registry; muốn nhiều process phải cấu hình multiprocess exporter thay vì chỉ tăng workers.

## Bốn panel RED

| Panel                  | Ý nghĩa                                                     | PromQL                                                                                                                                                                                       |
| ---------------------- | ----------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R – Request rate       | Tổng request/giây                                           | `sum(rate(flask_http_request_duration_seconds_count{job="flask-api"}[1m]))`                                                                                                                  |
| E – Server error rate  | Tổng 5xx/giây                                               | `sum(rate(flask_http_request_duration_seconds_count{job="flask-api",status=~"5.."}[1m])) or vector(0)`                                                                                       |
| E – Server error ratio | Phần trăm request trả 5xx                                   | `100 * ((sum(rate(flask_http_request_duration_seconds_count{job="flask-api",status=~"5.."}[1m])) or vector(0)) / sum(rate(flask_http_request_duration_seconds_count{job="flask-api"}[1m])))` |
| D – p95 duration       | 95% request có độ trễ thấp hơn mức này, xấp xỉ từ histogram | `histogram_quantile(0.95, sum by (le) (rate(flask_http_request_duration_seconds_bucket{job="flask-api"}[1m])))`                                                                              |

[Dashboard JSON](grafana/dashboards/flask-red.json) và [datasource](grafana/provisioning/datasources/prometheus.yml) được provision tự động. Không cần import hay chỉnh tay. Panel dùng cửa sổ 1 phút; dashboard hiển thị 5 phút gần nhất. Khi không có traffic, error ratio/p95 có thể không có giá trị hữu hạn; đây không phải bằng chứng dịch vụ khỏe.

## Một alert rule

[prometheus/alerts.yml](prometheus/alerts.yml) khai báo **Prometheus-managed alert**, không phải Grafana-managed alert:

- Tỷ lệ request trả 5xx trong 1 phút **> 5%**.
- Có **ít nhất 50 request** trong cùng cửa sổ để tránh báo động từ vài mẫu.
- Điều kiện duy trì **30 giây** (`for: 30s`), evaluate mỗi 5 giây.
- Labels: `severity=warning`, `service=bai3-api`.
- Prometheus thể hiện `inactive → pending → firing → inactive` khi hệ thống phục hồi. Grafana overlay annotation từ metric `ALERTS` lên 4 panel.

Bài này kiểm chứng đánh giá rule; chưa cấu hình Alertmanager/contact point gửi email hoặc tin nhắn. Cửa sổ ngắn dành cho demo; production nên chọn cửa sổ, số mẫu và burn-rate theo lưu lượng/SLO thực tế.

## Traffic và minh chứng thực tế

[verify_monitoring.py](verify_monitoring.py) chạy khoảng 4–5 phút:

1. Kiểm tra API, Prometheus, datasource/dashboard; xác nhận scrape target UP và gateway chặn metrics.
2. Phát traffic bình thường trong 35 giây, gồm 20% request chậm khoảng 120 ms.
3. Bật 10% request trả **503 cố ý** trong 80 giây, kiểm tra alert `firing`.
4. Query Prometheus cho cả 4 panel, kiểm tra mỗi kết quả có giá trị hữu hạn, rồi gọi Grafana renderer xuất PNG trong khi traffic lỗi tiếp tục.
5. Dừng lỗi, tiếp tục traffic bình thường 75 giây, xác nhận alert trở về `inactive` và xuất PNG phục hồi.
6. Dừng traffic tự động. Container vẫn chạy để bạn xem UI; dữ liệu đã scrape được giữ trong Docker volumes.

Các endpoint `/api/demo/slow` và `/api/demo/failure` chỉ dùng cho bài thực hành, không đưa lên production. Script không sửa metrics hay trạng thái alert bằng tay.

File nộp/minh chứng sau lần chạy thành công:

- [evidence/dashboard.png](evidence/dashboard.png): PNG dashboard có đủ 4 panel khi đang có lỗi.
- [evidence/dashboard-recovered.png](evidence/dashboard-recovered.png): dashboard sau khi phục hồi.
- [evidence/alert-firing.json](evidence/alert-firing.json): rule thực tế và trạng thái firing lấy từ Prometheus API.
- [evidence/verification.json](evidence/verification.json): scrape target, traffic, kết quả PromQL và các trạng thái alert theo thời gian.

## Kiểm thử

```powershell
# Kiểm tra Flask exporter trên máy host.
..\..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
..\..\.venv\Scripts\python.exe -m pytest -q

# Kiểm tra cấu hình và rule bằng promtool thật trong container.
docker compose exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
docker compose exec -T prometheus promtool check rules /etc/prometheus/alerts.yml
docker compose exec -T -w /etc/prometheus prometheus promtool test rules alerts.test.yml
```

[Rule tests](prometheus/alerts.test.yml) kiểm tra traffic bình thường không báo lỗi, sustained 10% 5xx chuyển từ pending sang firing, và ít mẫu không báo lỗi. Kiểm chứng end-to-end còn xác nhận firing và recovery bằng dữ liệu scrape thật.

## SLI/SLO và error budget minh họa

- **Availability SLI**: `1 - số HTTP 5xx / tổng request ứng dụng` (không tính health/metrics; bài demo tính các 4xx vào tổng request).
- **SLO ví dụ**: ít nhất 99% request không trả 5xx trong cửa sổ 30 ngày.
- **Error budget**: tối đa 1% tổng request trong cùng 30 ngày được trả 5xx. Ví dụ 1 triệu request thì budget là 10.000 request lỗi, không phải mặc định 432 phút downtime.
- **Latency SLI**: tỷ lệ request có latency ≤ 250 ms từ histogram; SLO ví dụ ≥ 95% trong 30 ngày. Panel p95 hỗ trợ quan sát, chưa chứng minh đạt SLO 30 ngày.
- Alert demo 5%/1m không thay thế SLO dài hạn hoặc multi-window burn-rate alert.

## Dừng và chạy lại

```powershell
docker compose down
# Khởi động lại vẫn giữ lịch sử Prometheus/Grafana:
docker compose up -d
```

Không commit `.env`, volumes hoặc mật khẩu. Để thay mật khẩu admin trên instance đã tồn tại, cần đổi trong Grafana; sửa `.env` không tự đổi mật khẩu đã lưu trong volume. Viewer anonymous chỉ dành cho môi trường local của bài tập.

## Tài liệu

- [prometheus_flask_exporter: metrics và grouping](https://github.com/rycus86/prometheus_flask_exporter)
- [Prometheus alerting rules](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)
- [Prometheus unit testing rules](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/)
- [Grafana image rendering](https://grafana.com/docs/grafana/latest/setup-grafana/image-rendering/)
