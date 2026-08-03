"""Observability — Block 4. 5 TODO.

    logger.py   hạ tầng log, request_id, cộng dồn usage    KHÔNG SỬA
    redact.py   che dữ liệu tài chính khỏi log             TODO 4.1
    cost.py     quy token ra USD                           TODO 4.2
    events.py   sự kiện tầng AI: llm_call, agent_step      TODO 4.3, 4.4
    access.py   một dòng tổng kết mỗi request HTTP         TODO 4.5

Phần còn lại của code import từ đây (``from ai_finance_coach import observability as obs``)
chứ không import thẳng từng module con — đổi cách sắp xếp bên trong không làm
hỏng chỗ khác.

─────────────────────────────────────────────────────────────────────────────
VÌ SAO CÓ LỚP `_tolerant` BÊN DƯỚI
─────────────────────────────────────────────────────────────────────────────
Code cho sẵn gọi 5 hàm TODO ở 12 chỗ khác nhau: orchestrator gọi `record_step`,
hai LLM client gọi `record_llm_call`, middleware gọi `log_access`.

Nếu để `NotImplementedError` bay thẳng ra thì trước khi làm Block 4, MỌI request
đều trả 500 — kể cả trang chat và những endpoint bạn vừa hoàn thành ở Block 3.
Bạn sẽ đi debug một thứ không hỏng.

Nên tầng này nuốt đúng một loại lỗi — `NotImplementedError` — rồi in ra một dòng
`todo_pending` nói rõ TODO nào còn thiếu. Service chạy được từ phút đầu, và bạn
luôn nhìn thấy mình còn nợ gì.

Làm xong TODO thì lớp này trong suốt hoàn toàn: không còn ngoại lệ để bắt, không
còn dòng cảnh báo nào. Nó KHÔNG nuốt bug của bạn — mọi lỗi khác (`KeyError`,
`TypeError`, sai kiểu trả về...) vẫn nổ bình thường như phải thế.
"""

from __future__ import annotations

import functools
from typing import Any, Callable

from . import access as _access
from . import cost as _cost
from . import events as _events
from . import redact as _redact
from .logger import add_usage, log, new_request_id, pop_usage, request_id_var

# ─────────────────────────────────────────────────────────────────────────
# Báo TODO còn thiếu — mỗi TODO đúng một lần, không spam ra log
# ─────────────────────────────────────────────────────────────────────────
_warned: set[str] = set()


def todo_pending(exc: BaseException) -> None:
    """In một dòng cảnh báo cho TODO chưa làm. Lặp lại thì im lặng."""
    marker = str(exc) or "TODO chưa xác định"
    if marker in _warned:
        return
    _warned.add(marker)
    log("todo_pending", severity="WARNING", todo=marker)


def _tolerant(fn: Callable, fallback: Any = None) -> Callable:
    """Bọc một hàm TODO: chưa làm thì cảnh báo và trả ``fallback``."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NotImplementedError as exc:
            todo_pending(exc)
            return fallback() if callable(fallback) else fallback

    return wrapper


# ─────────────────────────────────────────────────────────────────────────
# 5 hàm của Block 4, đã bọc. Chữ ký và giá trị trả về giống hệt bản gốc.
# ─────────────────────────────────────────────────────────────────────────
shape_of = _tolerant(_redact.shape_of, fallback=lambda: {"todo": "4.1"})
estimate_cost = _tolerant(_cost.estimate_cost, fallback=0.0)
record_llm_call = _tolerant(_events.record_llm_call)
record_step = _tolerant(_events.record_step)
log_access = _tolerant(_access.log_access)

__all__ = [
    "log",
    "new_request_id",
    "request_id_var",
    "add_usage",
    "pop_usage",
    "todo_pending",
    "estimate_cost",
    "shape_of",
    "record_llm_call",
    "record_step",
    "log_access",
]
