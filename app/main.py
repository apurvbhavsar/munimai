# MunimAI api - voice ws, REST for UI + ADK agent, static files
from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .live import MODEL, LiveBridge, broadcast_event
from .store import STORE

logging.basicConfig(level=logging.INFO)
STATIC = Path(__file__).resolve().parent.parent / "static"
API_TOKEN = os.getenv("MUNIM_API_TOKEN", "")

app = FastAPI(title="MunimAI", version="1.0")


def _auth(token: str | None) -> None:
    if API_TOKEN and token != API_TOKEN:
        raise HTTPException(401, "bad token")


@app.get("/health")  # /healthz is reserved on cloud run
def health():
    return {"ok": True, "model": MODEL}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await LiveBridge(websocket).run()


# ----------------------------------------------------------------- UI state
@app.get("/api/state")
def state():
    return JSONResponse(STORE.snapshot())


@app.post("/api/reset")
def reset(x_munim_token: str | None = Header(default=None)):
    _auth(x_munim_token)
    return STORE.reset()


@app.post("/api/approvals/{approval_id}/{decision}")
async def decide(approval_id: str, decision: str):
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "approve or reject")
    res = STORE.decide_approval(approval_id, decision == "approve")
    if res.get("status") == "approved":
        r = res["result"]
        await broadcast_event(f"Owner APPROVED on WhatsApp: {res['summary']}. It is now posted "
                              f"(khata, stock, bill, WhatsApp receipt done). Tell the merchant in one short line.")
    elif res.get("status") == "rejected":
        await broadcast_event(f"Owner REJECTED on WhatsApp: {res['summary']}. Nothing was posted. "
                              f"Tell the merchant politely in one short line and suggest taking cash or a smaller amount.")
    return res


# ------------------------------------------- back-office API (ADK agent / Gemini Enterprise)
@app.get("/api/dues")
def dues(min_days_overdue: int = 0):
    return STORE.get_customer_dues(min_days_overdue)


@app.get("/api/summary")
def summary():
    return STORE.get_today_summary()


@app.get("/api/customers/{name}")
def customer(name: str):
    return STORE.lookup_customer(name)


@app.get("/api/stock")
def stock():
    return {"items": STORE.snapshot()["items"]}


@app.get("/api/ledger")
def ledger(customer: str | None = None, limit: int = 20):
    rows = STORE.snapshot()["ledger"]
    if customer:
        c = STORE.lookup_customer(customer)
        rows = [r for r in rows if c.get("found") and r["customer_id"] == c["id"]]
    return {"entries": rows[:limit]}


class Reminders(BaseModel):
    customer_names: list[str] | None = None
    min_days_overdue: int = 30


@app.post("/api/reminders")
def reminders(body: Reminders, x_munim_token: str | None = Header(default=None)):
    _auth(x_munim_token)
    return STORE.send_payment_reminders(body.customer_names, body.min_days_overdue)


# ---------------------------------------------------------------- static UI
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/owner")
def owner():
    return FileResponse(STATIC / "owner.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
