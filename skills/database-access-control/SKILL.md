---
name: database-access-control
description: >
  Design and set up least-privilege database access: separate identities for migrations,
  the application, reporting and each user role; role-based grants; column-level grants
  that hide sensitive fields; row-level security for tenants, regions or confidential
  records; read-only and time-limited connections; and tests that prove the database
  refuses what the policy forbids. Covers PostgreSQL, SQL Server / Microsoft Fabric
  Warehouse and MySQL, with their traps. Use this skill whenever the user creates database
  users or roles, writes GRANT, REVOKE or DENY statements, sets up multi-tenant isolation,
  row-level security or column masking, asks what permissions a service account needs, or
  wants database permissions reviewed, even if they only say "lock down the DB user",
  "RLS", "tenant isolation" or "managers should only see their region".
license: MIT
metadata:
  category: security
  summary: >-
    Least-privilege database roles, column grants and row-level security for PostgreSQL,
    SQL Server / Fabric and MySQL, with tests that prove they hold.
  version: 1.0.0
---

# Database access control

The database is the layer that still holds when application code is wrong: a missed
injection, a guard bug, a stolen connection string. That only works if each application
and each role connects as its own identity, and that identity can do exactly what it needs
and nothing more.

Related skills: sql-injection-prevention (application code) and text-to-sql-guardrails
(SQL written by models, agents or users, which depends on the per-role identities set up
here).

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Set up roles and grants for a new service | Follow **Designing access**, then their database in `references/by-database.md` |
| Hide columns from some roles | **Column grants** below, then `references/by-database.md` |
| Isolate tenants or restrict rows | **Row-level security** below, then `references/by-database.md` |
| Review existing permissions | Follow **Reviewing** |
| Prove the permissions work | Read `references/testing.md` |

## Core rules, and why

1. **Separate identities by job.** Migration/owner (DDL, used only by the deploy pipeline),
   application (DML on its own tables), read-only reporting, and one per role for untrusted
   queries. The running app never connects as the owner or a superuser, because owners
   bypass grants and, in Postgres, row-level security.
2. **Grant to roles; assign roles to logins.** Grants then describe the policy, and people
   or services move between roles without re-granting object by object.
3. **Remove what defaults hand out.** `PUBLIC` in Postgres gets `CONNECT`, `TEMP` and
   `EXECUTE` on functions by default (and `CREATE` on schema `public` before 15); SQL
   Server's `public` role and `guest` user may have more than intended.
4. **Hide columns with column grants, rows with row-level security.** Where RLS doesn't
   exist (MySQL), use views that filter and grant on the views.
5. **Explicit DENY (SQL Server) beats any GRANT,** including grants through other roles.
   Use it for columns that must never be readable by a role, whatever else changes.
6. **The row filter's input must come from the server, not the query.** RLS keyed on a
   session setting is only as safe as whoever can set it: set it from the authenticated
   session (`SET LOCAL`, `sp_set_session_context ... @read_only = 1`), and make sure the
   role can't change it afterwards.
7. **Read-only means no side effects.** Besides `SELECT`-only grants: read-only
   transactions by default, no `TEMP`, no `EXECUTE` on functions that write, and no file,
   program or network privileges (`pg_read_server_files`, `FILE`, `xp_cmdshell`).
8. **Every identity has limits.** Statement timeout, idle-in-transaction timeout,
   connection limit, and a separate connection pool, so one role can't starve another.
9. **Keep grants generated from, or tested against, the application's policy.** A grant
   script edited by hand drifts from the code's idea of who sees what.
10. **Test it as the role, with the application bypassed.** Connect as each identity and
    run what the policy forbids. A permission error from the database is the only proof
    this layer exists.

## Designing access

1. List the actors (deploy pipeline, API, workers, reporting, each user role) and, for each,
   the tables, columns and row subsets it needs, and whether it writes.
2. Create one `NOLOGIN` group role per actor/role holding the grants; create login roles
   (or managed identities) that inherit exactly one group role.
3. Revoke the defaults, then grant the minimum: `USAGE` on the schema, `SELECT` (or listed
   columns), and `INSERT`/`UPDATE`/`DELETE` only where the actor writes.
4. Add row-level security where rows differ by tenant, region or sensitivity.
5. Set per-login limits: statement timeout, read-only default for read-only actors,
   connection limit.
6. Use managed/workload identity where the platform supports it, otherwise secrets from a
   secret store; TLS with certificate verification.
7. Write the integration tests in `references/testing.md` and run them in CI against the
   real engine in a container.

## Column grants

```sql
-- PostgreSQL / MySQL / SQL Server all support column lists on GRANT SELECT
GRANT SELECT (customer_id, name, country) ON app.customers TO q_support;
```

- **SQL Server / Fabric:** `SELECT COUNT(*)` needs `SELECT` on *every* column, so it fails
  for a role with partial column access. Use `COUNT(primary_key)`, which gives the same
  result.
- `SELECT *` fails for a role without access to every column. Applications and generated
  SQL must name columns (or expand `*` to the permitted set).
- Adding a column to a table doesn't grant it to roles with column-level grants, but does
  to roles granted the whole table. Review table-level grants when sensitive columns are
  added.

## Row-level security

- **PostgreSQL:** `ENABLE ROW LEVEL SECURITY` plus `FORCE ROW LEVEL SECURITY`, and
  `CREATE POLICY ... USING (...)`. Superusers, owners (without `FORCE`) and `BYPASSRLS`
  roles skip it.
- **SQL Server / Fabric:** an inline table-valued function `WITH SCHEMABINDING` and
  `CREATE SECURITY POLICY ... ADD FILTER PREDICATE` (and `BLOCK PREDICATE` for writes).
  Read the tenant or region from `SESSION_CONTEXT` set with `@read_only = 1`, or decide by
  `IS_ROLEMEMBER`.
- **MySQL:** no RLS. Use `SQL SECURITY DEFINER` views filtered on the session user, grant on
  the views, and grant nothing on the base tables.
- Index the column the policy filters on (`tenant_id`, `region`). Every query on the table
  gets that predicate.

Full scripts for each engine, audit queries and the grant generator are in
`references/by-database.md`.

## Reviewing

Report, most severe first:

1. Which identity does each service connect as? Owner, superuser, `db_owner` or a shared
   account across services and roles is the first finding.
2. What can each login actually do? Use the audit queries in `references/by-database.md`
   (`information_schema.column_privileges`, `sys.database_permissions`, `pg_roles`).
3. Are sensitive columns readable by roles that shouldn't see them, through table-level
   grants or views?
4. Is RLS enabled where rows differ by tenant or role, and can the app's role bypass it or
   change the setting it reads?
5. Are defaults revoked, and are dangerous privileges (`FILE`, `pg_execute_server_program`,
   `xp_cmdshell`, `SECURITY DEFINER` functions without a pinned `search_path`) absent?
6. Are there timeouts and connection limits?
7. Is there a test that connects as each role and gets refused?
