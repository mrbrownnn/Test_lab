"""Hạ tầng log — KHÔNG SỬA.

Một dòng = một JSON object trên stdout. Đó là thứ Railway, Cloud Logging,
Datadog đọc được. `print("xong rồi")` thì không.
"""

from __future__ import annotations

import contextvars
import json
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from ai_finance_coach.settings import LOG_LEVEL

# ─────────────────────────────────────────────────────────────────────────
# stdout phải là UTF-8
#
# Log của service này có tiếng Việt (câu người dùng nói, thông báo lỗi từ nhà
# cung cấp). Console Windows mặc định là cp1252 — `print` một chữ có dấu là ném
# UnicodeEncodeError, và vì nó xảy ra TRONG hàm log, bạn mất luôn dòng log lẽ ra
# nói cho bạn biết chuyện gì đang xảy ra.
#
# Container Linux vốn đã UTF-8 nên dòng này không đổi gì; nó chỉ cứu máy Windows.
# ─────────────────────────────────────────────────────────────────────────
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ─────────────────────────────────────────────────────────────────────────
# Ngữ cảnh request
# contextvars đi theo async task, nên mọi dòng log phát sinh trong cùng một
# request lấy được cùng request_id mà không phải truyền tay qua 4 tầng gọi hàm.
# ─────────────────────────────────────────────────────────────────────────
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_THRESHOLD = _LEVELS.get(LOG_LEVEL, 20)


def new_request_id() -> str:
    """Sinh một request id mới.

    Returns:
        Chuỗi 12 ký tự hex. Đủ ngắn để đọc bằng mắt trong log, đủ dài để không
        đụng nhau trong một ca vận hành.
    """
    return uuid.uuid4().hex[:12]


def log(event: str, severity: str = "INFO", **fields: Any) -> Optional[str]:
    """Ghi một dòng JSON ra stdout.

    ``request_id`` được tự động gắn vào từ contextvar, không cần truyền tay.

    Args:
        event: Tên sự kiện, ví dụ ``"llm_call"``. Đây là trường dùng để lọc log.
        severity: ``DEBUG``/``INFO``/``WARNING``/``ERROR``/``CRITICAL``. Viết hoa
            là tên khóa Google Cloud Logging hiểu để lọc và tô màu.
        **fields: Mọi trường thêm, được đổ phẳng vào cùng dòng JSON.

    Returns:
        Dòng JSON đã in, hoặc None nếu ``severity`` thấp hơn ``LOG_LEVEL``.
    """
    if _LEVELS.get(severity.upper(), 20) < _THRESHOLD:
        return None
    record = {
        "event": event,
        "severity": severity.upper(),
        "ts": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id_var.get(),
        **fields,
    }
    line = json.dumps(record, ensure_ascii=False, default=str)
    print(line, file=sys.stdout, flush=True)
    return line


# ─────────────────────────────────────────────────────────────────────────
# Cộng dồn theo request
# Một request HTTP sinh ra tới 4 lệnh gọi model. Muốn biết "câu hỏi này tốn bao
# nhiêu" thì phải cộng lại, chứ không nhìn từng dòng lẻ.
# Dùng dict thay contextvar vì ta cần CỘNG DỒN, không phải ghi đè.
# ─────────────────────────────────────────────────────────────────────────
_accum: dict = {}


def add_usage(tokens: int = 0, usd_cost: float = 0.0, llm_calls: int = 1) -> None:
    """Cộng dồn mức tiêu thụ của một lệnh gọi model vào tổng của request hiện tại.

    TODO 4.3 gọi hàm này. Bộ đếm tự tìm đúng request qua ``request_id_var``.

    Args:
        tokens: Tổng token của lệnh gọi (prompt + completion).
        usd_cost: Chi phí USD của lệnh gọi.
        llm_calls: Số lệnh gọi cộng thêm. Mặc định 1.
    """
    bucket = _accum.setdefault(
        request_id_var.get(), {"tokens": 0, "usd_cost": 0.0, "llm_calls": 0}
    )
    bucket["tokens"] += tokens or 0
    bucket["usd_cost"] += usd_cost or 0.0
    bucket["llm_calls"] += llm_calls


def pop_usage() -> dict:
    """Lấy tổng của request hiện tại rồi DỌN SẠCH bộ đếm.

    TODO 4.5 gọi hàm này. Là ``pop`` chứ không phải ``get``: không dọn thì
    request sau thừa hưởng chi phí của request trước.

    Returns:
        dict ``{"tokens": int, "usd_cost": float, "llm_calls": int}``. Trả về
        toàn số 0 nếu request này chưa gọi model lần nào.
    """
    bucket = _accum.pop(request_id_var.get(), {"tokens": 0, "usd_cost": 0.0, "llm_calls": 0})
    bucket["usd_cost"] = round(bucket["usd_cost"], 8)
    return bucket
