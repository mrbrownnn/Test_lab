"""Financial profile + session store — DO NOT EDIT.

The service's entire "memory" lives here.

╔══════════════════════════════════════════════════════════════════════════╗
║ KNOWN RISK — deliberately left in place at Level 1                       ║
║ SESSIONS is a dict in this process's RAM:                                ║
║   • redeploy    → every user's profile is wiped                          ║
║   • 2 replicas  → state splits in two, each ask gives a different answer  ║
║ Block 5 will make you PROVE the first one and write it into RUNBOOK.md.  ║
║ The fix (Postgres/Redis) is Level 2 material.                            ║
╚══════════════════════════════════════════════════════════════════════════╝
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .categories import normalize_category
from .money import format_vnd

DEFAULT_PROFILE: Dict[str, Any] = {
    "monthly_income": 0,
    "dependants": 0,
    "expenses": {},
    "debts": [],
    # The savings goal. Without these two fields, "tôi muốn tiết kiệm 100 triệu"
    # only lives in the conversation history — and disappears when the history is
    # trimmed, right when the user asks "kế hoạch của tôi đâu".
    "savings_goal": 0,
    "goal_months": 0,
}

# session_id → {"profile": {...}, "budget": {...}, "savings": {...}, "debt": {...}}
SESSIONS: Dict[str, Dict[str, Any]] = {}


def _new_session() -> Dict[str, Any]:
    """Build a blank session.

    ``dict(...)`` rather than assigning ``DEFAULT_PROFILE`` directly: assigning it
    directly means every session shares ONE dict, and user A sees user B's debts.
    """
    session: Dict[str, Any] = {
        "profile": dict(DEFAULT_PROFILE),
        "budget": None,
        "savings": None,
        "debt": None,
        # ── multi-turn conversation ──
        "history": [],      # [{"role": "user"|"assistant", "content": str}]
        "intent": None,     # most recent ANALYSIS intent, see agent/conversation.py
        "last_seen": None,  # last activity timestamp, for expiry
    }
    session["profile"]["expenses"] = {}
    session["profile"]["debts"] = []
    return session


def get_session(session_id: str, now: Optional[float] = None) -> Dict[str, Any]:
    """Fetch a session by id, creating a new one if missing or expired.

    Args:
        session_id: The session id the client keeps in localStorage.
        now: The timestamp used to compute expiry. Defaults to the current time;
            this parameter exists so tests can fast-forward the clock instead of
            waiting 30 real minutes.

    Returns:
        A dict with ``profile``, ``budget``, ``savings``, ``debt``, ``history``,
        ``intent`` and ``last_seen``.

    Note:
        A session silent for longer than ``session_idle_timeout_s`` is rebuilt from
        scratch — losing the profile, the history and the intent. That is
        intentional: tomorrow's "hello" should not be glued to yesterday's debt
        payoff plan.
    """
    # Imported here on purpose: conversation.py needs settings, while profile.py
    # is loaded very early in the agent import chain — a cycle would form if this
    # moved to the top.
    from .conversation import is_expired

    session = SESSIONS.get(session_id)
    if session is None or is_expired(session, now):
        session = _new_session()
        SESSIONS[session_id] = session
    return session


def update_profile(
    profile: Dict[str, Any],
    *,
    monthly_income: Optional[float] = None,
    dependants: Optional[int] = None,
    savings_goal: Optional[float] = None,
    goal_months: Optional[int] = None,
    expenses: Optional[Dict[str, float]] = None,
    add_debts: Optional[List[dict]] = None,
    remove_debts: Optional[List[str]] = None,
) -> List[str]:
    """Patch the financial profile in place and describe what changed.

    The three semantics below are deliberate, because the model calls this
    function repeatedly with **partial** information — people declare their
    finances gradually over a conversation::

        expenses      MERGE   saying "tiền ăn 300" must not wipe out the rent
        add_debts     APPEND  adding a second loan must not delete the first
        remove_debts  matches names CASE-INSENSITIVELY

    Args:
        profile: The profile, mutated IN PLACE. This is the dict inside ``SESSIONS``.
        monthly_income: New monthly income. None means leave it alone.
        dependants: Number of dependants. None means leave it alone.
        expenses: Expenses to merge in. Keys are normalised through
            ``normalize_category``; two keys folding onto the same category are
            summed.
        add_debts: Debts to ADD. Each item is a dict with ``name``, ``amount``,
            ``interest_rate``, ``min_payment``.
        remove_debts: Names of debts to delete, matched case-insensitively.

    Returns:
        A list describing the changes, e.g. ``["income=8.000.000đ", "expenses:Food"]``.
        ``["no-op"]`` when nothing changed.

        These strings contain VALUES, so they may only be returned to the user
        themselves and must never reach the logs — see ``orchestrator.run_turn``.
    """
    changes: List[str] = []

    if monthly_income is not None:
        profile["monthly_income"] = float(monthly_income)
        changes.append(f"income={format_vnd(float(monthly_income))}")

    if dependants is not None:
        profile["dependants"] = int(dependants)
        changes.append(f"dependants={int(dependants)}")

    if savings_goal is not None:
        profile["savings_goal"] = float(savings_goal)
        changes.append(f"savings_goal={format_vnd(float(savings_goal))}")

    if goal_months is not None:
        profile["goal_months"] = int(goal_months)
        changes.append(f"goal_months={int(goal_months)}")

    if expenses:
        merged = dict(profile.get("expenses") or {})
        normalized: Dict[str, float] = {}
        for key, value in expenses.items():
            canonical = normalize_category(key)
            normalized[canonical] = normalized.get(canonical, 0.0) + float(value or 0)
        merged.update(normalized)
        profile["expenses"] = merged
        changes.append("expenses:" + ",".join(sorted(normalized)))

    if add_debts:
        existing = list(profile.get("debts") or [])
        for d in add_debts:
            existing.append(
                {
                    "name": str(d.get("name", "Debt")),
                    "amount": float(d.get("amount", 0) or 0),
                    "interest_rate": float(d.get("interest_rate", 0) or 0),
                    "min_payment": (
                        float(d["min_payment"]) if d.get("min_payment") is not None else None
                    ),
                }
            )
        profile["debts"] = existing
        changes.append(f"+{len(add_debts)} debt")

    if remove_debts:
        targets = {n.strip().lower() for n in remove_debts if n}
        before = len(profile.get("debts") or [])
        profile["debts"] = [
            d for d in (profile.get("debts") or [])
            if str(d.get("name", "")).strip().lower() not in targets
        ]
        removed = before - len(profile["debts"])
        if removed:
            changes.append(f"-{removed} debt")

    return changes or ["no-op"]
