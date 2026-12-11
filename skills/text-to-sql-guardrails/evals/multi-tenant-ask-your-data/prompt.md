---
tags: [skill-creator]
max_turns: 30
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

we're adding an 'ask your data' box to our saas dashboard. claude generates postgres sql from the question and we run it. tables: accounts, users (has email + password_hash), invoices (amount, status), audit_events. customers must only see their own tenant's rows (every table has tenant_id). how do we make this safe? give me the actual code for the execution path.
