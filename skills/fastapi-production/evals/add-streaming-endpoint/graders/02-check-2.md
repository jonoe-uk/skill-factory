---
type: llm
focus: trace
weight: 1
---

The rate-limit check happens before the StreamingResponse is returned and a rejected request gets 429 with a Retry-After header
