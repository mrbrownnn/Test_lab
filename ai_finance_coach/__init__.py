"""AI Financial Coach — an AI service that runs on the web.

    settings.py     12-factor config, read entirely from environment variables
    main.py         FastAPI wiring: router + middleware + lifespan
    llm/            direct HTTP calls to the Gemini / OpenAI APIs
    agent/          orchestrator + prompts + schemas   — DO NOT EDIT
    api/            HTTP endpoints                     — health.py: Block 3
    observability/  logging, cost, redaction           — Block 4
    runtime/        graceful shutdown                  — Block 3
    web/            static chat page
"""
