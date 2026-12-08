# Thiết kế webhook cho hệ thống thanh toán

Payload của ý a nằm trong [payment.paid.json](./payment.paid.json). Trường `id` định danh sự kiện, không phải giao dịch hay lần gửi. `occurred_at` là thời điểm giao dịch chuyển trạng thái (UTC). `payment_id` và `order_id` dùng để đối chiếu; `amount` là số nguyên theo đơn vị nhỏ nhất của `currency` (ví dụ này là 250.000 đồng).

## b. Endpoint bị sập hoặc nhận sự kiện hai lần

- **Lần gửi đầu thất bại:** Cổng thanh toán lưu sự kiện và trạng thái giao trong hàng đợi bền vững. Nếu kết nối thất bại, timeout hoặc nhận lỗi tạm thời như `5xx` hay `429`, cổng lên lịch gửi lại cùng payload và **cùng event ID**, tăng thời gian chờ theo cấp số nhân (ví dụ 1 s, 2 s, 4 s) kèm jitter. Nếu có `Retry-After`, không gửi lại trước thời điểm được chỉ định.
- **Dừng gửi:** Phản hồi `2xx` xác nhận đã nhận; lỗi cấu hình như `401` hoặc `403` không được retry liên tục. Khi hết số lần thử hoặc quá thời hạn, ghi nhận giao thất bại để kiểm tra và gửi lại khi cần, vẫn giữ nguyên event ID.
- **Nhận trùng:** Merchant có thể đã cập nhật đơn hàng nhưng phản hồi bị mất, khiến cổng gửi lại. Merchant trả `2xx` cho bản gửi lại hợp lệ đã xử lý, nhưng không cập nhật đơn hàng hay ghi nhận doanh thu lần thứ hai.

## c. Header xác thực và cơ chế bỏ qua sự kiện đã xử lý

| Header | Nội dung |
| --- | --- |
| `X-Webhook-Timestamp` | Unix timestamp (giây) của lần gửi hiện tại. |
| `X-Webhook-Signature` | `v1=<hex>`: chữ ký HMAC-SHA256 tính trên timestamp, dấu chấm và byte nguyên gốc của HTTP body, dùng secret riêng của endpoint. |

1. **Xác thực trước khi xử lý:** Merchant kiểm tra timestamp trong khoảng cho phép (ví dụ lệch tối đa 5 phút), tính lại chữ ký trên body gốc và so sánh theo thời gian hằng. Nếu không hợp lệ, từ chối mà không ghi event ID. Mỗi lần retry có timestamp và chữ ký mới, nhưng payload và event ID không đổi.
2. **Chống xử lý trùng:** Dùng ràng buộc duy nhất trên `(merchant_id, event_id)`. Trong cùng một transaction, chèn khóa sự kiện và thực hiện thay đổi nghiệp vụ. Nếu khóa đã tồn tại do lần xử lý trước đã commit, trả `2xx` mà không thực hiện nghiệp vụ lần nữa. Ràng buộc duy nhất cũng chặn hai bản gửi đồng thời cùng xử lý thành công.
3. **Chỉ xác nhận sau khi commit:** Nếu nghiệp vụ lỗi, rollback cả thay đổi nghiệp vụ lẫn bản ghi sự kiện và trả lỗi tạm thời để cổng có thể gửi lại. Giữ bản ghi chống trùng ít nhất đến hết khoảng thời gian hệ thống cho phép gửi lại, kể cả gửi lại thủ công.
