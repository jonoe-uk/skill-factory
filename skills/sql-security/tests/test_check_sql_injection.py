"""Tests for scripts/check_sql_injection.py."""

from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_sql_injection", ROOT / "scripts" / "check_sql_injection.py")
assert spec and spec.loader
checker = importlib.util.module_from_spec(spec)
sys.modules["check_sql_injection"] = checker
spec.loader.exec_module(checker)


def findings(tmp_path: Path, code: str) -> list:
    f = tmp_path / "app.py"
    f.write_text(textwrap.dedent(code))
    return checker.scan_file(f)


@pytest.mark.parametrize(
    "code",
    [
        "cur.execute(f\"SELECT * FROM users WHERE name = '{name}'\")",
        'cur.execute("SELECT * FROM users WHERE id = %s" % user_id)',
        'cur.execute("SELECT * FROM users WHERE id = " + user_id)',
        'cur.execute("SELECT * FROM users WHERE id = {}".format(user_id))',
        'session.execute(text(f"SELECT * FROM users ORDER BY {col}"))',
        "User.objects.raw(f\"SELECT * FROM auth_user WHERE email = '{email}'\")",
        "pd.read_sql(f\"SELECT * FROM t WHERE d > '{since}'\", conn)",
        'await conn.fetch(f"SELECT * FROM t WHERE id = {i}")',
        "qs.extra(where=[f\"name = '{name}'\"])",
        'conn.exec_driver_sql("DELETE FROM t WHERE id = %d" % i)',
    ],
)
def test_inline_string_building_is_flagged(tmp_path: Path, code: str) -> None:
    assert len(findings(tmp_path, code)) == 1


def test_built_through_variable_is_flagged(tmp_path: Path) -> None:
    code = """
        def search(cur, term, status):
            sql = "SELECT id FROM orders WHERE 1=1"
            sql += f" AND status = '{status}'"
            cur.execute(sql)
    """
    (f,) = findings(tmp_path, code)
    assert "via variable 'sql'" in f.how


@pytest.mark.parametrize(
    "code",
    [
        'cur.execute("SELECT * FROM users WHERE id = %s", (user_id,))',
        'cur.execute("SELECT * FROM users WHERE id = :id", {"id": user_id})',
        'session.execute(text("SELECT * FROM users WHERE id = :id"), {"id": uid})',
        'cur.execute("SELECT * FROM users " "WHERE id = %s", (uid,))',
        'cur.execute("SELECT a " + "FROM t WHERE id = %s", (uid,))',
        'logger.info(f"running query for {user}")',
        'requests.get(f"https://api.example.com/{path}")',
        'page.text(f"Hello {name}")',
        'cur.execute(f"SELECT * FROM t ORDER BY {SORT[key]}")  # sql-safe: column from allowlist dict',
    ],
)
def test_safe_patterns_are_not_flagged(tmp_path: Path, code: str) -> None:
    assert findings(tmp_path, code) == []


def test_reassigning_a_constant_clears_the_taint(tmp_path: Path) -> None:
    code = """
        def f(cur, x):
            sql = f"SELECT * FROM t WHERE a = {x}"
            sql = "SELECT * FROM t WHERE a = %s"
            cur.execute(sql, (x,))
    """
    assert findings(tmp_path, code) == []


def test_variables_do_not_leak_between_functions(tmp_path: Path) -> None:
    code = """
        def a(x):
            sql = f"SELECT * FROM t WHERE a = {x}"
            return sql

        def b(cur, sql):
            cur.execute(sql, ())
    """
    assert findings(tmp_path, code) == []


def test_main_exit_codes(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text('cur.execute(f"SELECT * FROM t WHERE id = {i}")\n')
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "good.py").write_text('cur.execute("SELECT * FROM t WHERE id = %s", (i,))\n')
    assert checker.main([str(tmp_path / "bad.py")]) == 1
    assert checker.main([str(tmp_path / "ok")]) == 0
