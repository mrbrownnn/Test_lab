"""Chấm điểm — CHO SẴN.

    python grade.py             chấm tất cả, in bảng điểm
    python grade.py -k block3   chấm riêng một phần

Chỉ là vỏ mỏng gọi pytest. Bảng điểm do `tests/conftest.py` in ra, nên chỉ có
MỘT nguồn sự thật: thứ bạn thấy ở đây giống hệt thứ giảng viên thấy khi chạy
`pytest`. Hai đường chấm điểm song song là hai đường lệch nhau.

Xem mình đang chạy tới đâu (không chấm điểm):  python -m ai_finance_coach.doctor
"""

from __future__ import annotations

import subprocess
import sys


def main() -> int:
    return subprocess.call([sys.executable, "-m", "pytest", *sys.argv[1:]])


if __name__ == "__main__":
    raise SystemExit(main())
