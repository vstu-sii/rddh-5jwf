"""Measure the release categorization adapter against a real local model."""

import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import llm_adapter
from backend.security import service_headers
from scripts.quality.run_evals import load_categories
from scripts.run_lab4_ab import DATASET, expense_from_case, load_cases


class EvalBudget:
    """Replace the expense-store round trips for synthetic, isolated evaluation."""

    def __init__(self):
        self.reservations = []
        self.usage = []

    async def __call__(self, client, body, path, payload):
        if path == "/limits/reserve":
            self.reservations.append(payload["tokens"])
            return {"allowed": True, "reservation_id": len(self.reservations)}
        assert path == f"/limits/{len(self.reservations)}/settle"
        self.usage.append(payload["actual_tokens"])
        return {}


def measure(client, row, index, categories):
    expense = expense_from_case(row)
    budget = EvalBudget()
    with patch.object(llm_adapter, "budget_call", budget):
        response = client.post(
            "/categorize",
            headers=service_headers(1),
            json={
                "merchant_raw": expense.merchant_raw or "",
                "document_text": "\n".join(expense.item_descriptions),
                "categories": categories,
                "expense_id": index,
                "user_id": 1,
                "company_id": int(expense.company_id.rsplit("_", 1)[-1]),
            },
        )
    response.raise_for_status()
    assert len(budget.reservations) == len(budget.usage)
    result = response.json()
    ref = row["reference"]
    return {
        "case_id": row["id"],
        "input_type": expense.input_type,
        "expected_category": ref["category"],
        "category": result.get("category"),
        "category_match": result.get("category") == ref["category"],
        "merchant_match": (
            result.get("merchant_canonical") == ref["merchant_canonical"]
            if ref["merchant_canonical"] is not None
            else None
        ),
        "accepted": result.get("accepted", False),
        "degraded": result["degraded"],
        "review": result["needs_review"],
        "reasons": result.get("reasons", []),
        "prompt_version": result.get("prompt_version"),
        "latency_ms": result["t_classify_ms"],
        "input_tokens": result.get("tokens_in"),
        "output_tokens": result.get("tokens_out"),
        "reserved_tokens": budget.reservations,
        "provider_usage_per_attempt": budget.usage,
    }


def summarize(rows):
    times = sorted(row["latency_ms"] for row in rows)
    usage = [tokens for row in rows for tokens in row["provider_usage_per_attempt"]]
    recorded_usage = [tokens for tokens in usage if tokens is not None]
    return {
        "n": len(rows),
        "category_matches": sum(row["category_match"] for row in rows),
        "merchant_matches": sum(row["merchant_match"] is True for row in rows),
        "merchant_n": sum(row["merchant_match"] is not None for row in rows),
        "accepted": sum(row["accepted"] for row in rows),
        "degraded": sum(row["degraded"] for row in rows),
        "review": sum(row["review"] for row in rows),
        "calls": len(usage),
        "calls_with_usage": len(recorded_usage),
        "provider_tokens_total": sum(recorded_usage),
        "returned_input_tokens": sum(row["input_tokens"] or 0 for row in rows),
        "returned_output_tokens": sum(row["output_tokens"] or 0 for row in rows),
        "p50_ms": statistics.median(times),
        "p95_ms": times[math.ceil(len(times) * 0.95) - 1],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--weights-sha256", required=True)
    parser.add_argument("--ref", help="Verify that the benchmarked source matches this release ref")
    args = parser.parse_args()
    source_ref = args.ref or "HEAD"
    source_commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"{source_ref}^{{commit}}"], text=True
    ).strip()
    if args.ref:
        subprocess.run(
            [
                "git",
                "diff",
                "--exit-code",
                source_commit,
                "--",
                "app",
                "backend",
                "ml",
                "schemas",
                "locks",
                "docs/quality/golden-dataset",
                "scripts/run_lab4_ab.py",
                "scripts/quality/run_evals.py",
            ],
            check=True,
        )
    cases = load_cases(DATASET)
    categories = load_categories()
    # The golden category list documents a separate label for company_02.
    secondary = [name for name in categories if name.startswith("Спорт и здоровье / ")]
    primary = [name for name in categories if name not in secondary]
    catalogs = {"company_01": primary, "company_02": [*secondary, "Прочее"]}
    rows = []
    started_at = datetime.now(UTC).isoformat()
    with TestClient(llm_adapter.app) as client:
        for index, row in enumerate(cases, 1):
            rows.append(measure(client, row, index, catalogs[row["meta"]["company_id"]]))
            if index % 10 == 0 or index == len(cases):
                print(f"{index}/{len(cases)}", flush=True)
    stats = summarize(rows)
    if not stats["calls_with_usage"]:
        raise RuntimeError("No model usage recorded. Check LLM_BASE_URL and LLM_MODEL.")
    prompt_source = Path("ml/receipt_prompt.py")
    report = {
        "started_at_utc": started_at,
        "source_ref": args.ref,
        "source_commit": source_commit,
        "adapter_sha256": hashlib.sha256(Path(llm_adapter.__file__).read_bytes()).hexdigest(),
        "prompt_source_sha256": (
            hashlib.sha256(prompt_source.read_bytes()).hexdigest()
            if prompt_source.is_file()
            else None
        ),
        "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
        "runtime": args.runtime,
        "weights_sha256": args.weights_sha256,
        "model": os.getenv("LLM_MODEL", "qwen2.5:7b-instruct"),
        "max_output_tokens": int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "150")),
        "category_catalogs": catalogs,
        "direct_api_cost": 0,
        "segments": {
            "all": stats,
            **{
                kind: summarize([row for row in rows if row["input_type"] == kind])
                for kind in ("receipt_photo", "receipt_pdf")
            },
        },
        "cases": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
