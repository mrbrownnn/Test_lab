"""Chuyển kết quả analyst thành câu trả lời cho người dùng — KHÔNG SỬA.

VẤN ĐỀ NÀY FILE SINH RA ĐỂ GIẢI

``reply`` trả về cho người dùng vốn chỉ lấy từ ROUTER, mà router chạy TRƯỚC các
analyst. Hệ quả: service trả tiền cho một lệnh gọi model để sinh ra kế hoạch tài
chính, rồi kế hoạch đó nằm im trong panel bên phải, còn ô chat thì hiển thị một
câu router bịa ra khi chưa biết gì::

    người dùng:  "lên kế hoạch giùm tôi"
    savings:ok   → SavingsStrategy đầy đủ, đã validate
    ô chat hiện: "Bạn có thể cho tôi biết chi tiêu hàng tháng không?"

Người dùng hỏi kế hoạch, service làm ra kế hoạch, và người dùng không đọc được nó.

CÁCH GIẢI: DỰNG CÂU TRẢ LỜI TỪ DỮ LIỆU ĐÃ VALIDATE

Không gọi thêm model. Dữ liệu đã đi qua pydantic rồi, nên chỉ cần đọc ra thành
câu. Rẻ hơn (0 token), nhanh hơn (0 ms), và không bao giờ bịa số — đó là ba lý do
nên làm phần này bằng code chứ không bằng một lệnh gọi model nữa.
"""

from __future__ import annotations

from typing import Any, Optional

from .money import dinh_dang


def _so_thang_dat_muc_tieu(profile: dict) -> Optional[int]:
    """Bao nhiêu tháng thì đạt mục tiêu tiết kiệm, tính từ hồ sơ.

    Args:
        profile: Hồ sơ tài chính.

    Returns:
        Số tháng làm tròn lên, hoặc None nếu thiếu dữ liệu hoặc không dư đồng nào.

    Lưu ý:
        Đây là phép chia, không phải suy luận — nên để code làm. Model tính nhẩm
        cũng ra số, nhưng ra số khác nhau ở những lượt khác nhau.
    """
    muc_tieu = float(profile.get("savings_goal") or 0)
    thu_nhap = float(profile.get("monthly_income") or 0)
    chi_tieu = sum(float(v or 0) for v in (profile.get("expenses") or {}).values())
    du = thu_nhap - chi_tieu
    if muc_tieu <= 0 or du <= 0:
        return None
    return int(-(-muc_tieu // du))  # làm tròn LÊN


def _dong(nhan: str, gia_tri: str) -> str:
    return f"• {nhan}: {gia_tri}"


def tom_tat_savings(data: dict[str, Any], profile: dict) -> str:
    """Dựng câu trả lời cho kế hoạch tiết kiệm."""
    phan = []
    quy = data.get("emergency_fund") or {}
    if quy.get("recommended_amount"):
        phan.append(_dong("Quỹ khẩn cấp nên có", dinh_dang(float(quy["recommended_amount"]))))
    if quy.get("current_status"):
        phan.append(_dong("Tình trạng hiện tại", str(quy["current_status"])))

    thang = _so_thang_dat_muc_tieu(profile)
    if thang:
        muc_tieu = dinh_dang(float(profile["savings_goal"]))
        du = float(profile.get("monthly_income") or 0) - sum(
            float(v or 0) for v in (profile.get("expenses") or {}).values()
        )
        phan.append(
            _dong(f"Để đạt {muc_tieu}", f"dành {dinh_dang(du)}/tháng → khoảng {thang} tháng")
        )

    for r in (data.get("recommendations") or [])[:4]:
        muc = str(r.get("category", "")).strip()
        tien = r.get("amount")
        ly_do = str(r.get("rationale") or "").strip()
        mo_ta = dinh_dang(float(tien)) if tien else ""
        if ly_do:
            mo_ta = f"{mo_ta} — {ly_do}" if mo_ta else ly_do
        if muc:
            phan.append(_dong(muc, mo_ta or "—"))

    return "\n".join(phan)


def tom_tat_budget(data: dict[str, Any], profile: dict) -> str:
    """Dựng câu trả lời cho phân tích chi tiêu."""
    phan = []
    if data.get("total_expenses"):
        phan.append(_dong("Tổng chi mỗi tháng", dinh_dang(float(data["total_expenses"]))))

    nhom = data.get("spending_categories") or []
    if nhom:
        top = sorted(nhom, key=lambda x: float(x.get("amount") or 0), reverse=True)[:3]
        mo_ta = ", ".join(
            f"{c.get('category')} {dinh_dang(float(c.get('amount') or 0))}" for c in top
        )
        phan.append(_dong("Chiếm nhiều nhất", mo_ta))

    for r in (data.get("recommendations") or [])[:4]:
        loi_khuyen = str(r.get("recommendation") or "").strip()
        tiet_kiem = r.get("potential_savings")
        if loi_khuyen:
            duoi = f" (tiết kiệm ~{dinh_dang(float(tiet_kiem))}/tháng)" if tiet_kiem else ""
            phan.append(f"• {loi_khuyen}{duoi}")

    return "\n".join(phan)


def tom_tat_debt(data: dict[str, Any], profile: dict) -> str:
    """Dựng câu trả lời cho kế hoạch trả nợ."""
    phan = []
    if data.get("total_debt"):
        phan.append(_dong("Tổng nợ", dinh_dang(float(data["total_debt"]))))

    ke_hoach = data.get("payoff_plans") or {}
    for ten, nhan in (("avalanche", "Trả lãi cao trước"), ("snowball", "Trả khoản nhỏ trước")):
        kh = ke_hoach.get(ten) or {}
        if kh.get("months_to_payoff"):
            lai = kh.get("total_interest")
            duoi = f", tổng lãi {dinh_dang(float(lai))}" if lai else ""
            phan.append(_dong(nhan, f"{kh['months_to_payoff']} tháng{duoi}"))

    for r in (data.get("recommendations") or [])[:3]:
        tieu_de = str(r.get("title") or "").strip()
        if tieu_de:
            phan.append(f"• {tieu_de}")

    return "\n".join(phan)


_BANG = {
    "savings": tom_tat_savings,
    "budget": tom_tat_budget,
    "debt": tom_tat_debt,
}


def tom_tat(kind: str, data: Optional[dict], profile: dict) -> str:
    """Dựng câu trả lời cho một analyst bất kỳ.

    Args:
        kind: ``"budget"``, ``"savings"`` hoặc ``"debt"``.
        data: Kết quả đã validate, hoặc None nếu analyst hỏng.
        profile: Hồ sơ tài chính, dùng để tính thêm vài con số.

    Returns:
        Chuỗi nhiều dòng, hoặc rỗng nếu không có gì để nói. Bên gọi tự quyết định
        có ghép vào ``reply`` hay không.
    """
    if not data or kind not in _BANG:
        return ""
    try:
        return _BANG[kind](data, profile)
    except (TypeError, ValueError, KeyError):
        # Dữ liệu đã qua pydantic nên hiếm khi vào đây, nhưng một câu trả lời
        # thiếu vài dòng vẫn tốt hơn một request 500.
        return ""
