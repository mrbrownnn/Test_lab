"""Hai sự kiện của tầng AI: mỗi lệnh gọi model và mỗi bước của một lượt.

BLOCK 4 — 2 TODO: 4.3, 4.4

    record_llm_call   mỗi lệnh gọi model     ← llm/gemini.py, llm/openai.py gọi
    record_step       mỗi bước của một lượt  ← agent/orchestrator.py gọi

Một câu "phân tích tài chính giúp tôi" là 4 lệnh gọi model tuần tự, vài chục
giây, tiêu tiền thật. HTTP trả về đúng một con số: 200.

Bên trong con số 200 đó có thể là:

* một analyst trả JSON hỏng, card trống trơn
* model bị cắt giữa chừng vì chạm giới hạn token
* token tăng gấp 4 sau khi ai đó sửa một dòng prompt

Không cái nào lộ ra ở status code. Hai hàm dưới đây là chỗ service nhìn thấy
chính nó.
"""

from __future__ import annotations

from typing import Optional

from .cost import estimate_cost
from .logger import add_usage, log


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.3: Ghi lại một lệnh gọi model — dòng log đắt giá nhất của service
# ═══════════════════════════════════════════════════════════════════════════
def record_llm_call(
    *,
    provider: str,
    model: str,
    duration_ms: float,
    prompt_tokens: int,
    completion_tokens: int,
    finish_reason: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    """Ghi log MỘT lệnh gọi model và cộng dồn chi phí vào tổng của request.

    Yêu cầu: tính chi phí của lệnh gọi này, cộng nó vào bộ đếm của request hiện
    tại, rồi in ra một dòng log JSON.

    Đầu vào:
        provider: Tên nhà cung cấp, ``"gemini"`` hoặc ``"openai"``.
        model: ID model cụ thể, ví dụ ``"gemini-2.5-flash"``.
        duration_ms: Thời gian lệnh gọi, tính bằng mili-giây.
        prompt_tokens: Số token đầu vào. Bằng 0 khi lệnh gọi thất bại.
        completion_tokens: Số token đầu ra. Bằng 0 khi lệnh gọi thất bại.
        finish_reason: Lý do model dừng sinh, ví dụ ``"STOP"``. None nếu không rõ.
        error: Mô tả lỗi nếu lệnh gọi hỏng, ví dụ ``"http_429"``. None nếu thành công.

    Đầu ra:
        Không trả về gì. Tác dụng là một dòng log trên stdout và một lần cộng dồn.

    Gợi ý:
        1. ``cost = estimate_cost({"prompt_tokens": prompt_tokens,``
           ``"completion_tokens": completion_tokens})``
        2. ``add_usage(tokens=prompt_tokens + completion_tokens, usd_cost=cost)``
           — cộng dồn vào tổng của request hiện tại, để TODO 4.5 dùng
        3. ``log("llm_call", severity=..., provider=provider, model=model,``
           ``duration_ms=duration_ms, prompt_tokens=prompt_tokens,``
           ``completion_tokens=completion_tokens, usd_cost=cost,``
           ``finish_reason=finish_reason, error=error)``
        4. ``severity`` là ``"ERROR"`` khi có ``error``, ngược lại ``"INFO"``

    Lưu ý:
        - Hàm được gọi CẢ KHI lệnh gọi thất bại (token = 0, ``error`` có giá
          trị). Lệnh gọi hỏng vẫn tốn thời gian của người dùng, và chuỗi lỗi là
          thứ duy nhất giải thích được p99 xấu.
        - Chỉ in đúng MỘT dòng log. Gọi ``log()`` hai lần là test rớt.
        - Không log nội dung câu trả lời. Cần biết dài bao nhiêu thì log độ dài.

    Ví dụ:
        Dòng log bạn sẽ thấy::

            {"event":"llm_call", "severity":"INFO", "request_id":"9f2c1ab4e007",
             "provider":"gemini", "model":"gemini-2.5-flash", "duration_ms":1203.4,
             "prompt_tokens":412, "completion_tokens":88, "usd_cost":0.00034,
             "finish_reason":"STOP", "error":null}

        Ba lý do đây là dòng quan trọng nhất cả service:

        * Token là tiền, và đây là chỗ duy nhất nhìn thấy nó lúc nó phát sinh.
        * Model chiếm ~95% thời gian một request → p99 của service chính là p99
          của dòng này, không phải p99 của HTTP.
        * ``finish_reason`` bắt được kiểu hỏng vô hình nhất: model bị cắt vì
          chạm giới hạn token. HTTP vẫn 200, câu trả lời vẫn có, chỉ là cụt.
    """
    raise NotImplementedError("TODO 4.3: xem hướng dẫn ngay trên")


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.4: Ghi lại một bước trong lượt hội thoại
# ═══════════════════════════════════════════════════════════════════════════
def record_step(
    *,
    step: int,
    name: str,
    duration_ms: float,
    status: str,
    detail: Optional[dict] = None,
) -> None:
    """Ghi log một BƯỚC: router, update_profile, budget, savings, hoặc debt.

    Yêu cầu: in ra một dòng log ``agent_step``, với mức severity phụ thuộc vào
    ``status``, và đổ phẳng nội dung ``detail`` vào cùng dòng đó.

    Đầu vào:
        step: Số thứ tự bước trong lượt, bắt đầu từ 1.
        name: Tên bước — ``"router"``, ``"update_profile"``, ``"budget"``,
            ``"savings"``, ``"debt"``.
        duration_ms: Thời gian chạy bước, tính bằng mili-giây.
        status: ``"ok"`` (kết quả hợp lệ), ``"schema_invalid"`` (model trả JSON
            không đúng schema), hoặc ``"llm_error"`` (gọi model thất bại).
        detail: Thông tin thêm tùy bước, có thể None.

    Đầu ra:
        Không trả về gì. Tác dụng là một dòng log trên stdout.

    Gợi ý:
        1. ``severity`` là ``"INFO"`` khi ``status == "ok"``, còn lại ``"WARNING"``
        2. ``log("agent_step", severity=severity, step=step, name=name,``
           ``duration_ms=duration_ms, status=status, **(detail or {}))``

    Lưu ý:
        - ``detail`` phải được đổ PHẲNG bằng ``**detail``, không lồng thành một
          khóa con. Log phẳng thì query được bằng một biểu thức lọc; log lồng thì
          mỗi hệ thống lại đòi cú pháp khác nhau.
        - ``detail`` có thể là None — dùng ``**(detail or {})`` để không nổ.
        - Bên gọi (``orchestrator.py``) đã làm sạch ``detail`` trước khi truyền
          vào. Bạn chỉ đổ nó ra, ĐỪNG tự thêm gì: mọi thứ trong service này đi
          qua ``profile``, và đó là dữ liệu tài chính của người thật.

    Ví dụ:
        Dòng log bạn sẽ thấy::

            {"event":"agent_step", "severity":"INFO", "request_id":"9f2c1ab4e007",
             "step":1, "name":"router", "duration_ms":1210.0, "status":"ok",
             "action":"full"}

        Ba câu hỏi dòng này trả lời được mà access log thì không:

        * Bước nào chậm nhất? (thường là analyst thứ ba — prompt của nó dài nhất
          vì mang theo kết quả của hai bước trước)
        * Router có chọn đúng không, hay đang gọi "full analysis" cho một câu
          chào hỏi? (rất tốn tiền)
        * Tỉ lệ ``schema_invalid`` là bao nhiêu? Khác 0 nghĩa là prompt sai,
          không phải hạ tầng sai.
    """
    raise NotImplementedError("TODO 4.4: xem hướng dẫn ngay trên")
