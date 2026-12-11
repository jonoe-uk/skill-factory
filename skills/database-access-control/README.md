# database-access-control

A Claude skill for least-privilege database access: the layer that still holds when application code is wrong.

## What it covers

- Separate identities for migrations, the application, reporting and each user role
- Role-based and column-level grants, explicit `DENY`, revoking risky defaults
- Row-level security for tenants, regions and confidential records, with the session setting controlled by the server
- Read-only, time-limited connections and per-identity limits
- PostgreSQL, SQL Server / Microsoft Fabric Warehouse and MySQL scripts and audit queries, with their traps (`COUNT(*)` under column grants, RLS bypass for owners, `SECURITY DEFINER`)
- Integration tests that connect as each role and prove the database refuses what the policy forbids

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install database-access-control@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Related skills

- [`text-to-sql-guardrails`](../text-to-sql-guardrails/): running LLM- or user-written SQL on top of these identities
- [`sql-injection-prevention`](../sql-injection-prevention/): keeping input out of the SQL your code writes

## License

MIT, see the repository [LICENSE](../../LICENSE).
