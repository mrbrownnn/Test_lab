# ADR 0004 — Threat model: the bill is the attack surface

**Status:** accepted
**Date:** 2026-08-07

## Context

The previous design contained a careful, well-written threat model about prompt
injection: an attacker crafting a message that forces the router to choose
`full`, burning four model calls instead of one.

It was analysing the wrong attacker.

`/chat` had **no authentication, no rate limit, and no spend budget**. Anyone
with the URL could drain the operator API key with a shell loop:

```sh
while true; do curl -X POST .../chat -d '{"message":"phan tich"}'; done
```

No injection required. No cleverness required. That hole was larger than the one
three paragraphs had been written about.

`MAX_STEPS=4` capped calls **within one turn**. Nothing capped turns. And cost is
`calls x context`, where context grows with conversation length — forty turns
cost far more than three at identical `MAX_STEPS`.

## Decision

Order the threats by expected loss, and build the controls in that order.

### 1. Unauthenticated volume — highest expected loss

- OIDC bearer tokens. Signature against JWKS, `alg` against an allow-list (never
  the token's own header), `iss` and `aud` checked, `exp`/`nbf` with 30s leeway.
- Token bucket per IP **before** authentication, so a flood cannot reach the
  verifier — which does public-key crypto per request — at full rate.
- Token bucket per user for turns, a separate cheaper one for reads.

### 2. Authenticated over-use

- Daily **token budget** per user, reserved before the turn is queued and settled
  against actual afterwards. Reserve-then-settle rather than charge-after:
  charging after enforces the limit one turn late, and one turn is up to five
  model calls — enough for a loop to stay permanently ahead of its own ceiling.
- A lost settle leaves the user **over**-charged. That is the correct direction:
  an over-charge is visible and refundable, an under-charge is unbounded.
- 402, not 429, when the budget is exhausted. 429 means "slow down"; a client
  that slows down still never gets through. 402 is the true statement.

### 3. Prompt injection — real, and third

Still fully defended: normalise, scan, fence with a per-turn nonce, and force
output onto a pydantic schema. Both paths are covered, including the second-order
one where a payload planted on turn 1 detonates on turn 5 through the stored
profile.

But injection is now bounded by the two controls above. An attacker who succeeds
at forcing `full` on every turn still cannot exceed the victim's daily budget,
and the victim is an authenticated account rather than an anonymous request.

### 4. Data disclosure

- Logs record **shape, not value** — `{"has_income": true, "debt_count": 1}`,
  never the amounts. Logs are copied to other systems, retained for months, and
  read by more people than the database.
- `X-Request-Id` accepted from clients only when well-formed hex. Unvalidated, a
  newline in that header forges whole log entries.
- Session access is scoped to the owner **in the query**, not checked afterwards.
- Users can delete a session and everything derived from it.

## The observability link

The mechanism that **detects** a billing attack is the `http_request` log line
carrying `llm_calls` and `usd_cost`, plus the `usage_ledger` table.

The previous design had a `_tolerant` wrapper that let the service boot with
`record_llm_call`, `estimate_cost` and `log_access` as silent no-ops. It shipped
with its own detector disconnected.

That wrapper is **deleted**, not gated behind an environment variable. If
observability cannot record, the process fails to start. Security and
observability are one topic here, not two — and a switch that can turn the alarm
off is a switch that will eventually be found in the off position.
