"""Grading infrastructure — PROVIDED, do not edit.

Each test is tagged with a rubric item:

    @rubric("3.1", 5, "start_draining bật cờ và gọi lại handler cũ")
    def test_...():

One rubric item may have SEVERAL tests. The item only scores when **all** of its
tests pass — getting it half right is not getting it right.

Run:
    pytest                                   grade everything
    pytest tests/test_block3_lifecycle.py    grade one block
    pytest -q                                terser, the scoreboard still prints in full
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

# ── Blocks and their point caps ───────────────────────────────────────────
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
    """Attach a test to a rubric item. Several tests on one item score it once."""
    return pytest.mark.rubric(item=item, points=points, desc=desc)


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "rubric(item, points, desc): attach a test to a scoreboard item"
    )


def pytest_runtest_logreport(report):
    if report.when != "call" and not (report.when == "setup" and report.skipped):
        return
    marker = next((m for m in getattr(report, "rubric_marker", []) or []), None)
    if marker is None:
        return
    entry = _ITEMS.setdefault(
        marker["item"],
        {"points": marker["points"], "desc": marker["desc"], "results": [], "skips": 0},
    )
    if report.skipped:
        entry["skips"] += 1
    elif report.when == "call":
        entry["results"].append(report.passed)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Attach the rubric info to the report so the hook above can read it."""
    outcome = yield
    report = outcome.get_result()
    mark = item.get_closest_marker("rubric")
    report.rubric_marker = [mark.kwargs] if mark else []


# ── End-of-session scoreboard ─────────────────────────────────────────────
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

        # A skipped item counts in neither the NUMERATOR nor the DENOMINATOR.
        # Keeping it in the denominator would cost the student points for a test
        # their environment could not run.
        active = {k: v for k, v in items.items() if v["results"] or not v["skips"]}
        earned = sum(v["points"] for v in active.values() if v["results"] and all(v["results"]))
        possible = sum(v["points"] for v in active.values())

        write("")
        if not active:
            write(f"  {title:<44} SKIP  (bỏ qua, tính điểm thưởng)")
            bonus_possible += cap
        else:
            note = "" if possible == cap else f"   (bỏ qua {cap - possible}đ)"
            write(f"  {title:<44} {earned:>3}/{possible}{note}")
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

    remaining = [
        k
        for k, v in sorted(_ITEMS.items())
        if not (v["results"] and all(v["results"])) and not v["skips"]
    ]
    if remaining:
        write(f"  Việc tiếp theo: {remaining[0]}  —  {_ITEMS[remaining[0]]['desc']}")
    else:
        write("  Không còn mục nào chưa đạt.")
    write("")


# ── Environment prerequisites ─────────────────────────────────────────────
def _docker_ready() -> bool:
    """Docker is only usable when the CLI EXISTS **and** the daemon is running.

    Checking `shutil.which("docker")` alone is not enough: a machine with Docker
    Desktop installed but not started still has the CLI, and every command still
    fails. That is the most common state in a computer lab.
    """
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=25).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


DOCKER_READY = _docker_ready()

needs_docker = pytest.mark.skipif(
    not DOCKER_READY, reason="không có Docker đang chạy — Block 2 tính điểm thưởng"
)
