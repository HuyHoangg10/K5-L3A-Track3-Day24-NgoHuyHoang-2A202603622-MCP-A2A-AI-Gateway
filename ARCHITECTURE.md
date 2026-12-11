# Architecture Record · Day 24 · Track 3

Ngô Huy Hoàng · 2A202603622 · L3A. Hệ thống dựa hoàn toàn trên luật (rule-based), không dùng LLM:
không có chi phí API, kết quả lặp lại được, và mọi quyết định chỉ vào được một dòng code.

## 1. System overview

```text
inputs/<case_id>.json
   │  (CLI ghi case_received)
   ▼
Coordinator (solve_case, workflow.py)
   │ classify_claim(customer_message)  → chủ đề khiếu nại = GỢI Ý định tuyến, không phải sự thật
   │
   ├─task_assigned→ order-agent    get_order (bắt buộc, gateway.call) + get_order_items (try_call)
   │                  └─handoff ORDER_FOUND / ORDER_NOT_FOUND
   ├─task_assigned→ refund-agent   get_refunds        (khi claim về huỷ/hoàn tiền/hết hàng
   │                                                     hoặc đơn canceled/unavailable)
   ├─task_assigned→ payment-agent  get_payments       (khi claim KHÔNG phải về giao hàng)
   ├─task_assigned→ shipment-agent get_shipment       (khi claim về giao trễ / chưa nhận)
   │                  └─ nếu order.delivered ≠ shipment.delivered → policy-agent get_policy(data_sources)
   │
   ├─ decide(evidence) → primary_issue, tiền hoàn, bên chịu trách nhiệm, data_conflicts
   ├─task_assigned→ policy-agent   get_policy(topic của primary_issue), kiểm luật áp dụng có trong
   │                                policy → policy_decided
   └─task_assigned→ verifier       kiểm invariant (mục 6) → verification_completed (PASS hoặc DOWNGRADED_*)
   ▼
output dict (schema l3a-output-v2)  → CLI ghi outputs/<case_id>.json, case_finalized
   │
   └─ mọi lời gọi: ResilientGateway (idempotency, retry, timeout) → MCP Evidence Gateway (HTTP + Bearer)
```

File: `src/student_agent/workflow.py` (agent, quyết định, verifier), `src/student_agent/rules.py`
(hàm thuần: so ngày/giờ, tổng tiền, trùng capture), test riêng ở `student_tests/` (không sửa `tests/`).

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator | `case` (case_id, referenced_order_ids, customer_message) | Phân loại chủ đề claim bằng regex; giao việc theo chủ đề + trạng thái đơn; gọi `decide()` ghép kết luận. **Không gọi tool.** | `task_assigned` (target, decision_code: `LOOKUP_ORDER`, `CHECK_PAYMENTS`, ...) |
| Order/item | `order_id` | `get_order`, `get_order_items`: đơn có tồn tại không, trạng thái, item, seller, giá + phí ship | `handoff` `ORDER_FOUND` / `ORDER_NOT_FOUND` |
| Payment | `order_id`, item (đã có) | `get_payments`: tổng capture, trùng (cùng `authorization_id` + số tiền), thu thừa so với giá + phí ship, trả nhiều phần | `handoff` `DUPLICATE_CAPTURE_FOUND`, `CAPTURES_OVERCHARGE`, `CAPTURES_SPLIT`, `CAPTURES_MATCH`, `PAYMENTS_UNAVAILABLE` |
| Shipment | `order_id` | `get_shipment`: ngày giao (ngày lịch) so với ngày hẹn; ngày giờ bàn giao | `handoff` `DELIVERED_LATE`, `DELIVERED_ON_TIME`, `NOT_DELIVERED`, `SHIPMENT_NOT_FOUND` |
| Refund | `order_id` | `get_refunds`: trạng thái `pending`/`failed`, `expected_by`, lý do lỗi | `handoff` `REFUND_PENDING`, `REFUND_FAILED`, `REFUND_NONE` |
| Policy | topic | `get_policy(topic)` cho loại vấn đề và `data_sources` khi xung đột; xác nhận khoá luật đang áp dụng có trong policy | `policy_decided` (`APPLY_<KEY>` hoặc `POLICY_RULE_MISSING`), `handoff` |
| Verifier | output nháp + evidence đã nhận trong case | Kiểm invariant (mục 6). **Không gọi tool.** Sai thì hạ cấp, không sửa cho đẹp | `verification_completed` (`PASS` / `DOWNGRADED_<lý do>`, kèm hậu tố `_MISSING_<n>_TOOLS` nếu có tool lỗi) |

Quyền gọi tool: order-agent chỉ `get_order`, `get_order_items`; payment-agent chỉ `get_payments`;
shipment-agent chỉ `get_shipment`; refund-agent chỉ `get_refunds`; policy-agent chỉ `get_policy`.
Không agent nào gọi `get_seller`, `get_customer`, `get_product`: kết luận không cần chúng, và
trích dẫn domain không liên quan làm giảm precision của evidence.

## 3. Giao tiếp giữa các agent

- **Envelope**: các agent là coroutine trong cùng tiến trình, dùng chung một đối tượng `Evidence`
  của case (tên → MCP envelope gốc: `evidence_ref`, `domain`, `data`) và danh sách `missing` (tool
  lỗi sau retry). Agent chỉ ghi vào khoá của domain mình (`order`, `items`, `payments`, `shipment`,
  `refunds`, `policy:<topic>`). Coordinator nhận lại qua `handoff` có `decision_code`.
- **Correlation**: mọi lời gọi và mọi event mang `case_id` của case; `Evidence` tạo mới cho từng
  case; CLI gọi `gateway.forget_case(case_id)` sau mỗi case nên không có evidence chéo case.
- **Điều kiện handoff**: order-agent chạy đầu tiên; nếu `found=false` thì dừng, không giao thêm
  việc (bằng chứng vắng mặt đủ để kết luận). Refund/payment/shipment chỉ được giao khi đơn tồn
  tại, theo chủ đề claim và trạng thái đơn (đơn `canceled`/`unavailable` luôn kiểm refund +
  payment). Policy-agent được giao sau khi có kết luận nháp (biết topic cần hỏi), riêng
  `data_sources` được hỏi **trước** khi kết luận nếu phát hiện xung đột ngày giao.
- **Timeout / vòng lặp**: luồng là DAG cố định, mỗi agent chạy tối đa một lần mỗi case; không có
  vòng lặp. Timeout mỗi lời gọi do `RetryPolicy.call_timeout` (60 s), tối đa 3 lần thử.
- **Trace**: chỉ ghi event quan sát được (`task_assigned`, `tool_result_consumed`, `handoff`,
  `policy_decided`, `verification_completed`) với mã quyết định; không ghi lời khách, prompt hay
  suy luận.

## 4. Evidence lifecycle

1. `EvidenceGateway.call` (có sẵn) validate envelope theo `mcp-evidence-response-v1`; response sai
   contract → `ValueError` → `ErrorKind.INVALID_RESPONSE`, không dùng.
2. Agent lưu envelope nguyên vẹn vào `Evidence.items[name]` và emit ngay `tool_result_consumed`
   (actor = agent, `tool_name`, `evidence_refs=[ref]`).
3. `decide()` trả về danh sách **tên** evidence hỗ trợ kết luận (`cited`), ví dụ
   `duplicate_charge` → `payments` + `policy:payments`; `late_delivery_*` → `order`, `items`,
   `shipment`, `policy:late_delivery` (+ `policy:data_sources` khi xung đột).
4. `build_output()` đổi tên → `evidence_ref` chỉ từ `Evidence.items` của case này; ref không bao giờ
   được tạo, sửa hay chép. Evidence đã đọc nhưng không hỗ trợ kết luận (ví dụ `get_refunds` trả
   rỗng) có trong trace nhưng không trích trong output.
5. Verifier kiểm mọi ref trong output thuộc tập ref đã nhận trong case.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 (server tiêm lỗi: `503 service unavailable, try again`, khớp `TRANSIENT_MARKERS` "503", "unavailable", "try again" nên không cần sửa marker) | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | `get_order` hết retry → `GatewayError(transient)` → CLI ghi `insufficient_evidence` (`fallback.py`). Tool phụ (`try_call`) hết retry → agent handoff `*_UNAVAILABLE`, case hạ cấp `insufficient_evidence` / `needs_investigation`, confidence 0.2, hoàn 0, chỉ trích ref đã nhận | CLI: `verification_completed` `FALLBACK_TOOL_TRANSIENT`; agent: `verification_completed` `PASS_MISSING_<n>_TOOLS` |
| Not found | Không: cache âm theo idempotency key | Server trả `found=false` như evidence bình thường → `insufficient_evidence`, trích chính ref đó | `handoff` `ORDER_NOT_FOUND` / `SHIPMENT_NOT_FOUND` |
| Response sai evidence contract | Không | Fallback, không dùng dữ liệu đó | `FALLBACK_TOOL_INVALID_RESPONSE` |
| Entity ngoài phạm vi case (`... outside the scope of case ...`) | Không (`invalid_request`) | Chỉ gọi với `referenced_order_ids` của case nên không xảy ra; nếu có thì như dòng trên | `FALLBACK_TOOL_INVALID_REQUEST` |
| LLM lỗi / timeout / JSON hỏng | Không áp dụng: hệ không dùng LLM | Phân loại claim bằng regex (`rules.classify_claim`) | Không có |
| Source conflict (`order.order_delivered_customer_date` ≠ `shipment.delivered_at`) | Không | Hỏi `get_policy("data_sources")`, đọc nguồn được tin (hiện là shipment/carrier tracking), dùng nguồn đó, ghi `data_conflicts` (`field=delivered_at`, `sources=[order, shipment]`, `selected_source`, `resolution_code=POLICY_DATA_SOURCES_<SOURCE>`), confidence 0.85. Không đọc được policy → `insufficient_evidence` | `policy_decided` `APPLY_DELIVERY_DATE` |
| Invalid specialist result (thiếu trường ngày/giờ, payment lạ, policy thiếu khoá luật) | Không | `insufficient_evidence` / `needs_investigation`, không đoán; policy thiếu khoá → `POLICY_RULE_MISSING` và hạ cấp | `policy_decided` `POLICY_RULE_MISSING`; `verification_completed` `DOWNGRADED_<lý do>` |

Kiểm thử offline: `day24 simulate`, `pytest -q` (kit) và `pytest -q student_tests` (test của tôi,
gồm kịch bản tool phụ bị 503 liên tục → hạ cấp, không đoán).

## 6. Verification invariants

Verifier (`verify()` trong `workflow.py`) kiểm trước khi chốt; vi phạm đầu tiên → hạ cấp thành
`insufficient_evidence` / `needs_investigation`, confidence 0.2, chỉ trích ref `order` đã nhận:

1. **Schema**: output dựng bằng `build_output()` theo `l3a-output-v2`; CLI validate lại.
2. **Money totals**: tổng `refund_lines[].amount_brl` (làm tròn 2 số) = `recommended_refund_brl`.
3. **Evidence ownership**: mọi `evidence_refs` ∈ ref nhận từ gateway trong case này; không rỗng.
4. **Status/refund/action**: `action_required` phải có hành động; trạng thái khác thì không có
   tiền hoàn.
5. **Confidence bounds**: trong [0, 1]; `insufficient_evidence` thì confidence ≤ 0.5 và hoàn 0.
6. **Entity scope**: `order_ids` khớp `order_id` trong evidence; `payment_references` phải xuất
   hiện trong `get_payments` hoặc `get_refunds`.
7. **Responsibility/action consistency** (đảm bảo khi dựng): `late_delivery_seller` → party
   `seller` với `seller_id` của item và `seller_ids` khớp; `late_delivery_logistics` → party
   `logistics_provider` với `carrier_id`; vấn đề không ai có lỗi (`valid_split_payment`,
   `unsupported_claim`, `refund_pending`) → không có bên chịu trách nhiệm, không tiền hoàn.

Bảng luật nghiệp vụ (theo nội dung `get_policy`):

| primary_issue | Điều kiện (evidence) | Tiền hoàn / dòng | Bên chịu trách nhiệm |
| --- | --- | --- | --- |
| `insufficient_evidence` | `get_order.found=false` | 0 | unknown |
| `refund_failed` | có refund `failed` | `amount` của refund, entity `refund_id` | payment_provider |
| `refund_pending` | refund `pending` | 0 (policy: không hoàn mới) | — |
| `canceled_order_paid` / `unavailable_order_paid` | `order_status` canceled/unavailable, có capture | toàn bộ tiền đã capture, entity `order_id` | platform |
| `duplicate_charge` | 2 capture cùng `authorization_id` + số tiền | số tiền capture trùng, entity `payment_reference` bản trùng | payment_provider |
| `payment_mismatch` | tổng capture > giá + phí ship | phần chênh lệch | platform |
| `valid_split_payment` | nhiều capture, tổng = giá + phí ship | 0 | — |
| `late_delivery_seller` / `_logistics` | ngày lịch giao > ngày hẹn; bàn giao sau / không sau `shipping_limit_date` muộn nhất (có giờ) | tổng `freight_value`, entity `order_id` | seller (seller_id) / logistics_provider (carrier_id) |
| `unsupported_claim` | claim trễ nhưng giao đúng hạn; "chưa nhận" nhưng tracking đã giao; claim thanh toán nhưng 1 capture = tổng đơn | 0 | — |

Confidence: 0.9 cho kết luận theo luật xác định; 0.85 khi phải giải quyết xung đột nguồn hoặc
claim thanh toán chỉ khớp (không có bất thường); 0.3 cho `insufficient_evidence` do đơn không tồn
tại; 0.2 khi hạ cấp vì tool lỗi hoặc verifier.

## 7. Reproducibility

- Model/config: không dùng LLM (`LLM_PROVIDER` để trống). Luật xác định, không có random seed
  trong code của tôi; ngẫu nhiên chỉ đến từ lỗi tiêm `--fault-rate` của server và jitter backoff.
- Python 3.13 (yêu cầu ≥ 3.11), cài `pip install -e ".[dev]"`; phiên bản phụ thuộc giới hạn trong
  `pyproject.toml` (`mcp>=2,<3`, `httpx2>=2,<3`, `jsonschema>=4.25,<5`).
- Concurrency: CLI chạy tuần tự 100 case; mỗi case gọi tool tuần tự (4–5 lời gọi). `RetryPolicy`
  mặc định (3 lần, base 0.5 s, max 8 s, jitter 25 %, timeout 60 s), không sửa.
- Dữ liệu: `scripts/download_data.ps1` (Kaggle `olistbr/brazilian-ecommerce` + release `data-v2`),
  `day24 build-world` kiểm SHA-256 của world.
- Lệnh: `day24 mock-server [--fault-rate F]`, `day24 run --note "..."`, `day24 validate`,
  `day24 package`, `day24 verify --mssv 2A202603622`; test: `pytest -q` và
  `pytest -q student_tests`.
- Công cụ khảo sát `devtools/dump_evidence.py` chỉ gọi MCP, không đọc file của server; ref của
  nó không bao giờ được dùng trong output.
- Không ghi API key; `.env` bị `.gitignore` chặn.
