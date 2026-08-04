"""Rubric lock — PROVIDED.

This file does NOT grade student work. It grades **the assignment itself**.

WHY IT EXISTS

This codebase will keep growing: prompt-injection defence, rate limiting,
retries, circuit breakers... Every addition is a chance to accidentally drift the
rubric — a stray `@rubric` in a new place, a score "rounded" for balance, an item
split in two.

The damage does not show up straight away. It shows up when two cohorts sit the
same lab under different scoring, and nobody knows since when.

THE RULE
    Students are graded on exactly the 10 TODOs + Dockerfile + deploy, nothing else.

Changing the rubric means changing this file first — deliberately, visible in the
diff, not as a side effect of a security PR.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import BLOCKS

TESTS = Path(__file__).resolve().parent

# Test files that must NOT carry points: they protect the PROVIDED code, not the
# student's work.
NO_POINTS_FILES = {"test_security_injection.py", "test_rubric_lock.py",
                   "test_conversation.py", "test_reasoning.py"}

_RUBRIC = re.compile(r'@rubric\(\s*"([\d.]+)"\s*,\s*(\d+)\s*,')


def scan_rubric() -> dict[str, int]:
    """{item id: points}. Fails if the same item is assigned two different scores."""
    points: dict[str, int] = {}
    for f in sorted(TESTS.glob("test_*.py")):
        for item, pts in _RUBRIC.findall(f.read_text(encoding="utf-8")):
            pts = int(pts)
            if item in points and points[item] != pts:
                pytest.fail(f"item {item} is worth {points[item]} here and {pts} elsewhere")
            points[item] = pts
    return points


def test_total_is_exactly_100():
    assert sum(scan_rubric().values()) == 100


@pytest.mark.parametrize("prefix", sorted(BLOCKS))
def test_each_block_matches_its_cap(prefix):
    """A block's items must add up to the cap declared in conftest."""
    title, cap = BLOCKS[prefix]
    actual = sum(p for item, p in scan_rubric().items() if item.split(".")[0] == prefix)
    assert actual == cap, f"{title}: items add up to {actual} but the declared cap is {cap}"


def test_added_features_carry_no_points():
    """Injection defence, rate limiting and so on are PROVIDED code — students do not
    write them, so they must not be graded."""
    for filename in NO_POINTS_FILES:
        f = TESTS / filename
        if not f.exists():
            continue
        found = _RUBRIC.findall(f.read_text(encoding="utf-8"))
        assert not found, (
            f"{filename} carries points {found} — this file tests provided code, "
            "not a student TODO"
        )


def test_no_rubric_item_is_missing():
    """All 10 student TODOs have to be present, with no gaps."""
    points = scan_rubric()
    for i in range(1, 6):
        assert f"3.{i}" in points, f"no rubric item for TODO 3.{i}"
        assert f"4.{i}" in points, f"no rubric item for TODO 4.{i}"


def test_requirements_is_ascii_only():
    """``requirements.txt`` has to be readable as cp1252.

    pip reads requirements files using the system locale, NOT UTF-8. On Windows
    the default locale is cp1252, so a single accented character in this file
    kills every Windows student on the very first command of the lab::

        UnicodeDecodeError: 'charmap' codec can't decode byte 0x8d

    The error happens BEFORE they can run anything, so no scoreboard points at
    the cause. Vietnamese notes belong in the README.
    """
    raw = (TESTS.parent / "requirements.txt").read_bytes()
    try:
        raw.decode("cp1252")
    except UnicodeDecodeError as err:
        line_no = raw[: err.start].count(b"\n") + 1
        pytest.fail(
            f"requirements.txt has a non-ASCII character on line {line_no} (byte {err.start}). "
            "pip on Windows will not be able to read this file."
        )


def test_the_10_todos_are_worth_50_points():
    """25 (Block 3) + 25 (Block 4). This is the code students actually write."""
    points = scan_rubric()
    todo = sum(p for item, p in points.items() if item.split(".")[0] in ("3", "4"))
    assert todo == 50
