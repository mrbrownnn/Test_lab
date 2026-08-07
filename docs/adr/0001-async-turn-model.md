# ADR 0001 — Accept turns, do not serve them

**Status:** accepted
**Date:** 2026-08-07

## Context

One turn is up to five sequential model calls and runs for tens of seconds. The
previous design served that inside the HTTP request, synchronously, with no
streaming.

That single decision caused four separate problems, and they were being treated
as four unrelated bugs:

1. The request outlives ordinary proxy and load-balancer timeouts. The client
   sees a 504 while the work continues and completes, unread.
2. A client that disconnects — mobile network, backgrounded app, refresh — has
   already been charged for work nobody will read. There is no way to reattach.
3. A rollout has to drain for longer than a single turn, which is longer than any
   sensible health-check timeout. The two constraints are irreconcilable.
4. Retrying means the user retypes. There is no handle to retry *against*.

## Decision

`POST /v1/sessions/{id}/turns` returns **202 Accepted** with a turn id. The work
is queued. The answer arrives over `GET /v1/turns/{id}/events` as Server-Sent
Events, or by polling `GET /v1/turns/{id}` for clients that cannot hold a
connection.

A turn is a **row with a status**, not a log line.

## Consequences

All four problems dissolve rather than being individually mitigated:

- Every gateway request finishes in milliseconds, so proxy timeouts are
  irrelevant and the gateway drains in seconds.
- A disconnected client reconnects and resumes from `Last-Event-ID`. Events are
  replayed from Postgres, then the stream attaches to the live channel — pub/sub
  alone would lose whatever happened during the gap.
- The gateway and the worker now have *different* scaling and draining profiles,
  which is correct: one scales on request rate, the other on queue depth.
- Retry is idempotent, keyed by `Idempotency-Key`.

**What this costs.** The client is more complex: it must handle 202, hold an SSE
connection, and resume. A synchronous endpoint is genuinely simpler to consume,
and for a service whose answers took 200ms it would be the right choice. It does
not survive contact with a 40-second answer.

**What it does not fix.** A turn still has no partial output — the user waits for
the whole thing. Token-level streaming from the provider through to the client is
the obvious next step and is not built here.
