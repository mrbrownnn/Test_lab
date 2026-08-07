# ADR 0002 — The reasoning layer is a library, not a service

**Status:** accepted
**Date:** 2026-08-07

## Context

The system was asked to become "multi-service". The reasoning layer — eight
deterministic stages that turn facts into a checked financial plan — is the most
substantial component by line count, and the obvious candidate to extract.

## Decision

It stays a library inside `coach_core`. There are two deployables: **gateway**
and **worker**.

## Rationale

`coach_core.reasoning` performs **no I/O at all**. No network, no database, no
clock beyond what is passed in. It is a pure function from session state to an
advisory report.

Making a pure function into a service adds, in order: a network hop, a
serialisation format, a version-skew problem between caller and callee, a new
failure mode (the reasoning service is down), a new timeout to configure, and a
new thing to deploy. It removes nothing, because there is nothing to isolate — no
credentials it holds, no resource it contends for, no independent scaling axis.
It would be a service because the word "microservice" was in the requirements.

The split that *does* exist is real and is drawn along an actual fault line:

| | gateway | worker |
|---|---|---|
| Request duration | milliseconds | tens of seconds |
| Scales on | request rate | queue depth |
| Drain window | 10s | 150s |
| Public | yes | no |
| Holds the provider API key | **no** | yes |

That last row is the strongest argument for the boundary. The gateway is the
internet-facing process and it is never granted the model API key, so an
exploited gateway cannot be turned into a free inference endpoint. Two processes
with genuinely different privilege, exposure and lifecycle is a service boundary.
Two processes with identical everything and a network call between them is not.

## Consequences

- 199 core tests run in under a second, with no database, no Redis, no provider
  key and no network. That is a direct consequence of the core importing none of
  those things, and it is the property most worth protecting.
- If the reasoning layer ever grows an expensive dependency — a Monte Carlo
  simulation needing GPU, a market-data feed — the calculus changes and this ADR
  should be revisited.

## Revisit if

Reasoning acquires I/O, an independent scaling need, or a different security
posture from the worker that runs it.
