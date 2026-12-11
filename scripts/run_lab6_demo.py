"""Upload the five synthetic AI cases to a dedicated tagged Demo Day stack."""

import argparse
import hashlib
import json
import math
import re
import statistics
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values

from scripts.demo_seed.rehearse import fresh_photo
from scripts.run_lab6_ai import CASES, ENGLISH, FITNESS, TAG
from scripts.smoke_prototype import synthetic_pdf

AMOUNTS = {
    "english-photo": 2_490_000,
    "fitness-pdf": 350_000,
    "dinner-pdf": 180_000,
    "mixed-pdf": 120_017,
    "unreadable": None,
}


def run_case(client, case, repeat, categories, mode):
    _, document, expected = CASES[case]
    if case == "english-photo":
        data, extension, mime, source = fresh_photo(), "png", "image/png", "ocr"
    else:
        data = synthetic_pdf(document if document.strip() else "")
        data += b"\n%" + uuid.uuid4().hex.encode() + b"\n"
        extension, mime, source = "pdf", "application/pdf", "pdf_text"
    started = time.perf_counter()
    upload = client.post("/api/expenses", files={"file": (f"{case}.{extension}", data, mime)})
    if upload.status_code != 202:
        raise RuntimeError(f"{case}: upload returned HTTP {upload.status_code}")
    path = f"/api/expenses/{upload.json()['id']}"
    while time.perf_counter() - started < 100:
        response = client.get(path)
        response.raise_for_status()
        detail = response.json()
        if detail["status"] == "recognized":
            break
        if detail["status"] != "processing":
            raise RuntimeError(f"{case}: unexpected status {detail['status']}")
        time.sleep(0.1)
    else:
        raise TimeoutError(f"{case}: recognition did not complete")
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    (run,) = detail["runs"]
    original = client.get(path + "/file")
    original.raise_for_status()
    category = categories.get(detail["category_id"])
    expected_amount = AMOUNTS[case]
    if mode == "outage" and expected not in (ENGLISH, FITNESS):
        expected = None
    reason = detail["review_reason"] or ""
    needs_review = detail["needs_review"]
    if case == "unreadable":
        model_ok = run["degraded"] and needs_review and "receipt_text_missing" in reason
    elif mode == "outage":
        model_ok = run["degraded"] and needs_review and "model_unavailable" in reason
    else:
        model_ok = (
            not run["degraded"] and run["llm_provider"] == "local" and (run["tokens_in"] or 0) > 0
        )
    items = [item["amount_kopecks"] for item in detail["items"]]
    mixed_ok = case != "mixed-pdf" or (needs_review and sorted(items) == [20_017, 100_000])
    original_ok = hashlib.sha256(data).digest() == hashlib.sha256(original.content).digest()
    return {
        "case": case,
        "repeat": repeat,
        "passed": all(
            (
                model_ok,
                mixed_ok,
                original_ok,
                category == expected,
                run["source"] == source,
                detail["amount_kopecks"] == expected_amount,
            )
        ),
        "status": detail["status"],
        "amount_kopecks": detail["amount_kopecks"],
        "category": category,
        "needs_review": needs_review,
        "reason": reason,
        "items_kopecks": items,
        "original_preserved": original_ok,
        "user_visible_ms": elapsed_ms,
        **{
            key: run[key]
            for key in (
                "source",
                "llm_model",
                "llm_provider",
                "degraded",
                "t_classify_ms",
                "t_total_ms",
            )
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--mode", choices=("live", "outage"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    config = dotenv_values(args.env_file)
    if (
        not args.env_file.name.startswith(".env.demo")
        or config.get("APP_ENV") != "staging"
        or config.get("DEMO_ENVIRONMENT") != "1"
        or not re.fullmatch(r"[0-9]{4,5}", config.get("APP_PORT") or "")
        or args.repeat < 1
    ):
        parser.error("use a local demo staging env file and a positive repeat count")
    commit = subprocess.check_output(["git", "rev-parse", f"{TAG}^{{commit}}"], text=True).strip()
    url = f"http://127.0.0.1:{config['APP_PORT']}"
    started = datetime.now(UTC).isoformat()
    with httpx.Client(base_url=url, timeout=15, trust_env=False) as client:
        response = client.get("/version")
        response.raise_for_status()
        version = response.json()
        if version != {"release": f"demo-{commit[:12]}", "environment": "staging"}:
            raise RuntimeError(f"Unexpected demo release: {version}")
        response = client.post(
            "/api/login",
            json={
                "email": "anna.demo@example.test",
                "password": config["DEMO_EMPLOYEE_PASSWORD"],
            },
        )
        response.raise_for_status()
        client.headers["Authorization"] = f"Bearer {response.json()['token']}"
        response = client.get("/api/categories")
        response.raise_for_status()
        categories = {item["id"]: item["name"] for item in response.json()}
        rows = []
        for repeat in range(1, args.repeat + 1):
            for case in CASES:
                rows.append(run_case(client, case, repeat, categories, args.mode))
    times = sorted(row["user_visible_ms"] for row in rows)
    report = {
        "tag": TAG,
        "commit": commit,
        "version": version,
        "mode": args.mode,
        "started_at_utc": started,
        "scope": "HTTP upload to recognized, including store, queue, OCR/PDF, adapter and poll",
        "p50_ms": statistics.median(times),
        "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    passes = sum(row["passed"] for row in rows)
    print(f"{passes}/{len(rows)} passes; p95 {report['p95_ms']} ms. Report: {args.output}")
    return int(passes != len(rows))


if __name__ == "__main__":
    raise SystemExit(main())
