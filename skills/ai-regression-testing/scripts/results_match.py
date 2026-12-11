#!/usr/bin/env python3
"""Compare tabular results by what they contain, not how they were produced.

Grades an AI feature that returns rows (text-to-SQL, extraction to a table, analytics agents)
against an expected result set:

- Column names and column order are ignored. Extra columns in the actual result are allowed,
  up to a limit, as long as every expected column is present.
- Row order is ignored unless `ordered` is set.
- Numbers compare after rounding (2 decimal places by default); booleans compare as 0/1;
  numeric strings compare as numbers; dates compare in ISO format; None matches only None.

Stdlib only. Use as a library (`rows_match`) or from the command line:

    python results_match.py expected.json actual.json [--ordered]

where each file is {"columns": [...], "rows": [[...], ...]} or a bare list of rows.
Exit codes: 0 match, 1 mismatch, 2 bad input.
"""

from __future__ import annotations

import argparse
import datetime as dt
import decimal
import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NUMERIC = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
NULL = "∅"


def normalize(value: Any, decimals: int = 2) -> str:
    if value is None:
        return NULL
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int | float | decimal.Decimal):
        f = round(float(value), decimals)
        if f == 0:
            f = 0.0  # fold -0.0
        return str(int(f)) if f.is_integer() else f"{f:.{decimals}f}".rstrip("0")
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, str):
        s = value.strip()
        return normalize(float(s), decimals) if NUMERIC.match(s) else s
    return str(value)


@dataclass
class Match:
    ok: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.ok


def rows_match(
    expected: Sequence[Sequence[Any]],
    actual: Sequence[Sequence[Any]],
    *,
    ordered: bool = False,
    max_extra_columns: int = 4,
    decimals: int = 2,
) -> Match:
    exp = [[normalize(v, decimals) for v in r] for r in expected]
    act = [[normalize(v, decimals) for v in r] for r in actual]
    if len(exp) != len(act):
        return Match(False, f"row count {len(act)} != expected {len(exp)}")
    if not exp:
        return Match(True)
    m, k = len(exp[0]), len(act[0])
    if any(len(r) != m for r in exp) or any(len(r) != k for r in act):
        return Match(False, "rows have inconsistent widths")
    if k < m:
        return Match(False, f"{k} columns, expected at least {m}")
    if k - m > max_extra_columns:
        return Match(False, f"too many extra columns ({k} vs {m}, max {max_extra_columns} extra)")

    exp_cols = [Counter(r[j] for r in exp) for j in range(m)]
    act_cols = [Counter(r[c] for r in act) for c in range(k)]
    candidates = [[c for c in range(k) if act_cols[c] == exp_cols[j]] for j in range(m)]
    for j, cands in enumerate(candidates):
        if not cands:
            return Match(False, f"no column matches expected column {j + 1}")

    target_seq = [tuple(r) for r in exp]
    target_bag = Counter(target_seq)

    def search(j: int, chosen: list[int]) -> bool:
        if j == m:
            projected = [tuple(r[c] for c in chosen) for r in act]
            return projected == target_seq if ordered else Counter(projected) == target_bag
        return any(search(j + 1, [*chosen, c]) for c in candidates[j] if c not in chosen)

    if search(0, []):
        return Match(True)
    return Match(False, "values or row order differ" if ordered else "row values differ")


def load_rows(path: Path) -> list[list[Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("rows") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        raise ValueError(f'{path}: expected a list of rows or {{"rows": [...]}}')
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compare two result sets by content.")
    ap.add_argument("expected", type=Path)
    ap.add_argument("actual", type=Path)
    ap.add_argument("--ordered", action="store_true")
    ap.add_argument("--max-extra-columns", type=int, default=4)
    ap.add_argument("--decimals", type=int, default=2)
    args = ap.parse_args(argv)
    try:
        exp, act = load_rows(args.expected), load_rows(args.actual)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    result = rows_match(exp, act, ordered=args.ordered, max_extra_columns=args.max_extra_columns, decimals=args.decimals)
    print("match" if result else f"mismatch: {result.reason}")
    return 0 if result else 1


if __name__ == "__main__":
    sys.exit(main())
