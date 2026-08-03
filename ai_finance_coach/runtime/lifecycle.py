"""Graceful shutdown — vòng đời của process khi nhận tín hiệu tắt.

BLOCK 3 — 3 TODO: 3.1, 3.2, 3.3

Khi deploy bản mới, Railway gửi SIGTERM rồi đợi vài chục giây mới giết hẳn
process. App phớt lờ tín hiệu đó thì mọi lượt chat đang chạy dở bị cắt ngang —
người dùng thấy agent im bặt giữa câu.

Service này nặng hơn service thường: một lượt "phân tích toàn diện" gọi model 4
lần liên tiếp, mất vài chục giây. Tắt vội là cắt đúng vào giữa.

Trình tự đúng::

    SIGTERM đến
      → draining = True
      → /readyz  trả 503 NGAY      (Railway ngừng đẩy traffic vào instance này)
      → /healthz VẪN trả 200       (503 ở đây nghĩa là "restart tôi đi" — sai)
      → từ chối request MỚI, giữ request đang chạy
      → đợi in_flight về 0, tối đa DRAIN_DELAY_S giây
      → gọi lại handler cũ của uvicorn → process thoát, exit code 0

Lưu ý Windows:
    Chạy ``python -m ai_finance_coach.main`` trên Windows thì SIGTERM gần như vô
    dụng. Kiểm chứng bài này bằng ``docker stop`` — container luôn là Linux nên
    hành vi giống hệt nhau trên cả ba hệ điều hành.
"""

from __future__ import annotations

import asyncio
import signal
import time


class ShutdownGuard:
    """Giữ trạng thái vòng đời của process và đếm request đang chạy dở.

    Attributes:
        draining: True sau khi nhận tín hiệu tắt. ``/readyz`` đọc cờ này.
        in_flight: Số request HTTP đang xử lý dở.
        started_at: Mốc thời gian khởi động, dùng để tính ``uptime_s``.
    """

    def __init__(self) -> None:
        self.draining = False
        self.in_flight = 0
        self.started_at = time.monotonic()
        self._previous: dict = {}  # handler cũ của uvicorn, nhớ lại trong arm()

    # ===== KHÔNG SỬA ĐOẠN NÀY =====

    @property
    def uptime_s(self) -> float:
        """Số giây process đã sống, làm tròn 1 chữ số. Dùng cho ``/readyz``."""
        return round(time.monotonic() - self.started_at, 1)

    def enter(self) -> None:
        """Đánh dấu một request bắt đầu. Middleware ở ``main.py`` gọi hàm này."""
        self.in_flight += 1

    def leave(self) -> None:
        """Đánh dấu một request kết thúc. Không bao giờ để in_flight âm."""
        self.in_flight = max(0, self.in_flight - 1)

    # ===== HẾT PHẦN KHÔNG SỬA =====

    # ═══════════════════════════════════════════════════════════════════════
    # TODO 3.1: Bật cờ drain khi nhận tín hiệu tắt
    # ═══════════════════════════════════════════════════════════════════════
    def start_draining(self, signum=None, frame=None) -> None:
        """Xử lý SIGTERM / SIGINT: bật cờ drain rồi nhường lại cho uvicorn.

        Yêu cầu: bật cờ báo hiệu service đang tắt dần, sau đó gọi lại handler mà
        uvicorn đã đăng ký trước đó cho chính tín hiệu này.

        Đầu vào:
            signum: Mã tín hiệu Python truyền vào, ví dụ ``signal.SIGTERM``.
            frame: Stack frame tại thời điểm nhận tín hiệu. Không dùng tới.

        Đầu ra:
            Không trả về gì. Tác dụng nằm ở việc đổi trạng thái và gọi tiếp.

        Gợi ý:
            1. ``self.draining = True``
            2. ``previous = self._previous.get(signum)``
            3. Nếu ``callable(previous)`` thì gọi ``previous(signum, frame)``

        Lưu ý:
            - Mỗi tín hiệu chỉ có MỘT handler. Đăng ký handler của mình là ghi đè
              handler của uvicorn — thứ thực sự chịu trách nhiệm dừng server. Quên
              gọi lại nó thì app bật cờ "đang tắt" rồi chạy tiếp mãi mãi, cho tới
              khi Railway hết kiên nhẫn và giết cứng. Đúng cái ta đang tránh.
            - ``_previous`` có thể rỗng nếu ``arm()`` chưa chạy. Phải kiểm
              ``callable`` trước khi gọi, đừng để nổ ``TypeError``.
            - Không gọi mạng, không ghi file, không ``await`` trong hàm này.
              Signal handler chạy xen giữa bytecode — làm gì nặng là hỏng.
        """
        raise NotImplementedError("TODO 3.1: xem hướng dẫn ngay trên")

    # ═══════════════════════════════════════════════════════════════════════
    # TODO 3.2: Đăng ký handler cho SIGTERM và SIGINT
    # ═══════════════════════════════════════════════════════════════════════
    def arm(self) -> None:
        """Cài ``start_draining`` làm handler, nhớ lại handler cũ để gọi tiếp.

        Yêu cầu: với cả hai tín hiệu SIGTERM và SIGINT, lưu handler hiện tại vào
        ``self._previous`` rồi mới trỏ tín hiệu đó về ``self.start_draining``.

        Đầu vào:
            Không có.

        Đầu ra:
            Không trả về gì. Sau khi chạy, ``self._previous`` có 2 khóa.

        Gợi ý:
            Lặp qua ``(signal.SIGTERM, signal.SIGINT)``, mỗi vòng làm đúng hai
            việc theo thứ tự:

            1. ``self._previous[sig] = signal.getsignal(sig)``   ← nhớ cũ TRƯỚC
            2. ``signal.signal(sig, self.start_draining)``        ← rồi mới đè

        Lưu ý:
            - Thứ tự hai dòng là bắt buộc. Đảo lại thì thứ bạn "nhớ" chính là
              handler của mình, và bước 3 của TODO 3.1 sẽ gọi lại chính nó —
              đệ quy vô tận.
            - Hàm này được ``lifespan`` trong ``main.py`` gọi, tức là SAU khi
              uvicorn đã cài handler của nó. Gọi sớm hơn thì cái ta nhớ được chỉ
              là handler mặc định của Python, và uvicorn sẽ đè lên ta ngay sau đó.
            - SIGTERM = Railway yêu cầu tắt. SIGINT = người dùng bấm Ctrl+C.
        """
        raise NotImplementedError("TODO 3.2: xem hướng dẫn ngay trên")

    # ═══════════════════════════════════════════════════════════════════════
    # TODO 3.3: Đợi request đang chạy dở kết thúc
    # ═══════════════════════════════════════════════════════════════════════
    async def wait_for_drain(self, timeout_s: float) -> float:
        """Chờ ``in_flight`` về 0, nhưng không chờ quá ``timeout_s``.

        Yêu cầu: lặp chờ chừng nào còn request đang chạy VÀ chưa hết thời gian
        cho phép. Thoát ngay khi một trong hai điều kiện không còn đúng.

        Đầu vào:
            timeout_s: Số giây tối đa được phép chờ. ``lifespan`` truyền
                ``DRAIN_DELAY_S`` vào đây.

        Đầu ra:
            Số giây thực tế đã chờ, làm tròn 2 chữ số. ``lifespan`` ghi nó vào
            log ``service_stopped`` để bạn chỉnh ``DRAIN_DELAY_S`` bằng số đo
            thật chứ không bằng cảm tính.

        Gợi ý:
            1. Ghi lại mốc bắt đầu bằng ``time.monotonic()``
            2. ``while self.in_flight > 0 and (đã chờ) < timeout_s:``
            3. Trong vòng lặp: ``await asyncio.sleep(0.2)``
            4. Trả về khoảng thời gian đã trôi qua, ``round(..., 2)``

        Lưu ý:
            - Phải là ``await asyncio.sleep``, KHÔNG phải ``time.sleep``.
              ``time.sleep`` chặn cả event loop, nên chính những request bạn
              đang chờ sẽ không bao giờ chạy xong. Vòng lặp chờ mà chặn thứ mình
              đang chờ là một trong những bug khó thấy nhất ở tầng này.
            - Bắt buộc có timeout. Không có thì một request treo giữ process
              sống mãi, Railway giết cứng, và bạn mất luôn cả những request lẽ
              ra kịp xong.
            - Nhịp 0.2 giây: đủ mượt để thoát sớm khi xong việc, đủ thưa để
              không đốt CPU trong lúc đang tắt.

        Ví dụ:
            in_flight = 0 ngay từ đầu  → trả về ~0.0 (thoát gần như tức thì)
            in_flight = 1 và không bao giờ xong, timeout_s = 5  → trả về ~5.0
        """
        raise NotImplementedError("TODO 3.3: xem hướng dẫn ngay trên")


# ===== KHÔNG SỬA — một instance dùng chung cho cả app =====
shutdown_guard = ShutdownGuard()
