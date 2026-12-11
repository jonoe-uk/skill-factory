# Testing database permissions

The only test that proves the database layer exists: connect as each role and run what the policy forbids, with every application check bypassed.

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
