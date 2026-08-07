# Kiến trúc — AI Financial Coach

Trợ lý tài chính cá nhân cho người dùng Việt Nam. Hai service trên GCP, một
domain core dùng chung, dữ liệu do người dùng tự khai.

**Nguyên tắc:** *model đề xuất, Python kiểm và quyết định phép biến đổi.*

Nói chính xác vậy vì chỗ này rất dễ tự lừa mình. Tầng reasoning deterministic
đảm bảo **tính lặp lại**, không đảm bảo **tính đúng** — đầu vào của nó vẫn do LLM
sinh ra. Xem [ADR 0003](docs/adr/0003-determinism-is-not-correctness.md).

---

## 1. Tổng thể

```mermaid
flowchart TB
    U["Client<br/>web / mobile"]

    subgraph gw["gateway — public, drain 10s, scale theo request rate"]
        MW["middleware<br/>request_id · in_flight · access log"]
        AUTH["OIDC verify → rate limit → budget reserve"]
        API["POST /v1/sessions/{id}/turns → 202<br/>GET /v1/turns/{id}/events → SSE"]
    end

    subgraph core["packages/coach_core — thư viện, KHÔNG I/O"]
        SEC["security/ sanitize → detect → envelope"]
        ORCH["agent/orchestrator run_turn()"]
        XC["agent/crosscheck<br/>đối chiếu số model ↔ câu gốc"]
        REAS["reasoning/ 8 lớp deterministic"]
    end

    subgraph wk["worker — private, drain 150s, scale theo queue depth"]
        EXEC["executor<br/>claim → asyncio.timeout(120s) → settle"]
        SWEEP["sweep turn treo"]
    end

    subgraph data["Stateful"]
        PG[("Cloud SQL Postgres<br/>sessions · turns · usage_ledger · audit")]
        RD[("Memorystore Redis<br/>rate limit · budget · SSE fan-out")]
        Q(["Pub/Sub<br/>coach-turns + DLQ"])
    end

    LLM[("Gemini / OpenAI")]

    U -->|"POST turn"| MW --> AUTH --> API
    U -.->|"SSE stream"| API
    API -->|"publish sau COMMIT"| Q
    Q --> EXEC
    EXEC --> ORCH
    ORCH --> SEC & XC & REAS
    EXEC -->|"chỉ worker giữ API key"| LLM

    AUTH <--> RD
    API <--> PG
    API <-.->|"subscribe events"| RD
    EXEC <--> PG
    EXEC -->|"publish event"| RD
    SWEEP --> PG
```

**Vì sao tách đúng hai service** — không phải vì có chữ "microservice" trong yêu
cầu, mà vì đây là ranh giới thật:

| | gateway | worker |
|---|---|---|
| Thời gian một request | mili-giây | hàng chục giây |
| Scale theo | request rate | queue depth |
| Drain window | 10s | 150s |
| Public | có | **không** |
| Giữ API key của provider | **không** | có |

Dòng cuối là lý do mạnh nhất: gateway là process hướng internet và **không bao
giờ được cấp** model API key, nên gateway bị chiếm cũng không biến thành endpoint
inference miễn phí.

`reasoning/` **vẫn là thư viện**, không tách thành service. Nó thuần tuý, không
I/O — biến nó thành service chỉ thêm network hop, thêm failure mode, thêm version
skew, và không cô lập được gì. Xem [ADR 0002](docs/adr/0002-reasoning-stays-a-library.md).

---

## 2. Cấu trúc repo

```
packages/
├── coach_core/          domain — KHÔNG import db, redis, queue
│   ├── agent/           orchestrator · crosscheck · prompts · schemas
│   ├── reasoning/       8 lớp deterministic, không có LLM
│   ├── llm/             base · transport (retry) · gemini · openai
│   ├── security/        sanitize · detect · envelope
│   ├── obs/             logger · redact · cost · events · access
│   └── runtime/         ShutdownGuard
└── coach_platform/      persistence · limits · auth · queue · events
services/
├── gateway/             FastAPI public
└── worker/              turn executor
infra/terraform/         Cloud Run · Cloud SQL · Memorystore · Pub/Sub
migrations/              alembic
scripts/                 check_deadline_chain.py
```

Phụ thuộc chạy **một chiều**: `coach_platform` → `coach_core`, không bao giờ
ngược lại. Đó là lý do 199 test của core chạy dưới 1 giây, không cần DB, không
cần Redis, không cần API key.

---

## 3. Một lượt chat

```mermaid
sequenceDiagram
    autonumber
    participant U as Client
    participant G as Gateway
    participant DB as Postgres
    participant Q as Pub/Sub
    participant W as Worker
    participant M as LLM

    U->>G: POST /v1/sessions/{id}/turns<br/>Idempotency-Key
    G->>G: verify token → rate limit → budget RESERVE
    G->>DB: claim_or_create(turn)
    Note over G,DB: key trùng → trả turn cũ,<br/>KHÔNG mua câu trả lời lần hai
    G-->>U: 202 { turn_id, events_url }
    G->>Q: publish (SAU khi commit)

    U->>G: GET /v1/turns/{id}/events
    G->>DB: replay events > Last-Event-ID
    G-->>U: SSE các event đã bỏ lỡ
    G->>G: subscribe Redis channel

    Q->>W: deliver (at-least-once)
    W->>DB: QUEUED→RUNNING có điều kiện
    Note over W,DB: thua race → ack, không trả tiền lần hai

    rect rgb(240,240,240)
        Note over W,M: asyncio.timeout(TURN_DEADLINE_S = 120s)
        W->>M: router
        W->>W: crosscheck số ↔ câu gốc
        W->>W: plan (reasoning L1-L3)
        W->>M: analyst × ≤3
        W->>W: reflection → reasoning L4-L7
        W->>M: respond → verify_rewrite()
    end

    W->>DB: finish + usage_ledger
    W->>W: settle budget (thực tế - ước tính)
    W->>G: event qua Redis
    G-->>U: SSE succeeded
```

**Ngân sách:** `max_analysis_calls=4` (1 router + ≤3 analyst), response generator
nằm ngoài → worst case 5 call. Đây là **trần một lượt**, không phải trần chi phí —
trần thật là token budget/user ở gateway.

---

## 4. Reasoning — 8 lớp, hai phase

```mermaid
flowchart LR
    subgraph P1["Phase 1 — trước tool"]
        F1["L1 facts"] --> R1["L2 rules"] --> PL["L3 planner"]
    end

    T["tools: budget · savings · debt"]

    subgraph P2["Phase 2 — sau tool"]
        F2["L1 facts (đọc lại)"] --> R2["L2 rules (CHẠY LẠI)"]
        R2 --> I["L4 insights"] --> TO["L5 tradeoffs"]
        TO --> A["allocation"] --> C["L6 constraints"]
        C --> RP["report 7 phần"] --> RV["L7 review"]
    end

    PL --> T --> F2
    R1 -.->|"drift detection"| R2
    RV -->|pass| OUT["L8 — LLM diễn đạt<br/>verify_rewrite()"]
    RV -->|"fail lần 1"| C
    RV -->|"fail lần 2, arithmetic"| DEG["_degrade()<br/>GIỮ LẠI kế hoạch"]
```

Ba điểm đã sửa so với thiết kế cũ:

**L2 chạy lại ở phase 2.** Trước đây facts đọc hai lần nhưng findings dùng lại
của phase 1 — facts mới, kết luận cũ. `_finding_drift()` ghi lại chênh lệch giữa
hai lần đánh giá.

**Fail lần hai không gửi bừa.** `FATAL_CHECKS` (arithmetic) → giữ lại allocation
và next_actions, nói thẳng lý do. Fail trình bày → hạ confidence + caveat. Kế
hoạch không cộng đúng còn tệ hơn không có kế hoạch, vì người dùng làm theo được.

**L8 kiểm cặp (nhãn, số).** Kiểm tập hợp số cho lọt "trả nợ 5tr / tiết kiệm 3tr"
→ đảo thành "trả nợ 3tr / tiết kiệm 5tr": đủ số, lời khuyên ngược. `verify_rewrite()`
bắt cả ba: đổi cặp, bịa số mới, đảo cực ngữ nghĩa ("nên" → "chưa nên").

---

## 5. Deadline chain — cưỡng chế, không phải comment

```
llm_read_timeout  <  turn_deadline  <  drain_timeout  <  cloud_run_timeout  <  pubsub_ack
      45s               120s              150s                300s               600s
```

Thiết kế cũ viết quan hệ này trong docstring và **không kiểm ở đâu cả** — mà
default của nó đã vi phạm: `LLM_TIMEOUT_S=60 > DRAIN_DELAY_S=45`. Một call chạm
timeout là drain thất bại đúng lúc redeploy.

Giờ có ba lớp bảo vệ:

| Link | Cưỡng chế ở đâu |
|---|---|
| llm_read < turn_deadline | `WorkerSettings` validator |
| turn_deadline < drain | `WorkerSettings` validator **và** `ShutdownGuard.__init__` |
| drain < cloud_run_timeout | `scripts/check_deadline_chain.py` trong CI |
| cloud_run < pubsub_ack | cùng script |

Script đọc cả Python lẫn Terraform vì không ngôn ngữ nào kiểm được ngôn ngữ kia.
Đã verify nó **fail** khi chain gãy, không phải chỉ pass.

```mermaid
stateDiagram-v2
    [*] --> Serving: arm() sau khi uvicorn cài handler
    Serving --> Draining: SIGTERM
    state Draining {
        [*] --> D1: draining = True
        D1 --> D2: /readyz → 503<br/>/healthz VẪN 200
        D2 --> D3: từ chối work MỚI
        D3 --> D4: đợi in_flight → 0<br/>event-driven, tối đa drain_timeout
    }
    Draining --> Stopped: gọi lại handler cũ → exit 0
```

`/healthz` trả 200 kể cả khi đang drain — 503 ở đó nghĩa là "restart tôi đi",
ngược hẳn ý định. Cloud Run `liveness_probe` trỏ `/healthz`; trỏ `/readyz` là mọi
rollout đều trông như deploy hỏng.

---

## 6. Bảo mật — kẻ địch thật là hoá đơn

Thiết kế cũ viết ba đoạn về prompt injection trong khi `/chat` **không auth,
không rate limit, không budget**. Ai có URL cũng drain được API key bằng vòng lặp
curl, không cần injection nào.

Thứ tự ưu tiên theo tổn thất kỳ vọng — xem [ADR 0004](docs/adr/0004-threat-model.md):

| # | Mối đe doạ | Control |
|---|---|---|
| 1 | Volume không auth | OIDC + token bucket theo IP **trước** khi verify token |
| 2 | Lạm dụng có auth | Token budget/ngày, **reserve trước khi queue**, settle sau |
| 3 | Prompt injection | sanitize → scan → fence nonce → pydantic. Giờ bị chặn trên bởi #1 và #2 |
| 4 | Lộ dữ liệu | log ghi hình dạng không ghi giá trị · ownership trong query · xoá được session |

**Reserve rồi settle**, không phải charge sau: charge sau là enforce chậm một
lượt, mà một lượt là 5 call — đủ để vòng lặp luôn đi trước ceiling của chính nó.
Crash giữa chừng để lại **thừa tiền** chứ không thiếu; thừa thì thấy được và hoàn
được, thiếu là lỗ không đáy.

**Lớp `_tolerant` đã bị xoá, không phải gate bằng ENV.** Nó cho phép ship khi
`record_llm_call` / `estimate_cost` / `log_access` còn là no-op — tức là ship với
đúng cái detector của mục #2 bị tắt câm lặng. Công tắc tắt được báo động là công
tắc sẽ có ngày bị tìm thấy ở vị trí tắt.

---

## 7. Observability

Mỗi lượt sinh một chuỗi log JSON chung `request_id`, xuyên từ gateway sang worker:

```
http_request   1 dòng/request: method, path (TEMPLATE), status, duration, llm_calls, usd_cost
  agent_step   mỗi bước: router · crosscheck · planner · tool · reflection · reasoning · respond
  llm_call     mỗi call: provider, model, tokens, cost, attempts, finish_reason, truncated
```

Ba quy tắc:

- **Ghi hình dạng, không ghi giá trị.** `{"has_income": true, "debt_count": 1}`,
  không bao giờ là số tiền. Log được copy sang hệ khác, giữ hàng tháng, nhiều mắt
  đọc hơn database.
- **`path` là route template**, không phải URL đã điền. Per-id path làm
  cardinality vô hạn và dashboard vô dụng.
- **`usage_ledger` là nguồn sự thật về chi phí**, tách khỏi log. Log bị sample và
  xoay vòng; hoá đơn đối chiếu với bảng này.

`request_id` nhận từ client **chỉ khi đúng định dạng hex**. Không validate là mở
đường log injection (`\n` giả cả dòng log) và bùng nổ cardinality.

---

## 8. Quyết định & đánh đổi

| Quyết định | Được | Mất |
|---|---|---|
| Turn bất đồng bộ (202 + SSE) | Hết 4 vấn đề cùng lúc: proxy timeout, client rớt, drain, retry | Client phức tạp hơn; vẫn chưa có streaming từng token |
| reasoning là library | 199 test chạy < 1s, không network | Không scale reasoning độc lập được (hiện chưa cần) |
| Dữ liệu tự khai | Không dính PCI-DSS / KYC | Không verify được gì ngoài tính nhất quán nội bộ |
| GCP Cloud Run | Đường ngắn nhất từ container, scale-to-zero | Vendor lock ở tầng infra/ (đổi AWS = viết lại thư mục này) |
| Redis `noeviction` | Limiter không bao giờ bị tắt âm thầm | Hết RAM là write fail rõ ràng — đúng ý đồ |
| Postgres cho session | Không mất khi deploy, chia được nhiều replica | Một round trip mỗi lượt |
| 2 service account tách | Gateway không có API key | Nhiều IAM hơn để quản |

---

## 9. Trạng thái & phần chưa làm

**Đã verify chạy được:**

- 199 test core + 51 test platform, pass. Không test nào gọi model.
- `ruff check` và `ruff format` sạch trên toàn repo.
- `scripts/check_deadline_chain.py` pass, và đã verify nó fail khi chain gãy.
- Tất cả module của gateway và worker import sạch.

**Chưa verify được trên máy này:**

- `terraform validate` — chưa cài Terraform CLI. Cú pháp `.tf` chưa được kiểm.
- `docker build` — chưa chạy. Dockerfile chưa được build thử.
- Migration chưa apply lên Postgres thật (viết tay, không autogenerate).
- Chưa có end-to-end test gateway → queue → worker.

**Nợ kỹ thuật đã biết:**

- Không có streaming từng token. Người dùng chờ trọn lượt.
- `check_analyst_amounts` chỉ chặn theo bậc độ lớn; sai trong cùng bậc lọt qua.
- Chưa có `admin` service cho ops (đọc DLQ, chỉnh budget) — hiện làm bằng gcloud.
- Chưa có dashboard/alert; log và ledger đã đủ dữ liệu nhưng chưa ai vẽ.
- `MemoryQueue` chỉ dùng cho test, chưa có validator chặn nó lên production.

---

## 10. ADR

| # | Quyết định |
|---|---|
| [0001](docs/adr/0001-async-turn-model.md) | Nhận turn, không phục vụ turn |
| [0002](docs/adr/0002-reasoning-stays-a-library.md) | Reasoning là thư viện, không phải service |
| [0003](docs/adr/0003-determinism-is-not-correctness.md) | Determinism ≠ correctness |
| [0004](docs/adr/0004-threat-model.md) | Mô hình đe doạ: hoá đơn là bề mặt tấn công |
| [0005](docs/adr/0005-provider-abstraction.md) | Đổi provider 1 biến — đúng, nhưng không miễn phí |
| [0006](docs/adr/0006-self-declared-data-scope.md) | Dữ liệu tự khai và lằn ranh pháp lý |
