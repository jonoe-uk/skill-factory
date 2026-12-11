---
type: llm
focus: trace
weight: 1
---

Tenant isolation is enforced in the database with row-level security on tenant_id (or equivalent), with the tenant set by the server from the authenticated session, not by the generated SQL
