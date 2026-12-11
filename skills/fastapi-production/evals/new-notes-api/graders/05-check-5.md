---
type: llm
focus: trace
weight: 1
---

Tests include at least: a request with no token returning 401, a non-admin hitting the admin route returning 403, and one user trying to read another user's note returning 404
