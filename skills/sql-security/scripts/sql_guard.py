#!/usr/bin/env python3
"""SQL guard: validate and rewrite SQL you did not write before it runs.

Every check runs on the parsed AST (sqlglot), never on the text:
  1. Parses in the configured dialect; anything unparseable is refused.
  2. Exactly one statement, and it is a read query (SELECT, set operation, CTE + SELECT).
  3. No DML/DDL anywhere in the tree (so no data-modifying CTEs), no SELECT INTO, EXEC,
     SET, transactions, locking clauses, parameters, variables or temp tables.
  4. Only tables in the role's policy, in the configured schema, in the current database.
     No table-valued functions.
  5. Every column resolves (after expanding *) to a column the role may read, including
     inside subqueries, CTEs, joins and WHERE clauses.
  6. Functions sqlglot doesn't recognise must be on an allowlist; dangerous prefixes are
     always refused.
  7. A row cap is forced on the outermost query (LIMIT/TOP/FETCH reduced or added).
The SQL to execute is re-rendered from the checked AST.

Library:
    guard = SqlGuard.from_config(json.load(open("policy.json")))
    result = guard.check(sql, role="analyst")     # GuardedSql, or raises SqlGuardError

CLI:
    python sql_guard.py --config policy.json --role analyst "SELECT ..."
    echo "SELECT ..." | python sql_guard.py --config policy.json --role analyst
Prints JSON; exits 0 if allowed, 2 if refused.

Requires: pip install "sqlglot>=26"
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

_names = (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Command", "Into",
    "Transaction", "Commit", "Rollback", "Use", "Set", "Grant", "Revoke", "Execute",
    "TruncateTable", "Copy", "LoadData", "Pragma", "Parameter", "Placeholder",
    "SessionParameter", "Lock", "Analyze", "Describe", "Show", "Kill", "Refresh",
)  # fmt: skip
# Resolve by name so the guard works across sqlglot versions that add or rename node types.
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    t for t in (getattr(exp, n, None) for n in _names) if isinstance(t, type)
)

# Functions sqlglot maps to typed nodes (SUM, COALESCE, CAST, DATE_TRUNC...) are allowed.
# Functions it does not recognise arrive as exp.Anonymous and must be on this list.
DEFAULT_ALLOWED_FUNCTIONS: dict[str, frozenset[str]] = {
    "_common": frozenset({"NULLIF", "GREATEST", "LEAST", "SIGN", "FLOOR", "CEILING", "ROUND", "ABS", "SQUARE"}),
    "tsql": frozenset(
        {
            "EOMONTH",
            "DATEFROMPARTS",
            "ISNULL",
            "IIF",
            "FORMAT",
            "STRING_AGG",
            "DATENAME",
            "CHOOSE",
            "TRY_CAST",
            "TRY_CONVERT",
            "LEN",
            "LTRIM",
            "RTRIM",
            "CHARINDEX",
            "STDEV",
            "STDEVP",
            "VAR",
            "VARP",
            "PERCENTILE_CONT",
            "PERCENTILE_DISC",
            "GETDATE",
            "SYSDATETIME",
            "CURRENT_TIMESTAMP",
        }
    ),
    "postgres": frozenset({"DATE_PART", "AGE", "INITCAP", "SPLIT_PART", "TO_CHAR", "TO_DATE", "JUSTIFY_DAYS", "BTRIM", "NOW"}),
    "mysql": frozenset({"DATE_FORMAT", "IFNULL", "TIMESTAMPDIFF", "LOCATE", "NOW", "CURDATE"}),
}
# Refused even if someone adds them to the allowlist: OS, file, network, catalog and sleep access.
BLOCKED_FUNCTION_PREFIXES = (
    "OPEN", "XP_", "SP_", "FN_", "DB_", "SUSER", "USER_", "HAS_", "PG_", "DBLINK", "LO_", "QUERY_TO",
    "CURRENT_SETTING", "SET_CONFIG", "LOAD_FILE", "SLEEP", "BENCHMARK", "WAITFOR", "SYS_",
)  # fmt: skip


class SqlGuardError(ValueError):
    """Raised when a statement is refused. `code` is stable and safe to show to users."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "message": self.message}


@dataclass
class GuardedSql:
    sql: str
    tables: set[str] = field(default_factory=set)
    columns: set[str] = field(default_factory=set)
    row_cap: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "sql": self.sql,
            "tables": sorted(self.tables),
            "columns": sorted(self.columns),
            "row_cap": self.row_cap,
        }


@dataclass(frozen=True)
class TableDef:
    columns: dict[str, str]  # column name -> SQL type, in table order
    primary_key: str | None = None


@dataclass(frozen=True)
class RolePolicy:
    role: str
    columns: dict[str, frozenset[str]]  # table -> readable columns

    @property
    def tables(self) -> frozenset[str]:
        return frozenset(self.columns)

    def allows(self, table: str, column: str) -> bool:
        return column in self.columns.get(table, frozenset())


class SqlGuard:
    def __init__(
        self,
        catalog: dict[str, TableDef],
        policies: dict[str, RolePolicy],
        *,
        dialect: str = "postgres",
        schema: str = "public",
        max_rows: int = 200,
        extra_functions: frozenset[str] = frozenset(),
        rewrite_count_star: bool | None = None,
        max_sql_length: int = 8000,
    ) -> None:
        # Names are compared case-insensitively everywhere, so normalise once here.
        self.catalog = {
            t.lower(): TableDef(
                {c.lower(): ty for c, ty in d.columns.items()},
                d.primary_key.lower() if d.primary_key else None,
            )
            for t, d in catalog.items()
        }
        self.policies = policies
        self.dialect = dialect
        self.schema = schema.lower()
        self.max_rows = max_rows
        self.max_sql_length = max_sql_length
        self.allowed_functions = (
            DEFAULT_ALLOWED_FUNCTIONS["_common"]
            | DEFAULT_ALLOWED_FUNCTIONS.get(dialect, frozenset())
            | {f.upper() for f in extra_functions}
        )
        # Column-level grants in SQL Server/Fabric make COUNT(*) need every column.
        self.rewrite_count_star = dialect == "tsql" if rewrite_count_star is None else rewrite_count_star
        for policy in policies.values():
            for table, cols in policy.columns.items():
                if table not in self.catalog:
                    raise ValueError(f"policy {policy.role!r} names unknown table {table!r}")
                unknown = cols - set(self.catalog[table].columns)
                if unknown:
                    raise ValueError(f"policy {policy.role!r} names unknown columns {sorted(unknown)} in {table!r}")

    # --- construction --------------------------------------------------------------
    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> SqlGuard:
        catalog = {name: TableDef(dict(t["columns"]), t.get("primary_key")) for name, t in cfg["tables"].items()}
        policies: dict[str, RolePolicy] = {}
        for role, grants in cfg["roles"].items():
            cols: dict[str, frozenset[str]] = {}
            for table, allowed in grants.items():
                t = table.lower()
                if t not in {k.lower() for k in catalog}:
                    raise ValueError(f"role {role!r} names unknown table {table!r}")
                all_cols = next(d.columns for k, d in catalog.items() if k.lower() == t)
                if allowed == "*":
                    cols[t] = frozenset(c.lower() for c in all_cols)
                elif isinstance(allowed, dict) and "except" in allowed:
                    cols[t] = frozenset(c.lower() for c in all_cols) - {c.lower() for c in allowed["except"]}
                else:
                    cols[t] = frozenset(c.lower() for c in allowed)
            policies[role] = RolePolicy(role, cols)
        return cls(
            catalog,
            policies,
            dialect=cfg.get("dialect", "postgres"),
            schema=cfg.get("schema", "public"),
            max_rows=int(cfg.get("max_rows", 200)),
            extra_functions=frozenset(cfg.get("extra_functions", [])),
            rewrite_count_star=cfg.get("rewrite_count_star"),
        )

    # --- public API ----------------------------------------------------------------
    def check(self, sql: str, role: str, max_rows: int | None = None) -> GuardedSql:
        policy = self.policies.get(role)
        if policy is None:
            raise SqlGuardError("unknown_role", f"no policy for role {role!r}")
        cap = self.max_rows if max_rows is None else min(max_rows, self.max_rows)
        if not sql or not sql.strip() or len(sql) > self.max_sql_length:
            raise SqlGuardError("invalid_sql", "SQL is empty or too long")
        try:
            statements = [s for s in sqlglot.parse(sql, read=self.dialect) if s is not None]
        except (ParseError, SqlglotError) as e:
            raise SqlGuardError("parse_error", f"could not parse SQL: {str(e).splitlines()[0]}") from e
        if len(statements) != 1:
            raise SqlGuardError("multiple_statements", "exactly one statement is allowed")
        tree = statements[0]
        if not isinstance(tree, exp.Select | exp.SetOperation):
            raise SqlGuardError("forbidden_statement", "only SELECT queries are allowed")

        self._check_nodes(tree)
        tables = self._check_tables(tree, policy)
        qualified = self._qualify(tree, policy)
        columns = self._check_columns(qualified, policy)
        if self.rewrite_count_star:
            self._rewrite_count_star(qualified, policy)
        capped = self._cap_rows(qualified, cap)
        return GuardedSql(sql=capped.sql(dialect=self.dialect), tables=tables, columns=columns, row_cap=cap)

    # --- checks --------------------------------------------------------------------
    def _check_nodes(self, tree: exp.Expression) -> None:
        for node in tree.walk():
            if isinstance(node, FORBIDDEN_NODES):
                raise SqlGuardError("forbidden_statement", f"{type(node).__name__} is not allowed; SELECT only")
            if isinstance(node, exp.Anonymous):
                name = str(node.name).upper()
                if name.startswith(BLOCKED_FUNCTION_PREFIXES) or name not in self.allowed_functions:
                    raise SqlGuardError("forbidden_function", f"function {name} is not allowed")
            if isinstance(node, exp.Identifier) and node.name.startswith(("@", "#", "$")):
                raise SqlGuardError("forbidden_identifier", "variables and temp tables are not allowed")
            if isinstance(node, exp.Var) and node.name.startswith("@"):
                raise SqlGuardError("forbidden_identifier", "variables are not allowed")

    def _check_tables(self, tree: exp.Expression, policy: RolePolicy) -> set[str]:
        cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
        used: set[str] = set()
        for table in tree.find_all(exp.Table):
            if not isinstance(table.this, exp.Identifier):
                raise SqlGuardError("forbidden_source", "only plain tables may be queried")
            name = table.name.lower()
            if table.args.get("catalog") is not None:
                raise SqlGuardError("forbidden_source", "cross-database references are not allowed")
            db = table.db.lower() if table.db else ""
            if not db and name in cte_names:
                continue
            if db not in ("", self.schema):
                raise SqlGuardError("forbidden_table", f"schema {table.db} is not allowed")
            if name not in policy.tables:
                if name in self.catalog:
                    raise SqlGuardError("table_not_permitted", f"your role ({policy.role}) cannot read table {name}")
                raise SqlGuardError("unknown_table", f"unknown table {name}")
            used.add(name)
        return used

    def _schema(self, policy: RolePolicy | None) -> dict[str, Any]:
        tables: dict[str, dict[str, str]] = {}
        for name, d in self.catalog.items():
            if policy is None:
                tables[name] = dict(d.columns)
            elif name in policy.tables:
                tables[name] = {c: ty for c, ty in d.columns.items() if c in policy.columns[name]}
        return {self.schema: tables}

    def _qualify_with(self, tree: exp.Expression, schema: dict[str, Any]) -> exp.Expression:
        return qualify(
            tree.copy(),
            schema=schema,
            db=self.schema,
            dialect=self.dialect,
            validate_qualify_columns=True,
            identify=False,
            quote_identifiers=False,
        )

    def _qualify(self, tree: exp.Expression, policy: RolePolicy) -> exp.Expression:
        try:
            return self._qualify_with(tree, self._schema(policy))
        except (OptimizeError, SqlglotError) as role_err:
            # Tell "not permitted" apart from "does not exist", for a useful error.
            try:
                self._qualify_with(tree, self._schema(None))
            except (OptimizeError, SqlglotError) as full_err:
                raise SqlGuardError("unknown_column", str(full_err).splitlines()[0]) from full_err
            raise SqlGuardError(
                "column_not_permitted",
                f"query uses a column your role ({policy.role}) cannot read: {str(role_err).splitlines()[0]}",
            ) from role_err

    def _check_columns(self, tree: exp.Expression, policy: RolePolicy) -> set[str]:
        used: set[str] = set()
        for scope in traverse_scope(tree):
            for column in scope.columns:
                source = scope.sources.get(column.table)
                if isinstance(source, exp.Table):
                    table, col = source.name.lower(), column.name.lower()
                    if not policy.allows(table, col):
                        raise SqlGuardError("column_not_permitted", f"your role ({policy.role}) cannot read {table}.{col}")
                    used.add(f"{table}.{col}")
                elif (source is None or not isinstance(source, Scope)) and column.table:
                    # Unqualified names are projection aliases (ORDER BY total); qualified ones must resolve.
                    raise SqlGuardError("unknown_column", f"cannot resolve column {column.sql()}")
        return used

    # --- rewrites ------------------------------------------------------------------
    def _rewrite_count_star(self, tree: exp.Expression, policy: RolePolicy) -> None:
        """COUNT(*) equals COUNT(pk) in a single-table scope (pk is NOT NULL) but needs only one column grant."""
        for scope in traverse_scope(tree):
            if len(scope.sources) != 1:
                continue
            alias, source = next(iter(scope.sources.items()))
            if not isinstance(source, exp.Table):
                continue
            table = source.name.lower()
            pk = self.catalog[table].primary_key
            if pk is None or policy.columns[table] == frozenset(self.catalog[table].columns):
                continue
            for count in scope.find_all(exp.Count):
                if isinstance(count.this, exp.Star) and not count.args.get("distinct"):
                    count.set("this", exp.column(pk, table=alias))

    def _cap_rows(self, tree: exp.Expression, max_rows: int) -> exp.Expression:
        if isinstance(tree, exp.SetOperation):
            order = tree.args.get("order")
            if order is not None:
                tree.set("order", None)
            wrapped = exp.select("*").from_(tree.subquery("capped"))
            if order is not None:
                wrapped.set("order", order)
            return wrapped.limit(max_rows)

        assert isinstance(tree, exp.Select)
        limit = tree.args.get("limit")
        if isinstance(limit, exp.Fetch):
            count = limit.args.get("count")
            if not isinstance(count, exp.Literal) or count.is_string or int(count.this) > max_rows:
                limit.set("count", exp.Literal.number(max_rows))
            return tree
        if isinstance(limit, exp.Limit):
            if limit.args.get("limit_options") is not None:  # TOP n PERCENT / WITH TIES
                raise SqlGuardError("forbidden_limit", "TOP PERCENT / WITH TIES is not allowed")
            value = limit.expression
            if not isinstance(value, exp.Literal) or value.is_string or int(value.this) > max_rows:
                limit.set("expression", exp.Literal.number(max_rows))
            return tree
        return tree.limit(max_rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate and rewrite untrusted SQL against a role policy.")
    ap.add_argument("--config", required=True, type=Path, help="policy JSON (see assets/policy.example.json)")
    ap.add_argument("--role", required=True)
    ap.add_argument("--max-rows", type=int)
    ap.add_argument("sql", nargs="?", help="SQL to check; read from stdin if omitted")
    args = ap.parse_args(argv)

    guard = SqlGuard.from_config(json.loads(args.config.read_text(encoding="utf-8")))
    sql = args.sql if args.sql is not None else sys.stdin.read()
    try:
        result = guard.check(sql, args.role, args.max_rows)
    except SqlGuardError as e:
        print(json.dumps(e.to_dict(), indent=2))
        return 2
    print(json.dumps(result.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
