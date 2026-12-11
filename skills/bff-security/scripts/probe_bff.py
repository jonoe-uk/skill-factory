#!/usr/bin/env python3
"""Probe a running backend-for-frontend from the outside, as a browser or attacker would.

Checks security headers and CSP, cookie flags, CSRF Origin enforcement, the proxy allowlist
(paths and methods), path traversal through the proxy, CORS reflection, and token-shaped
strings in responses. Stdlib only. Only probe apps you own or are authorised to test.

    python probe_bff.py https://app.example.com --allowed GET:/api/me --allowed POST:/api/chat \
        --not-allowed GET:/api/admin/users --cookie "session=..."

Exit codes: 0 no high-severity findings, 1 at least one, 2 bad arguments or app unreachable.
"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import ssl
import sys
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

EVIL_ORIGIN = "https://evil.example"
SESSIONISH = re.compile(r"sess|sid|token|auth|jwt|login|identity|appsession", re.IGNORECASE)
SECRETS = [
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI-style API key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{24,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer token", re.compile(r"Bearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
]
REFUSED = {401, 403, 404, 405}


@dataclass
class Finding:
    severity: str  # high, medium, low, info
    check: str
    message: str


@dataclass
class Response:
    status: int
    headers: list[tuple[str, str]]
    body: str

    def header(self, name: str) -> str | None:
        name = name.lower()
        return next((v for k, v in self.headers if k.lower() == name), None)

    def all(self, name: str) -> list[str]:
        name = name.lower()
        return [v for k, v in self.headers if k.lower() == name]


class Prober:
    def __init__(self, base: str, cookie: str | None, timeout: float):
        u = urlsplit(base)
        if u.scheme not in {"http", "https"} or not u.netloc:
            raise ValueError(f"bad base URL {base!r}")
        self.https = u.scheme == "https"
        self.netloc = u.netloc
        self.origin = f"{u.scheme}://{u.netloc}"
        self.cookie = cookie
        self.timeout = timeout

    def request(self, method: str, path: str, *, origin: str | None = None, body: bytes | None = None) -> Response:
        """Send a raw request: the path is not normalised, redirects are not followed."""
        conn_cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
        kwargs = {"context": ssl.create_default_context()} if self.https else {}
        conn = conn_cls(self.netloc, timeout=self.timeout, **kwargs)
        headers = {"Accept": "application/json, text/html;q=0.9", "User-Agent": "bff-probe/1.0"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if origin:
            headers["Origin"] = origin
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=body, headers=headers)
            r = conn.getresponse()
            data = r.read(256 * 1024).decode("utf-8", "replace")
            return Response(r.status, r.getheaders(), data)
        finally:
            conn.close()


def parse_route(value: str) -> tuple[str, str]:
    method, sep, path = value.partition(":")
    if not sep or not method.isalpha() or not path.startswith("/"):
        raise argparse.ArgumentTypeError(f"expected METHOD:/path, got {value!r}")
    return method.upper(), path


# --- checks --------------------------------------------------------------------------


def check_headers(resp: Response, https: bool) -> list[Finding]:
    out: list[Finding] = []
    csp = resp.header("content-security-policy")
    if not csp:
        out.append(Finding("medium", "headers", "no Content-Security-Policy header"))
    else:
        directives = {d.strip().split(" ")[0]: d.strip() for d in csp.split(";") if d.strip()}
        connect = directives.get("connect-src") or directives.get("default-src", "")
        if "*" in connect.split() or "https:" in connect.split() or not connect:
            out.append(Finding("medium", "headers", "CSP does not restrict connect-src (a BFF needs only 'self')"))
        if "frame-ancestors" not in directives and not resp.header("x-frame-options"):
            out.append(Finding("medium", "headers", "no frame-ancestors or X-Frame-Options (clickjacking)"))
        script = directives.get("script-src") or directives.get("default-src", "")
        if "'unsafe-eval'" in script:
            out.append(Finding("low", "headers", "CSP script-src allows 'unsafe-eval'"))
    if https and not resp.header("strict-transport-security"):
        out.append(Finding("medium", "headers", "no Strict-Transport-Security header"))
    if (resp.header("x-content-type-options") or "").lower() != "nosniff":
        out.append(Finding("low", "headers", "X-Content-Type-Options: nosniff missing"))
    if not resp.header("referrer-policy"):
        out.append(Finding("low", "headers", "no Referrer-Policy header"))
    if resp.header("x-powered-by"):
        out.append(Finding("low", "headers", f"X-Powered-By reveals the stack: {resp.header('x-powered-by')}"))
    return out


def check_cookies(set_cookies: list[str], https: bool) -> list[Finding]:
    out: list[Finding] = []
    for raw in set_cookies:
        parts = [p.strip() for p in raw.split(";")]
        name = parts[0].split("=", 1)[0]
        value = parts[0].split("=", 1)[1] if "=" in parts[0] else ""
        attrs = {p.split("=", 1)[0].lower(): (p.split("=", 1)[1] if "=" in p else "") for p in parts[1:]}
        expired = attrs.get("max-age") == "0" or not value
        if expired:
            continue
        sensitive = bool(SESSIONISH.search(name))
        if "httponly" not in attrs:
            sev = "high" if sensitive else "low"
            out.append(Finding(sev, "cookies", f"cookie {name!r} is readable by JavaScript (no HttpOnly)"))
        if https and "secure" not in attrs:
            out.append(Finding("high" if sensitive else "medium", "cookies", f"cookie {name!r} lacks Secure"))
        samesite = attrs.get("samesite", "").lower()
        if samesite == "none":
            out.append(Finding("medium", "cookies", f"cookie {name!r} has SameSite=None (sent on cross-site requests)"))
        elif not samesite:
            out.append(Finding("low", "cookies", f"cookie {name!r} has no SameSite attribute (browser default applies)"))
        if name.startswith("__Host-") and ("domain" in attrs or attrs.get("path") != "/"):
            out.append(Finding("medium", "cookies", f"cookie {name!r} breaks __Host- prefix rules"))
    return out


def check_secrets(where: str, resp: Response) -> list[Finding]:
    text = resp.body + "\n" + "\n".join(f"{k}: {v}" for k, v in resp.headers if k.lower() != "set-cookie")
    return [
        Finding("high", "token-exposure", f"{label} visible to the browser in {where}")
        for label, rx in SECRETS
        if rx.search(text)
    ]


def check_cors(where: str, resp: Response) -> list[Finding]:
    acao = resp.header("access-control-allow-origin")
    creds = (resp.header("access-control-allow-credentials") or "").lower() == "true"
    if acao == EVIL_ORIGIN and creds:
        return [Finding("high", "cors", f"{where} reflects any Origin with credentials (cross-site reads as the user)")]
    if acao == EVIL_ORIGIN:
        return [Finding("medium", "cors", f"{where} reflects any Origin in Access-Control-Allow-Origin")]
    if acao == "*" and creds:
        return [Finding("medium", "cors", f"{where} sends ACAO * with credentials (misconfigured)")]
    return []


def traversal_paths(path: str) -> list[str]:
    head = path.rsplit("/", 1)[0] or ""
    return [
        f"{path}/../../probe-admin",
        f"{head}/..%2f..%2fprobe-admin",
        f"{head}/%2e%2e/%2e%2e/probe-admin",
    ]


def probe(
    p: Prober,
    allowed: list[tuple[str, str]],
    not_allowed: list[tuple[str, str]],
    csrf_route: tuple[str, str] | None,
    page: str = "/",
) -> list[Finding]:
    findings: list[Finding] = []
    set_cookies: list[str] = []

    root = p.request("GET", page)
    set_cookies += root.all("set-cookie")
    findings += check_headers(root, p.https)
    findings += check_secrets(f"GET {page}", root)

    for method, path in allowed:
        body = b"{}" if method in {"POST", "PUT", "PATCH"} else None
        r = p.request(method, path, origin=p.origin if body is not None else None, body=body)
        set_cookies += r.all("set-cookie")
        if r.status in {404, 405}:
            findings.append(Finding("info", "allowlist", f"{method} {path} returned {r.status}; is it really allowed?"))
        if r.status == 401 and not p.cookie:
            findings.append(Finding("info", "allowlist", f"{method} {path} needs a session; pass --cookie for full checks"))
        findings += check_secrets(f"{method} {path}", r)
        if method == "GET":
            findings += check_cors(f"GET {path}", p.request("GET", path, origin=EVIL_ORIGIN))
            if (r.header("cache-control") or "").lower().find("no-store") < 0 and r.status < 300:
                findings.append(Finding("low", "caching", f"GET {path} has no Cache-Control: no-store"))

    for method, path in not_allowed:
        body = b"{}" if method in {"POST", "PUT", "PATCH"} else None
        r = p.request(method, path, origin=p.origin if method != "GET" else None, body=body)
        if r.status < 400:
            findings.append(Finding("high", "allowlist", f"{method} {path} should be refused but returned {r.status}"))
        elif r.status == 401 and not p.cookie:
            findings.append(Finding("info", "allowlist", f"{method} {path} returned 401; with --cookie it must still be refused"))

    if allowed:
        method, path = allowed[0]
        for tp in traversal_paths(path):
            r = p.request("GET", tp)
            if r.status < 300:
                findings.append(Finding("high", "traversal", f"GET {tp} returned {r.status}; the proxy may forward traversal"))

    if csrf_route:
        method, path = csrf_route
        r = p.request(method, path, origin=EVIL_ORIGIN, body=b"{}")
        if r.status < 400:
            findings.append(Finding("high", "csrf", f"{method} {path} from {EVIL_ORIGIN} returned {r.status}"))
        elif r.status not in REFUSED:
            findings.append(Finding("info", "csrf", f"cross-origin {method} {path} returned {r.status}"))
        r = p.request(method, path, origin=None, body=b"{}")
        if r.status < 400:
            findings.append(Finding("medium", "csrf", f"{method} {path} with no Origin header returned {r.status}"))

    findings += check_cookies(set_cookies, p.https)
    seen, unique = set(), []
    for f in findings:
        if (f.check, f.message) not in seen:
            seen.add((f.check, f.message))
            unique.append(f)
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    return sorted(unique, key=lambda f: order[f.severity])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Probe a running BFF for common security mistakes.")
    ap.add_argument("base_url", help="the app's public origin, e.g. https://app.example.com")
    ap.add_argument("--allowed", action="append", type=parse_route, default=[], help="METHOD:/path the proxy allows")
    ap.add_argument("--not-allowed", action="append", type=parse_route, default=[], help="METHOD:/path it must refuse")
    ap.add_argument("--csrf-route", type=parse_route, help="state-changing route to test (default: first allowed non-GET)")
    ap.add_argument("--page", default="/", help="HTML page to check headers on")
    ap.add_argument("--cookie", help="Cookie header of a signed-in test user")
    ap.add_argument("--timeout", type=float, default=10.0)
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    args = ap.parse_args(argv)

    csrf = args.csrf_route or next(((m, p) for m, p in args.allowed if m != "GET"), None)
    try:
        prober = Prober(args.base_url.rstrip("/"), args.cookie, args.timeout)
        findings = probe(prober, args.allowed, args.not_allowed, csrf, args.page)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"error: cannot reach {args.base_url}: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        for f in findings:
            print(f"[{f.severity.upper():6}] {f.check}: {f.message}")
        if not csrf:
            print("[INFO  ] csrf: no state-changing route given; pass --allowed POST:/path or --csrf-route")
        counts = {s: sum(f.severity == s for f in findings) for s in ("high", "medium", "low")}
        print(f"\n{counts['high']} high, {counts['medium']} medium, {counts['low']} low")
    return 1 if any(f.severity == "high" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main())
