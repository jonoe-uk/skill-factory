"""Shared helpers for the factory scripts: find skills, read frontmatter, validate."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "skills"

ALLOWED_KEYS = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
# Not packaged: tests and evals at the skill root, caches anywhere.
ROOT_ONLY_EXCLUDES = {"evals", "tests"}
ANYWHERE_EXCLUDES = {"__pycache__", "node_modules", ".pytest_cache", ".DS_Store"}
SKILL_MD_SOFT_LIMIT = 500
LINK_RE = re.compile(r"(?<![\w/])((?:references|scripts|assets)/[\w./-]+)")


@dataclass
class Skill:
    path: Path
    meta: dict[str, Any]
    body: str

    @property
    def name(self) -> str:
        return str(self.meta.get("name", ""))

    @property
    def description(self) -> str:
        return " ".join(str(self.meta.get("description", "")).split())

    @property
    def summary(self) -> str:
        """Short catalogue line: metadata.summary, else the description's first sentence."""
        meta = self.meta.get("metadata") or {}
        if isinstance(meta, dict) and meta.get("summary"):
            return " ".join(str(meta["summary"]).split())
        first = self.description.split(". ")[0].rstrip(".")
        return (first[:157] + "...") if len(first) > 160 else first + "."

    @property
    def category(self) -> str:
        meta = self.meta.get("metadata") or {}
        return str(meta.get("category", "general")) if isinstance(meta, dict) else "general"

    @property
    def version(self) -> str:
        meta = self.meta.get("metadata") or {}
        return str(meta.get("version", "0.1.0")) if isinstance(meta, dict) else "0.1.0"


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def read_frontmatter(skill_md: Path) -> tuple[dict[str, Any], str]:
    text = skill_md.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.DOTALL)
    if not m:
        raise ValueError("SKILL.md must start with a YAML frontmatter block between --- lines")
    meta = yaml.safe_load(m.group(1))
    if not isinstance(meta, dict):
        raise ValueError("frontmatter must be a YAML mapping")
    return meta, m.group(2)


def discover(names: list[str] | None = None) -> list[Path]:
    if names:
        return [SKILLS_DIR / n for n in names]
    return sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))


def load(path: Path) -> Skill:
    meta, body = read_frontmatter(path / "SKILL.md")
    return Skill(path, meta, body)


def is_packaged(rel: Path) -> bool:
    if any(part in ANYWHERE_EXCLUDES for part in rel.parts):
        return False
    return not (len(rel.parts) > 1 and rel.parts[0] in ROOT_ONLY_EXCLUDES)


def validate(path: Path) -> Report:
    r = Report()
    skill_md = path / "SKILL.md"
    if not skill_md.is_file():
        r.errors.append("SKILL.md not found")
        return r
    try:
        meta, body = read_frontmatter(skill_md)
    except (ValueError, yaml.YAMLError) as e:
        r.errors.append(str(e))
        return r

    extra = set(meta) - ALLOWED_KEYS
    if extra:
        r.errors.append(f"unknown frontmatter keys: {', '.join(sorted(extra))} (allowed: {', '.join(sorted(ALLOWED_KEYS))})")

    name = meta.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name) or len(name) > 64:
        r.errors.append("name must be kebab-case, at most 64 characters")
    elif name != path.name:
        r.errors.append(f"name '{name}' must match its folder name '{path.name}'")

    desc = meta.get("description")
    if not isinstance(desc, str) or not desc.strip():
        r.errors.append("description is required")
    else:
        if len(desc) > 1024:
            r.errors.append(f"description is {len(desc)} characters; the maximum is 1024")
        if "<" in desc or ">" in desc:
            r.errors.append("description may not contain angle brackets")
        meta_block = meta.get("metadata") or {}
        summary = meta_block.get("summary") if isinstance(meta_block, dict) else None
        if summary and len(str(summary)) > 200:
            r.errors.append("metadata.summary must be at most 200 characters")
        if len(desc) < 80:
            r.warnings.append("description is short; say what the skill does AND when to use it")

    compat = meta.get("compatibility")
    if compat is not None and (not isinstance(compat, str) or len(compat) > 500):
        r.errors.append("compatibility must be a string of at most 500 characters")

    nested = [p for p in path.rglob("SKILL.md") if p != skill_md and is_packaged(p.relative_to(path))]
    if nested:
        r.errors.append(f"only one SKILL.md per skill; extra: {', '.join(str(p.relative_to(path)) for p in nested)}")

    lines = body.count("\n") + 1
    if lines > SKILL_MD_SOFT_LIMIT:
        r.warnings.append(f"SKILL.md body is {lines} lines; move detail into references/ (aim for < {SKILL_MD_SOFT_LIMIT})")

    for link in sorted(set(LINK_RE.findall(body))):
        target = link.rstrip(".,)`'\"")
        if not (path / target).exists():
            r.errors.append(f"SKILL.md mentions {target}, which does not exist")

    for ref in (path / "references").glob("*.md") if (path / "references").is_dir() else []:
        n = ref.read_text(encoding="utf-8").count("\n")
        if n > 300 and "## Contents" not in ref.read_text(encoding="utf-8"):
            r.warnings.append(f"{ref.relative_to(path)} is {n} lines; add a '## Contents' section")

    evals = path / "evals"
    if not evals.is_dir() or not any(evals.iterdir()):
        r.warnings.append("no evals/ test cases")
    else:
        for case in sorted(p for p in evals.iterdir() if p.is_dir()):
            for required in ("prompt.md", "case.yaml"):
                if not (case / required).is_file():
                    r.errors.append(f"evals/{case.name} is missing {required}")
            if not any((case / "graders").glob("*.md")):
                r.errors.append(f"evals/{case.name} has no graders")
    return r
