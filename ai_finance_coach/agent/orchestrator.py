"""Orchestrator — KHÔNG SỬA.

Đây là "con agent": khoảng 120 dòng Python tường minh, không framework.

Một lượt hội thoại:

    bước 1  router     ── 1 lệnh gọi model ──► quyết định làm gì
    bước 2  analyst    ── 1 lệnh gọi model ──► budget / savings / debt
    bước 3  analyst    (chỉ khi action="full")
    bước 4  analyst    (chỉ khi action="full")

Mỗi bước là một lệnh gọi HTTP tới nhà cung cấp, mỗi lệnh gọi tốn token và thời
gian. Đó là lý do service này là ví dụ tốt cho một buổi deploy: một request kéo
dài vài chục giây và tiêu tiền thật, nên graceful shutdown, timeout, health probe
và cost log đều có ý nghĩa đo được — không phải lý thuyết.

Bạn không sửa file này. Bạn ĐO nó: sau Block 4, mỗi lượt sẽ sinh ra một chuỗi
dòng log `agent_step` + `llm_call` cùng một `request_id`.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Optional, TypeVar

from pydantic import BaseModel, ValidationError

from ai_finance_coach import observability as obs
from ai_finance_coach import security as sec
from ai_finance_coach.llm import LLMError, get_client
from ai_finance_coach.settings import MAX_INPUT_CHARS, MAX_STEPS

from .profile import get_session, update_profile
from .prompts import BUDGET_SYSTEM, DEBT_SYSTEM, ROUTER_SYSTEM, SAVINGS_SYSTEM
from .schemas import BudgetAnalysis, DebtReduction, RouterDecision, SavingsStrategy

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.MULTILINE)

# Giữ kiểu schema truyền vào cho tới giá trị trả về, nhờ vậy `decision.action`
# được kiểm kiểu tĩnh thay vì rơi về BaseModel chung chung.
SchemaT = TypeVar("SchemaT", bound=BaseModel)

ANALYSTS = {
    "budget": (BUDGET_SYSTEM, BudgetAnalysis),
    "savings": (SAVINGS_SYSTEM, SavingsStrategy),
    "debt": (DEBT_SYSTEM, DebtReduction),
}


def _parse_json(text: str, model: type[SchemaT]) -> Optional[SchemaT]:
    """Ép text của model về đúng schema pydantic.

    Bỏ ``` fence trước khi parse: model được bảo "chỉ trả JSON" vẫn thường xuyên
    bọc trong khối markdown. Prompt là lời đề nghị, không phải ràng buộc.

    Args:
        text: Nguyên văn model trả về, có thể lẫn markdown fence.
        model: Lớp pydantic dùng để validate.

    Returns:
        Instance đã validate, hoặc None nếu không parse được hoặc sai schema.
        Đây cũng là tầng chặn JSON injection: trường lạ bị pydantic loại bỏ.
    """
    cleaned = _FENCE.sub("", text or "").strip()
    try:
        return model.model_validate(json.loads(cleaned))
    except (json.JSONDecodeError, ValidationError):
        return None


def _context_block(session: dict, include: list[str], nonce: str) -> str:
    """Ghép hồ sơ + kết quả các bước trước thành khối text cho analyst tiếp theo.

    Ba analyst không gọi nhau. Chúng chỉ đọc lại thứ bước trước đã ghi vào
    session — toàn bộ "trí nhớ" của hệ nằm ở đây.

    ĐÂY LÀ ĐƯỜNG SECOND-ORDER INJECTION

    `profile` KHÔNG phải dữ liệu sạch. `profile["debts"][i]["name"]` là chuỗi tùy
    ý do model trích ra từ lời người dùng (xem profile.py), rồi được đổ nguyên
    vào prompt của 3 analyst ở đây. Payload gieo ở lượt 1 sẽ nổ ở lượt 5 — một
    request khác, một request_id khác.

    Nên profile đi qua đúng quy trình như tin nhắn thô: quét, rồi bọc hàng rào.
    Kết quả của các bước trước (`budget`, `savings`) đã bị pydantic ép về schema
    nên an toàn hơn nhiều, nhưng vẫn nằm trong hàng rào cho nhất quán.
    """
    profile_json = json.dumps(session["profile"], ensure_ascii=False, indent=2)

    # Quét GIÁ TRỊ CHUỖI, không quét bản JSON: bản JSON chứa tên trường của chính
    # ta ("monthly_income", "debts") và sẽ khớp mẫu "JSON giả" ở MỌI request.
    nguoi_dung_nhap = "\n".join(sec.string_values(session["profile"]))
    if nguoi_dung_nhap:
        sec.scan_and_log(sec.normalize(nguoi_dung_nhap), source="stored_profile")

    blocks = [sec.wrap("financial_profile", sec.neutralize_tags(profile_json), nonce)]
    for key in include:
        value = session.get(key)
        if value:  # chỉ thêm khi CÓ — nhồi "BUDGET: null" vào prompt còn tệ hơn
            body = json.dumps(value, ensure_ascii=False, indent=2)
            blocks.append(sec.wrap(f"prior_analysis_{key}", sec.neutralize_tags(body), nonce))
    return "\n\n".join(blocks)


async def _run_analyst(session: dict, kind: str, step: int, nonce: str) -> tuple[str, Optional[dict]]:
    """Chạy một analyst. Trả về (status, kết quả đã validate)."""
    system, schema = ANALYSTS[kind]
    prior = {"budget": [], "savings": ["budget"], "debt": ["budget", "savings"]}[kind]
    started = time.perf_counter()

    try:
        result = await get_client().complete(
            system=system, user=_context_block(session, prior, nonce), json_mode=True
        )
    except LLMError as err:
        obs.record_step(
            step=step, name=kind,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            status="llm_error", detail={"error": str(err)[:200]},
        )
        return "llm_error", None

    parsed = _parse_json(result.text, schema)
    status = "ok" if parsed else "schema_invalid"
    obs.record_step(
        step=step, name=kind,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        status=status,
        detail={"chars": len(result.text or ""), "finish_reason": result.finish_reason},
    )
    if parsed is None:
        return status, None

    payload = parsed.model_dump()
    session[kind] = payload
    return "ok", payload


async def run_turn(session_id: str, message: str) -> dict[str, Any]:
    """Chạy trọn một lượt hội thoại. Đây là thứ ``/chat`` gọi.

    Args:
        session_id: Mã phiên. State lấy và ghi lại vào ``SESSIONS`` theo mã này.
        message: Tin nhắn thô của người dùng — dữ liệu KHÔNG đáng tin, được làm
            sạch và bọc hàng rào ở bước 0 trước khi vào prompt.

    Returns:
        dict gồm ``reply``, ``steps``, ``session_id`` và ``cards``. ``steps`` là
        nhật ký từng bước để hiển thị trên giao diện; ``cards`` là state hiện tại
        của 4 vùng dữ liệu.

        Lệnh gọi model hỏng KHÔNG ném ngoại lệ ra ngoài — hàm trả về một reply
        xin lỗi kèm ``steps`` có ``status="llm_error"``, để ``/chat`` vẫn là 200
        và người dùng vẫn nhận được câu trả lời tử tế.
    """
    session = get_session(session_id)
    steps: list[dict[str, Any]] = []

    # ── Bước 0: xử lý dữ liệu không đáng tin ──────────────────────────────
    # Nonce sinh MỚI mỗi lượt: kẻ tấn công không đoán được chuỗi đóng hàng rào,
    # và cũng không dùng lại được nonce học từ lượt trước.
    nonce = sec.new_nonce()
    sach, bi_cat = sec.clean(message, limit=MAX_INPUT_CHARS)
    sec.scan_and_log(sach, source="user_message", truncated=bi_cat)

    # ── Bước 1: router ────────────────────────────────────────────────────
    started = time.perf_counter()
    try:
        raw = await get_client().complete(
            system=ROUTER_SYSTEM,
            user=_context_block(session, [], nonce)
                 + "\n\n"
                 + sec.wrap("user_message", sach, nonce),
            json_mode=True,
        )
    except LLMError as err:
        obs.record_step(
            step=1, name="router",
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            status="llm_error", detail={"error": str(err)[:200]},
        )
        return {"reply": "Xin lỗi, hiện chưa gọi được model. Thử lại sau ít phút nhé.",
                "steps": [{"name": "router", "status": "llm_error"}], "session_id": session_id}

    decision = _parse_json(raw.text, RouterDecision)
    obs.record_step(
        step=1, name="router",
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        status="ok" if decision else "schema_invalid",
        detail={"action": decision.action if decision else None},
    )
    if decision is None:
        return {"reply": "Mình chưa hiểu ý bạn, nói lại giúp mình được không?",
                "steps": [{"name": "router", "status": "schema_invalid"}], "session_id": session_id}

    steps.append({"name": "router", "status": "ok", "action": decision.action})
    reply = decision.reply or ""

    # ── Bước 2+: thực thi ─────────────────────────────────────────────────
    if decision.action == "update_profile":
        changes = update_profile(
            session["profile"],
            monthly_income=decision.monthly_income,
            dependants=decision.dependants,
            expenses=decision.expenses,
            add_debts=decision.add_debts,
            remove_debts=decision.remove_debts,
        )
        # `changes` mang GIÁ TRỊ (vd. "income=$8,000") vì nó được trả về cho chính
        # người dùng ở `steps` bên dưới — đó là dữ liệu của họ, hiển thị lại là đúng.
        # Nhưng LOG thì không: log được sao chép sang hệ thống khác, giữ hàng tháng,
        # và nhiều người đọc được hơn database. Chỉ giữ TÊN trường, bỏ giá trị.
        obs.record_step(step=2, name="update_profile", duration_ms=0.0, status="ok",
                        detail={"changed": [c.split("=")[0] for c in changes]})
        steps.append({"name": "update_profile", "status": "ok", "changes": changes})

    elif decision.action in ANALYSTS:
        status, _ = await _run_analyst(session, decision.action, step=2, nonce=nonce)
        steps.append({"name": decision.action, "status": status})

    elif decision.action == "full":
        # MAX_STEPS chặn trần: 1 router + tối đa 3 analyst. Ranh giới này giữ cho
        # p99 của service không phụ thuộc vào việc model muốn làm bao nhiêu việc.
        for index, kind in enumerate(["budget", "savings", "debt"], start=2):
            if index > MAX_STEPS:
                steps.append({"name": kind, "status": "skipped_max_steps"})
                break
            status, _ = await _run_analyst(session, kind, step=index, nonce=nonce)
            steps.append({"name": kind, "status": status})

    return {
        "reply": reply.strip() or "Xong rồi nhé.",
        "steps": steps,
        "session_id": session_id,
        "cards": {
            "profile": session["profile"],
            "budget": session.get("budget"),
            "savings": session.get("savings"),
            "debt": session.get("debt"),
        },
    }
