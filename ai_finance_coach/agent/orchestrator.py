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
from typing import Any, Literal, Optional, TypeVar

from pydantic import BaseModel, ValidationError

from ai_finance_coach import observability as obs
from ai_finance_coach import security as sec
from ai_finance_coach.llm import LLMError, get_client
from ai_finance_coach.settings import MAX_INPUT_CHARS, MAX_STEPS, ROUTER_MIN_CONFIDENCE

from . import conversation as conv
from . import money
from . import reflection
from . import slots
from . import summary
from .profile import get_session, update_profile
from .prompts import BUDGET_SYSTEM, DEBT_SYSTEM, ROUTER_SYSTEM, SAVINGS_SYSTEM
from .schemas import BudgetAnalysis, DebtReduction, RouterDecision, SavingsStrategy

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.MULTILINE)

# Cung tap gia tri voi RouterDecision.action — khai bao mot lan de gan lai
# `decision.action` khong pha kiem kieu tinh.
Action = Literal["update_profile", "budget", "savings", "debt", "full", "reply"]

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


async def _chay_nhieu_tool(
    session: dict, can_chay: list[str], steps: list, nonce: str, tu_buoc: int
) -> list[str]:
    """Chạy một chuỗi tool theo đúng thứ tự planner đưa ra.

    Đây là phần "multi-tool chaining": một lượt chat gọi được nhiều tool liên
    tiếp, không dừng sau tool đầu tiên. Mỗi tool đọc được kết quả của tool trước
    qua ``session`` (xem ``_context_block``).

    Args:
        session: Dict phiên.
        can_chay: Tên các tool, theo thứ tự cần chạy.
        steps: Nhật ký bước, bị THÊM vào tại chỗ.
        nonce: Hàng rào của lượt này.
        tu_buoc: Số thứ tự bước bắt đầu, để log không bị trùng số.

    Returns:
        Danh sách đoạn tóm tắt, một đoạn cho mỗi tool chạy thành công.
    """
    tom_tat_cac_phan: list[str] = []

    da_chay = {s.get("name") for s in steps}
    for index, kind in enumerate([k for k in can_chay if k in ANALYSTS], start=tu_buoc):
        if kind in da_chay:
            continue  # planner xếp trùng — chạy lại là trả tiền hai lần cho một kết quả
        da_chay.add(kind)
        # MAX_STEPS chặn trần: ranh giới này giữ cho p99 của service không phụ
        # thuộc vào việc model muốn làm bao nhiêu việc.
        if index > MAX_STEPS:
            steps.append({"name": kind, "status": "skipped_max_steps"})
            break
        status, payload = await _run_analyst(session, kind, step=index, nonce=nonce)
        steps.append({"name": kind, "status": status})
        if status == "ok":
            doan = summary.tom_tat(kind, payload, session["profile"])
            if doan:
                tom_tat_cac_phan.append(doan)

    return tom_tat_cac_phan


def _ghep_cau_tra_loi(
    reply_router: str, tom_tat_cac_phan: list[str], cau_hoi_duoi: str = ""
) -> str:
    """Ghép lời dẫn của router với kết quả phân tích.

    Args:
        reply_router: Trường ``reply`` model sinh ra TRƯỚC khi analyst chạy.
        tom_tat_cac_phan: Các đoạn tóm tắt dựng từ kết quả đã validate.

    Returns:
        Câu trả lời cuối cùng cho người dùng.

    Lưu ý:
        Nếu đã có kết quả mà lời dẫn lại là một CÂU HỎI thì bỏ lời dẫn đi. Router
        viết nó lúc chưa biết gì, nên nó thường hỏi đúng thứ mà analyst vừa tính
        xong — hỏi lại người dùng thứ mình vừa trả lời là kiểu hỏng khó chịu nhất.
    """
    dan = (reply_router or "").strip()
    if not tom_tat_cac_phan:
        return dan or "Xong rồi nhé."
    if dan.endswith("?"):
        dan = ""
    return "\n\n".join(p for p in [dan, *tom_tat_cac_phan, cau_hoi_duoi] if p)


async def _lap_ke_hoach_lai(
    phan_ngu_canh: list[str], goi_y: str, nonce: str, session: dict, steps: list
) -> list[str]:
    """Gọi lại planner MỘT lần, kèm lý do lượt vừa rồi chưa đạt.

    Args:
        phan_ngu_canh: Các khối ngữ cảnh đã dựng ở lượt này, dùng lại nguyên.
        goi_y: Câu nhắc từ reflection — cụ thể là thiếu gì, nên làm gì.
        nonce: Hàng rào của lượt này.
        session: Dict phiên.
        steps: Nhật ký bước, bị THÊM vào tại chỗ.

    Returns:
        Các đoạn tóm tắt nếu vòng này chạy được tool, rỗng nếu vẫn không.

    Vì sao chỉ MỘT lần:
        Mỗi vòng là một lệnh gọi model. Không chặn thì một câu nói mơ hồ có thể
        kéo theo vô số vòng, và hóa đơn tăng theo mức độ mơ hồ của người dùng —
        thứ ta không kiểm soát được. Một vòng đủ để sửa lỗi phổ biến nhất (model
        hỏi lại thay vì trích xuất); hai vòng trở lên là dấu hiệu prompt sai chứ
        không phải model kém may.
    """
    nhac = sec.wrap("reflection_feedback", goi_y, nonce)
    try:
        raw = await get_client().complete(
            system=ROUTER_SYSTEM, user="\n\n".join([*phan_ngu_canh, nhac]), json_mode=True
        )
    except LLMError:
        return []

    lai = _parse_json(raw.text, RouterDecision)
    if lai is None:
        steps.append({"name": "replan", "status": "schema_invalid"})
        return []

    can_chay = list(lai.plan.tools) if (lai.plan and lai.plan.tools) else (
        ["budget", "savings", "debt"] if lai.action == "full"
        else [lai.action] if lai.action in ANALYSTS else []
    )
    steps.append({"name": "replan", "status": "ok", "tools": can_chay})
    if not can_chay:
        return []
    return await _chay_nhieu_tool(session, can_chay, steps, nonce, tu_buoc=MAX_STEPS)


def _giu_intent(
    decision: RouterDecision, session: dict, tin_nhan: str
) -> tuple[Action, Optional[str]]:
    """Quyết định action cuối cùng, có tính tới intent đang dở.

    Args:
        decision: Kết quả router vừa trả về.
        session: Dict phiên, để đọc intent trước.
        tin_nhan: Tin nhắn đã làm sạch của người dùng.

    Returns:
        ``(action, ly_do)``. ``ly_do`` khác None nghĩa là backend đã ghi đè
        quyết định của model, và giá trị của nó cho biết vì sao.

    Vì sao cần lớp này dù prompt đã dặn:
        Prompt là lời đề nghị, không phải ràng buộc — đây là câu đã nói ở
        ``_parse_json``, và nó đúng cả ở đây. Model vẫn thường xuyên trả
        ``action="reply"`` cho một chữ "ok", và hậu quả là chatbot hỏi lại
        "bạn cần hỗ trợ gì?" giữa cuộc trò chuyện. Đó là lỗi không sinh ra
        exception nào, không rớt test schema, và người dùng thấy ngay.

        Nên có hai tầng: prompt dạy model làm đúng, lớp này bắt lại khi nó
        không làm đúng.
    """
    # Lời cảm ơn: giữ nguyên "reply". Không reset hội thoại (intent vẫn còn
    # nguyên trong session), nhưng cũng không chạy lại analyst — người dùng đang
    # khép lại, không phải xin thêm.
    if conv.la_acknowledgement(tin_nhan):
        return "reply", "acknowledgement"

    intent_truoc = conv.intent_hien_tai(session)
    if not intent_truoc:
        return decision.action, None  # type: ignore[return-value]

    # Chỉ can thiệp khi model định rơi về trò chuyện chung.
    if decision.action != "reply":
        return decision.action, None

    if conv.la_follow_up(tin_nhan) or decision.follow_up:
        return intent_truoc, "follow_up"
    if decision.confidence < ROUTER_MIN_CONFIDENCE:
        return intent_truoc, "low_confidence"
    return decision.action, None


async def run_turn(session_id: str, message: str) -> dict[str, Any]:
    """Chạy trọn một lượt hội thoại. Đây là thứ ``/chat`` gọi.

    Args:
        session_id: Mã phiên. State lấy và ghi lại vào ``SESSIONS`` theo mã này.
            Phiên im lặng quá ``SESSION_TIMEOUT_S`` được dựng lại từ đầu.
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

    # Dựng ngữ cảnh TRƯỚC khi ghi tin mới vào lịch sử — nếu không, câu hiện tại
    # sẽ xuất hiện hai lần trong prompt: một lần trong history, một lần ở
    # <user_message>. Model đọc thấy lặp và dễ tưởng người dùng nhấn mạnh.
    khoi_lich_su = conv.render(session, nonce)
    intent_truoc = conv.intent_hien_tai(session)

    # ── Bước 1: router ────────────────────────────────────────────────────
    started = time.perf_counter()
    phan_ngu_canh = [_context_block(session, [], nonce)]
    if khoi_lich_su:
        phan_ngu_canh.append(khoi_lich_su)
    if intent_truoc:
        # Kèm luôn tình trạng thu thập: model cần biết còn thiếu gì để hỏi ĐÚNG
        # thứ đó, và biết khi nào đã đủ để thôi hỏi mà chạy.
        trang_thai = slots.mo_ta_con_thieu(intent_truoc, session["profile"]) or intent_truoc
        phan_ngu_canh.append(sec.wrap("active_intent", trang_thai, nonce))
    phan_ngu_canh.append(sec.wrap("user_message", sach, nonce))

    try:
        raw = await get_client().complete(
            system=ROUTER_SYSTEM, user="\n\n".join(phan_ngu_canh), json_mode=True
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
    if decision is None:
        obs.record_step(
            step=1, name="router",
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
            status="schema_invalid", detail={"action": None},
        )
        return {"reply": "Mình chưa hiểu ý bạn, nói lại giúp mình được không?",
                "steps": [{"name": "router", "status": "schema_invalid"}], "session_id": session_id}

    # Chốt chặn: model vẫn hay trả "reply" cho một chữ "ok".
    action, ly_do_ghi_de = _giu_intent(decision, session, sach)
    decision.action = action

    obs.record_step(
        step=1, name="router",
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
        status="ok",
        # KHÔNG log nội dung tin nhắn hay lịch sử — đó là dữ liệu tài chính.
        detail={"action": action, "confidence": decision.confidence,
                "prev_intent": intent_truoc, "intent_kept": ly_do_ghi_de},
    )

    steps.append({"name": "router", "status": "ok", "action": action,
                  **({"intent_kept": ly_do_ghi_de} if ly_do_ghi_de else {})})
    reply = decision.reply or ""
    tom_tat_cac_phan: list[str] = []

    # ── Bước 2: ghi nhận dữ kiện, BẤT KỂ action là gì ─────────────────────
    # Trích xuất thực thể và chọn hành động là hai việc độc lập. Câu "tôi muốn
    # tiết kiệm 100 triệu" vừa là yêu cầu lập kế hoạch, vừa mang theo mục tiêu —
    # chỉ ghi hồ sơ khi action=="update_profile" là vứt mất con số đó, và người
    # dùng sẽ phải khai lại thứ họ vừa nói.
    #
    # Hiệu chỉnh bậc trước khi ghi: model đọc "10 triệu" và đôi khi trả về 10.
    thu_nhap = money.suy_ra_bac(decision.monthly_income, message)
    muc_tieu = money.suy_ra_bac(decision.savings_goal, message)
    co_du_kien = any(
        x is not None for x in (
            thu_nhap, decision.dependants, muc_tieu, decision.goal_months,
            decision.expenses, decision.add_debts, decision.remove_debts,
        )
    )

    # Thứ tự ở đây là thứ tự ưu tiên khi suy ra workflow: nói "tiết kiệm 1 tỷ"
    # thì mục tiêu tiết kiệm quan trọng hơn khoản chi vừa tiện thể nhắc tới.
    slot_vua_khai = [
        ten for ten, co in (
            ("savings_goal", muc_tieu is not None),
            ("goal_months", decision.goal_months is not None),
            ("debts", bool(decision.add_debts)),
            ("expenses", bool(decision.expenses)),
            ("monthly_income", thu_nhap is not None),
        ) if co
    ]

    if co_du_kien:
        changes = update_profile(
            session["profile"],
            monthly_income=thu_nhap,
            dependants=decision.dependants,
            savings_goal=muc_tieu,
            goal_months=decision.goal_months,
            expenses=decision.expenses,
            add_debts=decision.add_debts,
            remove_debts=decision.remove_debts,
        )
        # `changes` mang GIÁ TRỊ (vd. "income=8.000.000đ") vì nó được trả về cho
        # chính người dùng ở `steps` — đó là dữ liệu của họ, hiển thị lại là đúng.
        # Nhưng LOG thì không: log được sao chép sang hệ thống khác, giữ hàng
        # tháng, và nhiều người đọc được hơn database. Chỉ giữ TÊN trường.
        obs.record_step(step=2, name="update_profile", duration_ms=0.0, status="ok",
                        detail={"changed": [c.split("=")[0] for c in changes]})
        steps.append({"name": "update_profile", "status": "ok", "changes": changes})

    # ── Bước 3+: thực thi kế hoạch ────────────────────────────────────────
    plan = decision.plan
    hoi_them = bool(plan and plan.next == "ask_user")

    # Planner nói chạy tool nào thì chạy đúng thứ đó. Không có plan thì rơi về
    # `action` — model cũ hơn hoặc lượt lỗi vẫn phải chạy được.
    can_chay: list[str] = []
    if plan and plan.next == "call_tools" and plan.tools:
        can_chay = list(plan.tools)
    elif action in ANALYSTS or action == "full":
        can_chay = ["budget", "savings", "debt"] if action == "full" else [action]

    if can_chay:
        tom_tat_cac_phan.extend(
            await _chay_nhieu_tool(session, can_chay, steps, nonce, tu_buoc=3)
        )
    elif co_du_kien and not hoi_them:
        # RESUME: người dùng vừa đưa nốt thứ ta hỏi. Dừng ở "đã cập nhật thông
        # tin" là bắt họ gõ thêm một câu để nhắc lại yêu cầu ban đầu — bot hỏi
        # một thứ, nhận được thứ đó, rồi quên mất mình hỏi để làm gì.
        cho_dang_do = conv.intent_hien_tai(session)
        if cho_dang_do and slots.du_dieu_kien(cho_dang_do, session["profile"]):
            steps.append({"name": "resume", "status": "ok", "intent": cho_dang_do})
            tom_tat_cac_phan.extend(
                await _chay_nhieu_tool(session, [cho_dang_do], steps, nonce, tu_buoc=3)
            )

    # ── REFLECTION: đã xong thật chưa, hay chỉ đang tưởng là xong? ────────
    # Kiểm bằng code, không gọi model: rẻ hơn, tất định hơn, và không để model
    # tự chấm bài của chính nó. Xem reflection.py.
    mo_khoa = slots.workflow_vua_mo_khoa(slot_vua_khai, session["profile"])
    xet = reflection.kiem_tra(
        intent=conv.intent_hien_tai(session) or (action if action in ANALYSTS else None),
        steps=steps, profile=session["profile"], reply=reply,
        co_tom_tat=bool(tom_tat_cac_phan), hoi_them=hoi_them, mo_khoa=mo_khoa,
        co_tien_trong_cau=money.phan_tich_tien(message) is not None,
    )
    if not xet.dat:
        steps.append({"name": "reflection", "status": "chua_dat", "reason": xet.ly_do})
        obs.record_step(step=MAX_STEPS, name="reflection", duration_ms=0.0,
                        status="chua_dat", detail={"reason": xet.ly_do})

        # Vá lại bằng chính dữ liệu đang có, KHÔNG gọi thêm model: thứ còn thiếu
        # luôn là "chạy nốt tool", mà tool nào thì slots đã biết rồi.
        bu = conv.intent_hien_tai(session) or mo_khoa
        if xet.ly_do in ("workflow_chua_xong", "hoi_lai_thu_da_biet",
                         "du_de_giup_ma_khong_giup") and bu:
            da_chay = {s.get("name") for s in steps}
            con_lai = [t for t in (["budget", "savings", "debt"] if bu == "full" else [bu])
                       if t not in da_chay]
            if con_lai:
                tom_tat_cac_phan.extend(
                    await _chay_nhieu_tool(session, con_lai, steps, nonce, tu_buoc=MAX_STEPS)
                )

        # Không vá tất định được (chưa biết chạy tool nào) → QUAY LẠI PLANNER,
        # đúng một lần, kèm lý do vừa trượt. Đây là vòng lặp mà spec mô tả:
        # Planner → tool → Reflection → chưa đạt → Planner. Giới hạn một vòng để
        # một lượt chat không bao giờ thành vòng lặp vô tận tốn tiền.
        #
        # CHỈ replan cho hai lý do "người dùng đưa dữ liệu mà không nhận lại gì".
        # Mở rộng ra mọi lý do thì một câu khai báo bình thường ("thu nhập 8
        # triệu" → "đã ghi nhận") cũng tốn thêm một lệnh gọi model, mà câu trả
        # lời đó vốn không sai.
        #
        # KHÔNG chặn theo `hoi_them`: với hai lý do này, việc planner chọn hỏi
        # thêm chính là TRIỆU CHỨNG cần sửa, không phải lý do để bỏ qua.
        elif xet.ly_do in ("hoi_lai_thu_vua_noi", "du_de_giup_ma_khong_giup") and (
            not tom_tat_cac_phan
        ):
            lai = await _lap_ke_hoach_lai(
                phan_ngu_canh, xet.goi_y, nonce, session, steps
            )
            if lai:
                tom_tat_cac_phan.extend(lai)
    else:
        steps.append({"name": "reflection", "status": "dat"})

    # Câu trả lời phải MANG THEO kết quả phân tích. Không có đoạn này thì service
    # trả tiền cho một lệnh gọi model, rồi kết quả nằm im trong panel bên phải
    # còn ô chat hiển thị một câu router bịa ra lúc chưa biết gì.
    # Intent của LƯỢT NÀY, suy từ TOOL ĐÃ CHẠY chứ không từ `action`. Khi planner
    # lái, action thường là "update_profile" trong khi tool chạy thật lại là
    # savings/budget — ghi theo action thì intent thành None và câu "tiếp đi" ở
    # lượt sau không có gì để bám vào.
    # Tính cả tool CHẠY HỎNG: người dùng vẫn muốn chủ đề đó, và lượt sau họ nói
    # "tiếp đi" thì ta phải thử lại đúng nó chứ không phải quên mất.
    da_chay_tool = [s["name"] for s in steps if s.get("name") in ANALYSTS]
    if len(da_chay_tool) >= 3:
        intent_luot_nay = "full"
    elif da_chay_tool:
        intent_luot_nay = da_chay_tool[0]
    else:
        intent_luot_nay = action

    # PROGRESSIVE ANSWER: có kết quả rồi thì mời bổ sung ở CUỐI, không hỏi thay
    # cho việc trả lời. "Đây là kế hoạch + để tối ưu hơn cho mình biết X" hữu ích
    # hơn hẳn "cho mình biết X đã" rồi im lặng.
    cau_hoi_duoi = ""
    if tom_tat_cac_phan:
        cau_hoi_duoi = slots.cau_hoi_toi_uu(intent_luot_nay, session["profile"])

    cau_tra_loi = _ghep_cau_tra_loi(reply, tom_tat_cac_phan, cau_hoi_duoi)

    # ── Bước cuối: chốt trạng thái phiên cho lượt sau ─────────────────────
    # Ghi lịch sử sau khi đã chạy xong, và ghi tin nhắn GỐC của người dùng chứ
    # không phải bản đã làm sạch — bản làm sạch là dạng dùng để so khớp, đưa nó
    # vào lịch sử là làm méo dần nội dung qua từng lượt.
    conv.ghi_nho(session, "user", message)
    conv.ghi_nho(session, "assistant", cau_tra_loi)
    conv.ghi_nho_intent(session, intent_luot_nay)
    conv.cham_moc(session)

    return {
        "reply": cau_tra_loi,
        "steps": steps,
        "session_id": session_id,
        "intent": conv.intent_hien_tai(session),
        "cards": {
            "profile": session["profile"],
            "budget": session.get("budget"),
            "savings": session.get("savings"),
            "debt": session.get("debt"),
        },
    }
