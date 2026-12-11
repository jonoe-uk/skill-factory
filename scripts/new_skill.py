#!/usr/bin/env python3
"""Start a new skill from template/.

    python scripts/new_skill.py my-skill --category development

Creates skills/my-skill/ with a SKILL.md skeleton, a README and a first eval case,
then prints the next steps. Refuses to overwrite an existing skill.
"""

from __future__ import annotations

import argparse
import shutil
import sys

from skilllib import NAME_RE, ROOT, SKILLS_DIR

TEMPLATE = ROOT / "template"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("name", help="kebab-case, e.g. postgres-migrations")
    ap.add_argument("--category", default="general")
    args = ap.parse_args()

    if not NAME_RE.match(args.name) or len(args.name) > 64:
        print("name must be kebab-case (lowercase letters, digits, single hyphens), at most 64 characters")
        return 1
    dest = SKILLS_DIR / args.name
    if dest.exists():
        print(f"{dest.relative_to(ROOT)} already exists")
        return 1

    shutil.copytree(TEMPLATE, dest)
    title = args.name.replace("-", " ").capitalize()
    for f in dest.rglob("*"):
        if f.is_file() and f.suffix in {".md", ".yaml"}:
            text = f.read_text(encoding="utf-8")
            text = text.replace("{{name}}", args.name).replace("{{title}}", title).replace("{{category}}", args.category)
            f.write_text(text, encoding="utf-8")
    print(f"created {dest.relative_to(ROOT)}/")
    print("next:")
    print(f"  1. write skills/{args.name}/SKILL.md (description first: what it does AND when to use it)")
    print(f"  2. replace the example eval in skills/{args.name}/evals/")
    print(f"  3. python scripts/validate.py {args.name}")
    print("  4. python scripts/build.py   # updates README catalogue + marketplace.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
