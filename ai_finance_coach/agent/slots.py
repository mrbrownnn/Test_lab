"""Slot filling: what each workflow needs before it can run — DO NOT EDIT.

Without this layer the conversation breaks at the most annoying possible point::

    user: "lên kế hoạch giùm tôi"
    bot:  "chi tiêu hàng tháng của bạn bao nhiêu?"
    user: "4 triệu"
    bot:  "Cảm ơn, tôi sẽ dùng thông tin này để giúp bạn."   ← and then stops
    user: "rồi kế hoạch của tao đâu"

The bot asks for something, gets it, and forgets why it asked. The user has to
restate their original request — exactly what the whole context layer exists to
prevent.

THREE THINGS THIS FILE DOES

    missing_slots()   what this workflow is still missing
    is_ready()        whether there is enough to run
    slot_label()      name a slot in human words, for the prompt

The caller (``orchestrator``) uses them to decide: after updating the profile, if
the in-flight workflow now has enough data, RUN IT in the same turn instead of
making the user type another message.
"""

from __future__ import annotations

from typing import Any

# ═══════════════════════════════════════════════════════════════════════════
# TWO SLOT TIERS — this is where it is decided whether the chatbot turns into a form
# ═══════════════════════════════════════════════════════════════════════════
#
# MINIMUM:  enough to say ONE USEFUL THING. Only when it is missing may we ask.
# OPTIONAL: nice to have — the advice gets sharper, but we can answer without it.
#
# Why they have to be separate:
#
#     user: "tiết kiệm 1 tỷ, nợ 200 triệu, lãi 6.5%, thu nhập 20 triệu"
#     bot:  "cho tôi biết khoản trả tối thiểu"        ← and then stops
#
# The user just supplied four numbers and got nothing back. Lumping every slot
# into one "required" list turns the assistant into a survey form: ask until the
# form is full, only then answer. With an income of 20 million we can already
# talk about savings rate, debt priority and estimated timelines — asking more is
# for OPTIMISING, not for STARTING.
#
# List order is the order to ask in. The bot asks for ONE slot per turn.
MINIMUM_SLOTS: dict[str, list[str]] = {
    "savings": ["monthly_income"],
    "budget": ["expenses"],
    "debt": ["debts"],
    "full": ["monthly_income"],
}

OPTIONAL_SLOTS: dict[str, list[str]] = {
    "savings": ["expenses", "savings_goal", "goal_months"],
    "budget": ["monthly_income"],
    "debt": ["monthly_income", "expenses"],
    "full": ["expenses", "debts"],
}

# Legacy alias kept for code that already referenced it.
REQUIRED_SLOTS = MINIMUM_SLOTS

_SLOT_LABELS = {
    "monthly_income": "thu nhập hàng tháng",
    "expenses": "chi tiêu hàng tháng",
    "savings_goal": "mục tiêu tiết kiệm",
    "goal_months": "thời hạn muốn đạt mục tiêu",
    "debts": "các khoản nợ",
}


def _has_value(profile: dict, slot: str) -> bool:
    """Does this slot hold usable data yet?

    Zero and empty collections both count as NOT filled: an income of 0 is not an
    answer, it is the default value of a blank profile.
    """
    value: Any = profile.get(slot)
    if isinstance(value, (dict, list)):
        return len(value) > 0
    return bool(value)


def missing_slots(intent: str, profile: dict) -> list[str]:
    """MINIMUM slots still missing — without these there is nothing useful to say.

    Args:
        intent: ``"savings"``, ``"budget"``, ``"debt"`` or ``"full"``.
        profile: The current financial profile.

    Returns:
        Slot names, in the order they should be asked for. Empty means there is
        enough to run.

    Examples:
        >>> missing_slots("savings", {"monthly_income": 0})
        ['monthly_income']
        >>> missing_slots("savings", {"monthly_income": 8000000})
        []
    """
    return [s for s in MINIMUM_SLOTS.get(intent, []) if not _has_value(profile, s)]


def improvable_slots(intent: str, profile: dict) -> list[str]:
    """OPTIONAL slots still missing — supplying them sharpens the advice.

    Used for the trailing *"để tối ưu hơn, bạn cho tôi biết..."* question — asked
    AFTER delivering value, not instead of delivering it.

    Examples:
        >>> improvable_slots("savings", {"monthly_income": 8000000})
        ['expenses', 'savings_goal', 'goal_months']
    """
    return [s for s in OPTIONAL_SLOTS.get(intent, []) if not _has_value(profile, s)]


def is_ready(intent: str, profile: dict) -> bool:
    """Is there enough to say something useful yet?

    This is NOT "do we have everything". Waiting for everything before answering
    turns the assistant into a form — see the note at the top of this file.
    """
    return intent in MINIMUM_SLOTS and not missing_slots(intent, profile)


def slot_label(slot: str) -> str:
    """The slot's name in human words, for a prompt or a question."""
    return _SLOT_LABELS.get(slot, slot)


def describe_missing(intent: str, profile: dict) -> str:
    """A one-line status of data collection, for the router prompt.

    Returns:
        Empty string if the intent needs no slots, otherwise a have/still-missing
        description.

    Examples:
        >>> describe_missing("budget", {"monthly_income": 8000000, "expenses": {}})
        'workflow=budget | đã có: thu nhập hàng tháng | còn thiếu: chi tiêu hàng tháng'
    """
    required = REQUIRED_SLOTS.get(intent)
    if not required:
        return ""
    missing = missing_slots(intent, profile)
    filled = [s for s in required if s not in missing]

    parts = [f"workflow={intent}"]
    if filled:
        parts.append("đã có: " + ", ".join(slot_label(s) for s in filled))
    if missing:
        parts.append("còn thiếu: " + ", ".join(slot_label(s) for s in missing))
    else:
        parts.append("ĐỦ DỮ LIỆU — chạy ngay, đừng hỏi thêm")
    return " | ".join(parts)


def optimization_question(intent: str, profile: dict) -> str:
    """A trailing question asking for at most TWO missing optional slots.

    Returns:
        Empty string when nothing is missing. Otherwise an invitation to supply
        more, placed AFTER the results.

    Note:
        Two things at most. Listing four missing items directly under a plan
        makes the reader feel the plan is not usable yet — the exact opposite of
        the intent.
    """
    missing = improvable_slots(intent, profile)[:2]
    if not missing:
        return ""
    names = " và ".join(slot_label(s) for s in missing)
    return f"Để tối ưu hơn, bạn cho mình biết thêm {names} nhé."


# Which workflow a freshly supplied fact suggests.
#
# A user saying "tôi muốn tiết kiệm 1 tỷ" is asking for a plan, not asking us to
# store a number. Without this table the planner records the goal and then asks
# for the deadline — and the user gets back exactly one question.
SLOT_TO_WORKFLOW: dict[str, str] = {
    "savings_goal": "savings",
    "goal_months": "savings",
    "debts": "debt",
    "expenses": "budget",
}


def workflow_unlocked_by(filled_slots: list[str], profile: dict) -> str:
    """Do the facts just supplied unlock any workflow?

    Args:
        filled_slots: Names of the fields written into the profile this turn.
        profile: The profile AFTER the write.

    Returns:
        The name of the workflow to run right now, or an empty string if there is
        still not enough.

    Examples:
        >>> workflow_unlocked_by(["savings_goal"], {"monthly_income": 20000000})
        'savings'
        >>> workflow_unlocked_by(["savings_goal"], {"monthly_income": 0})
        ''
    """
    for slot in filled_slots:
        workflow = SLOT_TO_WORKFLOW.get(slot)
        if workflow and is_ready(workflow, profile):
            return workflow
    return ""
