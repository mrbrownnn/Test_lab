# AI Financial Coach

Trợ lý tài chính cá nhân cho người dùng Việt Nam. Người dùng chat, hệ thống phân
tích ngân sách / tiết kiệm / kế hoạch trả nợ và trả về một bản tư vấn 7 phần đã
qua kiểm tra số học.

Không dùng agent framework, không dùng vendor SDK. Mọi lệnh gọi model là HTTP
thuần qua `httpx`.

**Kiến trúc chi tiết:** [ARCHITECTURE.md](ARCHITECTURE.md) ·
**Quyết định thiết kế:** [docs/adr/](docs/adr/)

---

## Chạy local

Cần Python 3.11+, Docker (cho Postgres + Redis), và một API key của Gemini hoặc
OpenAI.

```bash
# 1. Dependencies
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e packages/coach_core[test] \
            -e packages/coach_platform[test] \
            -e services/gateway[test] \
            -e services/worker[test]

# 2. Backing services
docker run -d --name coach-pg -e POSTGRES_PASSWORD=postgres \
    -e POSTGRES_DB=coach -p 5432:5432 postgres:16
docker run -d --name coach-redis -p 6379:6379 redis:7

# 3. Config
cp .env.example .env      # rồi điền GOOGLE_API_KEY hoặc OPENAI_API_KEY

# 4. Schema
cd migrations && DATABASE_URL=postgresql://postgres:postgres@localhost:5432/coach \
    alembic upgrade head && cd ..

# 5. Hai process, hai terminal
uvicorn gateway.main:app --reload --port 8000
python -m worker.main
```

Ở local đặt `AUTH_MODE=dev` và `QUEUE_BACKEND=memory` để không cần OIDC provider
hay Pub/Sub. Cả hai đều **không** dùng được ngoài môi trường local.

---

## Gọi thử

Một lượt chat là bất đồng bộ: nhận việc rồi trả kết quả qua stream. Lý do ở
[ADR 0001](docs/adr/0001-async-turn-model.md).

```bash
TOKEN="dev-token"          # AUTH_MODE=dev
BASE="http://localhost:8000"

# Tạo session
SID=$(curl -s -X POST $BASE/v1/sessions \
  -H "Authorization: Bearer $TOKEN" | jq -r .session_id)

# Gửi câu hỏi → 202 + turn_id
TID=$(curl -s -X POST $BASE/v1/sessions/$SID/turns \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: $(uuidgen)" \
  -H "Content-Type: application/json" \
  -d '{"message":"Lương 20 triệu, nhà 5 triệu, nợ thẻ 50 triệu. Phân tích giúp mình"}' \
  | jq -r .turn_id)

# Nhận kết quả
curl -N $BASE/v1/turns/$TID/events -H "Authorization: Bearer $TOKEN"
```

`Idempotency-Key` nên luôn gửi. Một lượt tốn tiền thật và chạy hàng chục giây,
nên client trên mạng chập chờn sẽ retry — không có key thì lần retry mua lại đúng
câu trả lời đó lần thứ hai.

---

## Test

```bash
pytest packages/coach_core      # 199 test, không cần DB / Redis / API key
pytest packages/coach_platform  #  51 test, SQLite + fakeredis
python scripts/check_deadline_chain.py
ruff check packages services scripts
```

Core test chạy dưới 1 giây và không chạm mạng. Đó là hệ quả trực tiếp của việc
`coach_core` không import database, Redis hay queue — và là tính chất đáng giữ
nhất trong repo này.

---

## Deploy

```bash
docker build --target gateway -t coach-gateway .
docker build --target worker  -t coach-worker  .
```

Production chạy trên GCP (Cloud Run + Cloud SQL + Memorystore + Pub/Sub), định
nghĩa trong [infra/terraform/](infra/terraform/). CI build image; deploy là
workflow thủ công nhận một git SHA — rollback vì thế là **cùng một thao tác** với
deploy, chỉ khác SHA.

Migration chạy như một bước riêng **trước** khi revision mới tồn tại, không phải
lúc app khởi động: nhiều replica boot cùng lúc sẽ đua nhau, và một schema đã
migrate bởi container sau đó fail health check là schema không rollback được.
Hệ quả: migration phải tương thích ngược với code **đang** chạy, vì suốt rollout
cả hai phiên bản đều sống.

---

## Cấu hình

Toàn bộ đọc từ biến môi trường, mỗi tầng một chỗ:

| Nhóm | Ở đâu | Ví dụ |
|---|---|---|
| Domain | `coach_core/settings.py` | `MODEL_PROVIDER`, `LLM_READ_TIMEOUT_S`, `MAX_ANALYSIS_CALLS` |
| Platform | `coach_platform/config.py` | `DATABASE_URL`, `REDIS_URL`, `DAILY_TOKEN_BUDGET`, `TURN_DEADLINE_S` |
| Infra | `infra/terraform/` | timeout Cloud Run, ack deadline Pub/Sub |

Các số về thời gian phải giữ đúng thứ tự:

```
llm_read_timeout  <  turn_deadline  <  drain_timeout  <  cloud_run_timeout  <  pubsub_ack
      45s               120s              150s                300s               600s
```

Ba link đầu được validate ngay khi process khởi động. Hai link cuối nằm trong
Terraform nên `scripts/check_deadline_chain.py` kiểm trong CI — không ngôn ngữ
nào kiểm được ngôn ngữ kia.

---

## Giới hạn đã biết

- Dữ liệu do người dùng tự khai, không kết nối ngân hàng. Xem
  [ADR 0006](docs/adr/0006-self-declared-data-scope.md).
- Đây là hướng dẫn tài chính chung, **không phải tư vấn đầu tư được cấp phép**.
- Chưa có streaming từng token — người dùng chờ trọn lượt.
- Phần chưa verify được (Terraform CLI, docker build, e2e) liệt kê ở
  [ARCHITECTURE.md §9](ARCHITECTURE.md).
