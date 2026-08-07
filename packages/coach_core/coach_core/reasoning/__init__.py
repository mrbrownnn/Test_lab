"""Reasoning layer — deterministic, LLM-free — DO NOT EDIT.

The model does not do the reasoning. It explains, summarises and phrases the
result. Everything that has to be *correct* happens here, in plain Python, where
it is cheap, deterministic and testable offline.

    User
      ↓
    Conversation Manager        agent/conversation.py
      ↓
    Planner                     reasoning/planner.py      Layer 3
      ↓
    Reasoning Engine            reasoning/engine.py
      ↓
    Execution Plan              reasoning/planner.py      Layer 3
      ↓
    Tool Orchestrator           agent/orchestrator.py
      ↓
    Reflection                  reasoning/review.py       Layer 7
      ↓
    LLM Response Generator      agent/prompts.RESPONSE_SYSTEM   Layer 8
      ↓
    User

THE EIGHT LAYERS

    facts.py       Layer 1  gather what is known — no inference
    rules.py       Layer 2  business rules → findings (codes + numbers, no prose)
    planner.py     Layer 3  decide strategy: ask or answer, which tools, which stages
    insights.py    Layer 4  turn findings into conclusions a person can act on
    tradeoffs.py   Layer 5  weigh options against each other and pick one
    constraints.py Layer 6  is the plan arithmetically possible? repair it if not
    review.py      Layer 7  quality checklist before anything is sent
    report.py      the 7-section advisory contract handed to Layer 8

WHY THIS IS NOT PROMPT ENGINEERING

Ask a model "is this financial plan feasible?" and you get a plausible answer
that changes between runs. Ask Python whether ``living + debt + saving`` exceeds
income and you get the same answer every time, for free, in microseconds.

The split is deliberate: arithmetic, business rules and feasibility belong in
code; wording belongs to the model.
"""

from __future__ import annotations

from .engine import PlanningResult, ReasoningResult, conclude_turn, plan_turn, run
from .facts import Debt, Facts, collect
from .planner import Allocation, Plan, Stage
from .report import AdvisoryReport
from .review import Review

__all__ = [
    "AdvisoryReport",
    "Allocation",
    "Debt",
    "Facts",
    "Plan",
    "PlanningResult",
    "ReasoningResult",
    "Review",
    "Stage",
    "collect",
    "conclude_turn",
    "plan_turn",
    "run",
]
