#!/usr/bin/env python3
"""Find SQL built from strings in Python code: the usual source of SQL injection.

Usage:
    python check_sql_injection.py PATH [PATH ...] [--json] [--include-tests]

Flags a call to a query-running function (execute, executemany, text, raw, read_sql,
exec_driver_sql, ...) whose SQL argument is built with an f-string, %-formatting,
.format() or + concatenation, either inline or through a variable assigned that way in
the same function. Parameterized calls (`cur.execute(sql, params)` with a constant `sql`)
are not flagged.

A line that is safe after review (for example, an identifier picked from an allowlist)
can be marked with a trailing comment:   # sql-safe: <reason>

Stdlib only; parses code with `ast` and never imports or runs it.
Exits 1 if anything is flagged.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

# Methods / functions whose first argument (or `sql=`/`query=`/`statement=` keyword) is SQL text.
SQL_SINKS = {
    "execute", "executemany", "executescript", "exec_driver_sql", "mogrify", "text", "raw",
    "read_sql", "read_sql_query", "fetch", "fetchrow", "fetchval", "copy_expert", "run_sql",
    "sql", "query", "extra",
}  # fmt: skip
# Sinks so generic that they are only flagged when the string clearly looks like SQL.
GENERIC_SINKS = {"query", "sql", "fetch", "text", "raw"}
SQL_KEYWORDS = re.compile(r"\b(select|insert|update|delete|from|where|join|values|order\s+by|group\s+by|union)\b", re.I)
SAFE_MARK = re.compile(r"#\s*sql-safe\b", re.I)
SKIP_DIRS = {".venv", "venv", "env", ".git", "__pycache__", "node_modules", "site-packages", ".tox", "build", "dist"}


@dataclass
class Finding:
    file: str
    line: int
    sink: str
    how: str
    snippet: str


def _built_how(node: ast.expr) -> str | None:
    """How a string expression is built from parts, or None if it's a constant / not a string build."""
    if isinstance(node, ast.JoinedStr) and any(isinstance(v, ast.FormattedValue) for v in node.values):
        return "f-string"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and _stringish(node.left):
        return "% formatting"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and (_stringish(node.left) or _stringish(node.right)):
        if not (_is_const_str(node.left) and _is_const_str(node.right)):
            return "concatenation"
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
        and _stringish(node.func.value)
    ):
        return ".format()"
    return None


def _is_const_str(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return True
    return isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and _is_const_str(node.left) and _is_const_str(node.right)


def _stringish(node: ast.expr) -> bool:
    return (
        (isinstance(node, ast.Constant) and isinstance(node.value, str))
        or isinstance(node, ast.JoinedStr)
        or (isinstance(node, ast.BinOp) and (_stringish(node.left) or _stringish(node.right)))
    )


def _text_of(node: ast.expr) -> str:
    """Literal text inside a string expression, used to decide if it looks like SQL."""
    parts: list[str] = []
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            parts.append(n.value)
    return " ".join(parts)


def _sink_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    if isinstance(call.func, ast.Name):
        return call.func.id
    return None


def _sql_arg(call: ast.Call, sink: str) -> ast.expr | None:
    if sink == "extra":  # Django .extra(where=[...], select={...})
        for kw in call.keywords:
            if kw.arg in ("where", "select", "tables", "order_by") and isinstance(kw.value, ast.List | ast.Dict):
                vals = kw.value.elts if isinstance(kw.value, ast.List) else [v for v in kw.value.values if v]
                for v in vals:
                    if _built_how(v):
                        return v
        return None
    for kw in call.keywords:
        if kw.arg in ("sql", "query", "statement", "operation"):
            return kw.value
    return call.args[0] if call.args else None


class Scanner(ast.NodeVisitor):
    def __init__(self, path: str, lines: list[str]) -> None:
        self.path = path
        self.lines = lines
        self.findings: list[Finding] = []
        self.built: list[dict[str, tuple[str, ast.expr]]] = [{}]  # per-function: var -> (how, expr)

    def _scoped(self, node: ast.AST) -> None:
        self.built.append({})
        self.generic_visit(node)
        self.built.pop()

    visit_FunctionDef = _scoped
    visit_AsyncFunctionDef = _scoped

    def visit_Assign(self, node: ast.Assign) -> None:
        how = _built_how(node.value)
        for target in node.targets:
            if isinstance(target, ast.Name):
                if how:
                    self.built[-1][target.id] = (how, node.value)
                else:
                    self.built[-1].pop(target.id, None)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        # sql += f" AND x = {v}"  /  sql += " AND " + v
        if isinstance(node.target, ast.Name) and isinstance(node.op, ast.Add):
            how = _built_how(node.value) or ("concatenation" if not _is_const_str(node.value) else None)
            if how:
                self.built[-1][node.target.id] = (how, node.value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        sink = _sink_name(node)
        if sink in SQL_SINKS:
            arg = _sql_arg(node, sink)
            how, source = None, arg
            if arg is not None:
                how = _built_how(arg)
                if how is None and isinstance(arg, ast.Name) and arg.id in self.built[-1]:
                    how, source = self.built[-1][arg.id]
                    how = f"{how} (via variable '{arg.id}')"
            if how and source is not None:
                looks_sql = bool(SQL_KEYWORDS.search(_text_of(source)))
                if (sink not in GENERIC_SINKS or looks_sql) and not self._marked_safe(node):
                    line = node.lineno
                    snippet = self.lines[line - 1].strip()[:160] if 0 < line <= len(self.lines) else ""
                    self.findings.append(Finding(self.path, line, sink, how, snippet))
        self.generic_visit(node)

    def _marked_safe(self, node: ast.Call) -> bool:
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        return any(SAFE_MARK.search(self.lines[i - 1]) for i in range(node.lineno, end + 1) if 0 < i <= len(self.lines))


def iter_files(paths: list[Path], include_tests: bool) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        if p.is_file() and p.suffix == ".py":
            out.append(p)
        elif p.is_dir():
            for f in sorted(p.rglob("*.py")):
                parts = set(f.parts)
                if parts & SKIP_DIRS:
                    continue
                if not include_tests and ({"tests", "test"} & parts or f.name.startswith("test_") or f.name == "conftest.py"):
                    continue
                out.append(f)
    return out


def scan_file(path: Path) -> list[Finding]:
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeDecodeError):
        return []
    scanner = Scanner(str(path), source.splitlines())
    scanner.visit(tree)
    return scanner.findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Find SQL built from strings in Python code.")
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--include-tests", action="store_true")
    args = ap.parse_args(argv)

    files = iter_files(args.paths, args.include_tests)
    findings = [f for path in files for f in scan_file(path)]
    if args.json:
        print(json.dumps({"files_scanned": len(files), "findings": [asdict(f) for f in findings]}, indent=2))
    else:
        for f in findings:
            print(f"{f.file}:{f.line}  SQL passed to {f.sink}() is built with {f.how}\n    {f.snippet}")
        print(f"\n{len(files)} files scanned, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
