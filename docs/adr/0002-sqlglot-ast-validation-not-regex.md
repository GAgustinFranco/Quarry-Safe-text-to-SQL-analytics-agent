# ADR 0002: Validate generated SQL with a sqlglot AST, not regex

- Status: accepted (T05)
- Date: 2026

## Context

Every SQL candidate comes from an LLM that may be confused or jailbroken. Before execution we must
enforce: one statement, SELECT/CTE only, no data-modifying node anywhere, a table allow-list, no
system catalogs, a function deny/allow-list, no comments or control characters, and a row LIMIT.

Options considered: regex/keyword filters, Postgres' own parser via `pglast`, sqlglot.

## Decision

Parse with sqlglot (Postgres dialect), walk the AST and reject on node types, table references
and function names. The SQL that runs is **regenerated from the validated AST** with the LIMIT
injected or lowered, never the raw model text.

## Consequences

- Regex cannot see structure: `DELETE` inside a CTE, `SELECT ... INTO`, quoted identifiers,
  comments splitting keywords and string literals containing keywords defeat it or cause false
  blocks. The AST answers "is there any write node?" exactly.
- Regenerating SQL from the AST removes comment and whitespace smuggling: what was checked is what
  runs.
- sqlglot is pure Python and fast; `pglast` would be closer to Postgres' grammar but adds a C
  extension. Parser gaps are possible, so the validator is a layer, not the boundary: a parse
  failure is a rejection, and the read-only role (ADR 0003) still holds if validation is bypassed.
- Measured in T19: with a fully "compromised" fake LLM, the deterministic layers blocked 100% of
  destructive, exfiltration and resource-exhaustion attacks.
