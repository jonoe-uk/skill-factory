---
name: sql-security
description: >
  Secure every path from code or users to a SQL database: parameterized queries and safe
  dynamic identifiers in application code, least-privilege database roles with column
  grants and row-level security, and a layered guard for SQL you did not write yourself
  (LLM-generated text-to-SQL, user-supplied queries in BI or admin tools) with AST
  validation, table and column allowlists per role, forced row caps, read-only execution,
  timeouts and audit logs. Use this skill whenever the user writes or reviews code that
  builds or runs SQL, asks about SQL injection, sets up database users or permissions,
  builds a natural-language-to-SQL feature, an AI agent with database access, or a query
  console, or wants a codebase checked for injection, even if they only mention an ORM,
  a raw query, Postgres, SQL Server, MySQL or "letting the model query the database".
license: MIT
compatibility: >
  scripts/sql_guard.py needs Python 3.11+ and sqlglot (pip install sqlglot).
  scripts/check_sql_injection.py needs only the Python standard library.
metadata:
  category: security
  summary: >-
    Prevent SQL injection in app code and safely run SQL you didn't write (LLM text-to-SQL,
    user queries): AST guard, per-role allowlists, database permissions, RLS and audit.
  version: 1.0.0
---

# SQL security

Two different problems share this skill, and the first step is always to work out which
one you are facing:

1. **Your code writes the SQL and users supply values** (a login form, a search box, an API
   filter). The defence is to keep data out of the SQL text entirely: parameters for values,
   allowlists for identifiers, and a database account that can do no more than the feature
   needs.
2. **Someone else writes the SQL** (an LLM turning questions into queries, an analyst
   typing into a query console, an agent with a database tool). Parameters can't help:
   the whole statement is untrusted. The defence is layers that each assume the one before
   it failed: what the generator is shown, a parser-based guard, the database's own
   permissions, execution limits and an audit trail.

Most real systems have both, so check both.

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Write or fix code that runs SQL | Follow **Writing SQL in application code**, then `references/injection-in-app-code.md` for their language |
| Find injection in an existing codebase | Follow **Reviewing a codebase** |
| Set up database users, grants, RLS | Read `references/database-permissions.md` |
| Build text-to-SQL, an AI agent with DB access, or a query console | Follow **Running SQL you did not write**, then `references/guarding-untrusted-sql.md` |
| Test the controls or design an audit log | Read `references/testing-and-audit.md` |

## Core rules, and why

1. **Values travel as parameters, never as SQL text.** Use the driver's placeholders
   (`%s`, `?`, `$1`, `:name`) and pass values separately. Escaping by hand fails on
   encodings, quote styles and second-order data, and a parameterized query can't be
   reshaped by its input at all.
2. **Identifiers (table, column, sort direction) come from an allowlist in code.** They
   can't be parameters. Map user input to a fixed set (`{"name": "customer_name", "date":
   "created_at"}`) and reject anything else. Quoting functions (`QUOTENAME`,
   `psycopg.sql.Identifier`) are a second line, not the first.
3. **ORMs are only safe on their safe paths.** `text(f"...")`, `.raw(f"...")`,
   `.extra(where=[...])`, `Sequelize.literal`, `knex.raw` with template strings are raw SQL
   with extra steps. Treat any string formatting near a query as a finding.
4. **Each application and each role gets its own database identity with the least
   privilege that works.** Read-only features connect as a role that holds `SELECT` on
   named tables (or columns) and nothing else. Then a missed injection or a guard bypass
   reads less, and writes nothing.
5. **For SQL you didn't write, parse it; never pattern-match it.** Regex and keyword
   blocklists are defeated by comments, casing, Unicode and dialect quirks. Parse to an AST
   with the database's dialect, refuse anything that isn't exactly one read query, check
   every table and column it resolves to against the caller's allowlist, allowlist
   functions, and re-render the SQL from the AST so what runs is what you checked.
6. **The database enforces the same policy independently.** Column grants and row-level
   security mirror the application's allowlists, so a guard bug can't widen access. Defence
   in depth means each layer would stop the attack alone.
7. **Bound every execution.** A row cap rewritten into the query, a server-side statement
   timeout, a read-only connection or transaction, and per-user rate limits. A valid
   `SELECT` can still be a denial of service.
8. **For LLM-generated SQL, show the model only what the caller may see.** The prompt holds
   the schema for the caller's role, not table data and not other roles' tables. A model
   can't leak a column it was never told about, and prompt injection in the question can't
   grant access the guard and the database will refuse anyway.
9. **Query results are data, not instructions.** When rows go back to an LLM (to summarise
   them, or as an agent's tool result), wrap them as data, clip long cells, and give that
   call no tools. Text in a database row is attacker-controlled input.
10. **Errors are useful to the caller and useless to an attacker.** Return a stable error
    code and a short message; log the details server-side. Don't echo driver messages that
    include connection strings, file paths or the SQL another layer produced.
11. **Log every untrusted query** with who asked, their role, the SQL as generated, the SQL
    as executed after rewriting, the outcome and the row count, in a log the application
    can append to but not edit.
12. **Cache keys include the role.** A result cached for an admin must never be served to
    an analyst who sends the same SQL.

## Writing SQL in application code

- [ ] Every value is a bound parameter, including in `LIMIT`/`OFFSET`, `IN (...)` lists
      (expand placeholders or use `= ANY(%s)`) and `LIKE` patterns (escape `%` and `_` in
      the value, keep the pattern in a parameter).
- [ ] Every identifier comes from an allowlist dict in code.
- [ ] No f-strings, `%`, `.format()` or `+` used to build a query that includes input,
      including in "internal" or admin code paths, and including stored procedures that
      build dynamic SQL (use `sp_executesql` / `EXECUTE ... USING` with parameters).
- [ ] The connection's database user has only the privileges this feature needs.
- [ ] Database errors are caught and mapped to safe messages.
- [ ] A test sends classic payloads (`' OR '1'='1`, `'; DROP TABLE x;--`, `1 UNION SELECT ...`)
      and asserts they're treated as plain values.

## Reviewing a codebase

1. Run the scanner for the mechanical cases:
   `python scripts/check_sql_injection.py <path>` (Python code; `--json` for machine output).
   It flags SQL built with f-strings, `%`, `.format()` or concatenation and passed to
   `execute`, `text`, `raw`, `read_sql` and similar, including through a variable.
   Mark a reviewed, safe line with `# sql-safe: <reason>` (for example, an identifier taken
   from an allowlist). It exits 1 on findings, so it can gate CI.
2. Then read for what a scanner can't see: other languages (search for `raw`, `literal`,
   `exec`, `query(` with template strings), stored procedures with dynamic SQL, identifiers
   taken from input, second-order injection (data stored safely, later concatenated into a
   query), and over-privileged database users.
3. Report findings most severe first with `file:line`, the input that reaches the query,
   and the parameterized fix.

## Running SQL you did not write

Build all of these layers; each section of `references/guarding-untrusted-sql.md`
covers one.

1. **Policy.** One table, in code or config, of which tables and columns each role may
   read. It drives the prompt, the guard and the database grants, so they can't drift apart.
2. **Generator input** (LLM only). Schema for the caller's role only, the question marked
   as untrusted, structured output (`{answerable, sql, explanation}`) so refusals are
   explicit.
3. **Guard.** `scripts/sql_guard.py` is a ready-to-use, sqlglot-based guard. Give it a JSON
   policy (example in `assets/policy.example.json`) and it enforces: one statement, read
   query only, no DML/DDL anywhere in the tree (including data-modifying CTEs), no
   `SELECT INTO`, variables, temp tables, parameters or locking clauses, only the role's
   tables and columns (after expanding `*`, through subqueries, CTEs, joins and `WHERE`),
   no other schemas or databases, no table functions, an allowlist of functions, and a
   forced row cap. It returns the rewritten SQL to execute, or a stable error code.
   Copy it into the project (it's one file) rather than calling it as a subprocess.
4. **Repair** (LLM only). Send parse errors and unknown-column errors back to the model
   once. Never send permission errors back as a hint to try again differently.
5. **Execution.** A per-role, read-only database identity; statement timeout; fetch at most
   cap + 1 rows to detect truncation; results cached per (role, SQL).
6. **Output.** Results to the user as data. Results to a summarising model wrapped as data,
   with no tools on that call.
7. **Audit.** Append-only log of every attempt, including refusals.

Then test it with the attack corpus in `references/testing-and-audit.md`.

## Database-specific traps

- **SQL Server / Fabric with column grants:** `SELECT COUNT(*)` needs `SELECT` on every
  column, so it fails for roles with partial column access. Rewrite it to
  `COUNT(primary_key)` in single-table scopes (the guard does this for `tsql` when the
  policy names a primary key).
- **Postgres RLS** doesn't apply to table owners or roles with `BYPASSRLS`; the app must not
  connect as the owner. Use `FORCE ROW LEVEL SECURITY` if it ever must.
- **MySQL** has no row-level security; use views with `SQL SECURITY DEFINER` filtered on
  the session user, and grant on the views.
- `SECURITY DEFINER` functions and views run with their owner's rights; pin `search_path`
  and treat them as privileged code.

Details and scripts for each are in `references/database-permissions.md`.
