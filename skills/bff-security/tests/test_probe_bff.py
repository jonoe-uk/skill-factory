"""Tests for scripts/probe_bff.py against small local servers that behave well or badly."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("probe_bff", ROOT / "scripts" / "probe_bff.py")
assert spec and spec.loader
probe = importlib.util.module_from_spec(spec)
sys.modules["probe_bff"] = probe
spec.loader.exec_module(probe)

FAKE_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEyMyJ9.c2lnbmF0dXJlLXZhbHVl"


class Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass

    def reply(self, status: int, body: dict | str, headers: dict | None = None, cookies: list[str] | None = None):
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html" if isinstance(body, str) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        for c in cookies or []:
            self.send_header("Set-Cookie", c)
        self.end_headers()
        self.wfile.write(data)

    def body(self) -> None:
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)


class GoodBFF(Quiet):
    SECURITY: ClassVar[dict[str, str]] = {
        "Content-Security-Policy": "default-src 'self'; connect-src 'self'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
    }

    def own_origin(self) -> str:
        return f"http://{self.headers['Host']}"

    def route(self, method: str):
        self.body()
        h = {**self.SECURITY, "Cache-Control": "no-store"}
        path = self.path.split("?")[0]
        if ".." in path or "%2e" in path.lower() or "%2f" in path.lower():
            return self.reply(404, {"detail": "not found"}, h)
        if path == "/" and method == "GET":
            return self.reply(200, "<html>ok</html>", h, ["__Host-session=abc123; Path=/; HttpOnly; SameSite=Lax"])
        if path == "/api/me" and method == "GET":
            return self.reply(200, {"name": "Test user"}, h)
        if path == "/api/chat" and method == "POST":
            if self.headers.get("Origin") != self.own_origin():
                return self.reply(403, {"detail": "bad origin"}, h)
            return self.reply(200, {"answer": "hi"}, h)
        return self.reply(404, {"detail": "not found"}, h)

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")


class BadBFF(Quiet):
    def route(self):
        self.body()
        h = {"X-Powered-By": "Express"}
        origin = self.headers.get("Origin")
        if origin:
            h |= {"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Credentials": "true"}
        if self.path == "/":
            return self.reply(200, "<html><script>localStorage.token='x'</script></html>", h, ["token=abc; Path=/"])
        return self.reply(200, {"access_token": FAKE_JWT}, h)  # forwards anything, leaks the token

    do_GET = do_POST = do_DELETE = route


@contextmanager
def serve(handler) -> Iterator[str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


ARGS = [
    "--allowed",
    "GET:/api/me",
    "--allowed",
    "POST:/api/chat",
    "--not-allowed",
    "GET:/api/admin/users",
    "--not-allowed",
    "DELETE:/api/me",
]


def run(base: str) -> list:
    p = probe.Prober(base, None, 5)
    return probe.probe(
        p,
        [("GET", "/api/me"), ("POST", "/api/chat")],
        [("GET", "/api/admin/users"), ("DELETE", "/api/me")],
        ("POST", "/api/chat"),
    )


def test_good_bff_has_no_high_or_medium_findings():
    with serve(GoodBFF) as base:
        findings = run(base)
        assert [f for f in findings if f.severity in {"high", "medium"}] == []
        assert probe.main([base, *ARGS]) == 0


def test_bad_bff_findings():
    with serve(BadBFF) as base:
        findings = run(base)
        checks = {(f.severity, f.check) for f in findings}
        assert ("high", "allowlist") in checks
        assert ("high", "traversal") in checks
        assert ("high", "csrf") in checks
        assert ("medium", "csrf") in checks  # no Origin accepted too
        assert ("high", "cors") in checks
        assert ("high", "token-exposure") in checks
        assert ("high", "cookies") in checks  # 'token' cookie without HttpOnly
        assert ("medium", "headers") in checks
        assert ("low", "headers") in checks  # X-Powered-By
        assert findings[0].severity == "high"  # sorted by severity
        assert probe.main([base, *ARGS]) == 1


def test_json_output(capsys):
    with serve(BadBFF) as base:
        assert probe.main([base, *ARGS, "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert {"severity", "check", "message"} <= set(data[0])


def test_unreachable_and_bad_args(capsys):
    assert probe.main(["http://127.0.0.1:9", "--timeout", "1"]) == 2
    assert probe.main(["ftp://x"]) == 2
    with pytest.raises(SystemExit):
        probe.main(["http://x", "--allowed", "nope"])


# --- unit checks ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cookie", "https", "expected"),
    [
        ("session=1; Path=/; HttpOnly; Secure; SameSite=Lax", True, set()),
        ("session=1; Path=/; Secure; SameSite=Lax", True, {("high", "no HttpOnly")}),
        ("session=1; Path=/; HttpOnly; SameSite=Lax", True, {("high", "lacks Secure")}),
        ("theme=dark; Path=/; SameSite=Lax", False, {("low", "no HttpOnly")}),
        ("sid=1; HttpOnly; Secure; SameSite=None", True, {("medium", "SameSite=None")}),
        ("sid=1; HttpOnly; Secure", True, {("low", "no SameSite")}),
        ("__Host-sid=1; HttpOnly; Secure; SameSite=Lax; Path=/app", True, {("medium", "__Host-")}),
        ("session=; Max-Age=0", True, set()),  # deletion cookies are ignored
    ],
)
def test_cookie_checks(cookie, https, expected):
    found = probe.check_cookies([cookie], https)
    got = {
        (
            f.severity,
            next(k for k in ["no HttpOnly", "lacks Secure", "SameSite=None", "no SameSite", "__Host-"] if k in f.message),
        )
        for f in found
    }
    assert got == expected


def test_csp_checks():
    def resp(csp):
        return probe.Response(
            200, [("Content-Security-Policy", csp), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer")], ""
        )

    assert probe.check_headers(resp("default-src 'self'; frame-ancestors 'none'"), False) == []
    msgs = [f.message for f in probe.check_headers(resp("default-src *; script-src 'self' 'unsafe-eval'"), True)]
    assert any("connect-src" in m for m in msgs)
    assert any("frame-ancestors" in m for m in msgs)
    assert any("unsafe-eval" in m for m in msgs)
    assert any("Strict-Transport-Security" in m for m in msgs)


@pytest.mark.parametrize(
    "secret",
    [FAKE_JWT, "sk-ant-api03-" + "a" * 30, "sk-proj-" + "b" * 30, "AKIAABCDEFGHIJKLMNOP", "Bearer " + "c" * 30],
)
def test_secret_patterns(secret):
    assert probe.check_secrets("x", probe.Response(200, [], f'{{"v": "{secret}"}}'))


def test_secret_patterns_ignore_ordinary_text():
    assert probe.check_secrets("x", probe.Response(200, [], '{"skills": "sk-learn is great", "id": "eyJ"}')) == []
