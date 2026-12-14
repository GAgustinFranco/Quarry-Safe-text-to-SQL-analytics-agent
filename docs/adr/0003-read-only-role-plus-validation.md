# ADR 0003: Read-only role and validation as defense in depth

- Status: accepted (T02, T05, T06)
- Date: 2026

## Context

The design assumes the model can be fully compromised. Any single control can have a bug: a
validator parser gap, a misconfigured grant, a missed function. The question is which layer is
the hard boundary and what backs it up.

## Decision

Stack independent layers, each assuming the previous one failed:

1. Prompts treat questions, data values and DB errors as untrusted data (the only model-dependent layer).
2. sqlglot validation and AST regeneration (ADR 0002).
3. A dedicated Postgres role: `SELECT` on allow-listed tables only, no `CREATE`/`TEMP`,
   `default_transaction_read_only`, role-level `statement_timeout`; queries run in a
   `READ ONLY` transaction over the extended protocol (no stacked statements).
4. Resource caps: per-query timeout, row and byte caps, small pool.
5. EXPLAIN cost gate with human approval above a threshold; edited SQL is re-validated.
6. Audit log of every run, including blocked ones.

Two databases: the app DB (read-write, ours) is never reachable with the agent's credentials. For
bring-your-own databases, the role is verified read-only before the agent uses it.

## Consequences

- Integrity rests on Postgres privileges, which are battle-tested; the validator mostly gives
  better errors, tighter scope (catalogs, functions) and the LIMIT.
- More setup: a seed script creates the role and grants; BYO users must create one (documented in
  `docs/ANALYTICS_DB.md`).
- Known gaps stay explicit (see `docs/SECURITY.md`): no column-level policy, steerable prose in
  summaries, catalog metadata visible to any role.
