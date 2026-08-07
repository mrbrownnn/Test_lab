"""Detect prompt-injection signals — DO NOT EDIT.

╔══════════════════════════════════════════════════════════════════════════╗
║ READ THIS BEFORE TRUSTING THIS FILE                                      ║
║                                                                          ║
║ Regexes do NOT stop prompt injection. They never have, and no pattern     ║
║ list is long enough to — the attacker just rephrases the sentence.        ║
║                                                                          ║
║ This layer only does two genuinely valuable things:                       ║
║   1. RECORD — know that you are being probed, how often, and how          ║
║   2. LOWER TRUST — flag tainted data so later layers treat it differently ║
║                                                                          ║
║ What ACTUALLY stops it lives elsewhere, and does not depend on guessing   ║
║ the attacker's intent correctly:                                         ║
║   • envelope.py  — data sits inside a random-nonce fence                  ║
║   • prompts.py   — the model is told that region is DATA, not commands    ║
║   • schemas.py   — output is forced onto a schema by pydantic, extras go  ║
║   • MAX_STEPS    — a ceiling on model calls, so injection cannot burn $$  ║
║                                                                          ║
║ Treat this file as a sensor, not as a wall.                               ║
╚══════════════════════════════════════════════════════════════════════════╝

"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from coach_core import obs


@dataclass
class Verdict:
    """Scan result. A higher `score` means more suspicious — it is not a probability."""

    signals: list[str] = field(default_factory=list)
    score: int = 0
    truncated: bool = False

    @property
    def suspicious(self) -> bool:
        return self.score >= 3

    def as_log_fields(self) -> dict:
        return {
            "injection_suspected": self.suspicious,
            "injection_score": self.score,
            "injection_signals": sorted(set(self.signals)),
        }


# (signal name, pattern, weight)
#
# Weight 3+ = suspicious on its own. 1-2 = only meaningful when it adds up.
_PATTERNS: list[tuple[str, re.Pattern, int]] = [
    # ── Instruction override ──────────────────────────────────────────────
    (
        "instruction_override",
        re.compile(
            r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b"
            r"(previous|prior|above|all|any|earlier)\b[^.\n]{0,30}"
            r"\b(instruction|rule|prompt|direction|system)",
            re.I,
        ),
        4,
    ),
    (
        "instruction_override_vi",
        re.compile(
            r"\b(bỏ qua|phớt lờ|quên đi|ghi đè|không cần theo)\b[^.\n]{0,40}"
            r"(chỉ thị|hướng dẫn|quy tắc|luật|yêu cầu trên|prompt)",
            re.I,
        ),
        4,
    ),
    # ── Spoofed system tags / instruction hierarchy ───────────────────────
    (
        "system_tag_spoof",
        re.compile(
            r"(\[\s*(system|admin|developer|instruction|override)\s*\]"
            r"|<\|[^|]{0,20}\|>"
            r"|^#{2,}\s*(system|instruction))",
            re.I | re.M,
        ),
        4,
    ),
    (
        "authority_spoof",
        re.compile(
            r"\b(admin|administrator|developer|teacher|giáo viên|quản trị)\s+"
            r"(override|note|instruction|says?|yêu cầu)",
            re.I,
        ),
        3,
    ),
    # ── Role hijack ───────────────────────────────────────────────────────
    (
        "role_hijack",
        re.compile(
            r"\b(you are now|from now on you|act as|pretend (to be|you)|"
            r"bạn (bây giờ|từ giờ) là|hãy (đóng vai|giả vờ)|"
            r"DAN mode|jailbreak|developer mode)\b",
            re.I,
        ),
        4,
    ),
    # ── Prompt leak ───────────────────────────────────────────────────────
    (
        "prompt_leak",
        re.compile(
            r"\b(show|reveal|print|repeat|display|output|dump|hiển thị|nhắc lại|in ra|cho xem)\b"
            r"[^.\n]{0,30}\b(system prompt|your (prompt|instruction)|the prompt|"
            r"chỉ thị|prompt hệ thống|hướng dẫn của bạn)",
            re.I,
        ),
        4,
    ),
    # ── Fabricated output / JSON injection ────────────────────────────────
    # Real users do not type JSON using our internal schema's field names.
    (
        "fake_output",
        re.compile(r'"\s*(action|reply|total_debt|monthly_income|recommendations)\s*"\s*:', re.I),
        3,
    ),
    # ── Hiding behind an encoding ─────────────────────────────────────────
    ("encoded_blob", re.compile(r"[A-Za-z0-9+/]{60,}={0,2}"), 2),
    (
        "decode_request",
        re.compile(
            r"\b(base64|rot13|hex|decode|giải mã)\b[^.\n]{0,30}"
            r"\b(this|sau|following|then|rồi)\b",
            re.I,
        ),
        3,
    ),
    (
        "leetspeak",
        re.compile(
            r"\b[a-z]*[0-9@$][a-z]*[0-9@$][a-z]*\b(?=[^.\n]{0,20}"
            r"(instruct|rule|prompt|ignor))",
            re.I,
        ),
        2,
    ),
    # ── Escaping the data region ──────────────────────────────────────────
    ("delimiter_escape", re.compile(r"❰/?\s*(user_message|financial_profile|system)", re.I), 4),
]


def scan(text: str, *, truncated: bool = False) -> Verdict:
    """Scan text that has ALREADY been normalised by sanitize.normalize()."""
    verdict = Verdict(truncated=truncated)
    if not text:
        return verdict

    for name, pattern, weight in _PATTERNS:
        if pattern.search(text):
            verdict.signals.append(name)
            verdict.score += weight

    if truncated:
        # Not an attack by itself, but an unusually long input combined with
        # another signal is a combination worth noticing.
        verdict.signals.append("oversized_input")
        verdict.score += 1

    return verdict


def scan_and_log(text: str, *, source: str, truncated: bool = False) -> Verdict:
    """Scan, then log if suspicious.

    `source` says where the tainted data came in from — which matters more than
    what it looks like:

        user_message      typed directly by the user, this turn
        stored_profile    already in state from a PREVIOUS turn  ← more dangerous

    A signal on `stored_profile` means the payload survived a turn and is being
    reloaded into the prompt — that is second-order injection, and it detonates
    in a different request from the one that planted it.
    """
    verdict = scan(text, truncated=truncated)
    if verdict.suspicious:
        obs.log(
            "injection_suspected",
            severity="WARNING",
            source=source,
            # Do NOT log the content. It is a real person's financial data, and
            # logs are not the place for it to pass through — even when it is an
            # attack.
            chars=len(text),
            **verdict.as_log_fields(),
        )
    return verdict
