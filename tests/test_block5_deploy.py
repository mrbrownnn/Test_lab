"""BLOCK 5 — Deploy, rollout, rollback, runbook.   15 + 10 + 5 = 30 điểm.

Không test nào gọi ra Railway: hạ tầng của người khác không phải thứ để chấm
điểm tự động. Cái chấm được là **bằng chứng** bạn để lại — railway.toml,
rollout.log, RUNBOOK.md — và ba thứ đó cũng chính là những gì một người trực ca
lúc 3h sáng có trong tay.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from conftest import rubric

ROOT = Path(__file__).resolve().parent.parent
RAILWAY = ROOT / "railway.toml"
ROLLOUT = ROOT / "rollout.log"
RUNBOOK = ROOT / "RUNBOOK.md"


def railway_text() -> str:
    if not RAILWAY.exists():
        pytest.fail("thiếu railway.toml")
    return RAILWAY.read_text(encoding="utf-8")


def railway_conf() -> dict:
    """Đọc railway.toml. Python 3.11 có sẵn tomllib, không cần cài thêm."""
    import tomllib

    try:
        return tomllib.loads(railway_text())
    except tomllib.TOMLDecodeError as err:
        pytest.fail(f"railway.toml sai cú pháp TOML: {err}")


# ═══════════════════════════════════════════════════════════════════════════
# 5.1–5.4 — cấu hình deploy (15đ)
# ═══════════════════════════════════════════════════════════════════════════
@rubric("5.1", 4, "railway.toml KHÔNG có startCommand")
def test_51_khong_co_start_command():
    """startCommand ghi đè CMD của image → vứt bỏ toàn bộ Block 2: dạng exec,
    PID 1, HEALTHCHECK, platform bỏ qua hết. Image là artifact duy nhất."""
    conf = railway_conf()
    deploy = conf.get("deploy", {})
    assert "startCommand" not in deploy, (
        "có startCommand trong railway.toml — platform chỉ được cấp biến môi "
        "trường, không được cấp lệnh chạy"
    )


@rubric("5.2", 3, "healthcheckPath trỏ vào /healthz")
def test_52_healthcheck_path():
    deploy = railway_conf().get("deploy", {})
    assert deploy.get("healthcheckPath") == "/healthz", (
        "healthcheckPath phải là /healthz (liveness), không phải /readyz: "
        "/readyz trả 503 lúc drain, Railway sẽ tưởng deploy hỏng"
    )


@rubric("5.3", 4, "healthcheckTimeout > DRAIN_DELAY_S")
def test_53_quan_he_ba_con_so():
    """1 lượt agent  <  DRAIN_DELAY_S  <  healthcheckTimeout.

    Sai chiều là platform giết process giữa lúc nó đang drain → cắt ngang câu
    trả lời của agent → rollout sinh mã 504.
    """
    from ai_finance_coach.settings import DRAIN_DELAY_S

    timeout = railway_conf().get("deploy", {}).get("healthcheckTimeout")
    assert timeout is not None, "thiếu healthcheckTimeout trong railway.toml"
    assert timeout > DRAIN_DELAY_S, (
        f"healthcheckTimeout={timeout} phải LỚN HƠN DRAIN_DELAY_S={DRAIN_DELAY_S}"
    )


@rubric("5.4", 4, ".env không lọt vào repo")
def test_54_env_khong_bi_commit():
    """Key lộ trong repo public bị bot quét ra trong vài phút, không phải vài ngày."""
    gitignore = ROOT / ".gitignore"
    assert gitignore.exists(), "thiếu .gitignore"
    patterns = [d.strip() for d in gitignore.read_text(encoding="utf-8").splitlines()]
    assert ".env" in patterns, ".gitignore phải chặn .env"

    try:
        tracked = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        pytest.skip("không chạy được git ở đây")

    if tracked.returncode != 0:
        pytest.skip("chưa phải git repo — nhớ kiểm lại trước khi nộp")

    files = tracked.stdout.split()
    assert ".env" not in files, "!!! .env ĐANG ĐƯỢC COMMIT — đổi key ngay lập tức"


# ═══════════════════════════════════════════════════════════════════════════
# 6.1 — rollout (10đ)
# ═══════════════════════════════════════════════════════════════════════════
@rubric("6.1", 10, "rollout.log: 100% mã 200 khi redeploy")
def test_61_rollout_khong_rot_request():
    """Bằng chứng zero-downtime.

    Sai một mắt là thấy ngay ở đây:
        thiếu `exec`               → SIGKILL → 502
        /readyz không 503 sớm      → 503
        DRAIN_DELAY_S > grace      → 504
    """
    if not ROLLOUT.exists():
        pytest.fail(
            "thiếu rollout.log — chạy vòng lặp curl trong lúc redeploy:\n"
            '  while true; do curl -s -o /dev/null -w "%{http_code}\\n" '
            "https://<app>.up.railway.app/healthz; sleep 0.2; done | tee rollout.log"
        )

    codes = [ln.strip() for ln in ROLLOUT.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(codes) >= 50, (
        f"chỉ có {len(codes)} dòng — vòng lặp phải chạy XUYÊN SUỐT lần redeploy, "
        "ít nhất ~50 mẫu mới nói lên điều gì"
    )

    khac_200 = [c for c in codes if c != "200"]
    assert not khac_200, (
        f"{len(khac_200)}/{len(codes)} request không phải 200: "
        f"{sorted(set(khac_200))} — xem bảng chẩn đoán trong docstring"
    )


# ═══════════════════════════════════════════════════════════════════════════
# 7.1 — runbook (5đ)
# ═══════════════════════════════════════════════════════════════════════════
@rubric("7.1", 5, "RUNBOOK.md đủ 4 mục, rollback có số đo thật")
def test_71_runbook():
    if not RUNBOOK.exists():
        pytest.fail("thiếu RUNBOOK.md")

    text = RUNBOOK.read_text(encoding="utf-8")
    low = text.lower()

    for tu_khoa, mo_ta in [
        ("http", "mục Service: URL công khai của bản deploy"),
        ("rollback", "mục Rollback: lệnh chính xác + thời gian đo thật"),
        ("sự cố", "mục 3 sự cố thường gặp: triệu chứng → nhìn ở đâu → xử lý"),
        ("rủi ro", "mục Rủi ro đã biết"),
    ]:
        assert tu_khoa in low, f"thiếu {mo_ta}"

    assert re.search(r"\d+\s*(giây|s\b|phút|min)", low), (
        "phần rollback phải có SỐ ĐO THẬT (bao nhiêu giây), không phải mô tả suông"
    )
