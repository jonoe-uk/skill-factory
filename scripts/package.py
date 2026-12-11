#!/usr/bin/env python3
"""Package skills as .skill files (zip archives) in dist/, for upload to the Claude apps.

    python scripts/package.py                     # all skills
    python scripts/package.py fastapi-production

evals/ and tests/ are left out; the repository LICENSE is added to each package.
Refuses to package a skill that fails validation.
"""

from __future__ import annotations

import argparse
import sys
import zipfile

from skilllib import ROOT, discover, is_packaged, validate

DIST = ROOT / "dist"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("skills", nargs="*")
    args = ap.parse_args()

    DIST.mkdir(exist_ok=True)
    status = 0
    for path in discover(args.skills):
        report = validate(path)
        if report.errors:
            print(f"skip {path.name}: fails validation (run scripts/validate.py {path.name})")
            status = 1
            continue
        out = DIST / f"{path.name}.skill"
        files = sorted(p for p in path.rglob("*") if p.is_file() and is_packaged(p.relative_to(path)))
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(f, f"{path.name}/{f.relative_to(path).as_posix()}")
            if not (path / "LICENSE").exists() and (ROOT / "LICENSE").exists():
                zf.write(ROOT / "LICENSE", f"{path.name}/LICENSE")
        print(f"packaged {out.relative_to(ROOT)} ({len(files)} files)")
    return status


if __name__ == "__main__":
    sys.exit(main())
