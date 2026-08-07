"""Logging infrastructure: one JSON object per line on stdout.

That is what Cloud Logging, Datadog and every log shipper can read.
``print("done!")`` is not.
"""

from __future__ import annotations

import contextvars
import json
import os
import re
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

# ─────────────────────────────────────────────────────────────────────────
# stdout must be UTF-8. This service logs Vietnamese text (provider error
# messages, category names). A Windows console defaults to cp1252 and raises
# UnicodeEncodeError on a single accented character — from inside the log
# function, so you also lose the line that would have explained it. Linux
# containers are already UTF-8; this only rescues developer machines.
# ─────────────────────────────────────────────────────────────────────────
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)

# Usage totals live in a contextvar rather than a module-level dict keyed by
# request id. The dict version leaks: any request that dies before its access log
# runs — a cancelled SSE stream, a worker killed mid-turn — leaves its bucket
# behind forever. A contextvar is collected with the context that owns it.
_usage_var: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "usage_totals", default=None
)

_LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}
_THRESHOLD = _LEVELS.get(os.getenv("LOG_LEVEL", "INFO").upper(), 20)

# A request id is echoed into every log line this request produces. Accepting it
# unvalidated from a client header means accepting newlines — which forge whole
# log entries — and unbounded distinct values, which blows up index cardinality
# on the logging backend. Hex only, bounded length.
_ID_PATTERN = re.compile(r"\A[0-9a-fA-F-]{8,36}\Z")


def new_request_id() -> str:
    """Generate a request id: 32 hex characters."""
    return uuid.uuid4().hex


def is_valid_request_id(value: str) -> bool:
    """Is this safe to echo into logs and propagate downstream?"""
    return bool(value) and bool(_ID_PATTERN.match(value))


def coerce_request_id(value: Optional[str]) -> str:
    """Accept a client-supplied id when it is well-formed, else mint a new one.

    Accepting an inbound ``X-Request-Id`` is what makes traces stitch together
    across the proxy, the gateway and the worker. Accepting it *unvalidated* is a
    log-injection primitive. Both facts are true, so: accept, but only the shape
    we would have generated ourselves.
    """
    if value and is_valid_request_id(value):
        return value
    return new_request_id()


@contextmanager
def bind_request_id(value: Optional[str] = None) -> Iterator[str]:
    """Bind a request id and a fresh usage accumulator for the enclosed block.

    Yields:
        The request id in effect.

    Note:
        Resets both contextvars on exit, including on exception. A middleware
        that binds without resetting leaks the previous request's id into
        whatever the worker picks up next.
    """
    rid = coerce_request_id(value)
    id_token = request_id_var.set(rid)
    usage_token = _usage_var.set({"tokens": 0, "usd_cost": 0.0, "llm_calls": 0})
    try:
        yield rid
    finally:
        _usage_var.reset(usage_token)
        request_id_var.reset(id_token)


def log(event: str, severity: str = "INFO", **fields: Any) -> Optional[str]:
    """Write one JSON line to stdout.

    ``request_id`` is attached automatically from the contextvar and is never
    passed by hand.

    Args:
        event: Event name, e.g. ``"llm_call"``. This is the field you filter on.
        severity: DEBUG/INFO/WARNING/ERROR/CRITICAL. Upper case is what Cloud
            Logging understands for filtering and colouring.
        **fields: Extra fields, flattened into the same JSON object.

    Returns:
        The line that was printed, or None if below the configured level.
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
    # ensure_ascii=False keeps Vietnamese readable; default=str keeps a stray
    # Decimal or datetime from taking down the log line it was meant to explain.
    line = json.dumps(record, ensure_ascii=False, default=str)
    print(line, file=sys.stdout, flush=True)
    return line


def add_usage(tokens: int = 0, usd_cost: float = 0.0, llm_calls: int = 1) -> None:
    """Add one model call's consumption to the current request's totals.

    Silently does nothing outside a :func:`bind_request_id` block — a model call
    made from a script or a test should not have to invent a request scope to be
    allowed to run.
    """
    bucket = _usage_var.get()
    if bucket is None:
        return
    bucket["tokens"] += tokens or 0
    bucket["usd_cost"] += usd_cost or 0.0
    bucket["llm_calls"] += llm_calls


def peek_usage() -> dict:
    """Read the current totals without clearing them."""
    bucket = _usage_var.get()
    if bucket is None:
        return {"tokens": 0, "usd_cost": 0.0, "llm_calls": 0}
    return {**bucket, "usd_cost": round(bucket["usd_cost"], 8)}


def pop_usage() -> dict:
    """Take the current request's totals and reset the counter.

    Returns:
        ``{"tokens": int, "usd_cost": float, "llm_calls": int}``, all zeros when
        this request never called a model.
    """
    totals = peek_usage()
    bucket = _usage_var.get()
    if bucket is not None:
        bucket.update({"tokens": 0, "usd_cost": 0.0, "llm_calls": 0})
    return totals
