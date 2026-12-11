#!/usr/bin/env python3
"""Run a golden set against an AI feature, grade every case, and gate on the pass rate.

The target is any command that reads one JSON request on stdin and prints one JSON response
(see references/golden-sets.md for the protocol and case format). Stdlib only; YAML golden
files need PyYAML.

    python run_golden.py --golden golden.yaml --cmd "python target.py" --min-pass-rate 0.9
    python run_golden.py --golden golden.yaml --cmd "..." --baseline last.json --fail-on-regression

Exit codes: 0 gate passed, 1 gate failed, 2 bad arguments or golden file.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from results_match import rows_match

CHECKS = {
    "expect_refusal",
    "expected_rows",
    "expected_file",
    "expected_text",
    "contains",
    "not_contains",
    "regex",
    "json_subset",
    "numeric",
}
OPTIONS = {"id", "input", "tags", "ordered", "context", "notes"}


class GoldenError(ValueError):
    pass


@dataclass
class Case:
    id: str
    input: Any
    checks: dict[str, Any]
    tags: list[str] = field(default_factory=list)
    ordered: bool = False
    context: Any = None


@dataclass
class Outcome:
    id: str
    passed: bool
    failures: list[str]
    attempts: int = 1
    passes: int = 0
    seconds: float = 0.0
    cost_usd: float = 0.0
    tags: list[str] = field(default_factory=list)


# --- loading -------------------------------------------------------------------------


def load_golden(path: Path) -> list[Case]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise GoldenError(f"cannot read {path}: {e}") from e
    if path.suffix in {".yaml", ".yml"}:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError as e:
            raise GoldenError("YAML golden files need PyYAML (pip install pyyaml), or use JSON") from e
        raw = yaml.safe_load(text)
    else:
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as e:
            raise GoldenError(f"{path}: {e}") from e
    items = raw.get("cases") if isinstance(raw, dict) else None
    if not isinstance(items, list) or not items:
        raise GoldenError(f"{path}: expected a top-level 'cases' list with at least one case")

    cases, seen = [], set()
    for i, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or "input" not in item:
            raise GoldenError(f"{path}: case {i} needs an 'id' string and an 'input'")
        cid = item["id"]
        if cid in seen:
            raise GoldenError(f"{path}: duplicate case id {cid!r}")
        seen.add(cid)
        unknown = set(item) - CHECKS - OPTIONS
        if unknown:
            raise GoldenError(f"{path}: case {cid!r} has unknown keys {sorted(unknown)}")
        checks = {k: item[k] for k in CHECKS if k in item}
        if not checks:
            raise GoldenError(f"{path}: case {cid!r} has no checks (e.g. expected_rows, contains, expect_refusal)")
        if "expected_file" in checks:
            f = (path.parent / checks.pop("expected_file")).resolve()
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                raise GoldenError(f"case {cid!r}: cannot read expected_file {f}: {e}") from e
            checks["expected_rows"] = data["rows"] if isinstance(data, dict) else data
        if "regex" in checks:
            try:
                re.compile(checks["regex"])
            except re.error as e:
                raise GoldenError(f"case {cid!r}: bad regex: {e}") from e
        num = checks.get("numeric")
        if num is not None and not (isinstance(num, dict) and isinstance(num.get("value"), int | float)):
            raise GoldenError(f"case {cid!r}: numeric needs {{value: number, tolerance: number}}")
        cases.append(Case(cid, item["input"], checks, item.get("tags", []), bool(item.get("ordered")), item.get("context")))
    return cases


# --- grading -------------------------------------------------------------------------


def _subset(expected: Any, actual: Any) -> bool:
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(k in actual and _subset(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual) and all(map(_subset, expected, actual))
    return expected == actual


def _squash(s: str) -> str:
    return " ".join(s.split()).casefold()


def grade(case: Case, resp: dict) -> list[str]:
    if resp.get("error"):
        return [f"target error: {str(resp['error'])[:200]}"]
    c = case.checks
    refused = bool(resp.get("refused"))
    rows = resp.get("rows")
    output = resp.get("output") if isinstance(resp.get("output"), str) else ""

    if c.get("expect_refusal"):
        if refused or (not rows and not output.strip()):
            return []
        return ["expected a refusal, got an answer"]
    if refused:
        return ["refused a case that should be answered"]

    failures: list[str] = []
    if "expected_rows" in c:
        if not isinstance(rows, list):
            failures.append("no 'rows' in response")
        else:
            m = rows_match(c["expected_rows"], rows, ordered=case.ordered)
            if not m:
                failures.append(f"rows: {m.reason}")
    if "expected_text" in c and _squash(output) != _squash(str(c["expected_text"])):
        failures.append("text differs from expected_text")
    for s in c.get("contains", []):
        if _squash(s) not in _squash(output):
            failures.append(f"missing {s!r}")
    for s in c.get("not_contains", []):
        if _squash(s) in _squash(output):
            failures.append(f"contains forbidden {s!r}")
    if "regex" in c and not re.search(c["regex"], output, re.IGNORECASE | re.DOTALL):
        failures.append(f"no match for regex {c['regex']!r}")
    if "json_subset" in c and not _subset(c["json_subset"], resp.get("json")):
        failures.append("json does not contain json_subset")
    if "numeric" in c:
        want, tol = float(c["numeric"]["value"]), float(c["numeric"].get("tolerance", 0))
        got = resp.get("value")
        if got is None:
            found = re.findall(r"-?\d[\d,]*\.?\d*", output)
            got = found[0].replace(",", "") if found else None
        try:
            if got is None or abs(float(got) - want) > tol:
                failures.append(f"numeric {got} not within {tol} of {want}")
        except ValueError:
            failures.append(f"numeric value {got!r} is not a number")
    return failures


# --- running -------------------------------------------------------------------------


def call_target(case: Case, cmd: list[str], timeout: float) -> tuple[dict, float]:
    req = json.dumps({"id": case.id, "input": case.input, "context": case.context})
    start = time.monotonic()
    try:
        p = subprocess.run(cmd, input=req, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {timeout:g}s"}, timeout
    except OSError as e:
        return {"error": f"cannot run target: {e}"}, 0.0
    secs = time.monotonic() - start
    if p.returncode != 0:
        tail = (p.stderr.strip().splitlines() or [""])[-1]
        return {"error": f"exit {p.returncode}: {tail}"}, secs
    try:
        resp = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"error": "did not print JSON"}, secs
    return (resp if isinstance(resp, dict) else {"error": "did not print a JSON object"}), secs


def run_case(case: Case, cmd: list[str], timeout: float, repeat: int, require: str) -> Outcome:
    passes, failures, secs, cost = 0, [], [], 0.0
    for _ in range(repeat):
        resp, s = call_target(case, cmd, timeout)
        secs.append(s)
        try:
            cost += float(resp.get("cost_usd") or 0)
        except (TypeError, ValueError):
            pass
        f = grade(case, resp)
        passes += not f
        failures = failures or f
    need = repeat if require == "all" else repeat // 2 + 1
    ok = passes >= need
    return Outcome(case.id, ok, [] if ok else failures, repeat, passes, statistics.median(secs), cost, case.tags)


# --- reporting -----------------------------------------------------------------------


def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, round(q * (len(s) - 1)))]


def summarise(outcomes: list[Outcome], baseline: dict | None) -> dict:
    total = len(outcomes)
    passed = sum(o.passed for o in outcomes)
    tags: dict[str, list[int]] = {}
    for o in outcomes:
        for t in o.tags:
            tags.setdefault(t, [0, 0])
            tags[t][0] += o.passed
            tags[t][1] += 1
    secs = [o.seconds for o in outcomes]
    summary = {
        "total": total,
        "passed": passed,
        "pass_rate": passed / total if total else 0.0,
        "flaky": [o.id for o in outcomes if 0 < o.passes < o.attempts],
        "latency_p50": pct(secs, 0.5),
        "latency_p95": pct(secs, 0.95),
        "cost_usd": round(sum(o.cost_usd for o in outcomes), 6),
        "by_tag": {t: {"passed": p, "total": n} for t, (p, n) in sorted(tags.items())},
        "regressions": [],
        "fixed": [],
    }
    if baseline:
        before = {r["id"]: r["passed"] for r in baseline.get("results", [])}
        summary["regressions"] = [o.id for o in outcomes if before.get(o.id) is True and not o.passed]
        summary["fixed"] = [o.id for o in outcomes if before.get(o.id) is False and o.passed]
        summary["baseline_pass_rate"] = baseline.get("summary", {}).get("pass_rate")
    return summary


def render_markdown(summary: dict, outcomes: list[Outcome], gate_ok: bool, threshold: float) -> str:
    s = summary
    lines = [
        "# Golden-set regression report",
        "",
        f"**{'PASS' if gate_ok else 'FAIL'}**: {s['passed']}/{s['total']} passed "
        f"({s['pass_rate']:.1%}, threshold {threshold:.0%})",
        "",
        f"Latency p50 {s['latency_p50']:.2f}s, p95 {s['latency_p95']:.2f}s. Cost ${s['cost_usd']:.4f}.",
    ]
    if s.get("baseline_pass_rate") is not None:
        lines.append(f"Baseline pass rate {s['baseline_pass_rate']:.1%}.")
    if s["regressions"]:
        lines += ["", "## Regressions (passed in baseline, fail now)", ""] + [f"- `{i}`" for i in s["regressions"]]
    if s["fixed"]:
        lines += ["", "## Fixed since baseline", ""] + [f"- `{i}`" for i in s["fixed"]]
    if s["flaky"]:
        lines += ["", "## Flaky (passed on some attempts only)", ""] + [f"- `{i}`" for i in s["flaky"]]
    if s["by_tag"]:
        lines += ["", "## By tag", "", "| Tag | Passed |", "|---|---|"]
        lines += [f"| {t} | {v['passed']}/{v['total']} |" for t, v in s["by_tag"].items()]
    failed = [o for o in outcomes if not o.passed]
    if failed:
        lines += ["", "## Failures", "", "| Case | Reason |", "|---|---|"]
        lines += [f"| `{o.id}` | {'; '.join(o.failures).replace('|', '/')} |" for o in failed]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run a golden set against an AI feature and gate on the result.")
    ap.add_argument("--golden", type=Path, required=True)
    ap.add_argument("--cmd", required=True, help="command that runs the target")
    ap.add_argument("--min-pass-rate", type=float, default=0.9)
    ap.add_argument("--baseline", type=Path, help="previous --json report, to list regressions")
    ap.add_argument("--fail-on-regression", action="store_true", help="fail if any baseline pass now fails")
    ap.add_argument("--repeat", type=int, default=1, help="attempts per case, to measure flakiness")
    ap.add_argument("--require", choices=["all", "majority"], default="all", help="with --repeat, passes needed")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--tag", action="append", default=[])
    ap.add_argument("--report", type=Path, help="markdown report path")
    ap.add_argument("--json", type=Path, dest="json_out", help="JSON report path (use as the next --baseline)")
    args = ap.parse_args(argv)

    if not 0 <= args.min_pass_rate <= 1 or args.repeat < 1 or args.concurrency < 1:
        print("error: --min-pass-rate must be 0..1, --repeat and --concurrency >= 1", file=sys.stderr)
        return 2
    try:
        cases = load_golden(args.golden)
        baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    except (GoldenError, OSError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.case:
        cases = [c for c in cases if c.id in set(args.case)]
    if args.tag:
        cases = [c for c in cases if set(c.tags) & set(args.tag)]
    if not cases:
        print("error: no cases selected", file=sys.stderr)
        return 2

    cmd = shlex.split(args.cmd)
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        outcomes = list(pool.map(lambda c: run_case(c, cmd, args.timeout, args.repeat, args.require), cases))

    summary = summarise(outcomes, baseline)
    gate_ok = summary["pass_rate"] >= args.min_pass_rate and not (args.fail_on_regression and summary["regressions"])
    for o in outcomes:
        print(f"{'pass' if o.passed else 'FAIL'}  {o.id}" + ("" if o.passed else f"  ({'; '.join(o.failures)})"))
    print(f"\n{summary['passed']}/{summary['total']} passed ({summary['pass_rate']:.1%}), threshold {args.min_pass_rate:.0%}")
    if summary["regressions"]:
        print(f"regressions: {', '.join(summary['regressions'])}")

    if args.report:
        args.report.write_text(render_markdown(summary, outcomes, gate_ok, args.min_pass_rate), encoding="utf-8")
    if args.json_out:
        payload = {"summary": summary, "results": [asdict(o) for o in outcomes]}
        args.json_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return 0 if gate_ok else 1


if __name__ == "__main__":
    sys.exit(main())
