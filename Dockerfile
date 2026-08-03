# ═══════════════════════════════════════════════════════════════════════════
# BLOCK 2 — Đóng gói service thành image chạy được trên cloud
# ═══════════════════════════════════════════════════════════════════════════
#
# Dưới đây là Dockerfile "chạy được nhưng chưa dùng được": một stage, chạy bằng
# root, base image nặng ~1GB, không health check, cổng cố định.
#
# ─── VIỆC CỦA BẠN ─────────────────────────────────────────────────────────
#
#   [ ] 1. Multi-stage
#          FROM python:3.11-slim AS builder   → cài dependency vào venv
#          FROM python:3.11-slim AS runtime   → chỉ COPY venv sang
#          Image runtime không mang theo pip cache và công cụ build.
#
#   [ ] 2. Base image slim (không dùng python:3.11 bản đầy đủ)
#
#   [ ] 3. COPY requirements.txt + pip install TRƯỚC khi COPY source
#          Sửa một dòng code không phải cài lại toàn bộ thư viện.
#
#   [ ] 4. Tạo user thường + lệnh USER
#          RUN useradd --create-home --uid 10001 appuser
#
#   [ ] 5. HEALTHCHECK gọi vào /healthz
#
#   [ ] 6. Đọc cổng từ biến PORT
#
#   [ ] 7. CMD phải để uvicorn thành PID 1
#
# ─── BỐN CÁI BẪY — MỖI CÁI MỘT DÒNG TRONG BẢNG CHẤM ───────────────────────
#
#   BẪY 1 — thiếu `exec` trong CMD
#     CMD ["sh","-c","uvicorn ..."]        uvicorn là CON của sh.
#                                          SIGTERM dừng ở sh, uvicorn không
#                                          bao giờ biết → Block 3 và 5 vô nghĩa.
#     CMD ["sh","-c","exec uvicorn ..."]   uvicorn THAY THẾ sh → thành PID 1.
#
#   BẪY 2 — HEALTHCHECK dùng curl
#     python:3.11-slim KHÔNG có curl, cũng không có wget.
#     Viết `HEALTHCHECK CMD curl -f .../healthz` thì container LUÔN unhealthy,
#     và log không nói một chữ nào về nguyên nhân.
#     Dùng Python đã cài sẵn:
#         HEALTHCHECK CMD python -c "import urllib.request,os,sys; ..."
#
#   BẪY 3 — quên PYTHONUNBUFFERED=1
#     Thiếu nó thì log JSON kẹt trong buffer. Container crash =
#     `docker logs` trống trơn, đúng lúc bạn cần log nhất.
#
#   BẪY 4 — API key lọt vào image
#     Không ARG, không ENV, không COPY .env.
#     Secret đã nướng vào một layer là vĩnh viễn — xóa ở layer sau vẫn moi lại
#     được bằng `docker history`. Secret truyền lúc CHẠY:
#         docker run -e GOOGLE_API_KEY=...
#
# ─── VỀ --start-period ────────────────────────────────────────────────────
#   Đo thời gian import thật rồi lấy khoảng gấp đôi:
#       python -c "import time;t=time.time();import ai_finance_coach.main;print(time.time()-t)"
#   Đặt quá ngắn thì container bị giết trước khi kịp khởi động xong.
#
# ─── KIỂM TRA ─────────────────────────────────────────────────────────────
#   pytest tests/test_block2_docker.py -v
#   docker build -t coach:prod .
#   docker images coach:prod                       # xem dung lượng
#   docker run --rm -e GOOGLE_API_KEY=$KEY -p 8000:8000 coach:prod
#   docker inspect --format '{{.State.Health.Status}}' <container>
# ═══════════════════════════════════════════════════════════════════════════

FROM python:3.11

WORKDIR /app

COPY . .

RUN pip install -r requirements.txt

EXPOSE 8000

CMD ["uvicorn", "ai_finance_coach.main:app", "--host", "0.0.0.0", "--port", "8000"]
