---
name: sql-injection-prevention
description: >
  Write, fix and review application code that runs SQL so user input can never change a
  query: bound parameters in every major driver and ORM (Python, JavaScript/TypeScript,
  Java, C#, Go), allowlists for dynamic identifiers and sorting, safe IN lists, LIKE and
  LIMIT, dynamic SQL in stored procedures, second-order injection and safe error handling,
  plus a scanner that finds string-built SQL in Python. Use this skill whenever the user
  writes or reviews code that builds or runs a SQL query, uses raw SQL or an ORM's raw
  escape hatch, adds search, filtering or sorting to an endpoint, asks about SQL injection
  or OWASP A03, or wants a codebase checked for injection, even if they only say "query",
  "cursor.execute", "knex.raw", "FromSqlRaw" or "make this endpoint safe".
license: MIT
metadata:
  category: security
  summary: >-
    Stop SQL injection in application code: parameters in every major driver and ORM,
    allowlisted identifiers, safe dynamic SQL, and a scanner for string-built queries.
  version: 1.0.0
---

# SQL injection prevention

Injection happens when input becomes part of the SQL *text*, so the database parses it as
code. The fix is structural: send the SQL and the values separately, so input can never
change the query's shape. This skill applies that rule to every place it tends to break.

This skill is about SQL your code writes. If the whole statement comes from somewhere else
(an LLM, an analyst, an agent), use the text-to-sql-guardrails skill. For database roles,
grants and row-level security, use the database-access-control skill.

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Write or fix code that runs SQL | Follow **Writing queries**, then `references/by-language.md` for their stack |
| Find injection in an existing codebase | Follow **Reviewing a codebase** |
| Add sorting, filtering or search | Read "Dynamic identifiers" and "IN lists, LIKE, LIMIT" in `references/by-language.md` |
| Fix a stored procedure | Read "Stored procedures and dynamic SQL" in `references/by-language.md` |
| Prove a fix works | Read `references/testing.md` |

## Core rules, and why

1. **Values travel as parameters, never as SQL text.** Use the driver's placeholders (`%s`,
   `?`, `$1`, `:name`, `@name`) and pass values separately. Escaping by hand fails on
   encodings, quote styles and dialects; a parameterized query can't be reshaped by its
   input at all.
2. **`execute(sql % params)` is not `execute(sql, params)`.** They look alike. Only the
   second is parameterized. The same goes for EF Core's `FromSqlRaw($"...")` versus
   `FromSql($"...")`, Prisma's `$queryRawUnsafe` versus the `$queryRaw` tagged template, and
   MyBatis `${}` versus `#{}`.
3. **Identifiers come from an allowlist in code.** Table names, column names and sort
   directions can't be parameters. Map the user's value through a dict
   (`{"name": "customer_name"}`) and reject anything else, so the user's string is only ever
   a lookup key. Quoting functions (`QUOTENAME`, `psycopg.sql.Identifier`, `%I`) are a
   second line, not the first.
4. **ORMs are only safe on their safe paths.** `text(f"...")`, `.raw(f"...")`,
   `.extra(where=[...])`, `Sequelize.literal`, `knex.raw` with a template string,
   `order_by(text(user_input))` are raw SQL with extra steps.
5. **Data from the database is still untrusted.** A value stored safely can be concatenated
   into SQL later by a report, export or admin tool (second-order injection). The same rules
   apply to it.
6. **Stored procedures don't fix injection by themselves.** One that builds a string and
   calls `EXEC(@sql)` is injectable. Use `sp_executesql` / `EXECUTE ... USING` with
   parameters.
7. **Errors don't leak SQL.** Catch driver errors, log them with a request ID, and return a
   generic message. Database error text gives away table names, columns and sometimes data,
   and error-based injection depends on seeing it.
8. **Least privilege limits the damage of a miss.** The application's database user should
   only be able to do what the feature needs (see the database-access-control skill).

## Writing queries

- [ ] Every value is a bound parameter, including `LIMIT`/`OFFSET`.
- [ ] `IN (...)` lists expand to one placeholder per value (or `= ANY(%s)` in Postgres), and an
      empty list returns early.
- [ ] `LIKE` patterns escape `%`, `_` and the escape character in the value, and the pattern
      is still a parameter.
- [ ] Every identifier is looked up in an allowlist dict.
- [ ] Dynamic filters are built from constant SQL fragments plus a parallel parameter list.
- [ ] No f-strings, `%`, `.format()`, `+` or template literals build SQL from input, in any
      code path, including internal and admin ones.
- [ ] Driver errors are caught and mapped to safe messages.
- [ ] A test sends classic payloads and asserts they're stored and matched as plain text
      (`references/testing.md`).

## Reviewing a codebase

1. Run the scanner on Python code:
   `python scripts/check_sql_injection.py <path>` (`--json` for machine-readable output,
   `--include-tests` to scan tests too). It flags SQL built with f-strings, `%`, `.format()`
   or concatenation and passed to `execute`, `executemany`, `text`, `raw`, `read_sql`,
   `exec_driver_sql`, `fetch`, Django `extra` and similar, including when the string is
   built in a variable first (`sql += f" AND x = {v}"`). It exits 1 on findings, so it can
   run in CI.
2. Review each finding. If the interpolated part is a constant or comes from an allowlist,
   it's safe: mark the line `# sql-safe: <reason>` so the scanner and the next reviewer
   know it was checked. Otherwise, parameterize it.
3. Then look for what the scanner can't see:
   - other languages: search for `raw`, `literal`, `Unsafe`, `exec`, `${` in mapper XML,
     and query calls with template strings;
   - stored procedures and migrations that build dynamic SQL;
   - identifiers taken from request input;
   - second-order paths: values read from the database and formatted into SQL;
   - the database user the app connects as.
4. Report findings most severe first, each with `file:line`, which input reaches the query,
   and the parameterized fix.

## Fix pattern

```python
# Before: injectable sort and search
rows = db.execute(f"SELECT id, name FROM products WHERE name LIKE '%{q}%' ORDER BY {sort}")

# After
SORTABLE = {"name": "name", "price": "price", "newest": "created_at"}
column = SORTABLE.get(sort)
if column is None:
    raise BadRequest("invalid sort")
pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
rows = db.execute(
    f"SELECT id, name FROM products WHERE name LIKE ? ESCAPE '\\' ORDER BY {column}",  # sql-safe: allowlisted column
    (pattern,),
)
```

Equivalent patterns for psycopg, SQLAlchemy, Django, node-postgres, mysql2, Prisma, Knex,
Sequelize, JDBC, JPA, MyBatis, ADO.NET, Dapper, EF Core and Go are in
`references/by-language.md`.
