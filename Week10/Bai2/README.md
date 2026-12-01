# Week10 – Bài 2: Bảo vệ Flask API

## Các lớp bảo vệ

Slide 13–14 định nghĩa 4 lớp: **secrets + headers + rate limit + JWT**. Validation và phân quyền được thêm để hoàn thành yêu cầu bài về nhà.

| Lớp              | Cách triển khai                                                                                                                | Minh chứng                                                                                                                        |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| 1. Secrets       | `JWT_SECRET` từ môi trường, không có khóa mặc định; từ chối khởi động nếu thiếu hoặc dưới 32 byte. Mật khẩu lưu hash Argon2id. | Kiểm tra khởi động thiếu secret bị từ chối; không thể chứng minh nơi lưu khóa chỉ bằng response curl.                             |
| 2. HTTPS/headers | Talisman bắt buộc HTTPS; HSTS 31536000, CSP `default-src 'none'`, `nosniff`, `DENY`; response `Cache-Control: no-store`.       | HTTP → 302; HTTPS → 200 với headers.                                                                                              |
| 3. Rate limit    | Login 5/phút theo IP; mỗi endpoint ghi 10/phút theo user đã verify JWT; đọc 60/phút. Có `Retry-After`.                         | Vượt quota → 429; token mới cùng user không làm mới quota; Bob có quota riêng; giả `X-Forwarded-For` không vượt được login limit. |
| 4. JWT           | HS256 allowlist, verify chữ ký, exp/iat/sub/iss/aud/jti/type/scopes, kiểm tra user tồn tại. Scope do server cấp.               | Thiếu/sai/hết hạn/sai chữ ký → 401; token đúng → 200; thiếu scope → 403.                                                          |
| Validation       | JSON Schema: object, trường bắt buộc, kiểu, email, độ dài, enum, chặn trường thừa/mass assignment; tối đa body 16 KiB.         | JSON sai → 400; Content-Type sai → 415; body quá lớn → 413.                                                                       |
| Object authz/SQL | Chủ bài mới được sửa/xóa; người khác không đọc private; bind parameter `?` cho SQL.                                            | Bob đọc/sửa/xóa private của Alice → 404; chuỗi SQL được lưu như nội dung bình thường.                                             |

## Cài đặt và chạy toàn bộ minh chứng (PowerShell từ gốc repo)

```powershell
.\.venv\Scripts\python.exe -m pip install -r Week10/Bai2/requirements-dev.txt
Set-Location Week10/Bai2
..\..\.venv\Scripts\python.exe -m pytest -q
..\..\.venv\Scripts\python.exe -X utf8 verify_curl.py
```

[verify_curl.py](verify_curl.py) tự tạo khóa/mật khẩu ngẫu nhiên và DB tạm, mở HTTP/HTTPS trên cổng trống, gọi **curl.exe thật** bằng subprocess, assert HTTP status/headers và dọn server/DB sau khi chạy. Không cần Docker, Redis hoặc server đã chạy sẵn. Token bị che trong báo cáo.

Script dùng chứng chỉ tự ký và `curl --insecure` **chỉ trên localhost**. Nó đặt quota ghi còn 3/phút để kiểm chứng nhanh; hai request JSON sai cũng tính quota, nên POST thứ 4 trả 429. Cấu hình app bình thường vẫn là 10/phút.

Kết quả được lưu ở [evidence/curl-results.txt](evidence/curl-results.txt). Đọc hoặc chụp cửa sổ terminal có dòng `PASS: 4 protection layers + validation + CRUD + object authorization.` để nộp bài.

## Tự chạy API để gọi curl thủ công

Từ thư mục bài tập, tạo secret riêng cho phiên PowerShell hiện tại:

```powershell
$env:JWT_SECRET = & ..\..\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
..\..\.venv\Scripts\python.exe -m flask --app app:create_app init-db
..\..\.venv\Scripts\python.exe -m flask --app app:create_app create-user --email alice@example.com
..\..\.venv\Scripts\python.exe -m flask --app app:create_app run --host 127.0.0.1 --port 5002 --cert adhoc
```

`create-user` hỏi mật khẩu hai lần và lưu hash, không có tài khoản/mật khẩu cố định trong source. DB được tạo tại `instance/posts.db`, đã được Git ignore. Nếu tạo tài khoản Bob, dừng server, gọi lại `create-user --email bob@example.com`, rồi chạy server lại trong cùng terminal để giữ secret.

Mở terminal PowerShell thứ hai để gọi curl. Thay mật khẩu bằng giá trị bạn vừa chọn:

```powershell
# HTTPS và headers: 200, HSTS, CSP, nosniff, DENY.
curl.exe -k -i https://localhost:5002/healthz

# Thiếu token: 401.
curl.exe -k -i https://localhost:5002/posts

# Đăng nhập. Dùng stdin để tránh lỗi escaping JSON của PowerShell.
$loginBody = @{ email = 'alice@example.com'; password = 'YOUR_LOCAL_PASSWORD' } | ConvertTo-Json -Compress
$login = $loginBody | curl.exe -k -sS https://localhost:5002/auth/login -H 'Content-Type: application/json' --data-binary '@-' | ConvertFrom-Json
$token = $login.access_token

# CRUD tạo: 201, đọc: 200.
$postBody = '{"content":"Hello SOA","visibility":"private"}'
$post = $postBody | curl.exe -k -sS https://localhost:5002/posts -H "Authorization: Bearer $token" -H 'Content-Type: application/json' --data-binary '@-' | ConvertFrom-Json
curl.exe -k -i "https://localhost:5002/posts/$($post.id)" -H "Authorization: Bearer $token"

# JSON sai kiểu: 400.
'{"content":123,"visibility":"private"}' | curl.exe -k -i https://localhost:5002/posts -H "Authorization: Bearer $token" -H 'Content-Type: application/json' --data-binary '@-'

# Vượt quota POST cùng user: sau 10 lượt/phút sẽ trả 429 + Retry-After.
1..11 | ForEach-Object {
    $postBody | curl.exe -k -sS -o NUL -w '%{http_code}\n' https://localhost:5002/posts -H "Authorization: Bearer $token" -H 'Content-Type: application/json' --data-binary '@-'
}
```

Đợi hết cửa sổ một phút nếu quota đã dùng hết. Để xem HTTP redirect bằng curl thật, dùng script minh chứng: Flask server TLS thủ công ở trên chỉ phục vụ HTTPS trên cổng 5002.

## Endpoint

| Method | Route         | Quyền                                                             |
| ------ | ------------- | ----------------------------------------------------------------- |
| GET    | `/healthz`    | Public, vẫn bắt buộc HTTPS                                        |
| POST   | `/auth/login` | JSON email/password; 5/phút/IP                                    |
| GET    | `/posts`      | `posts:read`; tối đa 100 bài public hoặc của mình                 |
| POST   | `/posts`      | `posts:write`; body content + visibility                          |
| GET    | `/posts/{id}` | `posts:read`; private chỉ chủ bài                                 |
| PATCH  | `/posts/{id}` | `posts:write`; chỉ chủ bài; ít nhất một trường content/visibility |
| DELETE | `/posts/{id}` | `posts:write`; chỉ chủ bài                                        |

## Giới hạn môi trường bài tập

- Memory rate-limit chỉ dành cho demo một process, reset khi restart. Khi chạy nhiều worker/instance, cấp `RATELIMIT_STORAGE_URI=redis://localhost:6379/0` và vận hành Redis dùng chung; app không fallback sang memory khi Redis lỗi.
- Không tin `X-Forwarded-For` do client gửi. Nếu triển khai sau reverse proxy, phải cấu hình proxy và số hop tin cậy phù hợp trước khi dùng IP forwarded.
- Chứng chỉ adhoc và development server chỉ dành cho local. Triển khai thực tế cần WSGI server và TLS hợp lệ ở reverse proxy; không dùng `-k` với server public.
- Secret tối thiểu 32 byte là kiểm tra độ dài, không đo entropy; hãy dùng bộ sinh ngẫu nhiên như lệnh hướng dẫn. Không đưa secret/password/token thật lên Git hoặc ảnh nộp bài.
- Input validation không thay thế output escaping. Nội dung bài viết là JSON; frontend phải render dạng text, tránh đưa thẳng vào HTML.

## Tài liệu đối chiếu

- [Flask-Talisman: HTTPS và headers](https://github.com/GoogleCloudPlatform/flask-talisman)
- [Flask-Limiter: configuration và storage](https://flask-limiter.readthedocs.io/en/stable/configuration.html)
- [PyJWT: verify claims](https://pyjwt.readthedocs.io/en/latest/usage.html)
