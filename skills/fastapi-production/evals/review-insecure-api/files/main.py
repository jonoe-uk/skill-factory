import os
import requests
import jwt
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

SECRET = os.getenv("JWT_SECRET", "billing-dev-secret")
app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

INVOICES = {1: {"id": 1, "owner": "alice", "amount": 120}, 2: {"id": 2, "owner": "bob", "amount": 900}}


def current_user(authorization: str = Header(...)):
    try:
        return jwt.decode(authorization.removeprefix("Bearer "), SECRET)
    except Exception as e:
        raise HTTPException(401, str(e))


def require_admin(user=Depends(current_user)):
    # TODO: check role
    return user


@app.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: int, user=Depends(current_user)):
    return INVOICES[invoice_id]


@app.post("/invoices/{invoice_id}/send")
async def send_invoice(invoice_id: int, user=Depends(current_user)):
    requests.post("https://mailer.internal/send", json=INVOICES[invoice_id])
    return {"sent": True}


@app.delete("/invoices/{invoice_id}")
async def delete_invoice(invoice_id: int, user=Depends(require_admin)):
    INVOICES.pop(invoice_id)
    return {"deleted": invoice_id}
