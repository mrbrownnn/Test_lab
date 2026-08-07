"""Observability.

    logger.py   JSON lines, request_id propagation, per-request usage totals
    redact.py   keep financial data out of the logs
    cost.py     tokens → USD
    events.py   AI-layer events: llm_call, agent_step
    access.py   one summary line per HTTP request

The rest of the code imports from here (``from coach_core import obs``) rather
than reaching into submodules, so the internals can be rearranged without a
cascade of edits.

There is deliberately no error-swallowing layer in this package. An earlier
revision wrapped every function so a missing implementation degraded to a no-op
and the service still booted. That is exactly backwards for this codebase: the
cost line is the *only* detector for the prompt-injection-as-billing-attack
described in docs/adr/0004-threat-model.md, and a wrapper that lets it silently
become a no-op is a wrapper that ships with the alarm disconnected. If
observability cannot record, the process should fail to start.
"""

from __future__ import annotations

from .access import log_access
from .cost import estimate_cost, price_per_1k, stale_price_vars
from .events import DEGRADED_STATUSES, record_llm_call, record_step
from .logger import (
    coerce_request_id,
    is_valid_request_id,
    peek_usage,
    add_usage,
    bind_request_id,
    log,
    new_request_id,
    pop_usage,
    request_id_var,
)
from .redact import mask_amounts, safe_error, shape_of

__all__ = [
    "log",
    "new_request_id",
    "bind_request_id",
    "request_id_var",
    "add_usage",
    "pop_usage",
    "peek_usage",
    "coerce_request_id",
    "is_valid_request_id",
    "estimate_cost",
    "price_per_1k",
    "stale_price_vars",
    "shape_of",
    "mask_amounts",
    "safe_error",
    "record_llm_call",
    "record_step",
    "log_access",
    "DEGRADED_STATUSES",
]
