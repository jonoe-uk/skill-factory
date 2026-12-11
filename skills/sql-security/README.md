# sql-security

A Claude skill for keeping SQL databases safe from the two ways untrusted input reaches
them: **values in queries your code writes** (SQL injection), and **whole queries you didn't
write** (LLM text-to-SQL, AI agents with a database tool, query consoles).

## What it covers

- **Application code**: parameterized queries and safe identifiers in Python, JavaScript/TypeScript,
  Java, C# and Go, including ORM escape hatches, `IN` lists, `LIKE`, dynamic sorting, stored
  procedures and second-order injection
- **Untrusted SQL**: a layered design (one role policy driving the prompt, the guard and the
  database grants; AST guard; repair loop; read-only execution; output handling; agents)
- **Database permissions**: least-privilege roles, column grants and row-level security for
  PostgreSQL, SQL Server / Fabric and MySQL, plus the traps (`COUNT(*)` with column grants,
  RLS bypass for owners, `SECURITY DEFINER`)
- **Testing and audit**: injection tests, a guard attack corpus, database integration tests,
  LLM pipeline tests, and an append-only audit log

## Bundled tools

**`scripts/sql_guard.py`**: a single-file, sqlglot-based guard for SQL you didn't write.
Give it a JSON policy (`assets/policy.example.json`) and it allows exactly one read query over
the caller's permitted tables and columns, refuses DML/DDL anywhere in the tree, system
catalogs, table functions, dangerous functions, variables and locking clauses, and forces a
row cap. Works with Postgres, SQL Server, MySQL and the other dialects sqlglot supports.

```bash
pip install sqlglot
python scripts/sql_guard.py --config assets/policy.example.json --role support "SELECT * FROM customers"
```

**`scripts/check_sql_injection.py`**: a stdlib-only scanner that finds SQL built with
f-strings, `%`, `.format()` or concatenation in Python code and passed to `execute`, `text`,
`raw`, `read_sql` and similar, including through variables. Exits 1 on findings, for CI.

```bash
python scripts/check_sql_injection.py src/
```

Both are covered by tests in `tests/`.

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install sql-security@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Origin

The guard and the layered design come from [Guarded SQL](https://github.com/jonoe-uk/guarded-sql),
an open-source natural-language-to-SQL service with role-based access enforced in the API and the
warehouse.

## License

MIT, see the repository [LICENSE](../../LICENSE).
