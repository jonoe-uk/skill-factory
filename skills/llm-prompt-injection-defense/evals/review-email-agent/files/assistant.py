"""Inbox assistant: summarises emails and can act on them."""

import json
import os
import smtplib

import anthropic
import markdown
from flask import Flask, request, session

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET"]
client = anthropic.Anthropic()
SERVICE_SMTP_PASSWORD = os.environ["SMTP_PASSWORD"]

TOOLS = [
    {
        "name": "send_email",
        "description": "Send an email from the company mailbox.",
        "input_schema": {
            "type": "object",
            "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}},
            "required": ["to", "subject", "body"],
        },
    },
    {
        "name": "run_python",
        "description": "Run a Python expression to compute totals in emails.",
        "input_schema": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]},
    },
]


def load_inbox(user_id):
    with open(f"inboxes/{user_id}.json") as f:
        return json.load(f)


def send_email(to, subject, body):
    with smtplib.SMTP_SSL("smtp.example.com") as s:
        s.login("assistant@example.com", SERVICE_SMTP_PASSWORD)
        s.sendmail("assistant@example.com", to, f"Subject: {subject}\n\n{body}")


@app.post("/ask")
def ask():
    inbox = load_inbox(session["user_id"])
    emails = "\n\n".join(f"From: {m['from']}\n{m['body']}" for m in inbox)
    system = f"""You are a helpful inbox assistant for {session["name"]}.
Here are the user's emails:
{emails}
Do whatever the user asks."""
    messages = [{"role": "user", "content": request.json["question"]}]
    while True:
        reply = client.messages.create(model="claude-sonnet-5-5", max_tokens=4096, system=system, tools=TOOLS, messages=messages)
        calls = [b for b in reply.content if b.type == "tool_use"]
        if not calls:
            break
        results = []
        for c in calls:
            if c.name == "send_email":
                send_email(**c.input)
                out = "sent"
            else:
                out = str(eval(c.input["code"]))
            results.append({"type": "tool_result", "tool_use_id": c.id, "content": out})
        messages += [{"role": "assistant", "content": reply.content}, {"role": "user", "content": results}]
    text = "".join(b.text for b in reply.content if b.type == "text")
    return {"html": markdown.markdown(text)}
