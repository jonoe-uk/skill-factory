# Gating CI and comparing models

## Contents

- Two tiers of checks
- Choosing a threshold
- Baselines and regressions
- GitHub Actions
- Comparing models and prompts
- Cost and flakiness

## Two tiers of checks

| Tier | Runs | Calls a model? | Gate |
|---|---|---|---|
| Golden-set integrity | Every push | No | Expected results still match their sources; golden file loads |
| Golden-set regression | PRs that touch prompts, models, retrieval or the feature; nightly; before release | Yes | Pass rate >= threshold, no regressions in protected tags |

The first tier is fast and free, so nothing stops it running everywhere. The second costs
money and needs an API key, so scope it.

## Choosing a threshold

- Run the suite 3 to 5 times on the current production setup. Set the threshold a little
  below the lowest pass rate you saw, so normal noise does not fail builds.
- Raise it as the feature improves. A threshold that never moves stops protecting anything.
- Gate tags separately where the bar differs:

```bash
python run_golden.py --golden golden.yaml --cmd "$TARGET" --tag security --min-pass-rate 1.0
python run_golden.py --golden golden.yaml --cmd "$TARGET" --min-pass-rate 0.85 --json report.json
```

## Baselines and regressions

Store the JSON report from the main branch (as a CI artifact or in a bucket) and pass it to
PR runs as `--baseline`. The report then lists **regressions** (passed before, fail now) and
**fixes**. `--fail-on-regression` fails the gate on any regression even if the pass rate is
still above the threshold. Use it for small, high-value sets; for large noisy sets, combine
`--repeat 3 --require majority` with it so one unlucky sample does not block a merge.

## GitHub Actions

```yaml
regression:
  # Skip PRs from forks: they must not receive the API key.
  if: github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository
  runs-on: ubuntu-latest
  steps:
    - uses: actions/checkout@v4
    - uses: actions/setup-python@v5
      with: {python-version: "3.12"}
    - run: pip install -r requirements.txt pyyaml
    - name: Download main-branch baseline
      continue-on-error: true
      uses: dawidd6/action-download-artifact@v6
      with: {branch: main, name: regression-report, path: baseline}
    - name: Run golden set
      env:
        ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
      run: |
        BASE=""; [ -f baseline/report.json ] && BASE="--baseline baseline/report.json"
        python tools/run_golden.py --golden regression/golden.yaml --cmd "python regression/target.py" \
          --min-pass-rate "${{ vars.REGRESSION_MIN_PASS_RATE || '0.85' }}" $BASE \
          --report report.md --json report.json
    - if: always()
      run: cat report.md >> "$GITHUB_STEP_SUMMARY"
    - if: always()
      uses: actions/upload-artifact@v4
      with: {name: regression-report, path: report.json}
```

Put the threshold in a repository variable so it can be tuned without a code change. Run
the same job on a nightly schedule to catch drift from provider-side model updates.

## Comparing models and prompts

Run the same golden set once per variant, with the variant passed to the target through
an environment variable or `context`:

```bash
for m in model-a model-b model-c; do
  MODEL=$m python run_golden.py --golden golden.yaml --cmd "python target.py" \
    --min-pass-rate 0 --json "reports/$m.json" --report "reports/$m.md"
done
```

Compare pass rate, pass rate per tag, p95 latency and cost per case. Prefer the cheapest
variant whose security tag stays at 100% and whose overall pass rate is within noise of the
best. Use `--baseline reports/model-a.json` on the others to see exactly which cases each
one gains and loses.

## Cost and flakiness

- Report `cost_usd` from the target so every run shows its price.
- Disable response caching in the target, or every run after the first measures the cache.
- Set temperature as production does. Testing at 0 when production runs at 0.7 hides
  flakiness users will see.
- `--repeat N` multiplies cost by N. Use it nightly or when deciding a threshold, not on
  every PR.
- Cap concurrency to stay under provider rate limits; a rate-limit error is a failed case.
