# Ngày 12 — Deploy & Observability cho một service AI

Bạn được cho sẵn một **AI Financial Coach** chạy được: người dùng chat, service
phân tích ngân sách / tiết kiệm / kế hoạch trả nợ.

Việc của bạn **không phải** viết agent. Việc của bạn là biến nó từ *"chạy được
trên máy tôi"* thành *"một địa chỉ công khai mà người khác dùng được, quan sát
được, và không rớt request khi bạn deploy bản mới"*.

Không framework agent, không SDK. Service gọi thẳng HTTP API
của Gemini hoặc OpenAI bằng `httpx` — đúng như một service AI chạy thật trên web,
và bạn nhìn thấy chính xác thứ đi qua dây, kể cả số token.

---

## 1. Bạn sẽ vận hành cái gì

```
                                bạn viết ở đây
                                       ↓
Trình duyệt ─► POST /chat ─► router ─► PLANNER ─┬─► Budget analyst  ─┐
                  │          (LLM)     (code)   ├─► Savings analyst ─┤ cho sẵn
                  │                             └─► Debt analyst    ─┘
                  │                                        │
                  │                             REASONING (code, không gọi model)
                  │                        rule → insight → trade-off
                  │                        → constraint → reflection
                  │                                        │
                  │                             Response generator (LLM)
                  │                                        │
                  └─────────── log JSON ◄──────────────────┘
                                    ↑
                              bạn viết ở đây

GET /healthz   GET /readyz   ←──  bạn viết
```

Với một module AI đa số sẽ hoạt động như sau: Một câu hỏi của người dùng → **gọi
model tuần tự** → vài chục giây → **tốn tiền**. HTTP chỉ trả về một con số: `200`.

Cả buổi học này là về việc nhìn thấy những gì nằm bên trong con số đó, và giữ cho
nó vẫn là `200` khi bạn deploy phiên bản mới.

Một lượt "phân tích toàn diện" dài nhất tốn **tối đa 5 lệnh gọi model**: 1 router
+ tối đa 3 analyst + 1 lần viết câu trả lời cuối. Con số này quan trọng ở Block 3
(`DRAIN_DELAY_S` phải đủ cho lượt dài nhất) và ở Block 4 (`llm_calls` trong log).

---

## 2. Bạn phải làm gì — 10 TODO + Dockerfile

| Block | File | TODO |
|---|---|---|
| **3 — Vòng đời** | `ai_finance_coach/runtime/lifecycle.py` | **3.1** `start_draining`<br>**3.2** `arm`<br>**3.3** `wait_for_drain` |
| | `ai_finance_coach/api/health.py` | **3.4** `/healthz`<br>**3.5** `/readyz` |
| **2 — Container** | `Dockerfile`, `.dockerignore` | sửa thành bản production-ready |
| **4 — Quan sát** | `ai_finance_coach/observability/redact.py` | **4.1** `shape_of` — che dữ liệu tài chính khỏi log |
| | `ai_finance_coach/observability/cost.py` | **4.2** `estimate_cost` — quy token ra USD |
| | `ai_finance_coach/observability/events.py` | **4.3** `record_llm_call` — token, latency, chi phí<br>**4.4** `record_step` — từng bước của một lượt |
| | `ai_finance_coach/observability/access.py` | **4.5** `log_access` — một dòng mỗi request HTTP |
| **5 — Lên cloud** | `railway.toml`, `RUNBOOK.md` | deploy, chứng minh rollout không rớt request, rollback |

> **Block 3 làm TRƯỚC Block 2, không phải theo số thứ tự.** `HEALTHCHECK` của
> Dockerfile gọi vào `/healthz` — mà `/healthz` chính là TODO 3.4. Làm Docker
> trước thì container **không bao giờ** đạt `healthy`, và bạn sẽ mất nửa tiếng
> debug một Dockerfile hoàn toàn đúng.

Mỗi TODO có hướng dẫn từng bước ngay trong docstring của hàm. Đọc kỹ phần
*"vì sao"* — bài kiểm tra miệng cuối buổi hỏi đúng chỗ đó.

### Xem mình đang ở đâu

```bash
python -m ai_finance_coach.doctor        # tình trạng hệ thống — KHÔNG gọi model, không tốn tiền
python grade.py               # bảng điểm
```

`doctor` trả lời *"hệ thống của tôi chạy tới đâu rồi"*: môi trường, key, 10 TODO,
và các endpoint nếu server đang bật. Chạy nó bất cứ lúc nào bạn thấy bí.

> **Thư mục `ai_finance_coach/agent/`, `ai_finance_coach/llm/` và
> `ai_finance_coach/reasoning/` bạn không sửa gì cả.**
> Cách bạn hiểu chúng không phải là điền vào chỗ trống, mà là **đo**: sau Block 4,
> bạn dùng chính những dòng log mình vừa viết để trả lời được
> *"một lượt full analysis tốn bao nhiêu tiền, bước nào chậm nhất, và vì sao"*.

---

## 3. Cài đặt

Cần: **Python 3.10+**, **Docker** (từ Block 2), **Git**, tài khoản **Railway**
(miễn phí), và **một API key**.

### Bước 1 — môi trường ảo

**Windows (PowerShell)**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Bước 2 — API key

Chọn **một** nhà cung cấp:

| | Lấy key | Ghi chú |
|---|---|---|
| **Gemini** (khuyến nghị) | https://aistudio.google.com/apikey | Có bậc miễn phí |
| **OpenAI** | https://platform.openai.com/api-keys | **Không** miễn phí, phải nạp tiền |

```bash
cp .env.example .env          # PowerShell: copy .env.example .env
```

Mở `.env`, đặt `MODEL_PROVIDER` và điền key tương ứng. Đổi provider về sau chỉ là
đổi đúng một dòng — không sửa code.

**Tên biến phải khớp provider**, đây là lỗi cấu hình hay gặp nhất:

| `MODEL_PROVIDER` | key đọc từ | giá đọc từ |
|---|---|---|
| `gemini` | `GOOGLE_API_KEY` | `GEMINI_PRICE_PER_1K_INPUT` / `_OUTPUT` |
| `openai` | `OPENAI_API_KEY` | `OPENAI_PRICE_PER_1K_INPUT` / `_OUTPUT` |

Đặt `GOOGLE_API_KEY` nhưng để `MODEL_PROVIDER=openai` thì service vẫn khởi động
bình thường và chỉ fail ở request đầu tiên của người dùng — trừ khi `/readyz`
bắt được từ trước. Đó chính là TODO 3.5.

> `.env` đã nằm trong `.gitignore`. **Không bao giờ commit nó.** Và đừng dán key
> vào `.env.example` — file đó **có** được commit. Key lộ trong một repo public bị
> bot quét ra trong vài phút, không phải vài ngày.

### Bước 3 — chạy

```bash
uvicorn ai_finance_coach.main:app --reload
python -m ai_finance_coach.doctor          # cửa sổ khác: xem mọi thứ có ổn không
```

Mở **http://localhost:8000** và thử:

```
thu nhập của tôi 25 triệu, tiền nhà 8 triệu, tiền ăn 4 triệu
tôi nợ thẻ tín dụng 30 triệu lãi 24%, muốn tiết kiệm 500 triệu trong 5 năm
phân tích tài chính giúp tôi
```

Nhìn terminal: mỗi lượt sinh ra một chuỗi dòng JSON, trong đó có `agent_step` cho
bước `planner` và `reasoning`. Đó là thứ bạn hoàn thiện ở Block 4.

> **Đừng dùng "Go Live" / Live Server** cho `ai_finance_coach/web/index.html`. Trang đó gọi
> API bằng đường dẫn tương đối (`fetch('/chat')`), nên mở ở cổng 5500 thì request
> đi vào hư không. Chính FastAPI phục vụ nó ở `/`.

### Ba thứ SAI mà đúng, ở trạng thái ban đầu

| Hiện tượng | Vì sao đúng |
|---|---|
| Chấm tròn góc trên **màu vàng**, ghi *"server UP · /readyz chưa làm"* | `/readyz` là TODO 3.5. Xong Block 3 nó chuyển xanh. |
| `/healthz` và `/readyz` trả **500** | TODO 3.4 và 3.5. |
| Log có dòng `todo_pending` | Nhắc bạn TODO nào còn thiếu. Hết TODO là hết dòng này. |

Chat vẫn chạy được ngay từ phút đầu, kể cả khi chưa làm TODO nào.

---

## 4. Cấu trúc thư mục

```
ai_finance_coach/
├── main.py              ráp FastAPI: router + middleware + lifespan
├── settings.py          cấu hình, đọc hết từ biến môi trường
├── doctor.py            tự kiểm tra: python -m ai_finance_coach.doctor
│
├── llm/                 ★ CHO SẴN — gọi model
│   ├── base.py            hợp đồng chung: LLMResult, LLMClient, LLMError
│   ├── gemini.py          HTTP client cho Gemini
│   └── openai.py          HTTP client cho OpenAI
│
├── agent/               ★ CHO SẴN — điều phối một lượt
│   ├── orchestrator.py    router → planner → tool → reasoning → viết trả lời
│   ├── prompts.py         5 prompt (4 phân tích + 1 viết câu trả lời)
│   ├── schemas.py         schema đầu ra (pydantic)
│   ├── profile.py         hồ sơ tài chính + kho phiên trong RAM
│   ├── conversation.py    lịch sử, intent, hết hạn phiên
│   ├── slots.py           slot tối thiểu / tối ưu
│   ├── summary.py         dựng câu trả lời từ dữ liệu đã validate
│   └── money.py  categories.py  reflection.py
│
├── reasoning/           ★ CHO SẴN — suy luận tất định, KHÔNG gọi model
│   ├── facts.py           Layer 1  gom dữ liệu
│   ├── rules.py           Layer 2  quy tắc nghiệp vụ
│   ├── planner.py         Layer 3  kế hoạch + phân bổ dòng tiền
│   ├── insights.py        Layer 4  kết luận
│   ├── tradeoffs.py       Layer 5  so sánh phương án, có mô phỏng trả nợ
│   ├── constraints.py     Layer 6  kiểm tính khả thi
│   ├── review.py          Layer 7  checklist trước khi gửi
│   ├── report.py          hợp đồng 7 mục
│   └── engine.py          chạy pipeline 2 pha
│
├── security/            ★ CHO SẴN — chống prompt injection
│   └── sanitize.py  detect.py  envelope.py
│
├── api/
│   ├── routes.py          /, /chat, /session/{id}      cho sẵn
│   └── health.py        ← BLOCK 3
│
├── observability/       ← BLOCK 4
│   ├── logger.py          hạ tầng log                  cho sẵn
│   ├── redact.py  cost.py  events.py  access.py
│
├── runtime/
│   └── lifecycle.py     ← BLOCK 3
│
└── web/index.html         trang chat                   cho sẵn

Dockerfile  .dockerignore   ← BLOCK 2
railway.toml  RUNBOOK.md    ← BLOCK 5
grade.py    chấm điểm       docs/

tests/
├── conftest.py                hạ tầng chấm điểm + bảng rubric
├── test_block2_docker.py      20đ — tự SKIP nếu không có Docker
├── test_block3_lifecycle.py   25đ
├── test_block4_logging.py     25đ
├── test_block5_deploy.py      30đ — deploy 15 + rollout 10 + runbook 5
├── test_reasoning.py          không tính điểm — bảo vệ lớp reasoning
├── test_conversation.py       không tính điểm — hội thoại nhiều lượt
└── test_security_injection.py không tính điểm — chống injection
```

Quy tắc dễ nhớ: **`agent/`, `llm/`, `reasoning/`, `security/` là thứ bạn đọc.
`observability/`, `runtime/`, `api/health.py` là thứ bạn viết.**

---

## 5. Lịch trình & điểm

| Giờ | Block | Kiểm tra | Điểm |
|---|---|---|---|
| 14:00–14:20 | Setup, chạy service, chat thử | `python -m ai_finance_coach.doctor` | — |
| 14:20–15:05 | **3 — Probe & drain** | `pytest tests/test_block3_lifecycle.py` | 25 |
| 15:05–15:55 | **2 — Container** | `pytest tests/test_block2_docker.py` | 20 |
| 15:55–16:05 | ☕ | | |
| 16:05–16:40 | **4 — Observability** | `pytest tests/test_block4_logging.py` | 25 |
| 16:40–17:15 | **5 — Deploy Railway** | `pytest tests/test_block5_deploy.py` | 15 |
| 17:15–17:45 | **5 — Rollout & rollback** | `rollout.log` 100% mã 200 | 10 |
| 17:45–18:00 | RUNBOOK + 3 câu phản ánh | | 5 |

Chạy tất cả: `pytest` · Xem điểm: `python grade.py` · Xem trạng thái: `python -m ai_finance_coach.doctor`

Bảng điểm in ra sau mỗi lần chạy, ghi rõ mục nào đạt, mục nào chưa, và **việc
tiếp theo nên làm**:

```
  BLOCK 3 — Probe & drain                       15/25
    [OK]   3.1   start_draining bật cờ và gọi lại handler cũ          5/5
    [OK]   3.2   arm nhớ handler cũ TRƯỚC khi ghi đè                  5/5
    [--]   3.3   wait_for_drain dùng await, thoát sớm, có timeout     0/5
  ────────────────────────────────────────────────────────────────────
  TỔNG                                          40/80   →  50.0/100
  Việc tiếp theo: 3.3  —  wait_for_drain dùng await, thoát sớm, có timeout
```

Một mục chỉ được điểm khi **tất cả** test của nó pass — làm đúng một nửa không
phải là làm đúng.

Các file test *không tính điểm* (`test_reasoning.py`, `test_conversation.py`,
`test_security_injection.py`) bảo vệ code cho sẵn. Nếu chúng đỏ mà bạn chưa đụng
vào `reasoning/` hay `agent/`, hãy gọi trợ giảng — đó là lỗi của bộ đề, không
phải của bạn.

### Nếu máy bạn không có Docker

Block 2 tự `SKIP`, 20 điểm của nó thành **điểm thưởng**, và 80 điểm còn lại được
quy về thang 100. Bạn không mất gì cả. Có Docker thì 20 điểm đó cộng thêm.

Cài Docker Desktop nhưng **chưa bật** cũng tính là không có — CLI vẫn tồn tại
nhưng mọi lệnh đều fail, và đó là trạng thái phổ biến nhất trong phòng máy.

Kẹt quá 10 phút thì gọi trợ giảng và **đi tiếp block sau** — làm được đến đâu có
điểm đến đó.

---

## 6. Nộp bài

Repo đặt tên đúng mẫu, **viết liền không dấu**:

```
DAY12-<Mã học viên>-<Họ và Tên>
ví dụ:  DAY12-2A202600280-NguyenVanAn
```

Nộp **link repository** lên LMS trước 18:00 cùng ngày. Repo để public, hoặc mời
tài khoản giảng viên vào với quyền đọc.

### Trừ điểm

| | |
|---|---|
| Sai quy tắc đặt tên repo | **−5** |
| Commit `.env` hoặc để lộ API key trong repo | **−10** |
| Không giải thích được code khi được hỏi | hủy điểm phần đó |

### Bài làm cá nhân

Được: đọc tài liệu, hỏi AI để **hiểu** khái niệm, hỏi trợ giảng, thảo luận cách
tiếp cận. Không được: chép code của người khác, nhờ làm hộ dù chỉ một phần, nộp
code mình không giải thích được.

Giảng viên chọn ngẫu nhiên 2–3 học viên mỗi buổi để hỏi trực tiếp. Hai bài trùng
nhau bất thường → **cả hai đều 0 điểm**.

---

## 7. Checklist trước khi nộp

- [ ] `python grade.py` — đã chạy, biết rõ mục nào còn rớt và vì sao
- [ ] `python -m ai_finance_coach.doctor` — không còn dòng `[--]` nào ngoài ý muốn
- [ ] Không còn `NotImplementedError` nào trong `ai_finance_coach/`
- [ ] `docker build` thành công, `docker inspect` báo container `healthy`
      *(bỏ qua nếu máy không có Docker — 20đ đó là điểm thưởng)*
- [ ] Public URL trên Railway sống, `/healthz` và `/readyz` đều 200
- [ ] `rollout.log` — có file, ít nhất 50 dòng, đếm được số dòng khác 200
- [ ] `RUNBOOK.md` — đủ 4 mục, phần rollback có số đo thật
- [ ] `.env` **không** nằm trong repo: `git ls-files | grep env` chỉ ra `.env.example`
- [ ] Mở `.env.example` đọc lại lần cuối — **không có key thật nào trong đó**
- [ ] Có commit ở nhiều mốc thời gian, không phải một commit duy nhất lúc 17:55
