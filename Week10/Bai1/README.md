# Week10 – Bài 1: Dockerfile và GitHub Actions cho Flask API

Viết Dockerfile và workflow GitHub Actions cho một Flask API bất kỳ, tag image bằng git SHA.

## Thành phần

- [app.py](app.py): API minh họa với `GET /api/hello`, `GET /healthz`, `GET /api/version`.
- [Dockerfile](Dockerfile): multi-stage, Python 3.12, Gunicorn, user không phải root, healthcheck. Hai worker là cấu hình minh họa, cần load test để chọn khi triển khai thực tế.
- [tests/test_api.py](tests/test_api.py): kiểm tra response, version, 404 và 405.
- [Workflow](../../.github/workflows/week10-bai1.yml): test → build → smoke test container → push GHCR. Workflow phải ở `.github/workflows` tại gốc repo thì GitHub mới tự phát hiện.

## Chạy local (PowerShell, từ gốc repo)

```powershell
.\.venv\Scripts\python.exe -m pip install -r Week10/Bai1/requirements-dev.txt
Set-Location Week10/Bai1
..\..\.venv\Scripts\python.exe -m pytest -q
..\..\.venv\Scripts\python.exe -m flask --app app run --port 8000
```

Flask development server chỉ dùng để thử local. Container dùng Gunicorn.

## Build và chạy Docker (từ gốc repo)

```powershell
$gitSha = git rev-parse HEAD
docker build --build-arg "GIT_SHA=$gitSha" -t "week10-bai1:$gitSha" ./Week10/Bai1
docker run --detach --name week10-bai1 -p 127.0.0.1:8000:8000 "week10-bai1:$gitSha"
curl.exe --fail http://localhost:8000/healthz
curl.exe --fail http://localhost:8000/api/hello
curl.exe --fail http://localhost:8000/api/version
docker inspect --format '{{.State.Health.Status}}' week10-bai1
docker stop week10-bai1
docker rm week10-bai1
```

Đợi khoảng 30 giây để Docker thực hiện healthcheck đầu tiên. `/api/version` phải trả đúng SHA đã truyền lúc build.

## Chạy trên GitHub cá nhân

1. Commit toàn bộ thư mục bài tập, **bao gồm requirements.txt**, và workflow ở gốc repo; push lên GitHub cá nhân. Bài tập có quy tắc `.gitignore` riêng để giữ file dependencies dù repo gốc đang bỏ qua file cùng tên.
2. Mở **Actions → Week10 Bai1 - Flask Docker CI**. Workflow chạy khi push/PR thay đổi bài tập; có thể bấm **Run workflow** trên nhánh mặc định sau khi workflow đã có trên nhánh đó.
3. Job `test` chạy pytest trên Python 3.12. Job `build` chỉ chạy khi test thành công, build image bằng full `${{ github.sha }}`, chạy container, gọi API và xác minh version.
4. Trên nhánh mặc định, workflow đăng nhập GHCR bằng `GITHUB_TOKEN` và push **chính image đã smoke test**. PR và các nhánh khác vẫn test/build nhưng không publish. Không cần Docker Hub hoặc PAT cá nhân.
5. Image có dạng `ghcr.io/<owner>/<repo>/week10-bai1:<full-git-sha>` (owner/repo viết thường). Không dùng tag `latest`. Mỗi commit có tag riêng; không ghi đè tag SHA khi publish thủ công.
6. Nộp link workflow và link lần chạy Actions thành công. Có thể đính kèm ảnh job xanh và image trong mục Packages.

```powershell
git add Week10/Bai1 .github/workflows/week10-bai1.yml
git commit -m "Add Week10 Bai1 Flask Docker CI with SHA image tags"
git push
```

Nếu GHCR báo từ chối quyền, kiểm tra chính sách repo/organization có cho GitHub Actions ghi Packages và package cùng tên có cấp quyền cho repo này. Image thường private khi tạo mới; đổi visibility trong Package settings nếu cần chia sẻ công khai.

## Kết quả mẫu

```json
{"status":"ok"}
{"message":"Xin chào từ Flask API!"}
{"version":"<full-git-sha>"}
```

Đây là bài tập build/CI, chưa triển khai lên server public. Cần chạy Actions trên GitHub để có bằng chứng build/publish thực tế.
