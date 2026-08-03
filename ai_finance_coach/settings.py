"""Cấu hình 12-factor — KHÔNG SỬA.

Không có giá trị cấu hình nào nằm rải rác trong code. Tất cả đọc từ biến môi
trường, ở đúng một chỗ. Cùng một image chạy được ở laptop, ở CI và trên Railway
mà không sửa một dòng nào.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()

SERVICE_NAME = "ai-financial-coach"
SERVICE_VERSION = os.getenv("SERVICE_VERSION", "1.0.0")

# ─────────────────────────────────────────────────────────────────────────
# Nhà cung cấp model — "gemini" hoặc "openai"
#
# Service này gọi thẳng HTTP API của nhà cung cấp, không qua framework agent
# nào. Đổi provider = đổi MỘT biến môi trường. Nhà cung cấp là **quyết định vận
# hành** (giá, quota, độ trễ, vùng phục vụ), không phải quyết định kiến trúc —
# đội vận hành phải đổi được nó lúc 3h sáng mà không cần lập trình viên.
# ─────────────────────────────────────────────────────────────────────────
MODEL_PROVIDER = os.getenv("MODEL_PROVIDER", "gemini").strip().lower()

# ⚠ Kiểm ID model có thật trước khi chạy:
#   Gemini: curl -s "https://generativelanguage.googleapis.com/v1beta/models?key=$GOOGLE_API_KEY"
#   OpenAI: curl -s https://api.openai.com/v1/models -H "Authorization: Bearer $OPENAI_API_KEY"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

# Timeout cho MỘT lệnh gọi model. Không có timeout thì một lệnh gọi treo giữ
# luôn một slot đồng thời mãi mãi — xem Level 2.
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "60"))

# Số lệnh gọi model tối đa cho một lượt (1 router + tối đa 3 analyst).
MAX_STEPS = int(os.getenv("MAX_STEPS", "4"))

# Độ dài tối đa của MỘT tin nhắn người dùng, tính bằng ký tự.
# Chống context overflow: viết thật dài để đẩy system prompt ra xa chỗ model chú
# ý nhất. Cắt ở tầng ứng dụng rẻ hơn nhiều so với trả tiền token cho việc đó.
MAX_INPUT_CHARS = int(os.getenv("MAX_INPUT_CHARS", "4000"))

# ─────────────────────────────────────────────────────────────────────────
# Hội thoại nhiều lượt
# ─────────────────────────────────────────────────────────────────────────
# Số tin nhắn gần nhất gửi kèm mỗi request.
#
# Đây là tham số CHI PHÍ, không phải tham số chất lượng. Mỗi tin giữ lại là token
# phải trả tiền ở MỌI lượt sau, không phải một lần — nên tăng nó lên gấp đôi là
# tăng gấp đôi phần chi phí ngữ cảnh của cả phiên. 16 là chỗ đứng giữa: đủ nhớ
# vài lượt qua lại, chưa đủ để hóa đơn phình.
HISTORY_MAX_MESSAGES = int(os.getenv("HISTORY_MAX_MESSAGES", "16"))

# Im lặng quá lâu thì coi như cuộc trò chuyện mới: xóa lịch sử và intent.
#
# Không có hạn này thì "xin chào" của ngày hôm sau vẫn bị dính vào kế hoạch trả
# nợ của hôm trước. Có hạn quá ngắn thì người dùng đi pha cà phê về là mất ngữ
# cảnh. 30 phút là quy ước phổ biến cho phiên web.
SESSION_TIMEOUT_S = float(os.getenv("SESSION_TIMEOUT_S", "1800"))

# Dưới ngưỡng này, router bị coi là "không chắc" và câu follow-up sẽ bám vào
# intent trước thay vì rơi về trò chuyện chung.
ROUTER_MIN_CONFIDENCE = float(os.getenv("ROUTER_MIN_CONFIDENCE", "0.6"))

# Cloud tự gán PORT và KHÔNG cho chọn. Cố định 8000 là deploy fail ở Block 5.
PORT = int(os.getenv("PORT", "8000"))

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Số giây tiếp tục xử lý request đang chạy sau khi nhận SIGTERM.
# Phải đủ cho MỘT LƯỢT DÀI NHẤT (full analysis = 4 lệnh gọi model tuần tự), và
# phải NHỎ HƠN healthcheckTimeout trong railway.toml:
#     1 lượt agent  <  DRAIN_DELAY_S  <  healthcheckTimeout
DRAIN_DELAY_S = float(os.getenv("DRAIN_DELAY_S", "45"))


def model_name() -> str:
    return OPENAI_MODEL if MODEL_PROVIDER == "openai" else GEMINI_MODEL


def model_label() -> str:
    """Tên đầy đủ, để đưa vào log và /readyz."""
    return f"{MODEL_PROVIDER}:{model_name()}"


def api_key() -> str:
    name = "OPENAI_API_KEY" if MODEL_PROVIDER == "openai" else "GOOGLE_API_KEY"
    return os.getenv(name, "").strip()


def api_key_configured() -> bool:
    """Có key cho provider ĐANG CHỌN không? KHÔNG gọi thử model — xem /readyz.

    Hàm này kiểm đúng một key, không phải "có key nào đó". Đặt GOOGLE_API_KEY
    nhưng để MODEL_PROVIDER=openai thì service khởi động bình thường rồi fail ở
    request đầu tiên — đúng kiểu lỗi mà readiness sinh ra để bắt sớm.
    """
    return bool(api_key())
