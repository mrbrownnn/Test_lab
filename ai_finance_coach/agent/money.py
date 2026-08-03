"""Tiền tệ: VND — KHÔNG SỬA.

Toàn bộ số tiền trong service này là **đồng Việt Nam**, lưu dưới dạng số nguyên
đồng (không phải nghìn đồng, không phải triệu đồng).

    "10 triệu"    →  10_000_000
    "2,4 triệu"   →   2_400_000
    "600 nghìn"   →     600_000

VÌ SAO CẦN MỘT BỘ PHÂN TÍCH RIÊNG DÙ ĐÃ CÓ MODEL TRÍCH XUẤT

Model đọc "10 triệu" và trả về... có khi là ``10000000``, có khi là ``10``, có
khi là ``400`` vì nó tự quy đổi sang USD. Cả ba đều là JSON hợp lệ, cả ba đều
qua được pydantic, và chỉ cái đầu đúng.

Sai đơn vị một triệu lần thì mọi phân tích sau đó đều vô nghĩa — mà không có
exception nào, không có test schema nào bắt được. Nên có một tầng kiểm tra tất
định đối chiếu lại với câu gốc của người dùng: xem ``suy_ra_bac()``.

VÌ SAO KHÔNG DÙNG float CHO TIỀN

Ở đây float là chấp nhận được vì ta chỉ ước lượng ngân sách, không hạch toán sổ
sách. Nhưng đừng bê cách này sang một hệ thống thanh toán thật — ở đó phải là
số nguyên đồng hoặc ``Decimal``.
"""

from __future__ import annotations

import re
from typing import Optional

# Bậc đơn vị tiếng Việt. Thứ tự trong regex quan trọng: "nghìn tỷ" phải được thử
# trước "tỷ", nếu không "tỷ" khớp trước và ta mất mất bậc lớn hơn.
BAC = {
    "nghìn tỷ": 1_000_000_000_000,
    "nghin ty": 1_000_000_000_000,
    "tỷ": 1_000_000_000,
    "ty": 1_000_000_000,
    "triệu": 1_000_000,
    "trieu": 1_000_000,
    "tr": 1_000_000,
    "nghìn": 1_000,
    "nghin": 1_000,
    "ngàn": 1_000,
    "ngan": 1_000,
    "k": 1_000,
}

_SO = r"(\d+(?:[.,]\d+)?)"
_TU_BAC = "|".join(sorted(BAC, key=len, reverse=True))
_MAU_TIEN = re.compile(rf"{_SO}\s*({_TU_BAC})\b", re.I)


def _ve_so(chuoi: str) -> float:
    """Đổi chuỗi số kiểu Việt sang float.

    ``"2,4"`` là hai phẩy bốn, không phải hai nghìn bốn. Còn ``"2.400"`` thì dấu
    chấm là phân cách nghìn. Phân biệt bằng số chữ số sau dấu.
    """
    chuoi = chuoi.strip()
    if "," in chuoi:
        return float(chuoi.replace(".", "").replace(",", "."))
    if "." in chuoi:
        phan = chuoi.split(".")
        # "2.400" -> phan cach nghin;  "2.4" -> thap phan
        if len(phan[-1]) == 3:
            return float(chuoi.replace(".", ""))
    return float(chuoi)


def phan_tich_tien(text: str) -> Optional[float]:
    """Rút số tiền đầu tiên trong câu, quy về đồng.

    Args:
        text: Câu người dùng viết.

    Returns:
        Số tiền tính bằng đồng, hoặc None nếu không tìm thấy đơn vị nào.
        Số trần không kèm đơn vị ("8000") trả về None — xem ``suy_ra_bac``.

    Examples:
        >>> phan_tich_tien("lương của tôi 10 triệu")
        10000000.0
        >>> phan_tich_tien("tiền nhà 2,4 triệu")
        2400000.0
        >>> phan_tich_tien("tiền ăn 600 nghìn")
        600000.0
        >>> phan_tich_tien("thu nhập 8000") is None
        True
    """
    khop = _MAU_TIEN.search(text or "")
    if not khop:
        return None
    return _ve_so(khop.group(1)) * BAC[khop.group(2).lower()]


def suy_ra_bac(gia_tri: Optional[float], cau_goc: str) -> Optional[float]:
    """Sửa lại giá trị model trích ra, nếu nó lệch bậc so với câu gốc.

    Args:
        gia_tri: Số model trả về.
        cau_goc: Câu gốc của người dùng, để đối chiếu.

    Returns:
        Giá trị đã hiệu chỉnh, hoặc chính ``gia_tri`` nếu không có gì đáng ngờ.

    Cách quyết định:
        Chỉ can thiệp khi câu gốc có đơn vị rõ ràng ("triệu", "nghìn"...) VÀ số
        model trả về lệch bậc ít nhất 100 lần so với số ta tự phân tích. Ngưỡng
        rộng như vậy là cố ý: ta muốn bắt lỗi "10 triệu → 10", không muốn tranh
        cãi với model về chuyện làm tròn.

    Examples:
        >>> suy_ra_bac(10, "lương 10 triệu")        # model quên nhân bậc
        10000000.0
        >>> suy_ra_bac(10_000_000, "lương 10 triệu")  # model đã đúng
        10000000.0
        >>> suy_ra_bac(8_000_000, "thu nhập 8000000")  # không có đơn vị, giữ nguyên
        8000000.0
    """
    if gia_tri is None:
        return None
    tu_cau = phan_tich_tien(cau_goc)
    if tu_cau is None or tu_cau == 0:
        return gia_tri
    if gia_tri == 0:
        return tu_cau
    ty_le = tu_cau / gia_tri
    return tu_cau if ty_le >= 100 or ty_le <= 0.01 else gia_tri


def dinh_dang(so_tien: float) -> str:
    """Định dạng tiền theo kiểu Việt Nam, dùng dấu chấm phân cách nghìn.

    Examples:
        >>> dinh_dang(8_000_000)
        '8.000.000đ'
        >>> dinh_dang(0)
        '0đ'
    """
    return f"{so_tien:,.0f}".replace(",", ".") + "đ"
