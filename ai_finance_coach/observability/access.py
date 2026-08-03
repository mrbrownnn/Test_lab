"""Một dòng tổng kết cho mỗi request HTTP.

BLOCK 4 — 1 TODO: 4.5

Dòng này nối hai thế giới lại:

    phía trên — HTTP, thứ Railway và load balancer nhìn thấy
    phía dưới — agent, thứ tiêu tiền

Cùng một ``request_id`` gắn cả hai với nhau.
"""

from __future__ import annotations

from .logger import log, pop_usage


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.5: Một dòng access log mang theo chi phí của tầng AI
# ═══════════════════════════════════════════════════════════════════════════
def log_access(method: str, path: str, status: int, duration_ms: float) -> None:
    """Ghi log kết thúc một request HTTP kèm tổng token và chi phí của nó.

    Yêu cầu: lấy tổng đã cộng dồn của request hiện tại, chọn mức severity theo
    status code, rồi in ra một dòng log gộp cả thông tin HTTP lẫn chi phí.

    Đầu vào:
        method: Phương thức HTTP, ví dụ ``"POST"``.
        path: Đường dẫn, ví dụ ``"/chat"``.
        status: Mã trạng thái HTTP trả về.
        duration_ms: Tổng thời gian xử lý request, tính bằng mili-giây.

    Đầu ra:
        Không trả về gì. Tác dụng là một dòng log trên stdout.

    Gợi ý:
        1. ``totals = pop_usage()`` → dict ``{"tokens", "usd_cost", "llm_calls"}``
           của cả request, do TODO 4.3 cộng dồn vào
        2. Chọn severity: ``status >= 500`` → ``"ERROR"``; ``status >= 400`` →
           ``"WARNING"``; còn lại → ``"INFO"``
        3. ``log("http_request", severity=severity, method=method, path=path,``
           ``status=status, duration_ms=duration_ms, **totals)``

    Lưu ý:
        - Phải là ``pop_usage()``, không phải một hàm chỉ đọc. Không dọn thì
          request sau thừa hưởng chi phí của request trước, và mọi con số về sau
          đều sai — sai theo hướng luôn tăng, nên rất dễ tưởng là traffic tăng.
        - ``**totals`` đổ phẳng ba khóa vào dòng log, đừng lồng thành khóa con.
        - Thứ tự ba nhánh severity: kiểm 500 trước 400, không thì mọi lỗi 5xx
          đều bị hạ xuống WARNING.

    Ví dụ:
        Dòng log bạn sẽ thấy::

            {"event":"http_request", "severity":"INFO", "request_id":"9f2c1ab4e007",
             "method":"POST", "path":"/chat", "status":200, "duration_ms":18402.5,
             "tokens":5231, "usd_cost":0.0041, "llm_calls":4}

        Một dòng, và bạn biết: request này mất 18 giây, gọi model 4 lần, tốn 0.4
        xu. Không có access log nào của framework nói được điều đó — uvicorn chỉ
        biết method, path, status, đúng những thứ ít giá trị nhất với một service
        AI.

        Tác dụng ở Block 5: khi vòng lặp curl trong lúc redeploy báo một mã 502,
        đây là dòng bạn tìm. Và nếu KHÔNG tìm thấy dòng nào có ``request_id`` đó,
        bạn vừa biết được rằng request ấy chết trước khi vào tới app.
    """
    raise NotImplementedError("TODO 4.5: xem hướng dẫn ngay trên")
