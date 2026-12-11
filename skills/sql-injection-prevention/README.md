# sql-injection-prevention

A Claude skill for writing, fixing and reviewing application code that runs SQL, so user input can never change a query.

## What it covers

- Parameterized queries in Python (DB-API, psycopg, SQLAlchemy, Django, pandas), JavaScript/TypeScript (pg, mysql2, Prisma, Knex, Sequelize), Java (JDBC, JPA, MyBatis), C# (ADO.NET, Dapper, EF Core) and Go
- The look-alike traps: `execute(sql % p)` vs `execute(sql, p)`, `FromSqlRaw` vs `FromSql`, `$queryRawUnsafe`, MyBatis `${}`
- Allowlisted identifiers and sorting, dynamic filters, `IN` lists, `LIKE` escaping, `LIMIT`
- Dynamic SQL in stored procedures, second-order injection, safe error handling
- Injection tests that prove input is treated as data

## Bundled tool

**`scripts/check_sql_injection.py`**: a stdlib-only scanner for Python that flags SQL built with f-strings, `%`, `.format()` or concatenation and passed to `execute`, `text`, `raw`, `read_sql` and similar, including through variables. Reviewed lines can be marked `# sql-safe: <reason>`. Exits 1 on findings, for CI.

```bash
python scripts/check_sql_injection.py src/
```

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install sql-injection-prevention@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Related skills

- [`text-to-sql-guardrails`](../text-to-sql-guardrails/): when the whole SQL statement is untrusted (LLMs, agents, query consoles)
- [`database-access-control`](../database-access-control/): least-privilege database users, so a missed injection can do less

## License

MIT, see the repository [LICENSE](../../LICENSE).
