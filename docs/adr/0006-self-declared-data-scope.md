# ADR 0006 — Self-declared data, and the regulatory line

**Status:** accepted
**Date:** 2026-08-07

## Context

This is a financial assistant for Vietnamese users, comparable in shape to the
advisory features in a wallet app. Two questions had to be settled before the
architecture could be: where does the data come from, and what is this product
allowed to say?

## Decision

### Data is self-declared

The user states their income, expenses, debts and goals in conversation. There is
no bank connection, no statement import, no transaction feed.

**Why:** connecting real transaction data changes the regulatory position
entirely — PCI-DSS scope if card data is touched, KYC obligations, and the
licensing questions that attach to handling payment information. Those are
answerable, but they are a different project with a different team, and building
the advisory engine first is the right order.

Statement/CSV import is the natural next step and would not cross the same lines.

### Personal data handling

A person's financial information is **sensitive personal data** under Nghị định
13/2023/NĐ-CP. The consequences are already in the architecture:

- Logs carry shape, not value (`coach_core.obs.redact`).
- Query Insights has `record_client_address = false`; pgaudit logs DDL only, not
  statement parameters.
- Postgres and Redis have no public IP.
- The user can delete a session and everything derived from it —
  `DELETE /v1/sessions/{id}` cascades to messages, turns and events.
- Nothing persists a raw provider response, because those echo the prompt and the
  prompt contains the profile.
- Data stays in `asia-southeast1`, the nearest region. Data residency is easier
  to argue about when the data has not moved.

### This is guidance, not licensed advice

The product does budgeting arithmetic and general guidance. It does not
recommend securities, insurance products, or specific financial instruments —
those attract licensing requirements this project has not met.

The reasoning layer supports this rather than merely disclaiming it:

- The 7-section advisory contract makes an **assumptions** section mandatory.
  Advice that hides its assumptions cannot be argued with, and advice that cannot
  be argued with is a horoscope with decimals.
- A **risks** section is mandatory.
- `report.confidence` and `report.caveats` carry uncertainty into the answer the
  user reads, not just into a log.
- When arithmetic checks fail twice, the plan is **withheld** rather than sent
  with a caveat. A plan that does not add up is worse than no plan, because the
  user can act on it.

## Consequences

- No transaction ingestion pipeline, no reconciliation, no categorisation model.
- Everything the user tells us is unverified by construction — which is exactly
  why ADR 0003's cross-check exists, and why it can only ever check *internal*
  consistency.
- If transaction import is added, this ADR is superseded and the compliance
  questions above must be answered before any code is written.
