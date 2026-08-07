# ADR 0005 — "Switch providers with one env var" is true, but not free

**Status:** accepted
**Date:** 2026-08-07

## Context

The design claims switching between Gemini and OpenAI is a single environment
variable. At the level of code, that is accurate: `llm/__init__.py` builds one
client or the other and nothing above the interface knows which.

The claim is incomplete in a way that matters operationally.

## What the abstraction does not cover

**Structured-output reliability differs.** Both clients request native JSON mode
where the provider offers it. The malformed-JSON rate is not the same between
them, and `_parse_json` returning `None` is not a neutral event — it aborts the
turn with an apology after paying for the call. A provider swap can therefore
change the *user-visible failure rate* without changing a line of application
code.

**Prompt behaviour differs.** The four system prompts were tuned against one
provider. Router accuracy — which action it picks, how often it drops the
magnitude word (see ADR 0003) — is a property of the model, not of the interface.

**Price tables differ, per direction.** This is why `cost.py` keys prices by
provider rather than using a flat pair. A single shared pair makes `usd_cost`
silently wrong after a swap, with nothing raising, until it meets an invoice.

**Retry semantics differ.** Rate-limit status codes and `Retry-After` behaviour
are not identical, though `transport.py` normalises the common cases.

## Decision

Keep the one-variable swap. It is genuinely valuable: it is an *operational*
lever — price, quota, latency, region — and ops must be able to pull it at 3am
without a developer.

But treat a provider switch as a **change requiring validation**, not a
configuration tweak:

1. Prices are per provider in config, and stale provider-less variables are
   logged loudly at startup rather than ignored.
2. The `usage_ledger` records `provider` and `model` **per row**, so historical
   spend prices at what it actually cost rather than at whatever is configured
   now.
3. `LLMResult.attempts` is logged, so a provider that is degraded is visible
   before it becomes user-visible.
4. `agent_step` records `schema_invalid` distinctly from `llm_error`, so the
   malformed-JSON rate is measurable per provider rather than inferred.

## Consequences

The lever stays. What changes is that pulling it is observable: schema-invalid
rate, attempt counts and per-provider cost are all measured, so a swap that makes
things worse shows up in a dashboard rather than in a support queue.
