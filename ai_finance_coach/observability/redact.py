"""Che dữ liệu nhạy cảm khỏi log.

BLOCK 4 — 1 TODO: 4.1

Luật tuyệt đối của service này: ``profile`` chứa thu nhập, các khoản nợ và chi
tiêu của người thật.

    Được log   : số lượng category, số khoản nợ, độ dài chuỗi, số token.
    Không log  : giá trị.

Log lộ dữ liệu tài chính không phải lỗi nhỏ. Ở nhiều nước đó là vi phạm pháp lý,
và log thì được sao chép sang hệ thống khác, giữ hàng tháng, và nhiều người đọc
được hơn database.
"""

from __future__ import annotations

from typing import Any


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.1: Mô tả hình dạng hồ sơ tài chính, không lộ nội dung
# ═══════════════════════════════════════════════════════════════════════════
def shape_of(profile: Any) -> dict:
    """Tóm tắt HÌNH DẠNG của hồ sơ tài chính để đưa vào log.

    Yêu cầu: trả về một dict mô tả hồ sơ có những gì và bao nhiêu, tuyệt đối
    không chứa bất kỳ con số tiền nào.

    Đầu vào:
        profile: Hồ sơ tài chính. Có thể là dict, cũng có thể là None hoặc kiểu
            khác — hàm phải chịu được cả hai.

    Đầu ra:
        Không phải dict → ``{"present": False}``

        Là dict → bốn khóa::

            {"present": True,
             "has_income": bool(profile.get("monthly_income")),
             "expense_categories": <số key trong profile["expenses"]>,
             "debt_count": <số phần tử trong profile["debts"]>}

    Gợi ý:
        1. ``isinstance(profile, dict)`` — không phải thì trả về sớm
        2. ``has_income``: ép ``profile.get("monthly_income")`` về bool
        3. ``expense_categories``: đếm ``len()`` của ``profile["expenses"]``
        4. ``debt_count``: đếm ``len()`` của ``profile["debts"]``

    Lưu ý:
        - ``expenses`` và ``debts`` có thể vắng mặt hoặc bằng None. Dùng
          ``profile.get("expenses") or {}`` để không nổ ``TypeError``.
        - Thu nhập bằng 0 phải cho ``has_income = False``, không phải True.
        - Đây là TODO đầu tiên của Block 4 vì khi bắt đầu thêm log, phản xạ tự
          nhiên là dump cả state ra cho dễ debug. Viết hàm này trước nghĩa là
          bạn đã có sẵn cách làm đúng ngay lúc cần nó nhất.

    Ví dụ:
        >>> shape_of({"monthly_income": 8000,
        ...           "expenses": {"Housing": 2400, "Food": 600},
        ...           "debts": [{"name": "Car"}]})
        {'present': True, 'has_income': True, 'expense_categories': 2, 'debt_count': 1}

        Nhìn kết quả là biết state đã có dữ liệu chưa, mà không ai biết người đó
        kiếm bao nhiêu tiền.

        Test sẽ chạy một lượt chat với thu nhập 123456 rồi khẳng định chuỗi
        ``"123456"`` KHÔNG xuất hiện ở bất kỳ đâu trong toàn bộ log thu được.
    """
    raise NotImplementedError("TODO 4.1: xem hướng dẫn ngay trên")
