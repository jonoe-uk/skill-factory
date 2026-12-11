---
name: ai-regression-testing
description: >
  Build regression tests for LLM and AI features that catch quality drops before users do:
  golden sets with results-based grading (compare what an answer contains or returns, not
  its wording), refusal and security cases, deterministic checks before LLM judges, pass-rate
  thresholds that gate CI, baselines that list newly failing cases, flakiness measurement
  with repeats, model and prompt comparisons, and cost and latency tracking. Includes a
  runner and a result-set comparer that work with any language through a JSON command
  protocol. Use this skill whenever the user changes a prompt, model, retrieval setup or
  agent and wants to know if it got worse, asks for evals, a golden or test set, an
  eval harness, a CI quality gate for an AI feature, or a model comparison, even if they
  only say "how do I test my chatbot", "did the new model break anything" or "evals".
license: MIT
metadata:
  category: testing
  summary: >-
    Regression-test AI features with golden sets: results-based grading, refusal cases,
    CI pass-rate gates, baselines, flakiness and model comparison.
  version: 1.0.0
---

# AI regression testing

An AI feature changes behaviour whenever its prompt, model, retrieval data, tools or
temperature changes, and none of that shows up in a normal code diff. A regression suite
answers one question on every such change: **is it still at least as good as before, on the
cases that matter?**

The core idea: grade **what the answer contains or does**, not how it is worded. Two
correct SQL queries rarely match as text but return the same rows. Two correct summaries
never match word for word but both name the refund amount. Deterministic checks of
outcomes are cheap, stable and explainable; save LLM judges for what cannot be checked
any other way.

## Pick the workflow

| The user wants to... | Do this |
|---|---|
| Start a test suite for a feature | Follow **Building a golden set**, then `references/golden-sets.md` |
| Grade free text (summaries, chat answers) | Read "Choosing checks" below, then `references/llm-judges.md` if checks are not enough |
| Gate CI or releases on quality | Read `references/ci-gating.md` |
| Compare models or prompts | Read "Comparing models and prompts" in `references/ci-gating.md` |
| Run a suite now | Use `scripts/run_golden.py` (see **Running**) |

For security-specific cases (injection attempts), also use the llm-prompt-injection-defense
skill; its attack suite complements a golden set.

## Building a golden set

1. **Collect real inputs.** Start from production logs, support tickets and the questions
   stakeholders actually ask. Synthetic cases fill gaps; they should not be the bulk.
2. **Cover the shape of the traffic, then the edges.** Common requests by volume, then
   each important category, then known past failures, then hard cases (ambiguity, empty
   results, large numbers, dates, multiple languages).
3. **Include cases that must be refused.** Out-of-scope requests, requests a role may not
   make, and injection attempts, marked `expect_refusal`. A model that answers everything
   scores well on answerable cases and is still broken.
4. **Write the expected outcome, not the expected wording.** Rows for queries, key facts
   for summaries, a label for classifiers, fields for extraction. See "Choosing checks".
5. **Generate expected results from a trusted source.** For text-to-SQL, run a reviewed
   reference query and store its rows; never hand-type large result sets. Re-generate
   when the underlying data changes, and review the diff.
6. **Tag every case** (category, difficulty, `security`, `regression-<issue>`), so reports
   show *where* quality moved, not just the total.
7. **Start with 30 to 100 cases.** Big enough to see a 5-point drop, small enough to
   review by hand. Add a case for every production failure you fix.

## Choosing checks

Use the cheapest check that captures "correct". Combine several on one case when needed.

| Output | Check | Golden key |
|---|---|---|
| Tabular result (SQL, analytics) | Same rows, ignoring column names, column order and (unless ordered) row order | `expected_rows` / `expected_file` |
| A number | Within a tolerance | `numeric` |
| Classification or routing | Exact label | `json_subset` or `expected_text` |
| Structured extraction | Required fields and values present | `json_subset` |
| Free text with key facts | Must mention X, must not mention Y | `contains`, `not_contains` |
| Formatted text | Pattern | `regex` |
| Must decline | Refused, or returned nothing | `expect_refusal` |
| Tone, helpfulness, faithfulness | LLM judge with a rubric | see `references/llm-judges.md` |

Rules that keep checks honest:

- **Do not grade on SQL text, code text or exact prose.** Grade the result.
- **Allow harmless extras.** An answer that adds an ID column or an extra sentence is
  usually fine; `results_match` allows up to 4 extra columns by default.
- **Normalise before comparing**: round numbers, compare booleans as 0/1, trim strings,
  ignore whitespace and case in text checks.
- **A refusal is not a pass for an answerable case**, and an answer is not a pass for a
  refusal case.

## Running

`scripts/run_golden.py` runs a golden file (YAML or JSON) against any target command that
speaks a small JSON protocol on stdin/stdout, grades each case, prints a summary and
exits non-zero if the gate fails.

```bash
python scripts/run_golden.py --golden golden.yaml --cmd "python eval_target.py" \
  --min-pass-rate 0.9 --report report.md --json report.json
python scripts/run_golden.py --golden golden.yaml --cmd "python eval_target.py" \
  --baseline main-report.json --fail-on-regression --repeat 3 --require majority
```

The report lists the pass rate, regressions and fixes against the baseline, flaky cases,
pass rate by tag, p50/p95 latency, cost and every failure with its reason.
`assets/golden.example.yaml` shows every check type. The target protocol and a sample
target are in `references/golden-sets.md`.

`scripts/results_match.py` is the comparer on its own, as a library (`rows_match`) or CLI,
for test suites that already have their own runner (pytest, Vitest, JUnit via a subprocess).

## Reading results

- **Look at failures before the number.** A drop from 92% to 90% that is two flaky cases
  differs from one that is a whole category failing.
- **Regressions matter more than the pass rate.** A change that fixes three cases and
  breaks two others may still be a bad trade if the two are security cases.
- **Flaky cases are information.** A case that passes 2 of 3 times is a real reliability
  problem for users; fix the prompt or tighten the check, do not just raise `--repeat`.
- **Security and refusal cases should be 100%.** Gate them separately with `--tag security
  --min-pass-rate 1`.
