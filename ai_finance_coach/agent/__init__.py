"""Agent logic — DO NOT EDIT — there is no TODO in here.

    orchestrator.py  one turn end to end: router → analyst(s)
    prompts.py       4 prompts
    schemas.py       output schemas (pydantic) — also what gets fed into the prompt
    profile.py       financial profile + in-memory session store
    categories.py    spending-category normalisation

No agent framework, no vendor SDK. Model calls live in `ai_finance_coach/llm/`,
and this whole layer is about 300 lines of Python you can read top to bottom.

You do not edit this directory. You MEASURE it — see `ai_finance_coach/observability/`.
"""

from .orchestrator import run_turn

__all__ = ["run_turn"]
