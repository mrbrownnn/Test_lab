"""Orchestrator: one conversation turn, end to end. No framework.

    step 0  sanitise + fence untrusted input
    step 1  router      ── 1 model call ──► decide what to do
    step 2  record facts, cross-checked against what the user actually wrote
    step 3  plan        (deterministic, reasoning layers 1-3)
    step 4+ analysts    ── up to 3 model calls ──► budget / savings / debt
            reflection  (deterministic) → patch or replan once
            reasoning   (deterministic, layers 4-7)
            respond     ── 1 model call ──► phrase it, verified afterwards

Every model call costs tokens and time, and one turn runs for tens of seconds.
That is why timeouts, deadlines, cost logging and graceful shutdown are load
bearing here rather than decorative.

Every turn emits a sequence of `agent_step` + `llm_call` lines sharing one
`request_id`. That sequence is the only view into what a 200 actually did.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Sequence
from typing import Any, Literal, TypeVar, cast

from pydantic import BaseModel, ValidationError

from coach_core import obs, reasoning
from coach_core import security as sec
from coach_core.llm import LLMError, get_client
from coach_core.settings import settings

from . import conversation as conv
from . import crosscheck, money, reflection, slots, summary
from .profile import get_session, update_profile
from .prompts import (
    BUDGET_SYSTEM,
    DEBT_SYSTEM,
    RESPONSE_SYSTEM,
    ROUTER_SYSTEM,
    SAVINGS_SYSTEM,
)
from .schemas import BudgetAnalysis, DebtReduction, RouterDecision, SavingsStrategy

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.MULTILINE)

# Same value set as RouterDecision.action — declared once so reassigning
# `decision.action` does not break static type checking.
Action = Literal["update_profile", "budget", "savings", "debt", "full", "reply"]

# Carries the schema type from the argument through to the return value, which
# is what keeps `decision.action` statically typed instead of degrading to a
# generic BaseModel.
SchemaT = TypeVar("SchemaT", bound=BaseModel)

ANALYSTS = {
    "budget": (BUDGET_SYSTEM, BudgetAnalysis),
    "savings": (SAVINGS_SYSTEM, SavingsStrategy),
    "debt": (DEBT_SYSTEM, DebtReduction),
}


def _expenses_as_items(expenses: dict | None) -> list[dict[str, Any]]:
    """Turn ``{"Nhà": 2_400_000}`` into ``[{"name": "Nhà", "amount": 2400000}]``.

    The cross-checker works on lists of items because that is the shape debts
    already have; expenses arrive as a mapping and are adapted here rather than
    giving the checker two code paths to keep in agreement.
    """
    if not expenses:
        return []
    return [
        {"name": str(name), "amount": float(amount)}
        for name, amount in expenses.items()
        if isinstance(amount, (int, float))
    ]


def _items_as_expenses(items: list[dict[str, Any]]) -> dict | None:
    """Inverse of :func:`_expenses_as_items`."""
    if not items:
        return None
    return {item["name"]: item["amount"] for item in items}


def _parse_json(text: str, model: type[SchemaT]) -> SchemaT | None:
    """Force the model's text onto a pydantic schema.

    Strips ``` fences before parsing: a model told to "return JSON only" still
    wraps it in a markdown block all the time. A prompt is a request, not a
    constraint.

    Args:
        text: The model's raw output, possibly containing markdown fences.
        model: The pydantic class used for validation.

    Returns:
        A validated instance, or None if it could not be parsed or did not match
        the schema. This is also the JSON-injection barrier: pydantic drops
        unknown fields.
    """
    cleaned = _FENCE.sub("", text or "").strip()
    try:
        return model.model_validate(json.loads(cleaned))
    except (json.JSONDecodeError, ValidationError):
        return None


def _context_block(session: dict, include: list[str], nonce: str) -> str:
    """Join the profile and earlier step results into a text block for the next analyst.

    The three analysts never call each other. They only re-read what an earlier
    step wrote into the session — the entire "memory" of the system is here.

    THIS IS THE SECOND-ORDER INJECTION PATH

    `profile` is NOT clean data. `profile["debts"][i]["name"]` is an arbitrary
    string the model extracted from what the user said (see profile.py), and it
    is dumped verbatim into all 3 analyst prompts here. A payload planted on turn
    1 detonates on turn 5 — a different request, a different request_id.

    So the profile goes through the same pipeline as a raw message: scan, then
    fence. Earlier step results (`budget`, `savings`) have already been forced
    onto a pydantic schema so they are much safer, but they stay inside the fence
    for consistency.
    """
    profile_json = json.dumps(session["profile"], ensure_ascii=False, indent=2)

    # Scan the STRING VALUES, not the JSON rendering: the JSON contains our own
    # field names ("monthly_income", "debts") and would match the "fake JSON"
    # pattern on EVERY request.
    user_supplied = "\n".join(sec.string_values(session["profile"]))
    if user_supplied:
        sec.scan_and_log(sec.normalize(user_supplied), source="stored_profile")

    blocks = [sec.wrap("financial_profile", sec.neutralize_tags(profile_json), nonce)]
    for key in include:
        value = session.get(key)
        if value:  # only add it when PRESENT — "BUDGET: null" in a prompt is worse
            body = json.dumps(value, ensure_ascii=False, indent=2)
            blocks.append(sec.wrap(f"prior_analysis_{key}", sec.neutralize_tags(body), nonce))
    return "\n\n".join(blocks)


async def _run_analyst(session: dict, kind: str, step: int, nonce: str) -> tuple[str, dict | None]:
    """Run one analyst. Returns (status, validated result)."""
    system, schema = ANALYSTS[kind]
    prior = {"budget": [], "savings": ["budget"], "debt": ["budget", "savings"]}[kind]
    started = time.perf_counter()

    try:
        result = await get_client().complete(
            system=system, user=_context_block(session, prior, nonce), json_mode=True
        )
    except LLMError as err:
        obs.record_step(
            step=step,
            name=kind,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            status="llm_error",
            detail={"error": str(err)[:200]},
        )
        return "llm_error", None

    parsed = _parse_json(result.text, schema)
    status = "ok" if parsed else "schema_invalid"
    obs.record_step(
        step=step,
        name=kind,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        status=status,
        detail={"chars": len(result.text or ""), "finish_reason": result.finish_reason},
    )
    if parsed is None:
        return status, None

    payload = parsed.model_dump()

    # An analyst legitimately COMPUTES new numbers, so this cannot demand that
    # every figure appear in the input. What it can catch is an order-of-magnitude
    # break: a monthly payment larger than anything the user has ever mentioned
    # did not come from their situation. Unlike router extraction there is no
    # authoritative second reading to substitute, so this only flags — and the
    # flag becomes a caveat the user actually sees, rather than a log line nobody
    # reads.
    texts, amounts = _source_material(session)
    flags = crosscheck.check_analyst_amounts(payload, texts, amounts)
    if not flags.ok:
        obs.record_step(
            step=step,
            name=f"{kind}_crosscheck",
            duration_ms=0.0,
            status="flagged",
            detail=flags.as_log_fields(),
        )
        session.setdefault("_crosscheck_flags", []).extend(d.field_path for d in flags.flagged)

    session[kind] = payload
    return "ok", payload


def _source_material(session: dict) -> tuple[list[str], list[float]]:
    """Everything an analyst could legitimately have derived a number from.

    Returns:
        ``(texts, amounts)`` — the user's own messages, and the amounts already
        stored in the profile as numbers.

    Note:
        Assistant turns are excluded on purpose. They contain numbers this system
        produced, so including them would let a wrong figure from turn 3 serve as
        its own justification on turn 4 — the check would stop detecting exactly
        the drift it exists to detect.
    """
    profile = session.get("profile") or {}
    texts = [
        str(msg.get("content", ""))
        for msg in (session.get("history") or [])
        if msg.get("role") == "user"
    ]
    amounts: list[float] = []
    for value in (profile.get("monthly_income"), profile.get("savings_goal")):
        if value:
            amounts.append(float(value))
    for debt in profile.get("debts") or []:
        if debt.get("amount"):
            amounts.append(float(debt["amount"]))
    amounts.extend(
        float(a) for a in (profile.get("expenses") or {}).values() if isinstance(a, (int, float))
    )
    return texts, amounts


async def _run_tool_chain(
    session: dict, tools_to_run: Sequence[str], steps: list, nonce: str, from_step: int
) -> list[str]:
    """Run a sequence of tools in exactly the order the planner gave.

    This is the "multi-tool chaining" part: one chat turn can call several tools
    back to back instead of stopping after the first. Each tool can read the
    previous tool's result through ``session`` (see ``_context_block``).

    Args:
        session: The session dict.
        tools_to_run: Tool names, in the order they should run.
        steps: The step log, APPENDED to in place.
        nonce: This turn's fence.
        from_step: The starting step number, so log step numbers do not collide.

    Returns:
        A list of summary blocks, one per tool that ran successfully.
    """
    summary_parts: list[str] = []

    already_run = {s.get("name") for s in steps}

    # max_analysis_calls caps MODEL CALLS, not step numbers. The router has already spent
    # one, so the analysts share what is left.
    #
    # Comparing the step INDEX against it was a real bug: with analysts numbered
    # 3, 4, 5 and a budget of 4, a "full" analysis silently dropped its third
    # analyst as `skipped_max_steps` on every single turn. Nothing failed, the
    # answer was simply missing a third of itself.
    spent = 1 + sum(
        1 for s in steps if s.get("name") in ANALYSTS and s.get("status") != "skipped_max_steps"
    )

    for index, kind in enumerate([k for k in tools_to_run if k in ANALYSTS], start=from_step):
        if kind in already_run:
            continue  # planner queued a duplicate — rerunning pays twice for one result
        already_run.add(kind)
        if spent >= settings().max_analysis_calls:
            steps.append({"name": kind, "status": "skipped_max_steps"})
            break
        spent += 1
        status, payload = await _run_analyst(session, kind, step=index, nonce=nonce)
        steps.append({"name": kind, "status": status})
        if status == "ok":
            part = summary.summarize(kind, payload, session["profile"])
            if part:
                summary_parts.append(part)

    return summary_parts


def _compose_reply(
    router_reply: str, summary_parts: list[str], follow_up_question: str = ""
) -> str:
    """Join the router's lead-in with the analysis results.

    Args:
        router_reply: The ``reply`` field the model produced BEFORE the analysts ran.
        summary_parts: Summary blocks built from validated results.

    Returns:
        The final answer for the user.

    Note:
        If there are results and the lead-in is a QUESTION, drop the lead-in. The
        router wrote it before it knew anything, so it usually asks for exactly
        what the analyst just computed — asking the user for something you just
        answered is the most irritating failure mode there is.
    """
    lead = (router_reply or "").strip()
    if not summary_parts:
        return lead or "Xong rồi nhé."
    if lead.endswith("?"):
        lead = ""
    return "\n\n".join(p for p in [lead, *summary_parts, follow_up_question] if p)


# Which advisory stage each analyst's output belongs under. The reasoning layer
# lays the plan out in stages; this is how the tool results get filed into them.
_TOOL_STAGE = {"budget": "cash_flow", "savings": "savings", "debt": "debt"}


def _stage_notes(session: dict, tools_run: list[str]) -> dict[str, str]:
    """Re-render each analyst's validated result and file it under its stage.

    Rebuilt from the session rather than threaded through the call chain: the
    payloads are already stored, ``summary.summarize`` is pure, and recomputing
    costs nothing next to the model call that produced them.
    """
    notes: dict[str, str] = {}
    for kind in tools_run:
        text = summary.summarize(kind, session.get(kind), session["profile"])
        if text:
            notes[_TOOL_STAGE.get(kind, kind)] = text
    return notes


async def _write_answer(report, nonce: str, steps: list) -> str | None:
    """Layer 8 — have the model phrase the finished advice.

    Args:
        report: The reviewed AdvisoryReport. Its numbers are already final.
        nonce: This turn's fence. The report embeds analyst text, which came from
            a model, which read user-controlled strings — so it is fenced like any
            other untrusted content.
        steps: The step log, APPENDED to in place.

    Returns:
        The rewritten answer, or None when the model failed, said nothing, or
        broke any of the checks in :meth:`AdvisoryReport.verify_rewrite`. The
        caller falls back to ``report.render()``, which is always correct — so a
        rejected rewrite costs a little latency, never accuracy.

    Note:
        Checking is what makes "the model must not change the numbers" a rule
        rather than a request. A model cannot be instructed into arithmetic
        honesty; it can only be checked afterwards.

        The check is on (label, amount) PAIRS, plus invented amounts and negated
        recommendations. Checking the set of amounts alone — an earlier version —
        passes a rewrite that swaps two of them, which keeps every number and
        reverses the advice.
    """
    payload = json.dumps(report.to_payload(), ensure_ascii=False, indent=2)
    block = sec.wrap("reasoning_report", sec.neutralize_tags(payload), nonce)
    started = time.perf_counter()

    try:
        result = await get_client().complete(system=RESPONSE_SYSTEM, user=block, json_mode=False)
    except LLMError as err:
        obs.record_step(
            step=settings().max_analysis_calls + 2,
            name="respond",
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            status="llm_error",
            detail={"error": str(err)[:200]},
        )
        steps.append({"name": "respond", "status": "llm_error"})
        return None

    text = (result.text or "").strip()
    problems = report.verify_rewrite(text)
    status = "ok" if not problems else ("empty" if problems == ["empty"] else "numbers_changed")

    obs.record_step(
        step=settings().max_analysis_calls + 2,
        name="respond",
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        status=status,
        # Failure CODES, not the amounts they refer to — every one of those is
        # the user's money. "amount_relabelled" is enough to investigate with.
        detail={
            "chars": len(text),
            "problems": [p.split(":", 1)[0] for p in problems],
            "problem_count": len(problems),
            "finish_reason": result.finish_reason,
        },
    )
    steps.append({"name": "respond", "status": status})
    return text if status == "ok" else None


async def _replan(
    context_parts: list[str], hint: str, nonce: str, session: dict, steps: list
) -> list[str]:
    """Call the planner ONE more time, with the reason the last round fell short.

    Args:
        context_parts: The context blocks already built this turn, reused as is.
        hint: The reflection note — specifically what is missing and what to do.
        nonce: This turn's fence.
        session: The session dict.
        steps: The step log, APPENDED to in place.

    Returns:
        Summary blocks if this round managed to run a tool, empty if it still did not.

    Why only ONCE:
        Every round is one more model call. Without a cap, a single vague sentence
        can pull in an unbounded number of rounds, and the bill scales with how
        vague the user is — something we do not control. One round fixes the most
        common failure (the model asking back instead of extracting); two or more
        is a sign of a bad prompt, not of an unlucky model.
    """
    reminder = sec.wrap("reflection_feedback", hint, nonce)
    try:
        raw = await get_client().complete(
            system=ROUTER_SYSTEM, user="\n\n".join([*context_parts, reminder]), json_mode=True
        )
    except LLMError:
        return []

    replanned = _parse_json(raw.text, RouterDecision)
    if replanned is None:
        steps.append({"name": "replan", "status": "schema_invalid"})
        return []

    tools_to_run = (
        list(replanned.plan.tools)
        if (replanned.plan and replanned.plan.tools)
        else (
            ["budget", "savings", "debt"]
            if replanned.action == "full"
            else [replanned.action]
            if replanned.action in ANALYSTS
            else []
        )
    )
    steps.append({"name": "replan", "status": "ok", "tools": tools_to_run})
    if not tools_to_run:
        return []
    return await _run_tool_chain(
        session, tools_to_run, steps, nonce, from_step=settings().max_analysis_calls
    )


def _keep_intent(
    decision: RouterDecision, session: dict, message: str
) -> tuple[Action, str | None]:
    """Decide the final action, taking an in-flight intent into account.

    Args:
        decision: What the router just returned.
        session: The session dict, for reading the previous intent.
        message: The user's cleaned message.

    Returns:
        ``(action, reason)``. A non-None ``reason`` means the backend overrode the
        model's decision, and its value says why.

    Why this layer is needed even though the prompt already says so:
        A prompt is a request, not a constraint — the same sentence as in
        ``_parse_json``, and it holds here too. The model still routinely returns
        ``action="reply"`` for the word "ok", and the result is a chatbot asking
        "bạn cần hỗ trợ gì?" in the middle of a conversation. That failure raises
        no exception, fails no schema test, and the user sees it immediately.

        So there are two layers: the prompt teaches the model to behave, and this
        layer catches it when it does not.
    """
    # A thank you: keep "reply". Do not reset the conversation (the intent stays
    # in the session), but do not re-run the analysts either — the user is
    # wrapping up, not asking for more.
    if conv.is_acknowledgement(message):
        return "reply", "acknowledgement"

    previous_intent = conv.current_intent(session)
    if not previous_intent:
        return decision.action, None  # type: ignore[return-value]

    # Only step in when the model is about to fall back to small talk.
    if decision.action != "reply":
        return decision.action, None

    if conv.is_follow_up(message) or decision.follow_up:
        return cast(Action, previous_intent), "follow_up"
    if decision.confidence < settings().router_min_confidence:
        return cast(Action, previous_intent), "low_confidence"
    return decision.action, None


async def run_turn(
    session_id: str,
    message: str,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one complete conversation turn.

    Args:
        session_id: Identifier for this conversation, used for logging and as the
            fallback lookup key.
        message: The user's raw message — UNTRUSTED data, cleaned and fenced in
            step 0 before it reaches any prompt.
        session: The conversation state to operate on, MUTATED IN PLACE. The
            caller owns loading and persisting it.

            Passing it in is what lets the same orchestrator run against an
            in-memory dict in tests and against Postgres in production, with no
            branch here and no database import in the domain core. Omitted, it
            falls back to the process-local store — which is fine for a single
            process and loses everything on restart, so services always pass it.

    Returns:
        A dict with ``reply``, ``steps``, ``session_id`` and ``cards``. ``steps``
        is the per-step log for the UI; ``cards`` is the current state of the 4
        data regions.

        A failed model call does NOT raise out of this function — it returns an
        apologetic reply plus ``steps`` containing ``status="llm_error"``, so
        ``/chat`` stays a 200 and the user still gets a decent answer.
    """
    if session is None:
        session = get_session(session_id)
    session.setdefault("profile", {})
    session.setdefault("history", [])
    steps: list[dict[str, Any]] = []

    # ── Step 0: handle untrusted data ─────────────────────────────────────
    # A FRESH nonce per turn: the attacker cannot guess the closing string, and
    # cannot reuse a nonce learned on an earlier turn either.
    nonce = sec.new_nonce()
    cleaned, truncated = sec.clean(message, limit=settings().max_input_chars)
    sec.scan_and_log(cleaned, source="user_message", truncated=truncated)

    # Build the context BEFORE writing the new message into the history — without
    # that, the current sentence appears twice in the prompt: once in the history
    # and once in <user_message>. The model reads the repetition and easily takes
    # it for emphasis.
    history_block = conv.render(session, nonce)
    previous_intent = conv.current_intent(session)

    # ── Step 1: router ────────────────────────────────────────────────────
    started = time.perf_counter()
    context_parts = [_context_block(session, [], nonce)]
    if history_block:
        context_parts.append(history_block)
    if previous_intent:
        # Include the collection status: the model needs to know what is still
        # missing so it asks for THAT, and when there is enough to stop asking
        # and just run.
        slot_status = slots.describe_missing(previous_intent, session["profile"]) or previous_intent
        context_parts.append(sec.wrap("active_intent", slot_status, nonce))
    context_parts.append(sec.wrap("user_message", cleaned, nonce))

    try:
        raw = await get_client().complete(
            system=ROUTER_SYSTEM, user="\n\n".join(context_parts), json_mode=True
        )
    except LLMError as err:
        obs.record_step(
            step=1,
            name="router",
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            status="llm_error",
            detail={"error": str(err)[:200]},
        )
        return {
            "reply": "Xin lỗi, hiện chưa gọi được model. Thử lại sau ít phút nhé.",
            "steps": [{"name": "router", "status": "llm_error"}],
            "session_id": session_id,
        }

    decision = _parse_json(raw.text, RouterDecision)
    if decision is None:
        obs.record_step(
            step=1,
            name="router",
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            status="schema_invalid",
            detail={"action": None},
        )
        return {
            "reply": "Mình chưa hiểu ý bạn, nói lại giúp mình được không?",
            "steps": [{"name": "router", "status": "schema_invalid"}],
            "session_id": session_id,
        }

    # Backstop: the model still likes answering "reply" to the word "ok".
    action, override_reason = _keep_intent(decision, session, cleaned)
    decision.action = action

    obs.record_step(
        step=1,
        name="router",
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        status="ok",
        # Do NOT log the message or the history — that is financial data.
        detail={
            "action": action,
            "confidence": decision.confidence,
            "prev_intent": previous_intent,
            "intent_kept": override_reason,
        },
    )

    steps.append(
        {
            "name": "router",
            "status": "ok",
            "action": action,
            **({"intent_kept": override_reason} if override_reason else {}),
        }
    )
    reply = decision.reply or ""
    summary_parts: list[str] = []

    # ── Step 2: record the facts, WHATEVER the action is ──────────────────
    # Extracting entities and choosing an action are two independent jobs. The
    # sentence "tôi muốn tiết kiệm 100 triệu" is both a request for a plan and a
    # goal — only writing the profile when action=="update_profile" throws that
    # number away, and the user has to state it again.
    #
    # Cross-check magnitudes before writing anything. The model reads "10 triệu"
    # and returns 10, or 400 having silently converted to USD. All three are
    # valid JSON, all three pass pydantic, and only one is right — so every
    # extracted amount is compared against a second, independent reading of the
    # user's ACTUAL sentence. See agent/crosscheck.py for why determinism
    # downstream does not make this optional.
    extracted, x_scalar = crosscheck.check_extracted(
        {"monthly_income": decision.monthly_income, "savings_goal": decision.savings_goal},
        message,
    )
    income = extracted["monthly_income"]
    savings_goal = extracted["savings_goal"]

    # Debts and expenses are lists: a sentence can carry several amounts, so each
    # item matches against the nearest amount rather than the first one.
    checked_debts, x_debts = crosscheck.check_itemised(
        decision.add_debts, "amount", message, prefix="debts"
    )
    checked_expense_items, x_expenses = crosscheck.check_itemised(
        _expenses_as_items(decision.expenses), "amount", message, prefix="expenses"
    )
    checked_expenses = _items_as_expenses(checked_expense_items)
    turn_crosscheck = crosscheck.merge(x_scalar, x_debts, x_expenses)

    if not turn_crosscheck.ok:
        obs.record_step(
            step=2,
            name="crosscheck",
            duration_ms=0.0,
            status="corrected",
            detail=turn_crosscheck.as_log_fields(),
        )

    has_facts = any(
        x is not None
        for x in (
            income,
            decision.dependants,
            savings_goal,
            decision.goal_months,
            decision.expenses,
            decision.add_debts,
            decision.remove_debts,
        )
    )

    # The order here is the priority order for inferring a workflow: saying
    # "tiết kiệm 1 tỷ" means the savings goal outranks an expense mentioned in
    # passing.
    filled_slots = [
        name
        for name, present in (
            ("savings_goal", savings_goal is not None),
            ("goal_months", decision.goal_months is not None),
            ("debts", bool(decision.add_debts)),
            ("expenses", bool(decision.expenses)),
            ("monthly_income", income is not None),
        )
        if present
    ]

    if has_facts:
        changes = update_profile(
            session["profile"],
            monthly_income=income,
            dependants=decision.dependants,
            savings_goal=savings_goal,
            goal_months=decision.goal_months,
            # The cross-checked values, not the model's raw ones. Writing the raw
            # ones here would put a wrong magnitude into storage, where it is
            # reloaded on every later turn and is no longer traceable to the
            # sentence that would have disproved it.
            expenses=checked_expenses,
            add_debts=checked_debts,
            remove_debts=decision.remove_debts,
        )
        # `changes` carries VALUES (e.g. "income=8.000.000đ") because it is
        # returned to the user themselves in `steps` — it is their data, showing
        # it back is right. The LOG is different: logs get copied to other
        # systems, kept for months, and read by more people than the database.
        # Keep only the FIELD NAMES.
        obs.record_step(
            step=2,
            name="update_profile",
            duration_ms=0.0,
            status="ok",
            detail={"changed": [c.split("=")[0] for c in changes]},
        )
        steps.append({"name": "update_profile", "status": "ok", "changes": changes})

    # ── Step 3: PLAN — reasoning Layers 1-3, before anything runs ─────────
    # The router's ExecutionPlan is a proposal from something that is usually
    # right. The deterministic planner checks it against what is actually on file
    # and has the last word: it will not ask for data we already hold, and it will
    # not stop before creating value.
    llm_plan = decision.plan
    asking_user = bool(llm_plan and llm_plan.next == "ask_user")
    llm_tools = (
        list(llm_plan.tools)
        if llm_plan and llm_plan.next == "call_tools" and llm_plan.tools
        else None
    )

    resumed_intent: str | None = None
    if override_reason == "acknowledgement":
        # A thank-you closes the turn. No goal means nothing is planned and
        # nothing runs — re-running an analysis here is 4 model calls to answer
        # somebody who is leaving.
        goal = None
    elif action in ANALYSTS or action == "full":
        goal = action
    elif has_facts and not asking_user:
        # RESUME: the user just supplied the last thing we asked for. Stopping at
        # "đã cập nhật thông tin" forces them to type another message restating
        # the original request — the bot asks for something, gets it, then
        # forgets why it asked.
        goal = conv.current_intent(session)
        resumed_intent = goal
    else:
        goal = None

    planning = reasoning.plan_turn(session, goal, llm_tools=llm_tools, llm_wants_to_ask=asking_user)
    obs.record_step(
        step=3, name="planner", duration_ms=0.0, status="ok", detail=planning.as_log_fields()
    )
    steps.append(
        {
            "name": "planner",
            "status": "ok",
            "decision": planning.plan.decision,
            "tools": list(planning.plan.tools),
            **(
                {"missing": list(planning.plan.missing_required)}
                if planning.plan.missing_required
                else {}
            ),
        }
    )

    tools_to_run = list(planning.plan.tools)
    if tools_to_run and resumed_intent:
        steps.append({"name": "resume", "status": "ok", "intent": resumed_intent})
    if tools_to_run:
        summary_parts.extend(
            await _run_tool_chain(session, tools_to_run, steps, nonce, from_step=4)
        )

    # ── REFLECTION: actually finished, or only feels finished? ────────────
    # Checked in code, without a model call: cheaper, deterministic, and it does
    # not let the model grade its own homework. See reflection.py.
    unlocked = slots.workflow_unlocked_by(filled_slots, session["profile"])
    review = reflection.check(
        intent=conv.current_intent(session) or (action if action in ANALYSTS else None),
        steps=steps,
        profile=session["profile"],
        reply=reply,
        has_summary=bool(summary_parts),
        # The DETERMINISTIC planner's decision, not the model's proposal. When the
        # planner blocked on a missing required slot, asking is the executed plan,
        # and judging the turn as if it had chosen to answer is judging something
        # that never happened.
        asking_user=planning.plan.should_ask or asking_user,
        unlocked_workflow=unlocked,
        money_in_message=money.parse_money(message) is not None,
    )
    if not review.passed:
        steps.append({"name": "reflection", "status": "incomplete", "reason": review.reason})
        obs.record_step(
            step=settings().max_analysis_calls,
            name="reflection",
            duration_ms=0.0,
            status="incomplete",
            detail={"reason": review.reason},
        )

        # Patch it up with the data already at hand, WITHOUT another model call:
        # what is missing is always "run the remaining tool", and slots already
        # knows which one.
        fallback = conv.current_intent(session) or unlocked
        if (
            review.reason in ("workflow_incomplete", "asked_known_info", "enough_data_not_used")
            and fallback
        ):
            already_run = {s.get("name") for s in steps}
            remaining = [
                t
                for t in (["budget", "savings", "debt"] if fallback == "full" else [fallback])
                if t not in already_run
            ]
            if remaining:
                summary_parts.extend(
                    await _run_tool_chain(
                        session, remaining, steps, nonce, from_step=settings().max_analysis_calls
                    )
                )

        # No deterministic patch available (we do not know which tool to run) →
        # BACK TO THE PLANNER, exactly once, carrying the reason it just failed.
        # This is the loop the spec describes: Planner → tool → Reflection →
        # not done → Planner. Capped at one round so a chat turn can never become
        # an infinite money-burning loop.
        #
        # ONLY replan for the two "user gave data and got nothing back" reasons.
        # Widening it to every reason means an ordinary statement ("thu nhập 8
        # triệu" → "đã ghi nhận") costs an extra model call too, and that answer
        # was not wrong in the first place.
        #
        # Do NOT gate on `asking_user`: for these two reasons, the planner
        # choosing to ask for more IS the symptom to fix, not a reason to skip.
        # Never replan when the planner blocked on a missing REQUIRED slot: the
        # second planning pass sees the same empty field and reaches the same
        # conclusion. That is a model call bought to be told what we already knew.
        elif review.reason in ("repeated_user_input", "enough_data_not_used") and (
            not summary_parts and not planning.plan.should_ask
        ):
            replanned = await _replan(context_parts, review.hint, nonce, session, steps)
            if replanned:
                summary_parts.extend(replanned)
    else:
        steps.append({"name": "reflection", "status": "ok"})

    # The answer has to CARRY the analysis results. Without this block the service
    # pays for a model call and the result then sits in the right-hand panel while
    # the chat box shows a sentence the router invented before it knew anything.
    # THIS TURN's intent, inferred from the TOOLS THAT RAN rather than from
    # `action`. When the planner is driving, action is often "update_profile"
    # while the tool that actually ran is savings/budget — recording by action
    # makes the intent None and leaves the next turn's "tiếp đi" nothing to
    # attach to.
    # Count FAILED tools too: the user still wants that topic, and if they say
    # "tiếp đi" next turn we have to retry it rather than forget it.
    tools_run = [s["name"] for s in steps if s.get("name") in ANALYSTS]
    if planning.plan.goal:
        # The planner's goal, not a headcount of tools. A "full" review of someone
        # with no debts legitimately runs two analysts instead of three, and
        # counting them would file the turn under "budget" — so next turn's
        # "tiếp đi" would come back with a spending breakdown instead of the full
        # picture they asked for.
        turn_intent = planning.plan.goal
    elif tools_run:
        turn_intent = tools_run[0]
    else:
        turn_intent = action

    # ── Reasoning Layers 4-7, then Layer 8 ───────────────────────────────
    # Only when a tool actually ran. Without analysis there is nothing to reason
    # over, and building a seven-section advisory around a greeting would be
    # padding the user has to read past.
    advisory = ""
    if tools_run:
        thinking = reasoning.conclude_turn(
            session,
            planning.plan,
            # For DRIFT DETECTION only — phase 2 recomputes the rules against
            # the facts as they are now. Passing these as the findings to use
            # was the bug: fresh facts, stale conclusions.
            prior_findings=planning.findings,
            stage_notes=_stage_notes(session, tools_run),
        )

        # An analyst amount that could not be reconciled with anything the user
        # said becomes a caveat in the answer, not just a log line. The user is
        # the only one positioned to say "no, my debt is 500 million".
        unverified = session.pop("_crosscheck_flags", [])
        if unverified:
            thinking.report.confidence = "medium"
            thinking.report.caveats.append(
                "Một vài con số mình tính ra chưa khớp với thông tin bạn đã cung "
                "cấp, bạn kiểm tra lại giúp mình nhé."
            )

        review_status = "ok" if thinking.review.passed else "review_failed"
        obs.record_step(
            step=settings().max_analysis_calls + 1,
            name="reasoning",
            duration_ms=0.0,
            status=review_status,
            detail={**thinking.as_log_fields(), "unverified_amounts": len(unverified)},
        )
        steps.append(
            {
                "name": "reasoning",
                "status": review_status,
                **({"failed": thinking.review.failed} if not thinking.review.passed else {}),
                **({"confidence": thinking.report.confidence} if thinking.degraded else {}),
            }
        )

        if thinking.has_advice:
            # The deterministic rendering is the reference answer. Layer 8 only
            # replaces it when the rewrite survives verify_rewrite().
            advisory = thinking.report.render()
            written = await _write_answer(thinking.report, nonce, steps)
            if written:
                advisory = written

    if advisory:
        final_reply = advisory
    else:
        # PROGRESSIVE ANSWER: once there are results, invite more detail at the END
        # instead of asking instead of answering. "Here is the plan + to tune it,
        # tell me X" is far more useful than "tell me X first" followed by silence.
        follow_up_question = ""
        if summary_parts:
            follow_up_question = slots.optimization_question(turn_intent, session["profile"])
        final_reply = _compose_reply(reply, summary_parts, follow_up_question)

    # ── Final step: commit session state for the next turn ────────────────
    # Write the history after everything has run, and store the user's ORIGINAL
    # message rather than the cleaned one — the cleaned form is for matching, and
    # putting it into the history slowly distorts the content turn after turn.
    conv.remember(session, "user", message)
    conv.remember(session, "assistant", final_reply)
    conv.remember_intent(session, turn_intent)
    conv.touch(session)

    return {
        "reply": final_reply,
        "steps": steps,
        "session_id": session_id,
        "intent": conv.current_intent(session),
        "cards": {
            "profile": session["profile"],
            "budget": session.get("budget"),
            "savings": session.get("savings"),
            "debt": session.get("debt"),
        },
    }
