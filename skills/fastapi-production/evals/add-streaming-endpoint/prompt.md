---
tags: [skill-creator]
max_turns: 30
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

I have a fastapi app (create_app in app/main.py, auth dependency CurrentUser in app/auth.py). add a POST /v1/summaries endpoint that takes a document text up to 20k chars and streams back a summary from an LLM client as server-sent events. limit each user to 10 requests a minute.
