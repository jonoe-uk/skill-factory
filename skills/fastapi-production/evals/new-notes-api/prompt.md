---
tags: [skill-creator]
max_turns: 30
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

can you scaffold a fastapi service for a notes app? users log in through our auth provider (we get RS256 JWTs, jwks at https://auth.example.com/.well-known/jwks.json), each user can create/list/get/delete only their own notes, and admins can list everyone's. postgres for storage. include tests.
