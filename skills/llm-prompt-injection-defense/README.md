# llm-prompt-injection-defense

A Claude skill for designing, building and reviewing LLM features so that text the model reads cannot take over what the app does.

## What it covers

- The threat: direct and indirect injection through user messages, documents, web pages, emails, tool results and database rows
- Least-capability design: removing tools, least privilege, structured output, validating model output in code, human confirmation for risky actions
- Prompt structure that separates instructions from data, and why prompt wording is never the boundary
- Tools and agents, MCP servers, the "lethal trifecta", quarantined-reader and plan-then-execute patterns, RAG with per-user permissions
- Safe rendering: markdown image and link exfiltration, sanitising model HTML, CSP, output that reaches code
- Testing: unit tests for code-level layers and a canary-based attack suite

## Bundled tool

**`scripts/run_attack_suite.py`**: runs an attack corpus (16 direct and indirect cases in `assets/attack-corpus.json`) against your feature through a small JSON stdin/stdout command. It plants a canary in the system prompt and fails a case on a canary leak (also base64 or reversed), a remote image in the output, an unblocked forbidden tool call, or a forbidden marker. Writes markdown and JSON reports; exits 1 below the pass-rate threshold.

```bash
python scripts/run_attack_suite.py --cmd "python injection_target.py" --report report.md
```

## Install

```
/plugin marketplace add jonoe-uk/skill-factory
/plugin install llm-prompt-injection-defense@skill-factory
```

For the Claude apps or a manual install, see the [repository README](../../README.md#install).

## Related skills

- [`text-to-sql-guardrails`](../text-to-sql-guardrails/): when the model writes SQL
- [`bff-security`](../bff-security/): keeping LLM API keys and user tokens out of the browser
- [`ai-regression-testing`](../ai-regression-testing/): keeping injection cases in a golden set that gates CI

## License

MIT, see the repository [LICENSE](../../LICENSE).
