# Báo cáo Day 24 · Track 3 · Ngô Huy Hoàng · 2A202603622

Fork: https://github.com/HuyHoangg10/K5-L3A-Track3-Day24-NgoHuyHoang-2A202603622-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `7941c98` (2026-12-11T02:45:42Z). Lần chạy `fault=0` đầu tiên trong `results/runs.csv`: `2026-12-11T02:45:59Z`, sau commit dự đoán 17 giây.

Cơ sở: lần chạy `--note "dev"` (fault 0) có 416 `requests` cho 100 case (≈ 4,16 lời gọi/case,
trong đó 100 lời gọi `get_order`). Server tiêm lỗi độc lập cho mỗi lời gọi với xác suất `f`;
`ResilientGateway` thử tối đa 3 lần. Với N ≈ 416 lời gọi logic:

- số retry kỳ vọng ≈ N·(f + f²) (retry sau lần 1 lỗi và sau lần 2 lỗi);
- số lời gọi hỏng hẳn (`failures`) ≈ N·f³;
- `server_calls` = `requests` + `retries` (mỗi retry là một lời gọi server mới), nên lớn hơn
  `requests` đúng bằng số retry;
- chỉ hỏng `get_order` (100/416 lời gọi) mới thành `fallback_cases` của CLI; hỏng tool phụ thì
  agent dùng `try_call` và tự hạ cấp case thành `insufficient_evidence` (không tính vào
  `fallback_cases`, nhưng vẫn mất điểm case đó).

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm; 416 requests = 416 server_calls, failures 0. Điểm nghiệp vụ như lần dev. |
| `fault=0.05` | ≈ 22 (khoảng 12–32) | 0 | 416·(0,05 + 0,0025) ≈ 21,8 retry; failures kỳ vọng 416·0,05³ ≈ 0,05 nên gần như chắc 0 case hỏng; server_calls ≈ 438. Retry che hết lỗi. |
| `fault=0.2` | ≈ 100 (khoảng 80–120) | ≈ 1 (0–3) | 416·(0,2 + 0,04) ≈ 99,8 retry; failures ≈ 416·0,008 ≈ 3,3; trong đó phần rơi vào `get_order` ≈ 100·0,008 = 0,8 case fallback CLI, còn ≈ 2,5 case bị agent hạ cấp. server_calls ≈ 516. Thời gian chạy dài hơn nhiều vì backoff 0,5–2 s mỗi retry. |

Dự đoán về chất lượng kết luận: ở `fault=0` và `0.05`, output giống hệt lần dev (luật xác định);
ở `fault=0.2` khoảng 3–4 case đổi sang `insufficient_evidence` với confidence 0,2 và hoàn 0 BRL,
nên sai nghiệp vụ ở các case đó. Lần chạy chấm điểm cuối cùng chạy lại ở fault 0.

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

Đối chiếu với `results/runs.csv`:

- `fault=0`: đúng hoàn toàn (dự đoán 0 retry / 0 fallback; đo được 0 retry, 0 failures, 0 fallback, 416 requests = 416 server_calls).
- `fault=0.05`: dự đoán ≈ 22 retry, đo được 19 retry (trong khoảng 12–32 đã nêu); failures 0 và fallback 0 đúng dự đoán. Chênh 3 retry là dao động ngẫu nhiên của lỗi tiêm (độ lệch chuẩn của số lời gọi lỗi lần đầu ≈ √(416·0,05·0,95) ≈ 4,4).
- `fault=0.2`: dự đoán ≈ 100 retry, đo được 82 (ở cận dưới của khoảng 80–120); failures dự đoán ≈ 3,3, đo được 2; `fallback_cases` dự đoán ≈ 1, đo được 0. Dự đoán fallback cao hơn thực tế vì cả 2 lời gọi hỏng hẳn rơi vào tool phụ (`get_payments` ở L3A_MOCK_005, `get_order_items` ở L3A_MOCK_040), không rơi vào `get_order`, nên CLI không ghi fallback; với kỳ vọng 0,8 case thì 0 là kết quả bình thường (P(0) ≈ e^-0,8 ≈ 0,45).
- Sai một chi tiết cơ chế: tôi dự đoán ≈ 2,5 case bị hạ cấp ở `fault=0.2`; thực tế 2 case thiếu tool nhưng chỉ 1 case (005) bị hạ cấp. Case 040 mất `get_order_items`, nhưng kết luận `refund_pending` chỉ cần `get_refunds` + policy, nên verifier vẫn PASS và kết luận không đổi. Tức là "thiếu tool" ≠ "hạ cấp": hạ cấp chỉ xảy ra khi tool thiếu nằm trên đường quyết định của loại vấn đề đó.
- `requests` ở `fault=0.2` là 415 thay vì 416: case 005 bị hạ cấp thành `insufficient_evidence` nên không còn gọi `get_policy(refund)`.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `a1ff2426f2f7` | 416 | 416 | 0 | 0 | 0 |
| `fault=0.05` | `a1ff2426f2f7` | 416 | 435 | 19 | 0 | 0 |
| `fault=0.2` | `a1ff2426f2f7` | 415 | 497 | 82 | 2 | 0 |

Ngoài ra `runs.csv` có lần `dev` (fault 0, 416/416/0/0/0) trước thí nghiệm và lần `final` (server khởi động lại không `--fault-rate`: 416 requests, 416 server_calls, 0 retry, 0 failures, 0 fallback) Cả 5 lần này cùng `workflow_sha` `a1ff2426f2f7`. Lần cuối `final-lf` (2026-12-11T02:51:52Z, server fault 0: 416 requests, 416 server_calls, 0 retry, 0 failures, 0 fallback, `workflow_sha` `8253325ce993`) là lần được chấm. Lý do chạy lại: `workflow.py` trên máy tôi (Windows, `core.autocrlf=true`) có xuống dòng CRLF nên băm ra `a1ff2426f2f7`, còn bản lưu trong git là LF (`8253325ce993`); `day24 verify` băm byte thô nên một bản clone LF (ví dụ CI ubuntu) sẽ báo mục 6 FAIL. Tôi khôi phục đúng byte LF của bản đã commit (nội dung, logic không đổi, `git diff` rỗng) rồi chạy lại ở fault 0; số đo trùng hệt lần `final`.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Ở `fault=0.05` retry che 100 %: 19 lỗi lần đầu, 0 lời gọi hỏng hẳn, 0 case bị ảnh hưởng. Ở `fault=0.2` retry che 80/82 chuỗi lỗi (2 lời gọi lỗi cả 3 lần, xác suất mỗi lời gọi 0,2³ = 0,8 %), tức 413/415 lời gọi logic thành công (99,5 %). Lỗi bắt đầu lọt qua retry từ khoảng `fault=0.2`: với 416 lời gọi, kỳ vọng số lời gọi hỏng là 0,05 ở `fault=0.05` nhưng 3,3 ở `fault=0.2`.
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? `requests` đếm lời gọi logic của agent, `server_calls` đếm mọi lần thực sự gửi tới server, kể cả lần retry sau 503. Vì `cache_hits` = 0 (mỗi case gọi mỗi tool một lần), chênh lệch đúng bằng số retry: `fault=0.05`: 435 − 416 = 19 = retries; `fault=0.2`: 497 − 415 = 82 = retries (tăng 19,8 % lời gọi server). Mỗi lần retry server vẫn ghi audit; các lần lỗi không có ref nên không bao giờ được trích dẫn.
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? `fallback_cases` = 0 (không lần `get_order` nào hỏng hẳn). Hai lời gọi hỏng hẳn: (1) L3A_MOCK_005: `get_payments` lỗi 3 lần → payment-agent handoff `PAYMENTS_UNAVAILABLE`, case bị agent hạ cấp thành `insufficient_evidence` / `needs_investigation`, confidence 0,2, hoàn 0 BRL thay vì `unavailable_order_paid` hoàn 245,66 BRL ở `fault=0` — sai nghiệp vụ nhưng không đoán số tiền, chỉ trích ref `get_order` đã nhận; trace ghi `verification_completed` = `PASS_MISSING_1_TOOLS`. (2) L3A_MOCK_040: `get_order_items` lỗi 3 lần → kết luận `refund_pending` (confidence 0,9) không đổi vì không cần item. Cả hai đúng lại ở lần `final` (fault 0).

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- `server_503_twice`: naive gọi `get_order` 1 lần, nhận `503 service unavailable` và CRASH cả lần chạy. Resilient: `classify()` thấy "503"/"unavailable" trong `TRANSIENT_MARKERS` → `ErrorKind.TRANSIENT` → `_call_with_retry` chờ backoff (`RetryPolicy.delay`: 0,5 s rồi 1 s, ± 25 % jitter) rồi thử lại; 2 retry, lần 3 thành công (4 lời gọi). Đây cũng là đường đi của lỗi tiêm ở `fault=0.2` (82 retry).
- `duplicate_calls`: naive gửi 5 lời gọi tới server; resilient chỉ 2, dedup 3 nhờ `idempotency_key(case_id, tool, args)` (cache kết quả + gộp lời gọi đang chạy). Trong lần chạy thật `cache_hits` = 0 vì workflow của tôi không hỏi lại cùng một tool trong một case.
- `full_outage`: naive CRASH; resilient hết 3 lần thử → `GatewayError` → fallback `insufficient_evidence` thay vì dừng 99 case còn lại.

## 3. Phân tích 3 case

### 3.1 Một case `insufficient_evidence`

**L3A_MOCK_007** — khách nói: "I paid for order … and never heard back. What happened?" (claim chủ đề `general`).

- order-agent gọi `get_order` → evidence `ev_MOCK_8_1-KSdPGFSD1hrSOp_BVg8FE7eWMID0` với `data.found=false` và warning "entity not found in source system". Handoff `ORDER_NOT_FOUND`; coordinator không giao thêm việc cho payment/shipment/refund vì không có đơn để kiểm.
- Kết luận: `insufficient_evidence`, `needs_investigation`, confidence 0,3, hoàn 0 BRL, hành động `ESCALATE_TO_MANUAL_REVIEW`, bên chịu trách nhiệm `unknown`. Trích đúng 1 ref: bằng chứng vắng mặt.
- Vì sao không phải `unsupported_claim`: `unsupported_claim` cần evidence **có** và nói ngược lời khách (ví dụ tracking ghi đã giao). Ở đây không có đơn, nên không có dữ liệu nào xác nhận hay bác bỏ việc khách đã trả tiền. 9/100 case cùng dạng (007, 019, 027, 028, 031, 036, 042, 061, 079).

### 3.2 Một case có `data_conflicts`

**L3A_MOCK_021** — khách nói: "Order … arrived 22 days late. I want compensation."

- order-agent: `get_order` (`ev_MOCK_v05FPDC28h8iPiKhxZcP6Z7F2n2IWuG3`, `order_delivered_customer_date` 2018-01-08) và `get_order_items` (`ev_MOCK_sZWq2MNsRiNiUQWfZCa3X_OS4KZXl3yF`, `shipping_limit_date` 2017-12-04 03:31, freight 14,10).
- shipment-agent: `get_shipment` (`ev_MOCK_v6Kpe-77uLMNF-C5CJvpp7kp_V8XH4U1`): `delivered_at` 2018-01-09, `estimated_delivery_date` 2017-12-18, `handed_to_carrier_at` 2017-11-29 18:59, carrier `carrier_loggi`.
- Hai nguồn lệch ngày giao (order 01-08, shipment 01-09) → policy-agent gọi `get_policy("data_sources")` **trước khi kết luận** (`ev_MOCK_UGh1nZKDrOM3SPdedPAC7PjcEjNVFMPC`): carrier tracking (shipment) là nguồn được tin → `policy_decided` `APPLY_DELIVERY_DATE`. `data_conflicts`: `field=delivered_at`, `sources=[order, shipment]`, `selected_source=shipment`, `resolution_code=POLICY_DATA_SOURCES_SHIPMENT`.
- Theo shipment: giao 2018-01-09 > hẹn 2017-12-18 (ngày lịch) → trễ 22 ngày (khớp lời khách, nhưng tôi không dùng con số của khách). Bàn giao 2017-11-29 18:59 trước hạn 2017-12-04 03:31 → lỗi hãng vận chuyển.
- policy `late_delivery` (`ev_MOCK_d3cNv-e147ucVJJCSobzsNZw10vytcjr`): hoàn tổng `freight_value` → `late_delivery_logistics`, hoàn 14,10 BRL (entity = order_id), bên chịu trách nhiệm `logistics_provider` / `carrier_loggi`, confidence 0,85 (thấp hơn 0,9 vì phải giải quyết xung đột). Ở case này cả hai nguồn đều cho kết luận "trễ" nên xung đột không đổi kết quả; 6 case có xung đột (021, 022, 046, 063, 092, 094).

### 3.3 Một case bạn làm sai hoặc không chắc

**L3A_MOCK_005** — khách nói: "Order …: item out of stock and I was charged anyway."

- Evidence: `get_order` (`order_status=unavailable`), `get_order_items` (`items: []`), `get_payments` (1 capture 245,66 BRL), `get_refunds` (rỗng), `get_policy(refund)`: hoàn toàn bộ số tiền đã capture, `refund_line_entity=order_id`. Kết luận `unavailable_order_paid`, hoàn 245,66 BRL, confidence 0,9.
- Không chắc 1 — bên chịu trách nhiệm: tôi chọn `platform` (party_id null) cho cả `unavailable_order_paid` và `canceled_order_paid`. Hết hàng có thể là lỗi `seller`, nhưng `items: []` nên không có `seller_id` nào trong evidence; policy không nói ai chịu trách nhiệm, nên đây là lựa chọn của tôi, không phải luật đọc từ evidence — có thể lệch đáp án ở 19 case (10 canceled + 9 unavailable).
- Sai nhỏ thật — mã handoff: payment-agent ghi `CAPTURES_OVERCHARGE` vì so 245,66 với tổng item = 0 (đơn không có item). Kết luận cuối không bị ảnh hưởng (coordinator xét trạng thái đơn trước luật thanh toán) nhưng trace gây hiểu nhầm. Sửa: payment-agent bỏ qua so sánh giá khi `items` rỗng và ghi `CAPTURES_RECEIVED`.
- Không chắc 3 — `case_status` của `refund_pending` (9 case): policy nói không hoàn mới, chỉ báo khách ngày dự kiến; tôi chọn `no_action` + `INFORM_CUSTOMER_REFUND_ETA`, đáp án có thể coi là `action_required`.
- Ở `fault=0.2`, case này bị hạ cấp thành `insufficient_evidence` vì `get_payments` hỏng 3 lần (mục 1).

## 4. Giới hạn

Bài là **mô phỏng**: dữ liệu, lời khiếu nại, lỗi gateway và cách chấm đều không phải hệ thống thật. Mỗi phần dưới đây kèm một hệ quả cụ thể cho kết luận của tôi.

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | 11 loại vấn đề xuất hiện gần đều (output của tôi: 9 case mỗi loại, `canceled_order_paid` 10) và mỗi case chỉ có một bất thường; luật "bất thường ưu tiên cao nhất thắng" của tôi chưa được thử với đơn có nhiều vấn đề cùng lúc (ví dụ vừa trễ vừa thu thừa). Refund, trùng capture, thu thừa là dữ liệu sinh nên luật so khớp chính xác `authorization_id` + số tiền có thể quá chặt với dữ liệu thật. |
| Lời khiếu nại sinh từ mẫu câu | Bộ regex `classify_claim` chỉ phủ khoảng 15 mẫu câu tiếng Anh của bộ case (đo: payment 30, late 23, refund 23, unavailable 9, general 6, canceled 5, not_received 4). Tin nhắn thật mơ hồ, nhiều ngôn ngữ sẽ rơi vào `general` và đi sai nhánh; vì vậy kết luận chủ yếu dựa trên trạng thái evidence, chủ đề claim chỉ dùng để định tuyến. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi là 503 độc lập mỗi lời gọi, không theo cụm, không có latency thật. Kết quả "retry che 80/82 chuỗi lỗi ở fault 0,2" chỉ đúng với lỗi độc lập; khi dịch vụ sập theo cụm, 3 lần thử với backoff vài giây sẽ hỏng nhiều case cùng lúc. Mỗi mức fault chỉ chạy 1 lần nên số retry (19, 82) có dao động ngẫu nhiên. |
| Chấm bằng scorer so với đáp án có sẵn | Tôi không thấy đáp án nên không đo được độ chính xác thật; "đúng" trong báo cáo chỉ là nhất quán với luật rút ra từ policy. Các lựa chọn không có trong policy (bên chịu trách nhiệm của đơn huỷ/hết hàng, `case_status` của refund pending) có thể lệch đáp án; điểm scorer không nói gì về chất lượng chăm sóc khách hàng thật. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- AI: Claude Code (Anthropic, model Claude Opus 5.5) hỗ trợ đọc tài liệu lab, viết script khảo sát `devtools/dump_evidence.py`, viết `rules.py`, `workflow.py`, test trong `student_tests/`, `ARCHITECTURE.md` và bản nháp báo cáo này; tôi đọc lại và chịu trách nhiệm giải thích từng dòng. Hệ thống không dùng LLM (rule-based, không gọi API).
- Tài liệu: README, RULES, RUBRIC, SUBMISSION, CHECKPOINTS, docs/GUIDE.md, docs/mock-server.md, docs/resilience.md, contracts/schemas, nội dung `get_policy` trả về từ gateway.
- Người đã trao đổi: không có.

## 6. Bonus (nếu làm)

Không làm bonus.
