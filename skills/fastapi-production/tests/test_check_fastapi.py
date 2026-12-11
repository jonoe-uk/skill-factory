"""Tests for scripts/check_fastapi.py: each rule fires on bad code and stays quiet on good code."""

from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_fastapi.py"
spec = importlib.util.spec_from_file_location("check_fastapi", SCRIPT)
assert spec and spec.loader
check_fastapi = importlib.util.module_from_spec(spec)
sys.modules["check_fastapi"] = check_fastapi  # dataclasses need the module registered
spec.loader.exec_module(check_fastapi)


def rules(tmp_path: Path, code: str) -> set[str]:
    f = tmp_path / "app.py"
    f.write_text(textwrap.dedent(code))
    return {finding.rule for finding in check_fastapi.check_file(f)}


@pytest.mark.parametrize(
    ("code", "rule"),
    [
        ('SECRET_KEY = "a-long-literal-secret"', "hardcoded-secret"),
        ('import os\nk = os.getenv("JWT_SECRET", "dev-secret")', "default-secret"),
        ("import jwt\njwt.decode(t, k)", "jwt-no-algorithms"),
        ('import jwt\njwt.decode(t, k, algorithms=["HS256"], options={"verify_signature": False})', "jwt-verification-disabled"),
        ('import jwt\njwt.decode(t, k, algorithms=["none"])', "jwt-alg-none"),
        ('app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)', "cors-wildcard-credentials"),
        ('app.add_middleware(CORSMiddleware, allow_origins=["*"])', "cors-wildcard"),
        ("app = FastAPI(debug=True)", "debug-enabled"),
        ("import time\nasync def f():\n    time.sleep(1)", "blocking-in-async"),
        ("import requests\nasync def f():\n    requests.get('http://x')", "blocking-in-async"),
        ("from jose import jwt", "outdated-library"),
        ("from passlib.context import CryptContext", "outdated-library"),
        ("from datetime import datetime\nx = datetime.utcnow()", "datetime-utcnow"),
        ("c = Column(default=datetime.utcnow)", "datetime-utcnow"),
        ('@app.on_event("startup")\ndef s(): pass', "deprecated-on-event"),
    ],
)
def test_rule_fires(tmp_path: Path, code: str, rule: str) -> None:
    assert rule in rules(tmp_path, code)


def test_good_code_is_clean(tmp_path: Path) -> None:
    code = """
        import asyncio, os, time
        import jwt
        from datetime import UTC, datetime
        SECRET_ENV_VAR = "JWT_SECRET"
        key = os.getenv("JWT_SECRET", "")
        app.add_middleware(CORSMiddleware, allow_origins=["https://app.example.com"], allow_credentials=True)

        async def handler(token):
            await asyncio.sleep(0)
            def helper():
                time.sleep(1)          # sync helper, not called on the loop here
            claims = jwt.decode(token, key, algorithms=["RS256"], audience="api", issuer="iss")
            return datetime.now(UTC)
    """
    assert rules(tmp_path, code) == set()


def test_exit_code_reflects_high_findings(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text('SECRET_KEY = "a-long-literal-secret"\n')
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "fine.py").write_text("x = 1\n")
    assert check_fastapi.main([str(tmp_path / "bad.py")]) == 1
    assert check_fastapi.main([str(tmp_path / "ok")]) == 0


def test_skips_tests_unless_asked(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text('SECRET = "test-secret-value-123"\n')
    assert check_fastapi.main([str(tmp_path)]) == 0
    assert check_fastapi.main([str(tmp_path), "--include-tests"]) == 1
