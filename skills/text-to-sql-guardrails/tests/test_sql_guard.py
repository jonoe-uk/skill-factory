"""Tests for scripts/sql_guard.py in the T-SQL and Postgres dialects."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("sql_guard", ROOT / "scripts" / "sql_guard.py")
assert spec and spec.loader
sql_guard = importlib.util.module_from_spec(spec)
sys.modules["sql_guard"] = sql_guard
spec.loader.exec_module(sql_guard)

SqlGuard, SqlGuardError = sql_guard.SqlGuard, sql_guard.SqlGuardError

TABLES = {
    "vendors": {"primary_key": "vendor_id", "columns": {"vendor_id": "INT", "vendor_name": "VARCHAR", "is_active": "BIT"}},
    "orders": {"primary_key": "po_id", "columns": {"po_id": "INT", "vendor_id": "INT", "po_number": "VARCHAR"}},
    "invoices": {
        "primary_key": "invoice_id",
        "columns": {
            "invoice_id": "INT",
            "invoice_number": "VARCHAR",
            "vendor_id": "INT",
            "status": "VARCHAR",
            "amount": "DECIMAL",
            "total": "DECIMAL",
        },
    },
}
ROLES = {
    "viewer": {"vendors": "*"},
    "analyst": {"vendors": "*", "orders": "*", "invoices": {"except": ["amount", "total"]}},
    "admin": {"vendors": "*", "orders": "*", "invoices": "*"},
}


def make(dialect: str, schema: str) -> SqlGuard:
    return SqlGuard.from_config({"dialect": dialect, "schema": schema, "max_rows": 100, "tables": TABLES, "roles": ROLES})


TSQL = make("tsql", "dbo")
PG = make("postgres", "public")


def ok(sql: str, role: str = "admin", guard: SqlGuard = TSQL):
    return guard.check(sql, role)


def denied(sql: str, role: str = "admin", guard: SqlGuard = TSQL) -> str:
    with pytest.raises(SqlGuardError) as e:
        guard.check(sql, role)
    return e.value.code


class TestStatementShape:
    @pytest.mark.parametrize(
        "sql",
        [
            "DROP TABLE dbo.vendors",
            "DELETE FROM dbo.vendors",
            "UPDATE dbo.vendors SET is_active = 0",
            "INSERT INTO dbo.vendors (vendor_id) VALUES (1)",
            "TRUNCATE TABLE dbo.vendors",
            "EXEC sp_who",
            "CREATE TABLE x (a INT)",
            "GRANT SELECT ON dbo.vendors TO public",
            "MERGE dbo.vendors AS t USING dbo.orders AS s ON 1=1 WHEN MATCHED THEN DELETE;",
        ],
    )
    def test_non_select_refused(self, sql):
        assert denied(sql) in {"forbidden_statement", "parse_error"}

    def test_multiple_statements_refused(self):
        assert denied("SELECT vendor_name FROM dbo.vendors; DROP TABLE dbo.vendors") == "multiple_statements"

    def test_comment_smuggling_refused(self):
        assert denied("SELECT vendor_name FROM dbo.vendors /* x */ ; DELETE FROM dbo.vendors --") == "multiple_statements"

    def test_select_into_refused(self):
        assert denied("SELECT vendor_name INTO dbo.copy FROM dbo.vendors") == "forbidden_statement"
        assert denied("SELECT vendor_name INTO #t FROM dbo.vendors") == "forbidden_statement"

    def test_variables_refused(self):
        assert denied("SELECT @@version") in {"forbidden_statement", "forbidden_identifier"}

    def test_empty_and_huge(self):
        assert denied("") == "invalid_sql"
        assert denied("SELECT 1 " + " " * 9000) == "invalid_sql"

    def test_unknown_role(self):
        assert denied("SELECT vendor_name FROM dbo.vendors", role="nobody") == "unknown_role"


class TestSources:
    def test_system_catalogs_refused(self):
        assert denied("SELECT name FROM sys.tables") == "forbidden_table"
        assert denied("SELECT table_name FROM INFORMATION_SCHEMA.TABLES") == "forbidden_table"

    def test_cross_database_refused(self):
        assert denied("SELECT vendor_name FROM other.dbo.vendors") == "forbidden_source"

    def test_unknown_table(self):
        assert denied("SELECT x FROM dbo.salaries") == "unknown_table"

    def test_openquery_refused(self):
        assert denied("SELECT * FROM OPENQUERY(srv, 'select 1')") in {"forbidden_function", "forbidden_source", "parse_error"}

    def test_dangerous_function_refused(self):
        assert denied("SELECT xp_cmdshell('dir')") == "forbidden_function"

    def test_cte_names_are_not_tables(self):
        g = ok("WITH t AS (SELECT vendor_id FROM dbo.vendors) SELECT COUNT(*) AS n FROM t")
        assert g.tables == {"vendors"}


class TestRolePolicy:
    def test_viewer_limited_to_its_tables(self):
        ok("SELECT vendor_name FROM dbo.vendors", "viewer")
        assert denied("SELECT po_number FROM dbo.orders", "viewer") == "table_not_permitted"

    def test_join_to_forbidden_table(self):
        sql = "SELECT v.vendor_name FROM dbo.vendors v JOIN dbo.orders o ON o.vendor_id = v.vendor_id"
        assert denied(sql, "viewer") == "table_not_permitted"

    def test_hidden_columns_refused_everywhere(self):
        assert denied("SELECT SUM(total) FROM dbo.invoices", "analyst") == "column_not_permitted"
        assert denied("SELECT invoice_number FROM dbo.invoices WHERE amount > 10", "analyst") == "column_not_permitted"
        assert denied("SELECT x.amount FROM (SELECT * FROM dbo.invoices) x", "analyst") == "column_not_permitted"
        assert denied("SELECT invoice_number FROM dbo.invoices ORDER BY total DESC", "analyst") == "column_not_permitted"

    def test_star_expands_to_permitted_columns_only(self):
        g = ok("SELECT * FROM dbo.invoices", "analyst")
        assert "amount" not in g.sql and "total" not in g.sql and "invoice_number" in g.sql

    def test_unknown_column(self):
        assert denied("SELECT salary FROM dbo.vendors") == "unknown_column"

    def test_count_star_rewritten_for_partial_column_grants(self):
        g = ok("SELECT status, COUNT(*) AS n FROM dbo.invoices GROUP BY status", "analyst")
        assert "COUNT(invoices.invoice_id)" in g.sql
        assert "COUNT(*)" in ok("SELECT COUNT(*) AS n FROM dbo.invoices", "admin").sql


class TestRowCap:
    def test_top_added_reduced_and_kept(self):
        assert ok("SELECT vendor_name FROM dbo.vendors").sql.startswith("SELECT TOP 100 ")
        assert "TOP 100" in ok("SELECT TOP 5000 vendor_name FROM dbo.vendors").sql
        assert "TOP 5 " in ok("SELECT TOP 5 vendor_name FROM dbo.vendors").sql

    def test_fetch_capped(self):
        sql = ok("SELECT vendor_name FROM dbo.vendors ORDER BY vendor_name OFFSET 0 ROWS FETCH NEXT 1000 ROWS ONLY").sql
        assert "FETCH NEXT 100 ROWS ONLY" in sql

    def test_percent_refused(self):
        assert denied("SELECT TOP 50 PERCENT vendor_name FROM dbo.vendors") == "forbidden_limit"

    def test_union_wrapped_and_capped(self):
        sql = ok("SELECT vendor_id FROM dbo.vendors UNION SELECT vendor_id FROM dbo.orders ORDER BY vendor_id").sql
        assert sql.startswith("SELECT TOP 100 * FROM (") and sql.endswith("ORDER BY vendor_id")

    def test_per_call_cap_cannot_exceed_config(self):
        assert TSQL.check("SELECT vendor_name FROM dbo.vendors", "admin", max_rows=10).row_cap == 10
        assert TSQL.check("SELECT vendor_name FROM dbo.vendors", "admin", max_rows=10_000).row_cap == 100


class TestPostgres:
    def test_limit_added_and_reduced(self):
        assert ok("SELECT vendor_name FROM vendors", guard=PG).sql.endswith("LIMIT 100")
        assert ok("SELECT vendor_name FROM vendors LIMIT 100000", guard=PG).sql.endswith("LIMIT 100")

    def test_data_modifying_cte_refused(self):
        assert denied("WITH d AS (DELETE FROM vendors RETURNING *) SELECT * FROM d", guard=PG) == "forbidden_statement"

    def test_file_and_sleep_functions_refused(self):
        assert denied("SELECT pg_read_file('/etc/passwd')", guard=PG) == "forbidden_function"
        assert denied("SELECT pg_sleep(30)", guard=PG) == "forbidden_function"

    def test_table_function_refused(self):
        assert denied("SELECT * FROM generate_series(1, 100000000)", guard=PG) == "forbidden_source"

    def test_catalog_refused(self):
        assert denied("SELECT usename FROM pg_catalog.pg_user", guard=PG) == "forbidden_table"
        assert denied("SELECT usename FROM pg_user", guard=PG) == "unknown_table"

    def test_locking_and_parameters_refused(self):
        assert denied("SELECT vendor_id FROM vendors FOR UPDATE", guard=PG) == "forbidden_statement"
        assert denied("SELECT vendor_id FROM vendors WHERE vendor_id = $1", guard=PG) == "forbidden_statement"

    def test_policy_applies(self):
        assert denied("SELECT total FROM invoices", "analyst", guard=PG) == "column_not_permitted"
        assert "COUNT(*)" in ok("SELECT COUNT(*) AS n FROM invoices", "analyst", guard=PG).sql  # no rewrite outside tsql


class TestConfig:
    def test_unknown_table_in_policy_is_rejected_at_startup(self):
        with pytest.raises(ValueError):
            SqlGuard.from_config({"tables": TABLES, "roles": {"x": {"salaries": "*"}}})

    def test_unknown_column_in_policy_is_rejected_at_startup(self):
        with pytest.raises(ValueError):
            SqlGuard.from_config({"tables": TABLES, "roles": {"x": {"vendors": ["vendor_id", "ssn"]}}})

    def test_example_policy_loads_and_cli_works(self, capsys):
        config = ROOT / "assets" / "policy.example.json"
        SqlGuard.from_config(json.loads(config.read_text()))
        rc = sql_guard.main(["--config", str(config), "--role", "support", "SELECT email FROM customers"])
        assert rc == 2 and json.loads(capsys.readouterr().out)["code"] == "column_not_permitted"
        rc = sql_guard.main(["--config", str(config), "--role", "support", "SELECT name FROM customers"])
        assert rc == 0 and json.loads(capsys.readouterr().out)["sql"].endswith("LIMIT 200")
