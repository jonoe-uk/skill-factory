---
tags: [skill-creator]
max_turns: 30
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

set up sql server permissions for our reporting service. it needs to read sales.orders and sales.customers, but not customers.tax_id or customers.date_of_birth. managers should only see rows for their own region (orders.region, customers.region). the service connects with one login per user role (sales_rep, manager, finance). finance sees everything.
