# Database access control by database: PostgreSQL, SQL Server / Fabric, MySQL

The database is the layer that holds when application code is wrong. Each application
and each role connects as its own identity, and that identity can do exactly what the
feature needs.

## Contents
- Principles
- PostgreSQL
- SQL Server and Microsoft Fabric Warehouse
- MySQL / MariaDB
- Keeping grants in sync with the application policy
- Connections and secrets

## Principles

- **Separate identities**: migration/owner (DDL), application (DML on its tables),
  read-only reporting, and one per role for untrusted SQL. Never run the app as the table
  owner or a superuser.
- **Grant to roles, assign roles to logins.** Grants then describe policy, and people or
  services move between roles without re-granting.
- **Revoke defaults.** Postgres grants `CONNECT` and `TEMP` to `PUBLIC`, and older
  versions `CREATE` on schema `public`. SQL Server's `public` role and `guest` user may
  have more than you expect.
- **Columns, then rows.** Column grants hide sensitive fields; row-level security hides
  sensitive records. Views can do both, where RLS isn't available.
- **Read-only also means no side effects**: no `EXECUTE` on functions that write, no
  `TEMP`, no access to file, network or OS functions.

## PostgreSQL

```sql
-- Owner role: owns objects; nobody logs in as it day to day
CREATE ROLE app_owner NOLOGIN;
ALTER SCHEMA app OWNER TO app_owner;

-- Lock down defaults
REVOKE ALL ON DATABASE appdb FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
REVOKE TEMP ON DATABASE appdb FROM PUBLIC;

-- Group roles (NOLOGIN) carry the policy
CREATE ROLE q_support NOLOGIN;
CREATE ROLE q_analyst NOLOGIN;
GRANT CONNECT ON DATABASE appdb TO q_support, q_analyst;
GRANT USAGE ON SCHEMA app TO q_support, q_analyst;

-- Column-level grants
GRANT SELECT (customer_id, name, country, created_at) ON app.customers TO q_support;
GRANT SELECT (order_id, customer_id, status, ordered_at) ON app.orders TO q_support;
GRANT SELECT ON app.orders TO q_analyst;
GRANT SELECT (customer_id, country, created_at) ON app.customers TO q_analyst;

-- Login roles inherit one group role each
CREATE ROLE svc_query_support LOGIN PASSWORD :'pw_support' IN ROLE q_support;
ALTER ROLE svc_query_support SET statement_timeout = '15s';
ALTER ROLE svc_query_support SET default_transaction_read_only = on;
ALTER ROLE svc_query_support SET idle_in_transaction_session_timeout = '30s';
```

**Row-level security:**

```sql
ALTER TABLE app.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.orders FORCE ROW LEVEL SECURITY;   -- applies to the owner too

-- Tenant isolation using a setting the app sets per request (SET LOCAL in the transaction)
CREATE POLICY tenant_isolation ON app.orders
    USING (tenant_id = current_setting('app.tenant_id')::uuid);

-- Role-based visibility
CREATE POLICY hide_confidential ON app.projects FOR SELECT
    USING (NOT is_confidential OR pg_has_role(current_user, 'q_admin', 'MEMBER'));
```

- RLS is bypassed by superusers, table owners (unless `FORCE`) and roles with `BYPASSRLS`.
- If the policy reads a setting (`current_setting('app.tenant_id')`), the app must set it
  with `SET LOCAL` inside the transaction, from the authenticated session, and untrusted SQL
  must not be able to change it. The guard refuses `SET` and `set_config`, so it can't.
- `SECURITY DEFINER` functions run as their owner: add `SET search_path = pg_catalog, app`
  to each, and grant `EXECUTE` narrowly (functions are executable by `PUBLIC` by default:
  `REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA app FROM PUBLIC`).
- Dangerous built-ins (`pg_read_file`, `lo_import`, `COPY ... PROGRAM`) need superuser or
  `pg_read_server_files` / `pg_execute_server_program`; make sure no app role has them.

**Audit what a role can do:**

```sql
SELECT table_schema, table_name, column_name, privilege_type
FROM information_schema.column_privileges WHERE grantee = 'q_support' ORDER BY 1, 2, 3;

SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolcanlogin;
```

## SQL Server and Microsoft Fabric Warehouse

```sql
CREATE ROLE query_viewer;
CREATE ROLE query_analyst;

GRANT SELECT ON dbo.vendors  TO query_viewer;
GRANT SELECT ON dbo.projects TO query_viewer;

-- Column-level: list the readable columns
GRANT SELECT ON dbo.invoices (invoice_id, invoice_number, vendor_id, status, due_date) TO query_analyst;

-- Explicit DENY beats any GRANT, including through other roles
DENY SELECT ON dbo.invoices (amount, tax, total) TO query_analyst;
```

**The `COUNT(*)` trap:** with column-level grants, `SELECT COUNT(*) FROM dbo.invoices`
needs `SELECT` on *every* column and fails for `query_analyst`. Rewrite it to
`COUNT(invoice_id)` (a NOT NULL primary key gives the same result). The guard in the text-to-sql-guardrails
skill does this automatically for the `tsql` dialect when the policy names a primary key.

**Row-level security:**

```sql
CREATE SCHEMA security;
GO
CREATE FUNCTION security.fn_project_visible(@is_confidential BIT)
RETURNS TABLE WITH SCHEMABINDING
AS RETURN
    SELECT 1 AS visible
    WHERE @is_confidential = 0 OR IS_ROLEMEMBER('query_admin') = 1;
GO
CREATE SECURITY POLICY security.project_confidentiality
    ADD FILTER PREDICATE security.fn_project_visible(is_confidential) ON dbo.projects
    WITH (STATE = ON);
```

For per-user or per-tenant rows, set `SESSION_CONTEXT` from the application
(`EXEC sp_set_session_context @key = N'tenant_id', @value = @tid, @read_only = 1`) and read
it in the predicate. `@read_only = 1` stops later SQL in the session from changing it.

**Connections:** `ApplicationIntent=ReadOnly` routes to a readable secondary where one
exists; `Encrypt=yes`; a query timeout on the connection or command. In Fabric and Azure
SQL, prefer managed identity or workload identity (Entra ID service principals per role)
over SQL logins with passwords.

**Audit:**

```sql
SELECT pr.name AS principal, pe.permission_name, pe.state_desc,
       OBJECT_NAME(pe.major_id) AS object, COL_NAME(pe.major_id, pe.minor_id) AS column_name
FROM sys.database_permissions pe
JOIN sys.database_principals pr ON pe.grantee_principal_id = pr.principal_id
WHERE pr.name LIKE 'query_%' ORDER BY 1, 4, 5;
```

## MySQL / MariaDB

```sql
CREATE ROLE 'q_support';
GRANT SELECT (customer_id, name, country) ON appdb.customers TO 'q_support';
CREATE USER 'svc_support'@'10.%' IDENTIFIED BY '...' DEFAULT ROLE 'q_support';
ALTER USER 'svc_support'@'10.%' WITH MAX_QUERIES_PER_HOUR 5000;
```

- No native row-level security. Create views that filter rows and grant on the views:

  ```sql
  CREATE SQL SECURITY DEFINER VIEW appdb.my_orders AS
    SELECT order_id, status, ordered_at FROM appdb.orders
    WHERE account_id = (SELECT account_id FROM appdb.db_users WHERE db_user = SUBSTRING_INDEX(USER(), '@', 1));
  GRANT SELECT ON appdb.my_orders TO 'q_support';
  ```
- Revoke `FILE`, `PROCESS`, `SUPER` and `GRANT OPTION` from application users; `FILE`
  enables `LOAD_FILE` and `INTO OUTFILE`.
- Set `max_execution_time` (milliseconds) per session for untrusted queries.

## Keeping grants in sync with the application policy

Generate the grant script from the same policy the guard uses, or test that they match:

```python
def grants_sql(policy: dict, schema: str, role_prefix: str = "q_") -> str:
    out = []
    for role, tables in policy["roles"].items():
        for table, cols in tables.items():
            all_cols = list(policy["tables"][table]["columns"])
            if cols == "*":
                cols = all_cols
            elif isinstance(cols, dict):
                cols = [c for c in all_cols if c not in cols["except"]]
            out.append(f"GRANT SELECT ({', '.join(cols)}) ON {schema}.{table} TO {role_prefix}{role};")
    return "\n".join(out)
```

Then run an integration test against a real database: connect as each role and try a
query the policy forbids (expect a permission error from the *database*, with the guard
bypassed). That's the test that proves the second layer exists.

## Connections and secrets

- One connection pool per role identity; size pools so one role can't starve another.
- TLS to the database, with certificate verification in production.
- Credentials from a secret store or, better, managed/workload identity with no stored
  secret. Rotate passwords; never commit them, and don't put them in connection strings
  that get logged.
- The migration identity is used only by the deploy pipeline, never by the running app.
