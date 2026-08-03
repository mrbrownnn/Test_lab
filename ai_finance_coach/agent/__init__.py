"""Logic agent — KHÔNG SỬA — không có TODO nào ở đây.

    orchestrator.py  vòng chạy một lượt: router → analyst(s)
    prompts.py       4 prompt
    schemas.py       schema đầu ra (pydantic) — cũng là thứ nhồi vào prompt
    profile.py       hồ sơ tài chính + kho phiên trong RAM
    categories.py    chuẩn hóa category chi tiêu

Không framework agent, không SDK của nhà cung cấp. Việc gọi model nằm ở
`ai_finance_coach/llm/`, và cả tầng này chỉ khoảng 300 dòng Python đọc được từ đầu đến cuối.

Bạn không sửa thư mục này. Bạn ĐO nó — xem `ai_finance_coach/observability/`.
"""

from .orchestrator import run_turn

__all__ = ["run_turn"]
