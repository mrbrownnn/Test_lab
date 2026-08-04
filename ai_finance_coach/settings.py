"""12-factor configuration — DO NOT EDIT.

No configuration value is scattered through the code. Everything is read from
environment variables, in exactly one place. The same image runs on a laptop, in
CI and on Railway without a single line changing.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()

SERVICE_NAME = "ai-financial-coach"
SERVICE_VERSION = os.getenv("SERVICE_VERSION", "1.0.0")

# ─────────────────────────────────────────────────────────────────────────
# Model provider — "gemini" or "openai"
#
# This service talks straight to the provider's HTTP API, with no agent
# framework in between. Switching provider = changing ONE environment variable.
# The provider is an **operational decision** (price, quota, latency, region),
# not an architectural one — ops has to be able to switch it at 3am without a
# developer.
# ─────────────────────────────────────────────────────────────────────────
MODEL_PROVIDER = os.getenv("MODEL_PROVIDER", "gemini").strip().lower()

# ⚠ Check the model ID actually exists before running:
#   Gemini: curl -s "https://generativelanguage.googleapis.com/v1beta/models?key=$GOOGLE_API_KEY"
#   OpenAI: curl -s https://api.openai.com/v1/models -H "Authorization: Bearer $OPENAI_API_KEY"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

# Timeout for ONE model call. Without a timeout a hung call holds a concurrency
# slot forever — see Level 2.
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "60"))

# Ceiling on ANALYSIS model calls per turn: 1 router + up to 3 analysts.
#
# It caps calls, not step numbers. The response generator that phrases the final
# answer sits outside this budget and only runs when there is finished advice to
# phrase, so the worst case for one turn is 5 calls, not 4.
MAX_STEPS = int(os.getenv("MAX_STEPS", "4"))

# Maximum length of ONE user message, in characters.
# Guards against context overflow: write something very long to push the system
# prompt away from where the model pays most attention. Cutting at the
# application layer is far cheaper than paying token cost for it.
MAX_INPUT_CHARS = int(os.getenv("MAX_INPUT_CHARS", "4000"))

# ─────────────────────────────────────────────────────────────────────────
# Multi-turn conversation
# ─────────────────────────────────────────────────────────────────────────
# How many recent messages ride along with each request.
#
# This is a COST parameter, not a quality parameter. Every message kept is
# tokens paid for on EVERY later turn, not once — so doubling it doubles the
# context cost of the whole session. 16 is the middle ground: enough to remember
# a few exchanges, not enough to inflate the bill.
HISTORY_MAX_MESSAGES = int(os.getenv("HISTORY_MAX_MESSAGES", "16"))

# Stay silent long enough and it counts as a new conversation: history and
# intent are cleared.
#
# Without this limit, tomorrow's "hello" is still glued to yesterday's debt
# payoff plan. Make it too short and the user loses context while making coffee.
# 30 minutes is the common convention for web sessions.
SESSION_TIMEOUT_S = float(os.getenv("SESSION_TIMEOUT_S", "1800"))

# Below this threshold the router counts as "unsure", and a follow-up sticks to
# the previous intent instead of falling back to small talk.
ROUTER_MIN_CONFIDENCE = float(os.getenv("ROUTER_MIN_CONFIDENCE", "0.6"))

# The cloud assigns PORT and does NOT let you pick it. Hardcoding 8000 is a
# failed deploy in Block 5.
PORT = int(os.getenv("PORT", "8000"))

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Seconds to keep serving in-flight requests after receiving SIGTERM.
# Must be enough for the LONGEST SINGLE TURN (full analysis = 4 sequential model
# calls), and must be SMALLER than healthcheckTimeout in railway.toml:
#     1 agent turn  <  DRAIN_DELAY_S  <  healthcheckTimeout
DRAIN_DELAY_S = float(os.getenv("DRAIN_DELAY_S", "45"))


def model_name() -> str:
    return OPENAI_MODEL if MODEL_PROVIDER == "openai" else GEMINI_MODEL


def model_label() -> str:
    """Fully qualified name, for logs and /readyz."""
    return f"{MODEL_PROVIDER}:{model_name()}"


def api_key() -> str:
    name = "OPENAI_API_KEY" if MODEL_PROVIDER == "openai" else "GOOGLE_API_KEY"
    return os.getenv(name, "").strip()


def api_key_configured() -> bool:
    """Is there a key for the CURRENTLY SELECTED provider? Does NOT call the model — see /readyz.

    This checks exactly one key, not "some key exists". Setting GOOGLE_API_KEY
    while MODEL_PROVIDER=openai starts the service up just fine and then fails on
    the first user request — exactly the class of bug readiness exists to catch
    early.
    """
    return bool(api_key())
