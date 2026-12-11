"""Routes incoming support tickets. Called by the helpdesk webhook."""

import json

import anthropic

client = anthropic.Anthropic()
MODEL = "claude-haiku-5-5"

PROMPT = """Classify the support ticket into one of: billing, bug, account, feature_request, other.
Also say whether a human must handle it (legal threats, safety issues, angry VIP customers).
Reply as JSON: {"category": ..., "needs_human": ...}"""


def classify(ticket: str) -> dict:
    msg = client.messages.create(
        model=MODEL,
        max_tokens=100,
        system=PROMPT,
        messages=[{"role": "user", "content": ticket}],
    )
    return json.loads(msg.content[0].text)
