"""One summary line per HTTP request.

This line joins the two halves of the system:

    above  HTTP — what the load balancer and the platform see
    below  the agent — what spends money

The same ``request_id`` ties them together. No framework access log can produce
it: uvicorn knows method, path and status, which are the three least interesting
facts about an AI request.
"""

from __future__ import annotations

from typing import Optional

from .logger import log, pop_usage


def log_access(
    method: str,
    path: str,
    status: int,
    duration_ms: float,
    *,
    user_id: Optional[str] = None,
    turn_id: Optional[str] = None,
) -> dict:
    """Close out an HTTP request with its token and cost totals attached.

    Args:
        method: HTTP method.
        path: Route path. Pass the *template* (``/v1/chat/turns/{id}``), not the
            filled-in URL — per-id paths make the metric cardinality unbounded
            and the dashboard useless.
        status: Response status.
        duration_ms: Total handling time.
        user_id: Authenticated subject, when there is one. Needed to answer
            "who is generating this bill", which is the whole point of a budget.
        turn_id: The turn this request created or streamed, for stitching the
            gateway's line to the worker's.

    Returns:
        The totals that were logged, so the caller can also charge them to a
        budget without popping the accumulator twice.

    Note:
        ``pop_usage`` clears as it reads. Using a read-only accessor here means
        the next request inherits this one's cost — and it drifts upward only,
        so it reads exactly like organic traffic growth.
    """
    totals = pop_usage()
    severity = "ERROR" if status >= 500 else ("WARNING" if status >= 400 else "INFO")
    log(
        "http_request",
        severity=severity,
        method=method,
        path=path,
        status=status,
        duration_ms=duration_ms,
        **totals,
        **({"user_id": user_id} if user_id else {}),
        **({"turn_id": turn_id} if turn_id else {}),
    )
    return totals
