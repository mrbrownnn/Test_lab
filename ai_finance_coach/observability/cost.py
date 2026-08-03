"""BLOCK 4 — Quy token ra tiền.   1 TODO: 4.2

Giá đọc từ biến môi trường, không hardcode. Nhà cung cấp đổi giá thì bạn sửa
`.env` và restart — không phải build lại image. Đây là tham số VẬN HÀNH, không
phải hằng số của chương trình.

GIÁ ĐI THEO PROVIDER
    Đổi MODEL_PROVIDER là đổi luôn bảng giá. Nếu giá nằm ở một cặp biến phẳng
    dùng chung, chuyển gemini ↔ openai sẽ khiến `usd_cost` sai âm thầm — không
    có lỗi nào báo, và bạn chỉ phát hiện khi đối chiếu với hóa đơn.

    Thứ tự ưu tiên:
        1. <PROVIDER>_PRICE_PER_1K_INPUT   trong .env    ← đặt cái này
        2. mặc định dưới đây

⚠ Số mặc định dưới đây là giá tại thời điểm viết lab. Giá thay đổi. Tra lại rồi
  ghi đè trong .env:
      https://ai.google.dev/pricing        (Gemini)
      https://openai.com/api/pricing       (OpenAI)
"""

from __future__ import annotations

import os
import sys

from ai_finance_coach.settings import MODEL_PROVIDER

# ===== KHÔNG SỬA ĐOẠN NÀY =====

# Giá USD cho 1000 token, theo từng provider: (input, output)
_DEFAULT_PRICES = {
    "gemini": ("0.00030", "0.00250"),
    "openai": ("0.00040", "0.00160"),
}


def _price(direction: str) -> float:
    """Lấy đơn giá 1K token của provider đang chọn.

    Args:
        direction: ``"INPUT"`` hoặc ``"OUTPUT"``.

    Returns:
        Đơn giá USD cho 1000 token, ưu tiên biến môi trường
        ``<PROVIDER>_PRICE_PER_1K_<direction>``, không có thì lấy mặc định.
    """
    index = 0 if direction == "INPUT" else 1
    fallback = _DEFAULT_PRICES.get(MODEL_PROVIDER, _DEFAULT_PRICES["gemini"])[index]
    return float(os.getenv(f"{MODEL_PROVIDER.upper()}_PRICE_PER_1K_{direction}", fallback))


PRICE_PER_1K_INPUT = _price("INPUT")
PRICE_PER_1K_OUTPUT = _price("OUTPUT")

# Bản cũ dùng hai biến phẳng không gắn provider. Còn sót lại trong .env thì nói
# thẳng ra là nó không có tác dụng — im lặng bỏ qua một biến cấu hình là cách
# chắc chắn để ai đó tin rằng mình đã đổi giá trong khi chưa.
for _stale in ("PRICE_PER_1K_INPUT", "PRICE_PER_1K_OUTPUT"):
    if os.getenv(_stale):
        print(
            f'{{"event":"config_ignored","severity":"WARNING","variable":"{_stale}",'
            f'"hint":"dung {MODEL_PROVIDER.upper()}_{_stale} thay the"}}',
            file=sys.stdout,
            flush=True,
        )

# ===== HẾT PHẦN KHÔNG SỬA =====


# ═══════════════════════════════════════════════════════════════════════════
# TODO 4.2: Quy số token ra tiền USD
# ═══════════════════════════════════════════════════════════════════════════
def estimate_cost(usage: dict) -> float:
    """Tính chi phí USD của MỘT lệnh gọi model.

    Yêu cầu: nhân số token đầu vào và đầu ra với đơn giá tương ứng rồi cộng lại.

    Đầu vào:
        usage: dict có thể chứa ``"prompt_tokens"`` và ``"completion_tokens"``.
            Cả hai khóa đều có thể vắng mặt hoặc bằng None.

    Đầu ra:
        Chi phí USD, làm tròn 8 chữ số thập phân. ``usage`` rỗng → ``0.0``.

    Gợi ý:
        1. ``prompt = usage.get("prompt_tokens") or 0``
        2. ``completion = usage.get("completion_tokens") or 0``
        3. ``return round(prompt / 1000 * PRICE_PER_1K_INPUT``
           ``+ completion / 1000 * PRICE_PER_1K_OUTPUT, 8)``

    Lưu ý:
        - ``usage`` rỗng (``{}``) phải trả ``0.0``, KHÔNG được nổ. Model thỉnh
          thoảng không trả về số token; thiếu số liệu là chuyện thường, sập vì
          thiếu số liệu thì không. Dùng ``or 0`` là đủ — nó xử lý cả None lẫn
          key không tồn tại.
        - Token vào và token ra KHÔNG cùng giá. Nhân chung một đơn giá là sai
          bản chất, và test sẽ bắt được.
        - Đừng hardcode đơn giá. Dùng hai hằng số ``PRICE_PER_1K_INPUT`` và
          ``PRICE_PER_1K_OUTPUT`` ở trên — chúng đã tự đọc theo provider.

    Ví dụ:
        >>> estimate_cost({"prompt_tokens": 1000, "completion_tokens": 500})
        0.00155   # với giá gemini: 0.0003 + 0.00125

        Vì sao service phải tự tính thay vì xem hóa đơn: hóa đơn cho bạn MỘT con
        số, cho CẢ THÁNG, và đến sau 30 ngày. Dòng log cho bạn chi phí của TỪNG
        request, sau 30 mili-giây. Chỉ cái thứ hai mới trả lời được "vì sao
        tháng này gấp đôi tháng trước".
    """
    raise NotImplementedError("TODO 4.2: xem hướng dẫn ngay trên")
