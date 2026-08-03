"""Khóa thang điểm — CHO SẴN.

File này KHÔNG chấm bài của học viên. Nó chấm **bộ đề**.

VÌ SAO CẦN

Codebase này sẽ còn: chống prompt injection, rate limit, retry,
circuit breaker... Mỗi lần thêm là một lần có nguy cơ vô tình làm trôi thang điểm
— thêm một `@rubric` ở chỗ mới, sửa số điểm cho "cân", tách một mục làm đôi.

Hậu quả không lộ ra ngay. Nó lộ ra khi hai lớp học cùng một bài lại có thang điểm
khác nhau, và không ai biết từ lúc nào.

NGUYÊN TẮC
    Học viên bị chấm trên đúng 10 TODO + Dockerfile + deploy, không gì khác.

Muốn đổi thang điểm thì phải sửa file này trước — cố ý, nhìn thấy được trong
diff, không phải tác dụng phụ của một PR về bảo mật.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import BLOCKS

TESTS = Path(__file__).resolve().parent

# Các file test KHÔNG được phép mang điểm: chúng bảo vệ code CHO SẴN, không phải
# bài của học viên.
KHONG_MANG_DIEM = {"test_security_injection.py", "test_rubric_lock.py",
                   "test_conversation.py"}

_RUBRIC = re.compile(r'@rubric\(\s*"([\d.]+)"\s*,\s*(\d+)\s*,')


def quet_rubric() -> dict[str, int]:
    """{mã mục: điểm}. Ném lỗi nếu cùng một mục bị gán hai mức điểm khác nhau."""
    diem: dict[str, int] = {}
    for f in sorted(TESTS.glob("test_*.py")):
        for item, pts in _RUBRIC.findall(f.read_text(encoding="utf-8")):
            pts = int(pts)
            if item in diem and diem[item] != pts:
                pytest.fail(f"mục {item} được gán {diem[item]}đ ở chỗ này và {pts}đ ở chỗ khác")
            diem[item] = pts
    return diem


def test_tong_diem_dung_100():
    assert sum(quet_rubric().values()) == 100


@pytest.mark.parametrize("prefix", sorted(BLOCKS))
def test_moi_block_dung_tran_diem(prefix):
    """Tổng điểm các mục của một block phải khớp trần khai báo trong conftest."""
    ten, tran = BLOCKS[prefix]
    thuc_te = sum(p for item, p in quet_rubric().items() if item.split(".")[0] == prefix)
    assert thuc_te == tran, f"{ten}: các mục cộng lại {thuc_te}đ nhưng trần khai báo {tran}đ"


def test_tinh_nang_them_vao_khong_mang_diem():
    """Chống injection, rate limit, v.v. là code CHO SẴN — học viên không viết,
    nên không được chấm."""
    for ten_file in KHONG_MANG_DIEM:
        f = TESTS / ten_file
        if not f.exists():
            continue
        found = _RUBRIC.findall(f.read_text(encoding="utf-8"))
        assert not found, (
            f"{ten_file} đang mang điểm {found} — file này test code cho sẵn, "
            "không phải TODO của học viên"
        )


def test_khong_mat_muc_nao():
    """Đúng 10 TODO của học viên phải có mặt, không thiếu mục nào."""
    diem = quet_rubric()
    for i in range(1, 6):
        assert f"3.{i}" in diem, f"thiếu mục chấm cho TODO 3.{i}"
        assert f"4.{i}" in diem, f"thiếu mục chấm cho TODO 4.{i}"


def test_requirements_khong_co_dau_tieng_viet():
    """``requirements.txt`` phải đọc được bằng cp1252.

    pip đọc file requirements bằng locale của hệ thống, KHÔNG phải UTF-8. Trên
    Windows locale mặc định là cp1252, nên một chữ có dấu trong file này là mọi
    học viên Windows chết ngay ở lệnh đầu tiên của bài::

        UnicodeDecodeError: 'charmap' codec can't decode byte 0x8d

    Lỗi xảy ra TRƯỚC khi họ chạy được bất cứ thứ gì, nên không có bảng điểm nào
    chỉ ra nguyên nhân. Ghi chú tiếng Việt để ở README.
    """
    raw = (TESTS.parent / "requirements.txt").read_bytes()
    try:
        raw.decode("cp1252")
    except UnicodeDecodeError as err:
        dong = raw[: err.start].count(b"\n") + 1
        pytest.fail(
            f"requirements.txt có ký tự ngoài ASCII ở dòng {dong} (byte {err.start}). "
            "pip trên Windows sẽ không đọc được file này."
        )


def test_10_todo_chiem_dung_50_diem():
    """25 (Block 3) + 25 (Block 4). Đây là phần code học viên thực sự viết ra."""
    diem = quet_rubric()
    todo = sum(p for item, p in diem.items() if item.split(".")[0] in ("3", "4"))
    assert todo == 50
