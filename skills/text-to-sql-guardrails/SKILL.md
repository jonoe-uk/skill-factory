---
name: text-to-sql-guardrails
description: >
  Safely run SQL you did not write: LLM text-to-SQL features, AI agents with a database
  tool, and query consoles. Covers a role policy that drives the prompt, the guard and the
  database grants; schema-only prompts; an AST-based guard (bundled, sqlglot) that allows
  one read query over each role's permitted tables and columns and forces a row cap;
  repair loops; read-only, time-limited execution; treating results as untrusted data;
  agent tool design; and append-only audit logs. Use this skill whenever the user builds or
  reviews an "ask your data" or natural-language query feature, gives a model or agent
  access to a database, lets users type SQL into an app, or asks how to stop a model from
  running dangerous or unauthorised SQL, even if they only say "chat with our database",
  "NL2SQL", "LLM writes the query" or "agent with Postgres access".
license: MIT
compatibility: >
  scripts/sql_guard.py needs Python 3.11+ and sqlglot (pip install sqlglot).
metadata:
  category: security
  summary: >-
    Safely run LLM-generated or user-written SQL: per-role policy, AST guard with column
    allowlists and row caps, read-only execution, untrusted results and audit.
  version: 1.0.0
---

# Text-to-SQL guardrails

When a model, an agent or a user writes the whole statement, parameters can't help: the
SQL itself is the untrusted input. Safety comes from layers that each assume the one
before it failed: what the generator is shown, a parser-based guard, the database's own
permissions, execution limits, careful handling of results, and an audit trail.

Two sibling skills cover what this one builds on: database-access-control (roles, column
grants, row-level security) and sql-injection-prevention (SQL your own code writes).

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Build a text-to-SQL or "ask your data" feature | Follow **Building it**, with `references/layers.md` for each layer |
| Give an agent a database tool | Follow **Building it**, then "Agents with a database tool" in `references/layers.md` |
| Add a guard to an existing pipeline | Use `scripts/sql_guard.py` (see **The guard**) |
| Review an existing implementation | Follow **Reviewing** |
| Test it or design the audit log | Read `references/testing-and-audit.md` |

## Core rules, and why

1. **The model's output is untrusted input.** Treat generated SQL like SQL from an anonymous
   user. Prompt injection, a confused model, or a user asking for data they can't see all
   end the same way: a statement that shouldn't run. The prompt reduces how often that
   happens; it doesn't stop it.
2. **One policy, three enforcers.** A single definition of which tables and columns each
   role may read drives the schema in the prompt, the guard's allowlist and the database
   grants. Generated from one source, they can't drift apart.
3. **Show the model only what the caller may see.** The prompt holds the schema for the
   caller's role: table and column names, types, descriptions, allowed enum values. No table
   data and no other roles' tables. A model can't leak a column it was never told about.
4. **Parse, never pattern-match.** Keyword and regex blocklists are defeated by comments,
   casing, encodings and dialect features. Parse to an AST in the database's dialect, check
   it, and execute SQL re-rendered from the checked tree.
5. **Allow exactly one read query.** Refuse multiple statements, any write or DDL anywhere
   in the tree (including data-modifying CTEs), `SELECT INTO`, `EXEC`, variables, temp
   tables, locking clauses, other schemas and databases, table functions, and functions
   that aren't on an allowlist.
6. **Check every column, in every scope.** Expand `*` to the permitted columns and resolve
   columns through subqueries, CTEs, joins, `WHERE` and `ORDER BY`. Filtering on a hidden
   column leaks it as surely as selecting it.
7. **The database enforces the policy independently.** Each role connects as its own
   read-only identity with matching column grants and row-level security. A guard bug then
   can't widen access.
8. **Bound every execution.** Forced row cap, server-side statement timeout, read-only
   transaction, fetch cap + 1 to detect truncation, per-user rate limits.
9. **Repair only what's fixable.** Send parse errors and unknown columns back to the model
   once. Never send permission refusals back: a retry teaches the model to search for a way
   around the policy.
10. **Results are data, not instructions.** Rows sent to a summarising model are wrapped as
    data, clipped and bounded, and that call has no tools. Text in a database row is
    attacker-controlled.
11. **The server owns identity.** The role comes from the authenticated session, never from
    the model, the agent or the request body.
12. **Log every attempt**, refusals included: user, role, question, generated SQL, executed
    SQL, outcome, error code, row count. Append-only. Cache results by (role, SQL), never by
    SQL alone.

## Building it

1. **Policy.** Write the role policy as data (`assets/policy.example.json` shows the format:
   tables with column types and primary keys; roles with `"*"`, a column list, or
   `{"except": [...]}`).
2. **Prompt.** Generate the schema text from the policy for the caller's role. Use structured
   output (`{"answerable": bool, "sql": str, "explanation": str}`), mark the question as
   untrusted, state the row cap. Template in `references/layers.md`.
3. **Guard.** Run `scripts/sql_guard.py` on every statement (next section).
4. **Repair.** One retry for `parse_error`, `unknown_column`, `unknown_table`; refuse
   anything else with a plain explanation.
5. **Execute.** Per-role read-only identity, statement timeout, fetch cap + 1, result cache
   keyed by (role, SQL).
6. **Respond.** Render results as data. For a summary, wrap rows in `<result>` tags, clip
   cells, send at most ~50 rows, and give the call no tools.
7. **Audit.** One append-only row per attempt.
8. **Test.** Attack corpus, fake-model pipeline tests and database role tests from
   `references/testing-and-audit.md`.

## The guard

`scripts/sql_guard.py` is a single-file guard built on sqlglot. Copy it into the project:

```python
import json
from pathlib import Path
from sql_guard import SqlGuard, SqlGuardError

guard = SqlGuard.from_config(json.loads(Path("policy.json").read_text()))

try:
    checked = guard.check(generated_sql, role=session.role)   # role from the session
except SqlGuardError as e:          # e.code is stable: table_not_permitted, forbidden_function, ...
    audit(outcome="refused_guard", error_code=e.code, generated_sql=generated_sql)
    raise
result = run_readonly(checked.sql, role=session.role, max_rows=checked.row_cap)
```

- Works with the dialects sqlglot supports (`postgres`, `tsql`, `mysql`, `snowflake`,
  `bigquery`, ...): set `dialect` and `schema` in the policy.
- Functions sqlglot recognises (aggregates, `CAST`, `COALESCE`, date functions) are allowed;
  others must be in `extra_functions`; file, network, sleep and catalog functions are always
  refused.
- For `tsql` with partial column grants it rewrites `COUNT(*)` to `COUNT(primary_key)`,
  because SQL Server requires `SELECT` on every column for `COUNT(*)`.
- It refuses a policy that names unknown tables or columns, at startup.
- From the shell: `python scripts/sql_guard.py --config policy.json --role analyst "SELECT ..."`
  prints JSON and exits 0 (allowed) or 2 (refused).

The guard reasons about tables and columns, not rows. Row rules (tenant, region,
confidentiality) belong in the database's row-level security or in views.

## Reviewing

Check each layer and report what's missing, most severe first:

1. Where does the SQL execute, and as which database identity? A shared, writable or owner
   connection is the first finding.
2. Is there a parser-based guard between generation and execution? Keyword checks count as
   no guard.
3. Does the prompt contain only the caller's schema, and no data?
4. Does anything bound execution (cap, timeout, read-only, rate limit)?
5. Where do results go next, and could text in a row act as instructions to a model with
   tools?
6. Who chooses the role, and is the cache keyed by it?
7. Is every attempt, including refusals, audited?
