"""BLOCK 4 — Observability.   25 points, 5 items (TODO 4.1 → 4.5).

Calls the functions directly in each submodule, NOT through
`ai_finance_coach.observability`: that package wraps these 5 functions in a
tolerant layer so the service still runs while the TODOs are unimplemented, so
going through it would never surface `NotImplementedError` — and every test would
pass by mistake.

No test touches the network.
"""

from __future__ import annotations

import contextlib
import io
import json

import pytest

from conftest import rubric

from ai_finance_coach.observability import access, cost, events, logger, redact


@pytest.fixture(autouse=True)
def clean_usage():
    """Clear the accumulator before and after each test — otherwise one test eats
    another's numbers."""
    logger._accum.clear()
    yield
    logger._accum.clear()


def capture_log(fn, *args, **kwargs) -> list[dict]:
    """Run fn and return the JSON lines it printed to stdout."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*args, **kwargs)
    out = []
    for line in buf.getvalue().splitlines():
        with contextlib.suppress(json.JSONDecodeError):
            out.append(json.loads(line))
    return out


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.1 — shape_of
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
def test_41_not_a_dict():
    assert redact.shape_of(None) == {"present": False}
    assert redact.shape_of("chuỗi") == {"present": False}


@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
def test_41_counts_correctly():
    got = redact.shape_of(
        {"monthly_income": 8000, "expenses": {"Housing": 2400, "Food": 600}, "debts": [{"name": "Car"}]}
    )
    assert got == {"present": True, "has_income": True, "expense_categories": 2, "debt_count": 1}


@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
def test_41_empty_profile():
    got = redact.shape_of({"monthly_income": 0, "expenses": {}, "debts": []})
    assert got["present"] is True
    assert got["has_income"] is False
    assert got["expense_categories"] == 0
    assert got["debt_count"] == 0


@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
def test_41_never_leaks_values():
    """The reason this whole function exists."""
    result = json.dumps(
        redact.shape_of({"monthly_income": 123456, "expenses": {"Housing": 98765}, "debts": []})
    )
    assert "123456" not in result
    assert "98765" not in result


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.2 — estimate_cost
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.2", 5, "estimate_cost đúng công thức, usage rỗng không nổ")
def test_42_empty_usage_returns_zero():
    """The model sometimes reports no token counts. Missing data is normal;
    crashing on missing data is not."""
    assert cost.estimate_cost({}) == 0.0
    assert cost.estimate_cost({"prompt_tokens": None, "completion_tokens": None}) == 0.0


@rubric("4.2", 5, "estimate_cost đúng công thức, usage rỗng không nổ")
def test_42_uses_the_right_formula():
    expected = 1000 / 1000 * cost.PRICE_PER_1K_INPUT + 500 / 1000 * cost.PRICE_PER_1K_OUTPUT
    got = cost.estimate_cost({"prompt_tokens": 1000, "completion_tokens": 500})
    assert got == pytest.approx(expected, abs=1e-9)


@rubric("4.2", 5, "estimate_cost đúng công thức, usage rỗng không nổ")
def test_42_input_and_output_are_priced_differently():
    """Same token count, different price in and out — one shared rate is
    fundamentally wrong."""
    input_only = cost.estimate_cost({"prompt_tokens": 1000, "completion_tokens": 0})
    output_only = cost.estimate_cost({"prompt_tokens": 0, "completion_tokens": 1000})
    assert input_only != output_only


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.3 — record_llm_call
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_logs_every_field():
    lines = capture_log(
        events.record_llm_call,
        provider="gemini", model="gemini-2.5-flash", duration_ms=1203.4,
        prompt_tokens=412, completion_tokens=88, finish_reason="STOP",
    )
    assert len(lines) == 1, "phải in đúng MỘT dòng log"
    d = lines[0]
    assert d["event"] == "llm_call"
    assert d["severity"] == "INFO"
    assert d["prompt_tokens"] == 412
    assert d["completion_tokens"] == 88
    assert d["finish_reason"] == "STOP"
    assert d["duration_ms"] == 1203.4
    assert d["usd_cost"] > 0


@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_errors_are_logged_at_error_severity():
    """A failed call still costs the user time, and the error string is the only
    thing that explains a bad p99."""
    d = capture_log(
        events.record_llm_call,
        provider="openai", model="x", duration_ms=50.0,
        prompt_tokens=0, completion_tokens=0, error="http_429",
    )[0]
    assert d["severity"] == "ERROR"
    assert d["error"] == "http_429"


@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_accumulates_into_the_request_total():
    """4 calls in one turn have to add up; individual lines are not the point."""
    for _ in range(3):
        capture_log(
            events.record_llm_call,
            provider="gemini", model="x", duration_ms=1.0,
            prompt_tokens=100, completion_tokens=50,
        )
    totals = logger.pop_usage()
    assert totals["llm_calls"] == 3, "chưa cộng dồn số lệnh gọi"
    assert totals["tokens"] == 450, "tokens phải là prompt + completion của cả 3 lệnh"
    assert totals["usd_cost"] > 0


@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_does_not_log_the_response_body():
    d = capture_log(
        events.record_llm_call,
        provider="gemini", model="x", duration_ms=1.0,
        prompt_tokens=10, completion_tokens=5, finish_reason="STOP",
    )[0]
    assert "text" not in d and "content" not in d and "reply" not in d


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.4 — record_step
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.4", 5, "record_step: mỗi bước, severity theo status")
def test_44_successful_step():
    d = capture_log(
        events.record_step, step=1, name="router", duration_ms=1210.0,
        status="ok", detail={"action": "full"},
    )[0]
    assert d["event"] == "agent_step"
    assert d["severity"] == "INFO"
    assert d["step"] == 1
    assert d["name"] == "router"
    assert d["action"] == "full", "detail phải được đổ phẳng ra bằng **detail"


@rubric("4.4", 5, "record_step: mỗi bước, severity theo status")
@pytest.mark.parametrize("status", ["schema_invalid", "llm_error"])
def test_44_failed_step_is_a_warning(status):
    """A non-zero schema_invalid rate means the prompt is wrong, not the
    infrastructure — visible only if it rises above INFO."""
    d = capture_log(events.record_step, step=2, name="budget", duration_ms=1.0, status=status)[0]
    assert d["severity"] == "WARNING"
    assert d["status"] == status


@rubric("4.4", 5, "record_step: mỗi bước, severity theo status")
def test_44_works_without_detail():
    d = capture_log(events.record_step, step=3, name="debt", duration_ms=1.0, status="ok")[0]
    assert d["name"] == "debt"


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.5 — log_access
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.5", 5, "log_access nối HTTP với chi phí của tầng AI")
def test_45_carries_the_request_totals():
    logger.add_usage(tokens=5231, usd_cost=0.0041, llm_calls=4)

    d = capture_log(access.log_access, method="POST", path="/chat", status=200, duration_ms=18402.5)[0]

    assert d["event"] == "http_request"
    assert d["severity"] == "INFO"
    assert d["method"] == "POST" and d["path"] == "/chat" and d["status"] == 200
    assert d["tokens"] == 5231
    assert d["llm_calls"] == 4
    assert d["usd_cost"] == pytest.approx(0.0041)


@rubric("4.5", 5, "log_access nối HTTP với chi phí của tầng AI")
@pytest.mark.parametrize(
    "status,severity", [(200, "INFO"), (302, "INFO"), (404, "WARNING"), (503, "ERROR"), (500, "ERROR")]
)
def test_45_severity_follows_status(status, severity):
    d = capture_log(access.log_access, method="GET", path="/x", status=status, duration_ms=1.0)[0]
    assert d["severity"] == severity


@rubric("4.5", 5, "log_access nối HTTP với chi phí của tầng AI")
def test_45_clears_the_counter_after_reading():
    """pop, not get: without clearing, the next request inherits the previous
    request's cost and every later number is wrong."""
    logger.add_usage(tokens=100, usd_cost=0.001, llm_calls=1)
    capture_log(access.log_access, method="GET", path="/a", status=200, duration_ms=1.0)

    d = capture_log(access.log_access, method="GET", path="/b", status=200, duration_ms=1.0)[0]
    assert d["tokens"] == 0 and d["llm_calls"] == 0


# ═══════════════════════════════════════════════════════════════════════════
# End to end — financial data must never leak into the logs
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
async def test_41_a_real_turn_never_leaks_income(monkeypatch):
    """Run one full turn with an income of 123456 and inspect ALL the log output.

    Checks both "123456" and "123,456": `update_profile` formats numbers with
    separators, so searching for the raw string alone misses it — the test would be
    green while the data still leaks.
    """
    from ai_finance_coach.agent import orchestrator
    from ai_finance_coach.llm.base import LLMResult

    responses = [
        {"action": "update_profile", "reply": "ok", "monthly_income": 123456,
         "expenses": {"Housing": 98765}},
    ]
    counter = {"i": 0}

    class FakeClient:
        async def complete(self, system, user, json_mode=False):
            i = counter["i"]
            counter["i"] += 1
            text = json.dumps(responses[i] if i < len(responses) else {"action": "chat", "reply": "ok"})
            return LLMResult(text=text, prompt_tokens=10, completion_tokens=5, finish_reason="stop")

    monkeypatch.setattr(orchestrator, "get_client", lambda: FakeClient())

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        await orchestrator.run_turn("phien-test", "thu nhập của tôi 123456")
    log = buf.getvalue()

    assert "123456" not in log, "thu nhập lọt vào log"
    assert "123,456" not in log, "thu nhập lọt vào log dưới dạng có dấu phẩy"
    assert "98765" not in log and "98,765" not in log, "số tiền chi tiêu lọt vào log"
