"""Conversation history, active intent and session expiry — DO NOT EDIT.

Without this layer every request is its own separate life: the user says "ok"
and the service has no idea what "ok" refers to, so the router falls back to
small talk and starts over. That is the most annoying failure mode a chatbot
has, because it raises no exception.

THREE THINGS CARRIED BETWEEN TURNS

    history   list of turns, trimmed to the N most recent messages
    intent    the most recent ANALYSIS intent, for follow-ups to attach to
    last_seen timestamp, so an expired session starts fresh

WHY `intent` ONLY REMEMBERS ANALYSIS INTENTS

If every action were stored, this flow would break::

    "Tôi muốn tiết kiệm 100 triệu"  → savings          intent = savings
    "Lương 10 triệu"                → update_profile   intent = update_profile  ✗
    "Tiếp đi"                       → attaches to update_profile → meaningless

Stating a financial fact is not a change of topic. So `update_profile` and
`reply` do not overwrite the intent — only ``budget``/``savings``/``debt``/``full``
do.

HISTORY IS UNTRUSTED DATA

Every old message is a string the user wrote, and it is loaded BACK into the
prompt on every later turn. A payload planted on turn 1 gets read again on turns
2, 3, 4... so history must go through the same pipeline as a fresh message:
clean, scan, fence. See ``render()`` below.
"""

from __future__ import annotations

import time
from typing import Any

from coach_core import security as sec
from coach_core.settings import settings

# Only these intents are remembered and attached to on a later turn.
ANALYSIS_INTENTS = frozenset({"budget", "savings", "debt", "full"})

# Follow-up phrases: the user is saying "keep going", not changing topic.
# Matched against the WHOLE sentence, and only for short ones — "ok" is a
# follow-up, while "ok vậy giờ tôi muốn xem kế hoạch trả nợ" is a new request.
_FOLLOW_UP = frozenset(
    {
        "ok",
        "oke",
        "okie",
        "okay",
        "k",
        "uk",
        "um",
        "ừ",
        "ừm",
        "uh",
        "vâng",
        "dạ",
        "đúng",
        "đúng rồi",
        "chuẩn",
        "được",
        "được rồi",
        # Answering YES to a closed question from the bot ("Bạn có muốn tôi... không?").
        # Without this group the bot asks, the user answers "có", and the bot falls
        # back to small talk — precisely the annoying failure this layer exists to
        # prevent.
        "có",
        "có chứ",
        "có nhé",
        "có ạ",
        "ừ có",
        "vâng có",
        "dạ có",
        "muốn",
        "muốn chứ",
        "đồng ý",
        "làm ơn",
        "cần",
        "cần chứ",
        "tiếp",
        "tiếp đi",
        "tiếp tục",
        "tiếp nào",
        "nói tiếp",
        "nói tiếp đi",
        "rồi sao",
        "rồi sao nữa",
        "sao nữa",
        "thế nào",
        "rồi thì sao",
        "chi tiết",
        "chi tiết hơn",
        "cụ thể",
        "cụ thể hơn",
        "rõ hơn",
        "nói rõ hơn",
        "giải thích",
        "giải thích thêm",
        "giải thích rõ hơn",
        "nói kỹ hơn",
        "ví dụ",
        "cho ví dụ",
        "ví dụ đi",
        "cho tôi ví dụ",
        "giúp tôi",
        "giúp tôi đi",
        "bạn giúp tôi đi",
        "giúp mình",
        "giúp mình đi",
        "làm đi",
        "làm tiếp",
        "làm tiếp đi",
        "thêm",
        "thêm đi",
        "nữa",
        "còn gì nữa",
        "còn cách khác không",
        "còn cách nào khác không",
        "còn cách khác",
        "có cách khác không",
        "cách khác",
        "phương án khác",
        "continue",
        "go on",
        "next",
        "more",
        "tell me more",
        "yes",
        "yeah",
        "sure",
    }
)

# CLOSING phrases — not a request for more.
#
# The original spec filed "thank you" under follow-ups. Doing that means a thank
# you re-runs the full analysis — 4 model calls, tens of seconds of waiting, real
# money — to answer somebody who is about to close the laptop.
#
# So they form a third group: do NOT reset the conversation, do NOT change the
# intent (so if they do keep talking we stay on topic), but do NOT re-run the
# analysts either.
_ACKNOWLEDGEMENT = frozenset(
    {
        "cảm ơn",
        "cám ơn",
        "cảm ơn bạn",
        "cám ơn bạn",
        "cảm ơn nhé",
        "cám ơn nhé",
        "cảm ơn nhiều",
        "cám ơn nhiều",
        "thanks",
        "thank you",
        "thank u",
        "tks",
        "ty",
        "hay quá",
        "tuyệt",
        "tuyệt vời",
        "ok cảm ơn",
        "ok cám ơn",
        "được rồi cảm ơn",
        "hiểu rồi",
        "rõ rồi",
        "biết rồi",
    }
)

_PUNCTUATION = " \t.!?,;:…"


def _normalize_sentence(text: str) -> str:
    """Fold a sentence into matching form: normalise unicode, lowercase, strip punctuation."""
    return sec.normalize(text or "").lower().strip(_PUNCTUATION)


def is_follow_up(text: str) -> bool:
    """Is this a "keep going" kind of message?

    Args:
        text: The user's raw message.

    Returns:
        True if it is a short follow-up that carries no new information.

    Examples:
        >>> is_follow_up("Ok")
        True
        >>> is_follow_up("bạn giúp tôi đi")
        True
        >>> is_follow_up("ok giờ tôi muốn xem kế hoạch trả nợ")
        False
    """
    sentence = _normalize_sentence(text)
    # A long sentence carries new information, even when it opens with "ok".
    if not sentence or len(sentence) > 40:
        return False
    # A thank you is not a request for more — see is_acknowledgement().
    if sentence in _ACKNOWLEDGEMENT:
        return False
    return sentence in _FOLLOW_UP


def is_acknowledgement(text: str) -> bool:
    """Is this a polite close rather than a request for more?

    Args:
        text: The user's raw message.

    Returns:
        True for "cảm ơn", "hay quá", "hiểu rồi"...

    Examples:
        >>> is_acknowledgement("Cảm ơn bạn")
        True
        >>> is_acknowledgement("tiếp đi")
        False
    """
    sentence = _normalize_sentence(text)
    if not sentence or len(sentence) > 40:
        return False
    return sentence in _ACKNOWLEDGEMENT


# ─────────────────────────────────────────────────────────────────────────
# Session lifecycle
# ─────────────────────────────────────────────────────────────────────────
def is_expired(session: dict, now: float | None = None) -> bool:
    """Has the session been silent for too long?

    Args:
        session: The session dict; needs a ``last_seen`` key.
        now: The timestamp to compare against, defaults to ``time.time()``. This
            parameter exists so tests can fast-forward the clock instead of
            waiting 30 real minutes.

    Returns:
        True if the silence exceeded ``session_idle_timeout_s``.
    """
    last = session.get("last_seen")
    if not last:
        return False
    return (now if now is not None else time.time()) - last > settings().session_idle_timeout_s


def touch(session: dict, now: float | None = None) -> None:
    """Mark the session as just having had activity."""
    session["last_seen"] = now if now is not None else time.time()


# ─────────────────────────────────────────────────────────────────────────
# History
# ─────────────────────────────────────────────────────────────────────────
def remember(session: dict, role: str, content: str) -> None:
    """Append one turn to the history, trimming the oldest once over the cap.

    Args:
        session: The session dict.
        role: ``"user"`` or ``"assistant"``.
        content: The message content.

    Note:
        Trim from the FRONT. The oldest message goes first, because recent
        context always beats distant context — and because every message kept is
        tokens paid for on EVERY later turn, not once.
    """
    if not content:
        return
    history: list[dict[str, Any]] = session.setdefault("history", [])
    history.append({"role": role, "content": content})
    cap = settings().history_max_messages
    if len(history) > cap:
        del history[: len(history) - cap]


def recent(session: dict, limit: int | None = None) -> list[dict[str, Any]]:
    """Return the most recent turns.

    Args:
        session: The session dict.
        limit: Maximum number of messages. Defaults to ``history_max_messages``.

    Returns:
        A list of ``{"role", "content"}``, oldest first.
    """
    history = session.get("history") or []
    n = limit or settings().history_max_messages
    return history[-n:]


def render(session: dict, nonce: str) -> str:
    """Build the history block that goes into the router prompt.

    Args:
        session: The session dict.
        nonce: This turn's random string, used as the fence.

    Returns:
        The fenced text block, or an empty string when there is no history yet.

    Note:
        Every line goes through ``sanitize`` before being joined, and the whole
        block sits inside the nonce fence. History is where a payload survives
        longest — planted once, re-read on every later turn — so it has to be
        handled more strictly than a fresh message, not more loosely.
    """
    history = recent(session)
    if not history:
        return ""

    lines = []
    for m in history:
        content, _ = sec.clean(str(m.get("content", "")), limit=600)
        lines.append(f"{m.get('role', '?')}: {content}")

    block = "\n".join(lines)
    sec.scan_and_log(sec.normalize(block), source="conversation_history")
    return sec.wrap("conversation_history", block, nonce)


# ─────────────────────────────────────────────────────────────────────────
# Intent
# ─────────────────────────────────────────────────────────────────────────
def remember_intent(session: dict, action: str) -> None:
    """Update the active intent, but only when it is an analysis intent."""
    if action in ANALYSIS_INTENTS:
        session["intent"] = action


def current_intent(session: dict) -> str | None:
    """The most recent analysis intent, or None if there is none."""
    intent = session.get("intent")
    return intent if intent in ANALYSIS_INTENTS else None
