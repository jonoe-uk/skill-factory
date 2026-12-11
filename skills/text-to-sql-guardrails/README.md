# text-to-sql-guardrails

A Claude skill for safely running SQL you did not write: LLM text-to-SQL features, AI agents with a database tool, and query consoles.

## What it covers

- One role policy driving the prompt, the guard and the database grants
- Schema-only prompts with structured output and the question marked untrusted
- An AST guard, a repair loop that never retries permission refusals, read-only time-limited execution
- Results treated as untrusted data when they go back to a model; agent tool design
- Attack corpus, fake-model pipeline tests and an append-only audit log

## Bundled tool

**`scripts/sql_guard.py`**: a single-file guard built on sqlglot, generalised from [Guarded SQL](https://github.com/jonoe-uk/guarded-sql). Given a JSON role policy (`assets/policy.example.json`), it allows exactly one read query over the caller's permitted tables and columns (expanding `*`, through subqueries, CTEs, joins and `WHERE`), refuses DML/DDL anywhere in the tree, system catalogs, table functions, dangerous functions, variables and locking clauses, and forces a row cap. Works with Postgres, SQL Server, MySQL and the other dialects sqlglot supports.

```bash
pip install sqlglot
python scripts/sql_guard.py --config assets/policy.example.json --role support "SELECT * FROM customers"
```

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install text-to-sql-guardrails@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Related skills

- [`database-access-control`](../database-access-control/): the per-role read-only identities, column grants and row-level security this design depends on
- [`sql-injection-prevention`](../sql-injection-prevention/): SQL your own code writes

## License

MIT, see the repository [LICENSE](../../LICENSE).
