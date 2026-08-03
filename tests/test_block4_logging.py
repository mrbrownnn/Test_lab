"""BLOCK 4 — Observability.   25 điểm, 5 mục (TODO 4.1 → 4.5).

Gọi thẳng hàm trong từng module con, KHÔNG qua `ai_finance_coach.observability`: gói đó bọc
5 hàm này bằng lớp tolerant để service chạy được khi TODO chưa làm, nên gọi qua đó
thì không bao giờ thấy `NotImplementedError` — và mọi test sẽ pass nhầm.

Không test nào chạm mạng.
"""

from __future__ import annotations

import contextlib
import io
import json

import pytest

from conftest import rubric

from ai_finance_coach.observability import access, cost, events, logger, redact


@pytest.fixture(autouse=True)
def sach_usage():
    """Dọn bộ cộng dồn trước và sau mỗi test — nếu không, test này ăn số của test kia."""
    logger._accum.clear()
    yield
    logger._accum.clear()


def bat_log(fn, *args, **kwargs) -> list[dict]:
    """Chạy fn và trả về các dòng JSON nó in ra stdout."""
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
def test_41_khong_phai_dict():
    assert redact.shape_of(None) == {"present": False}
    assert redact.shape_of("chuỗi") == {"present": False}


@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
def test_41_dem_dung():
    got = redact.shape_of(
        {"monthly_income": 8000, "expenses": {"Housing": 2400, "Food": 600}, "debts": [{"name": "Car"}]}
    )
    assert got == {"present": True, "has_income": True, "expense_categories": 2, "debt_count": 1}


@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
def test_41_ho_so_rong():
    got = redact.shape_of({"monthly_income": 0, "expenses": {}, "debts": []})
    assert got["present"] is True
    assert got["has_income"] is False
    assert got["expense_categories"] == 0
    assert got["debt_count"] == 0


@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
def test_41_khong_lot_gia_tri_ra_ngoai():
    """Điều kiện tồn tại của cả hàm này."""
    ket_qua = json.dumps(
        redact.shape_of({"monthly_income": 123456, "expenses": {"Housing": 98765}, "debts": []})
    )
    assert "123456" not in ket_qua
    assert "98765" not in ket_qua


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.2 — estimate_cost
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.2", 5, "estimate_cost đúng công thức, usage rỗng không nổ")
def test_42_usage_rong_tra_0():
    """Model thỉnh thoảng không trả số token. Thiếu số liệu là chuyện thường;
    sập vì thiếu số liệu thì không."""
    assert cost.estimate_cost({}) == 0.0
    assert cost.estimate_cost({"prompt_tokens": None, "completion_tokens": None}) == 0.0


@rubric("4.2", 5, "estimate_cost đúng công thức, usage rỗng không nổ")
def test_42_dung_cong_thuc():
    mong_doi = 1000 / 1000 * cost.PRICE_PER_1K_INPUT + 500 / 1000 * cost.PRICE_PER_1K_OUTPUT
    got = cost.estimate_cost({"prompt_tokens": 1000, "completion_tokens": 500})
    assert got == pytest.approx(mong_doi, abs=1e-9)


@rubric("4.2", 5, "estimate_cost đúng công thức, usage rỗng không nổ")
def test_42_input_va_output_tinh_gia_khac_nhau():
    """Cùng số token, vào và ra không cùng giá — tính chung một giá là sai bản chất."""
    chi_vao = cost.estimate_cost({"prompt_tokens": 1000, "completion_tokens": 0})
    chi_ra = cost.estimate_cost({"prompt_tokens": 0, "completion_tokens": 1000})
    assert chi_vao != chi_ra


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.3 — record_llm_call
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_ghi_du_truong():
    dong = bat_log(
        events.record_llm_call,
        provider="gemini", model="gemini-2.5-flash", duration_ms=1203.4,
        prompt_tokens=412, completion_tokens=88, finish_reason="STOP",
    )
    assert len(dong) == 1, "phải in đúng MỘT dòng log"
    d = dong[0]
    assert d["event"] == "llm_call"
    assert d["severity"] == "INFO"
    assert d["prompt_tokens"] == 412
    assert d["completion_tokens"] == 88
    assert d["finish_reason"] == "STOP"
    assert d["duration_ms"] == 1203.4
    assert d["usd_cost"] > 0


@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_loi_thi_severity_error():
    """Lệnh gọi hỏng vẫn tốn thời gian của người dùng, và chuỗi lỗi là thứ duy
    nhất giải thích được p99 xấu."""
    d = bat_log(
        events.record_llm_call,
        provider="openai", model="x", duration_ms=50.0,
        prompt_tokens=0, completion_tokens=0, error="http_429",
    )[0]
    assert d["severity"] == "ERROR"
    assert d["error"] == "http_429"


@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_cong_don_vao_tong_cua_request():
    """4 lệnh gọi trong một lượt phải cộng lại, không nhìn từng dòng lẻ."""
    for _ in range(3):
        bat_log(
            events.record_llm_call,
            provider="gemini", model="x", duration_ms=1.0,
            prompt_tokens=100, completion_tokens=50,
        )
    tong = logger.pop_usage()
    assert tong["llm_calls"] == 3, "chưa cộng dồn số lệnh gọi"
    assert tong["tokens"] == 450, "tokens phải là prompt + completion của cả 3 lệnh"
    assert tong["usd_cost"] > 0


@rubric("4.3", 5, "record_llm_call: token, chi phí, cộng dồn")
def test_43_khong_log_noi_dung_tra_loi():
    d = bat_log(
        events.record_llm_call,
        provider="gemini", model="x", duration_ms=1.0,
        prompt_tokens=10, completion_tokens=5, finish_reason="STOP",
    )[0]
    assert "text" not in d and "content" not in d and "reply" not in d


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.4 — record_step
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.4", 5, "record_step: mỗi bước, severity theo status")
def test_44_buoc_ok():
    d = bat_log(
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
def test_44_buoc_hong_thi_warning(status):
    """schema_invalid khác 0 nghĩa là prompt sai, không phải hạ tầng sai — chỉ
    nhìn ra được nếu nó nổi lên trên INFO."""
    d = bat_log(events.record_step, step=2, name="budget", duration_ms=1.0, status=status)[0]
    assert d["severity"] == "WARNING"
    assert d["status"] == status


@rubric("4.4", 5, "record_step: mỗi bước, severity theo status")
def test_44_khong_co_detail_van_chay():
    d = bat_log(events.record_step, step=3, name="debt", duration_ms=1.0, status="ok")[0]
    assert d["name"] == "debt"


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.5 — log_access
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.5", 5, "log_access nối HTTP với chi phí của tầng AI")
def test_45_mang_theo_tong_cua_request():
    logger.add_usage(tokens=5231, usd_cost=0.0041, llm_calls=4)

    d = bat_log(access.log_access, method="POST", path="/chat", status=200, duration_ms=18402.5)[0]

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
def test_45_severity_theo_status(status, severity):
    d = bat_log(access.log_access, method="GET", path="/x", status=status, duration_ms=1.0)[0]
    assert d["severity"] == severity


@rubric("4.5", 5, "log_access nối HTTP với chi phí của tầng AI")
def test_45_don_sach_sau_khi_lay():
    """pop chứ không phải get: không dọn thì request sau thừa hưởng chi phí của
    request trước, và mọi con số về sau đều sai."""
    logger.add_usage(tokens=100, usd_cost=0.001, llm_calls=1)
    bat_log(access.log_access, method="GET", path="/a", status=200, duration_ms=1.0)

    d = bat_log(access.log_access, method="GET", path="/b", status=200, duration_ms=1.0)[0]
    assert d["tokens"] == 0 and d["llm_calls"] == 0


# ═══════════════════════════════════════════════════════════════════════════
# Xuyên suốt — dữ liệu tài chính không được rò ra log
# ═══════════════════════════════════════════════════════════════════════════
@rubric("4.1", 5, "shape_of mô tả hình dạng, không lộ giá trị")
async def test_41_mot_luot_that_khong_lo_thu_nhap(monkeypatch):
    """Chạy trọn một lượt với thu nhập 123456 rồi soi TOÀN BỘ log.

    Kiểm cả "123456" lẫn "123,456": `update_profile` định dạng số có dấu phẩy,
    nên chỉ tìm chuỗi thô là bỏ lọt — test xanh trong khi dữ liệu vẫn rò.
    """
    from ai_finance_coach.agent import orchestrator
    from ai_finance_coach.llm.base import LLMResult

    phan_hoi = [
        {"action": "update_profile", "reply": "ok", "monthly_income": 123456,
         "expenses": {"Housing": 98765}},
    ]
    dem = {"i": 0}

    class FakeClient:
        async def complete(self, system, user, json_mode=False):
            i = dem["i"]
            dem["i"] += 1
            text = json.dumps(phan_hoi[i] if i < len(phan_hoi) else {"action": "chat", "reply": "ok"})
            return LLMResult(text=text, prompt_tokens=10, completion_tokens=5, finish_reason="stop")

    monkeypatch.setattr(orchestrator, "get_client", lambda: FakeClient())

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        await orchestrator.run_turn("phien-test", "thu nhập của tôi 123456")
    log = buf.getvalue()

    assert "123456" not in log, "thu nhập lọt vào log"
    assert "123,456" not in log, "thu nhập lọt vào log dưới dạng có dấu phẩy"
    assert "98765" not in log and "98,765" not in log, "số tiền chi tiêu lọt vào log"
