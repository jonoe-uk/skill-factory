#!/usr/bin/env python3
"""Validate every skill (or the ones named). Exits 1 on any error.

python scripts/validate.py                 # all skills
python scripts/validate.py fastapi-production
python scripts/validate.py --strict        # warnings fail too
"""

from __future__ import annotations

import argparse
import sys

from skilllib import discover, validate


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("skills", nargs="*")
    ap.add_argument("--strict", action="store_true", help="treat warnings as errors")
    args = ap.parse_args()

    failed = False
    for path in discover(args.skills):
        report = validate(path)
        bad = report.errors or (args.strict and report.warnings)
        print(f"{'FAIL' if bad else 'ok  '} {path.name}")
        for e in report.errors:
            print(f"     error:   {e}")
        for w in report.warnings:
            print(f"     warning: {w}")
        failed |= bool(bad)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
