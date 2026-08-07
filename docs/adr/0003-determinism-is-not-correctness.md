# ADR 0003 — Determinism is not correctness

**Status:** accepted
**Date:** 2026-08-07

## Context

The previous architecture document opened with:

> **Model chỉ diễn đạt, Python mới quyết định.**
> (The model only phrases; Python decides.)

That is half true, and the false half is the important one.

Python decides the **transformation**. The **inputs** to that transformation are
produced by a language model: the router extracts entities from a sentence, and
three analysts produce the figures that `constraints.py` then checks
`living + debt + saving <= income` against.

So if an analyst reads *"nợ 500 triệu"* as 50 triệu:

- Layer 6 confirms the plan is feasible — against the wrong number.
- Layer 7 passes the checklist — the wrong number is internally consistent.
- Layer 8 preserves every figure — faithfully preserving the wrong one.
- The user receives financial advice that is **wrong, perfectly consistent, and
  wearing the appearance of having been verified through eight layers.**

Determinism buys **reproducibility**, not **correctness**. The old document sold
the second while delivering the first. A deterministic pipeline makes a mistake
identical every time; it does not make it a smaller mistake.

## Decision

Add an explicit cross-check layer, `coach_core.agent.crosscheck`, and state the
principle accurately:

> **Model đề xuất, Python kiểm và quyết định phép biến đổi.**

Two independent readings of the same sentence are compared: the model's, and a
regex parser that understands Vietnamese magnitude words.

| Source | Treatment | Why |
|---|---|---|
| Router scalars (`monthly_income`, `savings_goal`) | **Corrected** | The parser read the user's actual words; the model paraphrased them. |
| Itemised debts and expenses | **Corrected**, matched positionally | A sentence carries several amounts; comparing all of them against the first corrupts the rest. |
| Analyst output | **Flagged**, never corrected | Analysts legitimately compute new numbers. There is no second reading to substitute, so the honest move is to record the doubt. |

A flag becomes a **caveat the user sees**, not a log line nobody reads. The user
is the only party who can say "no, my debt is 500 million".

## Consequences

- Values written to storage are cross-checked *before* being written. Writing the
  raw model value means a wrong magnitude is reloaded on every later turn, no
  longer traceable to the sentence that would have disproved it.
- The check is deliberately wide (a factor of 100). It exists to catch
  "10 triệu read as 10", not to argue about rounding.
- Analyst flags reduce `report.confidence` to `medium`, which the user sees.

## Known limits

- A model error **within** an order of magnitude is undetectable by this method.
  Reading 5.2 million as 5.5 million passes, and always will.
- The analyst check only bounds against the largest known amount. A
  plausible-looking fabrication inside that bound is not caught.
- What would actually close this is a second model reading the same input and
  disagreeing, or the ledger reconciling against a real transaction feed. Both
  are out of scope for a self-declared-data product.
