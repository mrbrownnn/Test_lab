"""AI Financial Coach — service AI chạy trên web.

    settings.py     cấu hình 12-factor, đọc hết từ biến môi trường
    main.py         ráp FastAPI: router + middleware + lifespan
    llm/            gọi thẳng HTTP API của Gemini / OpenAI
    agent/          orchestrator + prompt + schema   — KHÔNG SỬA
    api/            endpoint HTTP                    — health.py: Block 3
    observability/  log, cost, redact                — Block 4
    runtime/        graceful shutdown                — Block 3
    web/            trang chat tĩnh
"""
