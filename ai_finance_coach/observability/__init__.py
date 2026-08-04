"""Observability — Block 4. 5 TODOs.

    logger.py   logging infrastructure, request_id, usage accumulator  DO NOT EDIT
    redact.py   keep financial data out of the logs                    TODO 4.1
    cost.py     turn tokens into USD                                   TODO 4.2
    events.py   AI-layer events: llm_call, agent_step                  TODO 4.3, 4.4
    access.py   one summary line per HTTP request                      TODO 4.5

The rest of the code imports from here
(``from ai_finance_coach import observability as obs``) instead of reaching into
the submodules — rearranging the internals does not break anything else.

─────────────────────────────────────────────────────────────────────────────
WHY THE `_tolerant` LAYER BELOW EXISTS
─────────────────────────────────────────────────────────────────────────────
The provided code calls the 5 TODO functions from 12 different places: the
orchestrator calls `record_step`, both LLM clients call `record_llm_call`, the
middleware calls `log_access`.

If `NotImplementedError` were allowed to fly straight out, then before Block 4
is done EVERY request would return 500 — including the chat page and the
endpoints you just finished in Block 3. You would go debug something that is not
broken.

So this layer swallows exactly one kind of error — `NotImplementedError` — and
prints a `todo_pending` line naming the TODO that is still missing. The service
runs from minute one, and you can always see what you still owe.

Once the TODOs are done this layer is completely transparent: no exception left
to catch, no warning line left to print. It does NOT swallow your bugs — every
other error (`KeyError`, `TypeError`, a wrong return type, ...) still blows up
exactly as it should.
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
# Report a missing TODO — once per TODO, so it does not spam the log
# ─────────────────────────────────────────────────────────────────────────
_warned: set[str] = set()


def todo_pending(exc: BaseException) -> None:
    """Print one warning line for an unimplemented TODO. Repeats stay silent."""
    marker = str(exc) or "TODO chưa xác định"
    if marker in _warned:
        return
    _warned.add(marker)
    log("todo_pending", severity="WARNING", todo=marker)


def _tolerant(fn: Callable, fallback: Any = None) -> Callable:
    """Wrap a TODO function: warn and return ``fallback`` while it is unimplemented."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NotImplementedError as exc:
            todo_pending(exc)
            return fallback() if callable(fallback) else fallback

    return wrapper


# ─────────────────────────────────────────────────────────────────────────
# The 5 Block 4 functions, wrapped. Same signatures and return values as the
# originals.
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
