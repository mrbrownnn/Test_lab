"""Logging infrastructure — DO NOT EDIT.

One line = one JSON object on stdout. That is what Railway, Cloud Logging and
Datadog can read. `print("done!")` is not.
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
# stdout has to be UTF-8
#
# This service logs Vietnamese text (what the user said, provider error
# messages). The default Windows console is cp1252 — `print`ing a single accented
# character raises UnicodeEncodeError, and because it happens INSIDE the log
# function you also lose the very log line that would have told you what was
# going on.
#
# Linux containers are UTF-8 already so this line changes nothing there; it only
# rescues Windows machines.
# ─────────────────────────────────────────────────────────────────────────
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ─────────────────────────────────────────────────────────────────────────
# Request context
# contextvars follow the async task, so every log line produced within one
# request picks up the same request_id without threading it by hand through four
# layers of function calls.
# ─────────────────────────────────────────────────────────────────────────
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_THRESHOLD = _LEVELS.get(LOG_LEVEL, 20)


def new_request_id() -> str:
    """Generate a new request id.

    Returns:
        A 12-character hex string. Short enough to read by eye in the logs, long
        enough not to collide within one on-call shift.
    """
    return uuid.uuid4().hex[:12]


def log(event: str, severity: str = "INFO", **fields: Any) -> Optional[str]:
    """Write one JSON line to stdout.

    ``request_id`` is attached automatically from the contextvar; you never pass
    it by hand.

    Args:
        event: Event name, e.g. ``"llm_call"``. This is the field you filter on.
        severity: ``DEBUG``/``INFO``/``WARNING``/``ERROR``/``CRITICAL``. Upper
            case is the key name Google Cloud Logging understands for filtering
            and colouring.
        **fields: Any extra fields, flattened into the same JSON line.

    Returns:
        The JSON line that was printed, or None if ``severity`` is below
        ``LOG_LEVEL``.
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
# Per-request accumulation
# One HTTP request produces up to 4 model calls. To answer "what did this
# question cost" you have to add them up, not stare at individual lines.
# A dict rather than a contextvar because we need to ACCUMULATE, not overwrite.
# ─────────────────────────────────────────────────────────────────────────
_accum: dict = {}


def add_usage(tokens: int = 0, usd_cost: float = 0.0, llm_calls: int = 1) -> None:
    """Add one model call's consumption to the current request's totals.

    TODO 4.3 calls this. The counter finds the right request through
    ``request_id_var``.

    Args:
        tokens: Total tokens for the call (prompt + completion).
        usd_cost: USD cost of the call.
        llm_calls: How many calls to add. Defaults to 1.
    """
    bucket = _accum.setdefault(
        request_id_var.get(), {"tokens": 0, "usd_cost": 0.0, "llm_calls": 0}
    )
    bucket["tokens"] += tokens or 0
    bucket["usd_cost"] += usd_cost or 0.0
    bucket["llm_calls"] += llm_calls


def pop_usage() -> dict:
    """Take the current request's totals and CLEAR the counter.

    TODO 4.5 calls this. It is a ``pop``, not a ``get``: without clearing, the
    next request inherits the previous request's cost.

    Returns:
        ``{"tokens": int, "usd_cost": float, "llm_calls": int}``. All zeros if
        this request never called the model.
    """
    bucket = _accum.pop(request_id_var.get(), {"tokens": 0, "usd_cost": 0.0, "llm_calls": 0})
    bucket["usd_cost"] = round(bucket["usd_cost"], 8)
    return bucket
