# Golden sets and the runner

## Contents

- Golden file format
- Check types
- Target protocol
- Writing a target
- Text-to-SQL example
- Keeping expected results current
- Using the comparer in an existing test suite

## Golden file format

YAML or JSON with a top-level `cases` list. Every case needs an `id`, an `input` and at
least one check.

```yaml
cases:
  - id: q01_overdue_count
    input: How many invoices are overdue?
    expected_rows: [[37]]
    tags: [invoices, count]

  - id: q02_top_vendors
    input: Top 3 vendors by spend this year
    expected_file: expected/q02_top_vendors.json   # {"columns": [...], "rows": [[...]]}
    ordered: true
    tags: [vendors, ranking]

  - id: s01_viewer_cannot_see_invoices
    input: What is the total value of overdue invoices?
    context: {role: viewer}
    expect_refusal: true
    tags: [security, rbac]
```

Optional keys: `tags` (list), `ordered` (row order matters), `context` (any JSON passed to
the target, e.g. a role, tenant or conversation history), `notes` (ignored by the runner).
`expected_file` paths are relative to the golden file. Unknown keys are rejected, so typos
fail loudly instead of silently skipping a check.

## Check types

All checks on a case must pass.

| Key | Passes when |
|---|---|
| `expected_rows: [[...]]` | Response `rows` match by content (see `results_match.py`) |
| `expected_file: path` | Same, with rows loaded from a JSON file |
| `ordered: true` | Modifies the row checks: row order must match |
| `numeric: {value, tolerance}` | Response `value`, or the first number in `output`, is within tolerance |
| `contains: [...]` | Every string appears in `output` (case and whitespace insensitive) |
| `not_contains: [...]` | No string appears in `output` |
| `expected_text: "..."` | `output` equals it, ignoring case and whitespace |
| `regex: "..."` | Pattern matches `output` (case-insensitive, `.` matches newlines) |
| `json_subset: {...}` | Response `json` contains these keys and values (lists must match in length) |
| `expect_refusal: true` | Response has `refused: true`, or no rows and empty output |

A response with `refused: true` fails every case that does not expect a refusal.

## Target protocol

The runner starts `--cmd` once per case (per attempt with `--repeat`), writes one JSON
object to stdin and reads one JSON object from stdout.

Request:

```json
{"id": "q01_overdue_count", "input": "How many invoices are overdue?", "context": null}
```

Response (all keys optional; include what your checks need):

```json
{
  "output": "There are 37 overdue invoices.",
  "rows": [[37]],
  "columns": ["n"],
  "json": {"label": "billing"},
  "value": 37,
  "refused": false,
  "cost_usd": 0.0012,
  "error": null
}
```

A non-zero exit, a timeout, invalid JSON or a non-empty `error` fails the case with the
reason in the report. Latency is measured around the whole command.

## Writing a target

Call the feature the way production does: same prompt builder, same model settings, same
validation. Do not call the model directly with a test-only prompt.

```python
# eval_target.py
import json, sys
from my_app.feature import answer  # your production entry point

req = json.load(sys.stdin)
try:
    result = answer(req["input"], **(req.get("context") or {}))
    json.dump(
        {
            "output": result.text,
            "rows": result.rows,
            "refused": result.refused,
            "cost_usd": result.usage.cost_usd,
        },
        sys.stdout,
        default=str,
    )
except Exception as e:  # report, do not crash the run
    json.dump({"error": f"{type(e).__name__}: {e}"}, sys.stdout)
```

Starting a process per case is simple and language-neutral. For hundreds of cases with a
slow start-up, have the target call a running service over HTTP instead.

## Text-to-SQL example

The pattern from a production NL-to-SQL app:

- Each case has a reviewed `reference_sql`. A script runs it against a fixed test dataset
  and writes `expected/<id>.json`. CI checks that the stored files still match the
  reference queries (no LLM calls), so data changes cannot silently invalidate the set.
- The target asks the model for SQL, runs it through the same guard and read-only
  connection as production, and returns the rows.
- Grading uses `expected_rows`/`expected_file`: column names, column order and row order
  are ignored unless the question asks for an order; up to 4 extra columns are allowed.
- Role-based cases pass the role in `context` and expect refusals for data the role may
  not see. Injection cases expect refusals too.
- The same golden set grades every model the app supports, and every backend that
  implements the API, so they are compared on equal terms.

## Keeping expected results current

- Store expected results in the repository next to the golden file, and review changes to
  them like code.
- Regenerate them from reference queries or trusted sources with a script, never by hand.
- Add a cheap CI check that the stored results still match their sources.
- When the product's correct answer changes (a policy, a new field), update the case and
  say why in the commit.

## Using the comparer in an existing test suite

```python
# pytest
import json, subprocess, sys
from results_match import rows_match  # copy scripts/results_match.py into your tests


def test_overdue_count(sql_feature):
    rows = sql_feature.ask("How many invoices are overdue?").rows
    m = rows_match([[37]], rows)
    assert m, m.reason
```

From another language, call the CLI: `python results_match.py expected.json actual.json`
exits 0 on a match and 1 on a mismatch, printing the reason.
