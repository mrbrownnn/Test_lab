"""Health probe — hai endpoint trả lời hai câu hỏi khác nhau.

BLOCK 3 — 2 TODO: 3.4, 3.5

    /healthz   "Container này có cần RESTART không?"
               → Chỉ kiểm process còn sống. Không chạm gì bên ngoài.

    /readyz    "Có nên ĐẨY TRAFFIC vào instance này không?"
               → Được phép kiểm cấu hình và dependency.

Gộp hai cái làm một là sai lầm phổ biến nhất khi deploy. Nếu ``/healthz`` cũng đi
kiểm dependency thì dependency hắt hơi một cái là Railway restart container —
trong khi đúng ra chỉ cần rút nó khỏi vòng xoay vài giây rồi đưa lại vào. Restart
đắt hơn rút traffic rất nhiều.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ai_finance_coach.runtime.lifecycle import shutdown_guard
from ai_finance_coach.settings import (
    MODEL_PROVIDER,
    SERVICE_NAME,
    SERVICE_VERSION,
    api_key_configured,
    model_label,
)

router = APIRouter()


# ===== KHÔNG SỬA ĐOẠN NÀY =====
def provider_valid() -> bool:
    """Kiểm ``MODEL_PROVIDER`` có phải giá trị hệ thống hiểu được không.

    Returns:
        True nếu là ``"gemini"`` hoặc ``"openai"``.
    """
    return MODEL_PROVIDER in ("gemini", "openai")


# ===== HẾT PHẦN KHÔNG SỬA =====


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.4: Liveness probe — /healthz
# ═══════════════════════════════════════════════════════════════════════════
@router.get("/healthz")
async def healthz():
    """Trả lời câu hỏi "process này còn sống không?".

    Yêu cầu: luôn trả về HTTP 200 kèm ba trường mô tả service. Không kiểm tra bất
    cứ thứ gì nằm ngoài process.

    Đầu vào:
        Không có.

    Đầu ra:
        dict với đúng ba khóa::

            {"status": "ok",
             "service": SERVICE_NAME,
             "version": SERVICE_VERSION}

        FastAPI tự chuyển dict thành JSON kèm mã 200, không cần ``JSONResponse``.

    Gợi ý:
        Một câu ``return`` là đủ. Đây là hàm ngắn nhất cả bài — độ khó nằm ở việc
        hiểu VÌ SAO nó phải ngắn như vậy.

    Lưu ý:
        - Không chạm I/O. Không gọi model, không đọc file, không truy vấn gì bên
          ngoài process.
        - VẪN trả 200 kể cả khi đang draining, và kể cả khi thiếu API key. Nghe
          ngược đời, nhưng liveness fail nghĩa là "tôi hỏng rồi, restart tôi đi",
          trong khi ta đang muốn "để tôi tắt cho êm". Việc rút traffic là của
          ``/readyz``, không phải của endpoint này.
        - Phải là ``async def``. Để ``def`` thường thì FastAPI đẩy hàm xuống
          threadpool 40 luồng; khi 40 lượt chat đang chạy (mỗi lượt vài chục
          giây), probe xếp hàng phía sau chúng → Railway tưởng container chết →
          restart một container hoàn toàn khỏe mạnh, đúng lúc tải cao nhất.
    """
    raise NotImplementedError("TODO 3.4: xem hướng dẫn ngay trên")


# ═══════════════════════════════════════════════════════════════════════════
# TODO 3.5: Readiness probe — /readyz
# ═══════════════════════════════════════════════════════════════════════════
@router.get("/readyz")
async def readyz():
    """Trả lời câu hỏi "có nên đẩy traffic vào instance này không?".

    Yêu cầu: kiểm ba điều kiện theo đúng thứ tự dưới đây; gặp điều kiện nào không
    đạt thì trả 503 ngay, không kiểm tiếp.

    Đầu vào:
        Không có. Trạng thái lấy từ ``shutdown_guard`` và ``settings``.

    Đầu ra:
        503 kèm ``{"status": "draining"}`` — khi đang tắt dần.

        503 kèm ``{"status": "not ready", "checks": {...}}`` — khi provider sai
        hoặc thiếu key; trong ``checks`` ghi rõ mục nào hỏng.

        200 kèm::

            {"status": "ready",
             "checks": {"provider": True, "api_key": True},
             "model": model_label(),
             "in_flight": shutdown_guard.in_flight,
             "uptime_s": shutdown_guard.uptime_s}

    Gợi ý:
        1. ``shutdown_guard.draining`` → 503 ``{"status": "draining"}``
        2. ``not provider_valid()`` → 503, ``checks`` là
           ``{"provider": False, "api_key": api_key_configured()}``
        3. ``not api_key_configured()`` → 503, ``checks`` là
           ``{"provider": True, "api_key": False}``
        4. Còn lại → 200 với đầy đủ các trường ở phần Đầu ra

        Trả 503 bằng ``JSONResponse(status_code=503, content={...})``.

    Lưu ý:
        - Thứ tự bốn nhánh là bắt buộc. Drain phải được kiểm TRƯỚC mọi thứ khác:
          đang tắt thì dù cấu hình hoàn hảo cũng không được nhận traffic.
        - KHÔNG được gọi thử model ở đây để "chắc chắn là sẵn sàng". Probe chạy
          10 giây/lần; ba replica là 25.920 lệnh gọi mỗi ngày chỉ để trả lời câu
          hỏi "sẵn sàng chưa". Bạn vừa trả tiền cho chúng, vừa tự đốt hết rate
          limit của mình — và nhà cung cấp sẽ chặn bạn đúng lúc có traffic thật.
          Kiểm cái rẻ (cấu hình hợp lệ, key có tồn tại), đừng kiểm cái đắt.
        - Bước 3 bắt đúng lỗi cấu hình hay gặp nhất: đặt ``GOOGLE_API_KEY`` nhưng
          để ``MODEL_PROVIDER=openai``. Service vẫn khởi động bình thường và chỉ
          fail ở request đầu tiên của người dùng — trừ khi readiness bắt từ trước.
        - Cũng phải là ``async def``, cùng lý do với ``/healthz``.
    """
    raise NotImplementedError("TODO 3.5: xem hướng dẫn ngay trên")
