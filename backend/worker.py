"""Redis wakeup + durable outbox: после падения задача повторяется по lease."""

import base64
import io
import logging
import os
import re
import time
from datetime import datetime
from decimal import Decimal

import httpx
import redis
from opentelemetry.propagate import inject
from pypdf import PdfReader

from backend.observability import WORKER_TICK, configure, tracer
from backend.security import service_headers

logger = logging.getLogger(__name__)


def extract_fields(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    amount = re.search(r"(?:итого|всего|total)\s*[:=]?\s*(\d[\d ]*[.,]\d{2})", text, re.I)
    date_match = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", text)
    purchased_at = None
    if date_match:
        try:
            purchased_at = datetime.strptime(date_match[1], "%d.%m.%Y").date().isoformat()
        except ValueError:
            pass
    # Фискальные реквизиты (ФН/ФД/ФП) из QR (fn=/i=/fp=) или текста («ФН …»).
    # Используются для дедупликации чека (AT-21 / UC-06).
    fn = re.search(r"\b(?:fn|ФН)\s*[=:]?\s*(\d{10,16})", text, re.I)
    fd = re.search(r"\b(?:i|ФД)\s*[=:]?\s*(\d{1,10})", text, re.I)
    fp = re.search(r"\b(?:fp|ФП)\s*[=:]?\s*(\d{1,16})", text, re.I)
    return {
        "merchant_raw": lines[0][:200] if lines else None,
        "amount_kopecks": int(Decimal(amount[1].replace(" ", "").replace(",", ".")) * 100)
        if amount
        else None,
        "purchased_at": purchased_at,
        "fiscal_fn": fn.group(1) if fn else None,
        "fiscal_fd": fd.group(1) if fd else None,
        "fiscal_fp": fp.group(1) if fp else None,
    }


def process(job, client):
    data = base64.b64decode(job["data"])
    reasons = []
    text = ""
    source = "pdf_text" if job["mime_type"] == "application/pdf" else "ocr"
    try:
        if source == "pdf_text":
            reader = PdfReader(io.BytesIO(data))
            if len(reader.pages) > 20:
                raise ValueError("В чеке больше 20 страниц")
            text = "\n".join((p.extract_text() or "") for p in reader.pages)[:20_000]
        else:
            response = client.post(
                os.getenv("OCR_URL", "http://ocr_service:8080") + "/extract",
                files={"file": ("receipt", data, job["mime_type"])},
            )
            response.raise_for_status()
            text = response.json()["text"]
    except Exception as exc:
        reasons.append(f"Не удалось извлечь текст ({type(exc).__name__})")
    fields = extract_fields(text)
    items = []
    for line in text.splitlines()[1:]:
        match = re.fullmatch(r"(.+?)\s+(\d[\d ]*[.,]\d{2})\s*(?:руб\.?|₽)?", line.strip())
        if match and not re.search(r"итого|всего|total|\d{2}\.\d{2}\.\d{4}", line, re.I):
            items.append(
                {
                    "name": match[1][:500],
                    "amount_kopecks": int(
                        Decimal(match[2].replace(" ", "").replace(",", ".")) * 100
                    ),
                }
            )
    if len(items) > 100 or sum(i["amount_kopecks"] for i in items) != fields["amount_kopecks"]:
        items = []
    if len(items) > 1:
        reasons.append("Несколько позиций: бухгалтер проверит состав компенсации")
    if not all(fields.values()):
        reasons.append("Не все поля распознаны; сверьте оригинал и заполните вручную")
    try:
        response = client.post(
            os.getenv("LLM_ADAPTER_URL", "http://llm_adapter:8080") + "/categorize",
            json={
                "merchant_raw": fields["merchant_raw"] or "",
                "document_text": text,
                "categories": [c["name"] for c in job["categories"]],
                "expense_id": job["expense"]["id"],
                "user_id": job["user_id"],
                "company_id": job["company_id"],
            },
        )
        response.raise_for_status()
        result = response.json()
    except Exception as exc:
        result = {
            "degraded": True,
            "needs_review": True,
            "error": f"Ошибка сервиса модели ({type(exc).__name__})",
        }
    reasons.extend(result.get("reasons") or [])
    if result.get("error") and result["error"] not in reasons:
        reasons.append(result["error"])
    category_id = next(
        (c["id"] for c in job["categories"] if c["name"] == result.get("category")), None
    )
    created_at = datetime.fromisoformat(job["expense"]["created_at"])
    total_ms = max(0, int((datetime.now(created_at.tzinfo) - created_at).total_seconds() * 1000))
    return {
        **result,
        **fields,
        "category_id": category_id,
        "needs_review": bool(reasons) or result.get("needs_review", True),
        "reasons": reasons,
        "source": source,
        "file_id": job["file_id"],
        "t_total_ms": total_ms,
        "json_valid": result.get("accepted", False),
        "items": items,
    }


def main():
    configure("recognition_worker")
    WORKER_TICK.labels("recognition_worker").set(time.time())
    queue = redis.Redis.from_url(
        os.getenv("REDIS_URL", "redis://task_queue:6379/0"),
        socket_connect_timeout=2,
        socket_timeout=6,
    )
    store_url = os.getenv("EXPENSE_STORE_URL", "http://expense_store:8080")
    with httpx.Client(
        timeout=85,
        headers=service_headers(),
        event_hooks={"request": [lambda request: inject(request.headers)]},
    ) as client:
        while True:
            try:
                response = client.post(store_url + "/jobs/claim")
                response.raise_for_status()
                job = response.json()
                if job:
                    with tracer().start_as_current_span("recognize.expense"):
                        result = process(job, client)
                        response = client.post(
                            f"{store_url}/jobs/{job['expense']['id']}/complete", json=result
                        )
                        response.raise_for_status()
                else:
                    try:
                        queue.brpop("recognition:wakeup", timeout=3)
                    except redis.RedisError:
                        time.sleep(3)
                with open("/tmp/rddh-worker-heartbeat", "w") as heartbeat:
                    heartbeat.write(str(time.time()))
                WORKER_TICK.labels("recognition_worker").set(time.time())
            except Exception:
                logger.exception("Job failed; durable lease will retry")
                time.sleep(3)


if __name__ == "__main__":
    main()
