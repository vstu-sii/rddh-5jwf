"""Локальная доставка алертов: без внешних email/чатов и их секретов."""

import os
from collections import deque

import httpx
from fastapi import Depends, FastAPI, HTTPException

from backend.observability import event, instrument
from backend.security import internal

app = FastAPI(title="RDDH Alert audit")
instrument(app, "alert_sink")
received = deque(maxlen=200)


@app.get("/health")
def health():
    if os.getenv("LOKI_READY_URL"):
        try:
            httpx.get(os.environ["LOKI_READY_URL"], timeout=3).raise_for_status()
        except httpx.HTTPError:
            raise HTTPException(503, "Loki is not ready") from None
    return {"status": "ok"}


@app.post("/alerts")
def alerts(body: dict):
    for alert in body.get("alerts", []):
        labels = alert.get("labels") or {}
        item = {
            "alertname": labels.get("alertname", "unknown"),
            "severity": labels.get("severity", "unknown"),
            "state": alert.get("status", body.get("status", "unknown")),
        }
        received.append(item)
        event("alert_sink", "alert.received", **item)
    return {"status": "received"}


@app.get("/events", dependencies=[Depends(internal)])
def events():
    return list(received)
