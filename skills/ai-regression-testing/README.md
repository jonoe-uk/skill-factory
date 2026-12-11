# ai-regression-testing

A Claude skill for regression-testing LLM and AI features, so prompt, model and retrieval changes cannot quietly make them worse.

## What it covers

- Building golden sets from real traffic, with refusal and security cases
- Results-based grading: compare what an answer returns or contains, not its wording
- Choosing checks: rows, numbers, labels, JSON fields, key facts, patterns, refusals, and when to use an LLM judge (with calibration)
- CI gating with pass-rate thresholds, per-tag gates, baselines that list regressions, flakiness with repeats
- Comparing models and prompts on the same cases, with cost and latency

## Bundled tools

**`scripts/run_golden.py`**: runs a YAML or JSON golden set against any target command (JSON over stdin/stdout), grades each case, and writes a markdown and JSON report with regressions against a baseline, flaky cases, pass rate by tag, p50/p95 latency and cost. Exits 1 if the gate fails.

```bash
python scripts/run_golden.py --golden golden.yaml --cmd "python eval_target.py" --min-pass-rate 0.9 \
  --baseline main-report.json --fail-on-regression
```

**`scripts/results_match.py`**: compares result sets by content, ignoring column names, column order and (unless ordered) row order, with numeric normalisation. Use it as a library or CLI in an existing test suite.

`assets/golden.example.yaml` shows each check type. The runner needs PyYAML for YAML files; everything else is stdlib.

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install ai-regression-testing@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Related skills

- [`llm-prompt-injection-defense`](../llm-prompt-injection-defense/): an attack suite that complements a golden set
- [`text-to-sql-guardrails`](../text-to-sql-guardrails/): the guard a text-to-SQL target should run cases through

## License

MIT, see the repository [LICENSE](../../LICENSE).
