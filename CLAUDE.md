# Working in skill-factory

This repository publishes Claude skills. Each skill lives in `skills/<name>/`.

## Adding or changing a skill

1. New skill: `python scripts/new_skill.py <name> --category <category>`, then fill in the
   template. Use the skill-creator skill, if available, to draft, test and refine it.
2. Follow the quality bar in `CONTRIBUTING.md`, especially: the description says what AND when,
   rules carry their reasons, detail goes in `references/`.
3. Run before committing:
   - `python scripts/validate.py <name>`
   - `python -m pytest skills/<name>` (if the skill has tests)
   - `python scripts/build.py` (regenerates the README catalogue and `.claude-plugin/marketplace.json`)
4. Never edit the generated catalogue block in `README.md` or `marketplace.json` by hand.
5. Bump `metadata.version` in the skill's frontmatter when its behaviour changes.

## Conventions

- Skill names are kebab-case and match their folder.
- Scripts inside skills use only the Python standard library unless the skill documents otherwise.
- `evals/` and `tests/` are never packaged into `.skill` files.
