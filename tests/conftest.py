"""Hạ tầng chấm điểm — CHO SẴN, không sửa.

Mỗi test gắn một nhãn rubric:

    @rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
    def test_...():

Một mục rubric có thể có NHIỀU test. Mục đó chỉ được điểm khi **tất cả** test
của nó pass — làm đúng một nửa không phải là làm đúng.

Chạy:
    pytest                      chấm tất cả
    pytest tests/test_block3_lifecycle.py    chấm riêng một block
    pytest -q                   gọn hơn, bảng điểm vẫn in đầy đủ
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

# ── Các block và trần điểm ────────────────────────────────────────────────
BLOCKS: dict[str, tuple[str, int]] = {
    "2": ("BLOCK 2 — Container", 20),
    "3": ("BLOCK 3 — Probe & drain", 25),
    "4": ("BLOCK 4 — Observability", 25),
    "5": ("BLOCK 5 — Deploy Railway", 15),
    "6": ("Rollout & rollback", 10),
    "7": ("RUNBOOK + phản ánh", 5),
}

# item -> {"points", "desc", "results": [...], "skips": int}
_ITEMS: dict[str, dict] = {}


def rubric(item: str, points: int, desc: str):
    """Gắn một test vào mục rubric. Nhiều test chung một item thì cộng điểm một lần."""
    return pytest.mark.rubric(item=item, points=points, desc=desc)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "rubric(item, points, desc): gắn test vào một mục của bảng điểm"
    )


def pytest_runtest_logreport(report):
    if report.when != "call" and not (report.when == "setup" and report.skipped):
        return
    marker = next((m for m in getattr(report, "rubric_marker", []) or []), None)
    if marker is None:
        return
    entry = _ITEMS.setdefault(
        marker["item"], {"points": marker["points"], "desc": marker["desc"], "results": [], "skips": 0}
    )
    if report.skipped:
        entry["skips"] += 1
    elif report.when == "call":
        entry["results"].append(report.passed)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Đính thông tin rubric vào report để hook trên đọc được."""
    outcome = yield
    report = outcome.get_result()
    mark = item.get_closest_marker("rubric")
    report.rubric_marker = [mark.kwargs] if mark else []


# ── Bảng điểm cuối phiên ──────────────────────────────────────────────────
def pytest_terminal_summary(terminalreporter):
    if not _ITEMS:
        return

    write = terminalreporter.write_line
    write("")
    write("  ╔══════════════════════════════════════════════════════════════════╗")
    write("  ║  BẢNG ĐIỂM — Ngày 12: Deploy & Observability                     ║")
    write("  ╚══════════════════════════════════════════════════════════════════╝")

    earned_total = 0
    possible_total = 0
    bonus_earned = 0
    bonus_possible = 0

    for prefix, (title, cap) in BLOCKS.items():
        items = {k: v for k, v in sorted(_ITEMS.items()) if k.split(".")[0] == prefix}
        if not items:
            continue

        # Mục bị skip không vào TỬ SỐ lẫn MẪU SỐ. Giữ nó ở mẫu số là bắt học viên
        # mất điểm cho một test mà môi trường không cho phép chạy.
        active = {k: v for k, v in items.items() if v["results"] or not v["skips"]}
        earned = sum(v["points"] for v in active.values() if v["results"] and all(v["results"]))
        possible = sum(v["points"] for v in active.values())

        write("")
        if not active:
            write(f"  {title:<44} SKIP  (bỏ qua, tính điểm thưởng)")
            bonus_possible += cap
        else:
            ghi_chu = "" if possible == cap else f"   (bỏ qua {cap - possible}đ)"
            write(f"  {title:<44} {earned:>3}/{possible}{ghi_chu}")
            earned_total += earned
            possible_total += possible

        for name, data in items.items():
            if data["skips"] and not data["results"]:
                mark, got = "[skip]", "  —"
            elif data["results"] and all(data["results"]):
                mark, got = "[OK]  ", f"{data['points']:>3}"
            else:
                mark, got = "[--]  ", "  0"
            write(f"    {mark} {name:<5} {data['desc']:<50} {got}/{data['points']}")

    write("")
    write("  " + "─" * 68)
    if possible_total:
        scaled = round(earned_total / possible_total * 100, 1)
        write(f"  {'TỔNG':<44} {earned_total:>3}/{possible_total}   →  {scaled}/100")
    if bonus_possible:
        state = f"{bonus_earned}/{bonus_possible}" if bonus_earned else f"—/{bonus_possible}"
        write(f"  {'Điểm thưởng (block đã bỏ qua)':<44} {state:>7}")
    write("")

    remaining = [k for k, v in sorted(_ITEMS.items()) if not (v["results"] and all(v["results"])) and not v["skips"]]
    if remaining:
        write(f"  Việc tiếp theo: {remaining[0]}  —  {_ITEMS[remaining[0]]['desc']}")
    else:
        write("  Không còn mục nào chưa đạt.")
    write("")


# ── Điều kiện môi trường ──────────────────────────────────────────────────
def _docker_ready() -> bool:
    """Docker chỉ dùng được khi CÓ CLI **và** daemon đang chạy.

    Kiểm mỗi `shutil.which("docker")` là chưa đủ: máy cài Docker Desktop nhưng
    chưa bật thì CLI vẫn có, mọi lệnh vẫn fail. Đó là trạng thái phổ biến nhất
    trong phòng máy.
    """
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(
            ["docker", "info"], capture_output=True, timeout=25
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


DOCKER_READY = _docker_ready()

needs_docker = pytest.mark.skipif(
    not DOCKER_READY, reason="không có Docker đang chạy — Block 2 tính điểm thưởng"
)
