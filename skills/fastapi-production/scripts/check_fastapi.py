#!/usr/bin/env python3
"""Static first-pass checker for common FastAPI security and production pitfalls.

Usage:
    python check_fastapi.py PATH [PATH ...] [--json] [--min-severity low|medium|high]

Scans .py files (recursively for directories), skipping virtualenvs, caches and tests.
Exits 1 if any high-severity finding is reported, so it can gate CI.

It parses code with `ast` and never imports or runs it. A clean result means
"nothing obvious", not "secure": authorization logic still needs a human review.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2}
SKIP_DIRS = {".venv", "venv", "env", ".git", "__pycache__", "node_modules", "site-packages", ".tox", "build", "dist"}
SECRET_NAME = re.compile(r"(secret|password|passwd|api[_-]?key|private[_-]?key|token|signing[_-]?key)", re.I)
BLOCKING_CALLS = {
    ("time", "sleep"): "time.sleep blocks the event loop; use await asyncio.sleep",
    ("requests", "get"): "requests is blocking; use a shared httpx.AsyncClient",
    ("requests", "post"): "requests is blocking; use a shared httpx.AsyncClient",
    ("requests", "put"): "requests is blocking; use a shared httpx.AsyncClient",
    ("requests", "patch"): "requests is blocking; use a shared httpx.AsyncClient",
    ("requests", "delete"): "requests is blocking; use a shared httpx.AsyncClient",
    ("requests", "request"): "requests is blocking; use a shared httpx.AsyncClient",
    ("subprocess", "run"): "subprocess.run blocks; use asyncio.create_subprocess_exec",
    ("subprocess", "check_output"): "subprocess.check_output blocks; use asyncio.create_subprocess_exec",
}
OUTDATED_MODULES = {
    "jose": ("medium", "python-jose is poorly maintained and has had CVEs; use PyJWT"),
    "passlib": ("medium", "passlib is unmaintained and breaks with newer bcrypt; use pwdlib[argon2]"),
}


@dataclass
class Finding:
    severity: str
    rule: str
    file: str
    line: int
    message: str


def _dotted(node: ast.AST) -> tuple[str, ...]:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return tuple(reversed(parts))
    return ()


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _nonempty_str(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip() != ""


class Checker(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.findings: list[Finding] = []
        self._async_depth = 0

    def add(self, severity: str, rule: str, node: ast.AST, message: str) -> None:
        self.findings.append(Finding(severity, rule, self.path, getattr(node, "lineno", 0), message))

    # --- imports ---------------------------------------------------------------------
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._check_module(alias.name, node)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module:
            self._check_module(node.module, node)
        self.generic_visit(node)

    def _check_module(self, module: str, node: ast.AST) -> None:
        top = module.split(".")[0]
        if top in OUTDATED_MODULES:
            sev, msg = OUTDATED_MODULES[top]
            self.add(sev, "outdated-library", node, msg)

    # --- async scope -----------------------------------------------------------------
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._async_depth += 1
        self.generic_visit(node)
        self._async_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        # A nested sync def inside an async def runs wherever it's called; don't inherit.
        saved, self._async_depth = self._async_depth, 0
        for dec in node.decorator_list:
            if _dotted(dec.func if isinstance(dec, ast.Call) else dec)[-1:] == ("on_event",):
                self.add("low", "deprecated-on-event", dec, "@app.on_event is deprecated; use a lifespan context manager")
        self.generic_visit(node)
        self._async_depth = saved

    # --- assignments -----------------------------------------------------------------
    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._check_secret_literal(target.id, node.value, node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name) and node.value is not None:
            self._check_secret_literal(node.target.id, node.value, node)
        self.generic_visit(node)

    def _check_secret_literal(self, name: str, value: ast.expr, node: ast.AST) -> None:
        if SECRET_NAME.search(name) and _nonempty_str(value):
            text = value.value  # type: ignore[attr-defined]
            # Ignore obvious non-secrets: env-var names, claim names, header names, URLs.
            if re.fullmatch(r"[A-Z0-9_]+", text) or text.startswith(("http://", "https://")) or len(text) < 8:
                return
            self.add("high", "hardcoded-secret", node, f"'{name}' is assigned a literal; load it from settings/env")

    # --- calls -----------------------------------------------------------------------
    def visit_Call(self, node: ast.Call) -> None:
        name = _dotted(node.func)

        # os.getenv("X_SECRET", "default") / os.environ.get(...)
        if name[-2:] in {("os", "getenv"), ("environ", "get")} and len(node.args) >= 2:
            key, default = node.args[0], node.args[1]
            if _nonempty_str(key) and SECRET_NAME.search(key.value) and _nonempty_str(default):  # type: ignore[attr-defined]
                self.add(
                    "high", "default-secret", node, f"{key.value} falls back to a hard-coded default; fail at startup instead"
                )  # type: ignore[attr-defined]

        # jwt.decode(...) checks
        if name[-1:] == ("decode",) and name[:1] in {("jwt",), ("jose",)}:
            if _kw(node, "algorithms") is None:
                self.add("high", "jwt-no-algorithms", node, "jwt.decode without algorithms=[...] allows algorithm confusion")
            options = _kw(node, "options")
            if isinstance(options, ast.Dict):
                for k, v in zip(options.keys, options.values, strict=False):
                    if _nonempty_str(k) and k.value.startswith("verify_") and isinstance(v, ast.Constant) and v.value is False:  # type: ignore[union-attr]
                        sev = "high" if k.value in ("verify_signature", "verify_exp", "verify_aud") else "medium"  # type: ignore[union-attr]
                        self.add(sev, "jwt-verification-disabled", node, f"jwt.decode disables {k.value}")  # type: ignore[union-attr]
            alg = _kw(node, "algorithms")
            if isinstance(alg, ast.List) and any(
                isinstance(e, ast.Constant) and str(e.value).lower() == "none" for e in alg.elts
            ):
                self.add("high", "jwt-alg-none", node, "jwt.decode accepts the 'none' algorithm")

        # CORS
        if name[-1:] == ("add_middleware",) and node.args and _dotted(node.args[0])[-1:] == ("CORSMiddleware",):
            origins = _kw(node, "allow_origins")
            wildcard = isinstance(origins, ast.List) and any(isinstance(e, ast.Constant) and e.value == "*" for e in origins.elts)
            regex = _kw(node, "allow_origin_regex")
            if regex is not None and _nonempty_str(regex) and regex.value in (".*", "^.*$", ".+"):  # type: ignore[attr-defined]
                wildcard = True
            if wildcard and _is_true(_kw(node, "allow_credentials")):
                self.add(
                    "high",
                    "cors-wildcard-credentials",
                    node,
                    "CORS allows any origin with credentials; any site can make authenticated requests",
                )
            elif wildcard:
                self.add("low", "cors-wildcard", node, "CORS allows any origin; list exact origins from settings")

        # FastAPI(debug=True)
        if name[-1:] == ("FastAPI",) and _is_true(_kw(node, "debug")):
            self.add("medium", "debug-enabled", node, "FastAPI(debug=True) returns tracebacks to clients")

        # uvicorn.run(..., reload=True) in app code
        if name[-2:] == ("uvicorn", "run") and _is_true(_kw(node, "reload")):
            self.add("low", "uvicorn-reload", node, "uvicorn reload=True should be development-only")

        # datetime.utcnow()
        if name[-1:] == ("utcnow",):
            self.add("low", "datetime-utcnow", node, "datetime.utcnow() is deprecated and naive; use datetime.now(UTC)")

        # blocking calls inside async def
        if self._async_depth and name[-2:] in BLOCKING_CALLS:
            self.add("medium", "blocking-in-async", node, BLOCKING_CALLS[name[-2:]])  # type: ignore[index]

        self.generic_visit(node)

    # --- attribute references (catch default=datetime.utcnow without a call) ---------
    def visit_keyword(self, node: ast.keyword) -> None:
        if node.arg in ("default", "onupdate") and _dotted(node.value)[-1:] == ("utcnow",):
            self.add("low", "datetime-utcnow", node.value, "default=datetime.utcnow is naive; use server_default=func.now()")
        self.generic_visit(node)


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


def check_file(path: Path) -> list[Finding]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError) as e:
        return [Finding("low", "parse-error", str(path), getattr(e, "lineno", 0) or 0, f"could not parse: {e}")]
    checker = Checker(str(path))
    checker.visit(tree)
    return checker.findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    ap.add_argument("--min-severity", choices=list(SEVERITY_RANK), default="low")
    ap.add_argument("--include-tests", action="store_true", help="also scan test files")
    args = ap.parse_args(argv)

    files = iter_files(args.paths, args.include_tests)
    findings = [f for path in files for f in check_file(path)]
    findings = [f for f in findings if SEVERITY_RANK[f.severity] >= SEVERITY_RANK[args.min_severity]]
    findings.sort(key=lambda f: (-SEVERITY_RANK[f.severity], f.file, f.line))

    if args.json:
        print(json.dumps({"files_scanned": len(files), "findings": [asdict(f) for f in findings]}, indent=2))
    else:
        for f in findings:
            print(f"{f.severity.upper():6} {f.file}:{f.line}  [{f.rule}] {f.message}")
        counts = {s: sum(1 for f in findings if f.severity == s) for s in ("high", "medium", "low")}
        print(f"\n{len(files)} files scanned: {counts['high']} high, {counts['medium']} medium, {counts['low']} low")
    return 1 if any(f.severity == "high" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
