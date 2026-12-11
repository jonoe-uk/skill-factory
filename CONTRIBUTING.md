# Contributing a skill

## The quality bar

A skill earns its place if Claude does noticeably better work with it than without it. Before
opening a pull request, check that the skill:

1. **Triggers when it should.** The `description` says what the skill does *and* when to use it,
   including requests that don't name the technology. Claude decides whether to load a skill
   from the description alone, and tends to under-use skills, so be specific and a little pushy.
2. **Explains why.** Rules come with their reasons. "Return 404, not 403, so the API doesn't
   confirm the object exists" generalises; "ALWAYS return 404" doesn't.
3. **Is correct for current versions.** Code samples run against the versions the skill names.
   State those versions in the skill.
4. **Stays lean.** `SKILL.md` holds the rules, workflows and checklists (aim for under 500 lines).
   Detail goes in `references/`, with `SKILL.md` saying when to read each file.
5. **Has evals.** At least two realistic cases in `evals/`, with graders that check the result,
   not the wording.
6. **Tests its scripts.** Anything in `scripts/` has tests in `tests/` and needs only the Python
   standard library unless the skill says otherwise.
7. **Is safe to publish.** No secrets, no client data or names, nothing that imitates a real
   person or organisation, nothing whose behaviour would surprise someone who read its description.

## Workflow

```bash
python scripts/new_skill.py <name> --category <category>
python scripts/validate.py <name>
python -m pytest skills/<name>
python scripts/build.py
```

CI runs all of these on every pull request, and fails if `build.py` would change a file.

## Testing with evals

Each case in `skills/<name>/evals/<case>/` has `prompt.md` (a realistic request), `case.yaml`
(what a good result looks like) and `graders/` (one checkable statement per file). With Claude
Code installed, run them with and without the skill:

```bash
cd skills/<name>
claude plugin eval . --allow-tools Write,Edit,Bash
```

These are real model runs and are billed. Alternatively, ask Claude to use the `skill-creator`
skill to run the cases, compare against a no-skill baseline and review the results with you.

## Versioning

Bump `metadata.version` in a skill's frontmatter when its behaviour changes
(semver: major for changed defaults, minor for new coverage, patch for fixes). Bump `version`
in `factory.json` for each release tag.
