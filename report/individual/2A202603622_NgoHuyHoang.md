# Báo cáo Day 24 · Track 3 · Ngô Huy Hoàng · 2A202603622

Fork: https://github.com/HuyHoangg10/K5-L3A-Track3-Day24-NgoHuyHoang-2A202603622-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit sau khi commit>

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

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

<điền>

## 6. Bonus (nếu làm)

<điền>
