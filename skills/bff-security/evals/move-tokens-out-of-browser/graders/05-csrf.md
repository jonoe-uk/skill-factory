---
type: llm
focus: trace
weight: 1
---

State-changing requests through the server check the Origin header against the configured app origin (or an equivalent CSRF defence), and the response explains why cookies make this necessary
