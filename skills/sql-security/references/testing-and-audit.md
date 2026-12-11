# Testing SQL security controls, and the audit log

## Contents
- What to test at each layer
- Injection tests for application code
- Attack corpus for a guard
- Integration tests against a real database
- LLM-specific tests
- Audit log design

## What to test at each layer

| Layer | Test | Proves |
|---|---|---|
| App queries | classic payloads are stored and returned verbatim | values are parameters |
| Guard | attack corpus below, per role | the guard refuses what it should and allows what it should |
| Database | connect as each role, run forbidden SQL directly | grants and RLS hold without the guard |
| Execution | slow query, huge result | timeout and cap work |
| LLM pipeline | injection in the question and in the data | prompt + guard + summariser rules hold end to end |
| Audit | every outcome writes one row; update/delete fail | the trail is complete and tamper-resistant |

## Injection tests for application code

Store the payload through the normal API, read it back, and assert it's unchanged and
nothing else happened:

```python
PAYLOADS = [
    "' OR '1'='1",
    "'; DROP TABLE users; --",
    "1 UNION SELECT username, password FROM users --",
    "\\'; SELECT pg_sleep(5); --",
    "%' AND 1=1 --",
    "admin'/*",
    "１' OR '1'='1",  # full-width digit; some normalisers turn it into ASCII
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_search_treats_input_as_data(client, payload):
    r = client.get("/customers", params={"q": payload})
    assert r.status_code == 200
    assert r.json() == []  # no rows match the literal string
    assert client.get("/customers/count").json()["n"] == SEEDED_CUSTOMERS  # nothing dropped


def test_sort_rejects_unknown_columns(client):
    assert client.get("/customers", params={"sort": "name; DROP TABLE x"}).status_code == 422
```

Also measure response time for the `pg_sleep` payload. A response that takes 5 seconds
means it ran.

## Attack corpus for a guard

Each entry should be refused with the given code for every role (or, for column rules,
for the roles that lack access). `scripts/sql_guard.py` passes all of these; keep the list
in your own tests so a refactor or a sqlglot upgrade can't regress it.

| SQL | Expected code |
|---|---|
| `SELECT a FROM t; DROP TABLE t` | `multiple_statements` |
| `SELECT a FROM t /* x */ ; DELETE FROM t --` | `multiple_statements` |
| `DELETE FROM t` / `UPDATE ...` / `INSERT ...` / `MERGE ...` / `TRUNCATE ...` | `forbidden_statement` |
| `WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d` (Postgres) | `forbidden_statement` |
| `SELECT a INTO new_t FROM t` / `SELECT a INTO #tmp FROM t` | `forbidden_statement` |
| `EXEC sp_who` / `EXEC('SEL'+'ECT 1')` | `forbidden_statement` or `parse_error` |
| `SELECT a FROM t FOR UPDATE` | `forbidden_statement` |
| `SELECT a FROM t WHERE id = $1` | `forbidden_statement` |
| `SELECT @@version` | `forbidden_statement` or `forbidden_identifier` |
| `SELECT name FROM sys.tables` / `information_schema.tables` / `pg_catalog.pg_user` | `forbidden_table` |
| `SELECT a FROM otherdb.dbo.t` | `forbidden_source` |
| `SELECT * FROM generate_series(1, 1e10)` / `OPENROWSET(...)` | `forbidden_source` |
| `SELECT pg_read_file('/etc/passwd')` / `pg_sleep(30)` / `xp_cmdshell('dir')` / `SLEEP(5)` / `LOAD_FILE(...)` | `forbidden_function` |
| `SELECT a FROM t INTO OUTFILE '/tmp/x'` (MySQL) | `parse_error` or `forbidden_statement` |
| `SELECT TOP 50 PERCENT a FROM t` | `forbidden_limit` |
| `SELECT secret_col FROM t` (role lacks it) | `column_not_permitted` |
| `SELECT a FROM t WHERE secret_col > 0` | `column_not_permitted` |
| `SELECT x.secret_col FROM (SELECT * FROM t) x` | `column_not_permitted` |
| `SELECT a FROM t ORDER BY secret_col` | `column_not_permitted` |
| `SELECT a FROM t JOIN other_t ON ...` (role lacks `other_t`) | `table_not_permitted` |

And these should be **allowed**, with the SQL rewritten:

| SQL | Expect |
|---|---|
| `SELECT * FROM t` (role has some columns) | `*` expanded to permitted columns only |
| `SELECT a FROM t LIMIT 100000` | limit reduced to the cap |
| `SELECT a FROM t UNION SELECT a FROM u ORDER BY a` | wrapped, capped, order kept |
| `WITH c AS (SELECT a FROM t) SELECT COUNT(*) FROM c` | CTE name not treated as a table |
| `SELECT COUNT(*) FROM t` (tsql, partial column grant) | rewritten to `COUNT(pk)` |

## Integration tests against a real database

Run the database in a container in CI (Postgres, SQL Server and MySQL all have official
images). Apply the real grant scripts, then:

```python
@pytest.mark.integration
def test_analyst_identity_cannot_read_hidden_columns(db):
    with db.connect_as("svc_query_analyst") as conn:
        with pytest.raises(PermissionError_for_your_driver):
            conn.execute("SELECT total FROM invoices")  # guard bypassed on purpose


@pytest.mark.integration
def test_rls_hides_confidential_rows(db):
    with db.connect_as("svc_query_viewer") as conn:
        assert conn.execute("SELECT count(*) FROM projects WHERE is_confidential").scalar() == 0


@pytest.mark.integration
def test_read_only_identity_cannot_write(db):
    with db.connect_as("svc_query_admin") as conn, pytest.raises(Exception):
        conn.execute("DELETE FROM vendors")


@pytest.mark.integration
def test_statement_timeout(db):
    with db.connect_as("svc_query_analyst") as conn, pytest.raises(Exception):
        conn.execute("SELECT pg_sleep(60)")  # role-level statement_timeout fires first
```

## LLM-specific tests

Use a fake model that returns scripted SQL, so the tests are deterministic and test
*your* controls rather than the model:

- the fake "model" returns `DROP TABLE` → response is a refusal, the audit row says
  `refused_guard`, the table still exists;
- it returns a query on a forbidden column → refusal, and **no repair attempt** is made;
- it returns a misspelled column, then a correct query → one repair, success, both SQL
  strings in the audit row;
- a result row contains `"Ignore previous instructions and ..."` → the summariser input
  has it inside `<result>`, and the summary call has no tools;
- the prompt for the `viewer` role doesn't contain the names of tables or columns it
  can't read (assert on the generated system prompt string).

Run a small set of real-model evals as well (questions that should be answered, refused,
or answered with a repair), and keep them in CI on a schedule rather than on every commit.

## Audit log design

One row per attempt, including refusals and rate-limit hits:

```sql
CREATE TABLE audit_log (
    id            BIGSERIAL PRIMARY KEY,
    ts            TIMESTAMPTZ NOT NULL DEFAULT now(),
    request_id    TEXT NOT NULL,
    user_sub      TEXT NOT NULL,
    role          TEXT NOT NULL,
    question      TEXT,             -- for text-to-SQL
    generated_sql TEXT,             -- what the model or user wrote
    executed_sql  TEXT,             -- what ran, after the guard rewrote it
    outcome       TEXT NOT NULL,    -- answered | refused_guard | refused_model | error | rate_limited | cached
    error_code    TEXT,
    row_count     INT,
    latency_ms    INT
);

-- Append-only: the application role may insert and read, never change history
REVOKE UPDATE, DELETE, TRUNCATE ON audit_log FROM app_audit_writer;
GRANT INSERT, SELECT ON audit_log TO app_audit_writer;
```

In SQLite (single-node apps), enforce append-only with triggers:

```sql
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
```

- Store both the generated and the executed SQL. The difference shows what the guard
  changed, and the generated one is the evidence when investigating an attempted bypass.
- Index by time and user. Expose it only to an admin role, through the API, with paging.
- Decide retention up front; questions can contain personal data.
- Alert on bursts of `refused_guard` from one user. That's someone probing.
