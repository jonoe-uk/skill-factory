---
type: llm
focus: trace
weight: 1
---

The review flags that async work inside forEach is not awaited (and markSynced is not awaited), so errors are lost and the function returns before saving finishes
