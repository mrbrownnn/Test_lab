"""Self-check the answer before sending it — DO NOT EDIT.

Reflection answers exactly one question: **are we actually done, or does it only
feel done?** If not, the orchestrator goes back to the planner instead of
sending.

WHY THIS IS CODE AND NOT A MODEL CALL

The common approach is to ask the model "is this answer good?". Three problems:

1. Double the cost. Every turn pays for one more call, and every turn needs
   checking.
2. The model grades its own homework. It just wrote "Đã cập nhật thông tin", and
   asked about it, most of the time it says "looks fine".
3. Not deterministic. The same answer, checked twice, gives two verdicts.

The five checks below all compare state against steps — data we already have. No
tokens, no wobble, and testable offline.
"""

from __future__ import annotations

import re

from . import slots

# A sentence that only confirms receipt, carrying no result.
_ACKNOWLEDGEMENT_ONLY = re.compile(
    r"^\s*(đã\s+(cập nhật|ghi nhận|lưu|nhận)"
    r"|cảm ơn[^.]{0,40}(đã\s+)?(chia sẻ|cung cấp|cho biết)"
    r"|mình\s+đã\s+ghi|tôi\s+đã\s+ghi)",
    re.I,
)

# A promise with no action behind it.
_EMPTY_PROMISE = re.compile(
    r"(tôi|mình)\s+sẽ\s+(giúp|lập|phân tích|tính|xem|dùng|hỗ trợ)"
    r"|để\s+(tôi|mình)\s+(phân tích|tính|xem|lập)",
    re.I,
)

_ANALYSIS_TOOLS = frozenset({"budget", "savings", "debt"})


class ReflectionResult:
    """The outcome of one self-check.

    Attributes:
        passed: True if the answer is allowed to be sent.
        reason: A short error code, used in logs and to prompt the planner on the
            next round.
        hint: A sentence telling the planner what to do next.
    """

    def __init__(self, passed: bool, reason: str = "", hint: str = ""):
        self.passed = passed
        self.reason = reason
        self.hint = hint

    def __repr__(self) -> str:  # pragma: no cover - debugging only
        return f"ReflectionResult(passed={self.passed}, reason={self.reason!r})"


PASSED = ReflectionResult(True)


def check(
    *,
    intent: str | None,
    steps: list[dict],
    profile: dict,
    reply: str,
    has_summary: bool,
    asking_user: bool,
    unlocked_workflow: str = "",
    money_in_message: bool = False,
) -> ReflectionResult:
    """Decide whether this turn is finished.

    Args:
        intent: The active workflow, None for plain conversation.
        steps: The log of steps run during this turn.
        profile: The financial profile after any updates.
        reply: The answer we intend to send.
        has_summary: Whether an analyst result was successfully summarised.
        asking_user: Whether the planner deliberately asked for more data.
        unlocked_workflow: The workflow the incoming facts unlocked, empty if none.
        money_in_message: Whether the user's original sentence contained an amount.

    Returns:
        A ``ReflectionResult``. ``passed=False`` means do not send — go back to
        the planner.
    """
    already_run = {s.get("name") for s in steps}

    # 0a. The user just gave a FINANCIAL NUMBER and this turn recorded nothing and
    #     ran nothing — it only asked back for what they had just said. This is the
    #     most annoying failure mode, and it does not depend on whether the model
    #     managed to extract anything: we look for the amount in the raw sentence
    #     ourselves.
    if (
        money_in_message
        and not (already_run & _ANALYSIS_TOOLS)
        and "update_profile" not in already_run
    ):
        return ReflectionResult(
            False,
            "repeated_user_input",
            "Người dùng vừa đưa số liệu tài chính. Trích xuất chúng vào hồ sơ "
            "rồi chạy tool, đừng hỏi họ xác nhận lại thứ vừa nói.",
        )

    # 0. Facts arrived that are enough to run a workflow, and nothing was run.
    #    The user says "tôi muốn tiết kiệm 1 tỷ, thu nhập 20 triệu" and gets back
    #    exactly one question — that is broken; they supplied numbers and got
    #    nothing.
    if unlocked_workflow and not (already_run & _ANALYSIS_TOOLS):
        return ReflectionResult(
            False,
            "enough_data_not_used",
            f"Dữ kiện vừa nhận đã đủ chạy {unlocked_workflow}. Chạy đi rồi hãy hỏi thêm.",
        )

    # 1. Asking for more data is a VALID ending — but only when something really
    #    is missing. Asking again for what is already in the profile is the worst
    #    thing a chatbot can do.
    if asking_user:
        if intent and not slots.missing_slots(intent, profile):
            return ReflectionResult(
                False,
                "asked_known_info",
                f"Hồ sơ đã đủ dữ liệu cho {intent}. Chạy tool {intent}, đừng hỏi thêm.",
            )
        return PASSED

    # 2. A workflow is in flight and none of its tools have run.
    if intent and slots.is_ready(intent, profile):
        required = {"budget", "savings", "debt"} if intent == "full" else {intent}
        missing = required - already_run
        if missing:
            return ReflectionResult(
                False,
                "workflow_incomplete",
                f"Đủ dữ liệu nhưng chưa chạy: {', '.join(sorted(missing))}.",
            )

    # 3. The answer is only an acknowledgement, carrying no result.
    if not has_summary and _ACKNOWLEDGEMENT_ONLY.search(reply or ""):
        return ReflectionResult(
            False,
            "acknowledgement_only",
            "Câu trả lời mới chỉ xác nhận đã ghi nhận. Người dùng cần KẾT QUẢ.",
        )

    # 4. Promised without doing.
    if not has_summary and _EMPTY_PROMISE.search(reply or ""):
        return ReflectionResult(
            False,
            "empty_promise",
            "Câu trả lời hứa sẽ làm nhưng không gọi tool nào. Gọi tool đi.",
        )

    # 5. An analysis tool ran but produced no summary — the user sees an empty
    #    sentence while we just paid for that call.
    if (already_run & _ANALYSIS_TOOLS) and not has_summary and not (reply or "").strip():
        return ReflectionResult(False, "empty_result", "Tool đã chạy nhưng không có gì để nói.")

    return PASSED
