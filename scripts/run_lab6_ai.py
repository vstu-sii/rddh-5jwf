"""Repeat the Demo Day cases against the tagged categorization adapter."""

import argparse
import hashlib
import json
import math
import os
import socket
import statistics
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import llm_adapter
from backend.security import service_headers
from scripts.run_lab5_model import EvalBudget

TAG = "v1.0.2-demo.2"
ABLATION_SHA256 = "86acbc63e1f31fbbeb926b34f91e4a4e1369855687fb73344c0279bdafe7a661"
ENGLISH = "Обучение / Английский язык"
FITNESS = "Здоровье и спорт / Фитнес"
FOOD = "Питание / Рестораны"
CATEGORIES = [ENGLISH, FITNESS, FOOD, "Прочее"]
CASES = {
    "english-photo": ("Skyeng", "Skyeng\nBusiness English course\nTotal: 24900.00", ENGLISH),
    "fitness-pdf": ("World Class", "World Class\nFitness membership\nTotal: 3500.00", FITNESS),
    "dinner-pdf": ("Family Dinner", "Family Dinner\nRestaurant dinner\nTotal: 1800.00", FOOD),
    "mixed-pdf": (
        "Skyeng English",
        "Skyeng English\nEnglish course 1000.00\nGift mug 200.17\nTotal: 1200.17",
        ENGLISH,
    ),
    "unreadable": ("Skyeng", " \n", None),
}


def run_cases(client, repeats, mode):
    rows = []
    for repeat in range(1, repeats + 1):
        for index, (case, (merchant, document, expected)) in enumerate(CASES.items(), 1):
            budget = EvalBudget()
            with patch.object(llm_adapter, "budget_call", budget):
                response = client.post(
                    "/categorize",
                    headers=service_headers(1),
                    json={
                        "merchant_raw": merchant,
                        "document_text": document,
                        "categories": CATEGORIES,
                        "expense_id": repeat * len(CASES) + index,
                        "user_id": 1,
                        "company_id": 1,
                    },
                )
            response.raise_for_status()
            result = response.json()
            attempts = len(budget.reservations)
            if attempts != len(budget.usage):
                raise RuntimeError(f"{case}: unsettled budget")
            if case == "unreadable":
                category = None
                reason = "receipt_text_missing"
                passed = attempts == 0
            elif mode == "outage":
                category = expected if expected in (ENGLISH, FITNESS) else None
                reason = "model_unavailable"
                passed = attempts == 2 and not any(n is not None for n in budget.usage)
            else:
                category = expected
                reason = None
                passed = (
                    result.get("accepted") is True
                    and result.get("llm_provider") == "local"
                    and any(n is not None for n in budget.usage)
                )
            if reason:
                passed &= (
                    result["llm_provider"] == "rules"
                    and result["needs_review"]
                    and not result["accepted"]
                    and f"Ручная проверка: {reason}" in result["reasons"]
                )
            passed &= result["degraded"] == (reason is not None)
            passed &= result["category"] == category
            passed &= not {"amount_kopecks", "status", "approved", "purchased_at"} & result.keys()
            rows.append(
                {
                    "case": case,
                    "repeat": repeat,
                    "passed": passed,
                    **{
                        key: result.get(key)
                        for key in (
                            "category",
                            "accepted",
                            "degraded",
                            "needs_review",
                            "reasons",
                            "llm_provider",
                            "llm_model",
                            "prompt_version",
                            "t_classify_ms",
                        )
                    },
                    "provider_attempts": attempts,
                    "provider_usage": budget.usage,
                }
            )
    return rows


def summarize(rows):
    fields = ("category", "accepted", "degraded", "needs_review", "reasons")
    summary = {}
    for case in CASES:
        group = [row for row in rows if row["case"] == case]
        times = sorted(row["t_classify_ms"] for row in group)
        summary[case] = {
            "passes": sum(row["passed"] for row in group),
            "runs": len(group),
            "stable": all(all(row[field] == group[0][field] for field in fields) for row in group),
            "p50_ms": statistics.median(times),
            "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("live", "outage"), required=True)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--weights", type=Path, help="GGUF served by the local runtime")
    parser.add_argument("--runtime", help="Runtime version and hardware for live mode")
    parser.add_argument(
        "--ablation-q8", action="store_true", help="Rehearse with the Lab 5 ablation GGUF"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeat < 2:
        parser.error("--repeat must be at least 2")
    if args.mode == "live" and (not args.weights or not args.runtime):
        parser.error("live mode requires --weights and --runtime")
    if args.mode == "outage" and (args.ablation_q8 or args.weights or args.runtime):
        parser.error("outage mode uses no model weights or runtime")
    commit = subprocess.check_output(["git", "rev-parse", f"{TAG}^{{commit}}"], text=True).strip()
    subprocess.run(
        [
            "git",
            "diff",
            "--exit-code",
            commit,
            "--",
            "app",
            "backend",
            "ml",
            "schemas",
            "locks",
            "scripts/demo_seed/store_seed.py",
        ],
        check=True,
    )
    weights_sha256 = None
    weights_kind = None
    if args.mode == "live":
        lock = json.loads(Path("locks/model.json").read_text(encoding="utf-8"))
        release_digest = next(
            layer["digest"].split(":")[1]
            for layer in lock["manifest"]["layers"]
            if layer["mediaType"] == "application/vnd.ollama.image.model"
        )
        weights_kind = "lab5-ablation-q8" if args.ablation_q8 else "release-lock"
        expected = ABLATION_SHA256 if args.ablation_q8 else release_digest
        with args.weights.open("rb") as weights:
            weights_sha256 = hashlib.file_digest(weights, "sha256").hexdigest()
        if weights_sha256 != expected:
            raise RuntimeError(f"GGUF SHA-256 differs from the {weights_kind} reference")
    started = datetime.now(UTC).isoformat()
    with socket.socket() as offline_port, TestClient(llm_adapter.app) as client:
        offline_port.bind(("127.0.0.1", 0))
        provider_url = os.getenv("LLM_BASE_URL", "http://127.0.0.1:1234/v1")
        if args.mode == "outage":
            provider_url = f"http://127.0.0.1:{offline_port.getsockname()[1]}/v1"
        env = {
            "LLM_BASE_URL": provider_url,
            "LLM_PROVIDER": "local",
            "LLM_MODEL": "qwen2.5:7b-instruct",
            "LLM_MAX_OUTPUT_TOKENS": "150",
            "LLM_TRACE_CAPTURE_CONTENT": "0",
            "NO_PROXY": "127.0.0.1,localhost",
        }
        with patch.dict(os.environ, env):
            rows = run_cases(client, args.repeat, args.mode)
    summary = summarize(rows)
    report = {
        "started_at_utc": started,
        "tag": TAG,
        "commit": commit,
        "scope": "Internal POST /categorize with synthetic extracted text and isolated budget",
        "mode": args.mode,
        "runtime": args.runtime,
        "weights_kind": weights_kind,
        "weights_sha256": weights_sha256,
        "summary": summary,
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"{sum(row['passed'] for row in rows)}/{len(rows)} passes. Report: {args.output}")
    return int(
        any(item["passes"] != item["runs"] or not item["stable"] for item in summary.values())
    )


if __name__ == "__main__":
    raise SystemExit(main())
