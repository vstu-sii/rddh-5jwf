"""Measure policy retrieval against golden labels without generating LLM answers."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from ml.models.baseline import build_search_query
from scripts.lab4_policy_search import CORPUS, PolicyFixtureRetriever
from scripts.run_lab4_ab import DATASET, expense_from_case, load_records


def measure(retriever, record, limit):
    expense = expense_from_case(record)
    expected = set(record["meta"]["expected_context"])
    if not expected:
        raise ValueError(f"{expense.expense_id}: missing relevant document labels")
    query = build_search_query(expense)
    started = perf_counter()
    docs = retriever.search(
        company_id=expense.company_id,
        policy_version=expense.policy_version,
        query=query,
        limit=limit,
    )
    latency_ms = (perf_counter() - started) * 1000
    found = [doc.source_id for doc in docs]
    hits = [index for index, source in enumerate(found, 1) if source in expected]
    return {
        "case_id": expense.expense_id,
        "company_id": expense.company_id,
        "input_type": expense.input_type,
        "expected": json.dumps(sorted(expected)),
        "retrieved": json.dumps(found),
        "hit_at_1": int(bool(hits) and hits[0] == 1),
        "precision_at_k": len(hits) / limit,
        "recall_at_k": len(hits) / len(expected),
        "reciprocal_rank": 1 / hits[0] if hits else 0.0,
        "documents_returned": len(found),
        "search_ms": round(latency_ms, 6),
    }


def summarize(rows):
    latency = sorted(row["search_ms"] for row in rows)
    return {
        "queries": len(rows),
        "no_results": sum(row["documents_returned"] == 0 for row in rows),
        "queries_with_hit_at_k": sum(row["recall_at_k"] > 0 for row in rows),
        "hit_at_1": mean(row["hit_at_1"] for row in rows),
        "precision_at_k": mean(row["precision_at_k"] for row in rows),
        "recall_at_k": mean(row["recall_at_k"] for row in rows),
        "mrr_at_k": mean(row["reciprocal_rank"] for row in rows),
        "p50_search_ms": median(latency),
        "p95_search_ms": latency[math.ceil(len(latency) * 0.95) - 1],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--limit", type=int, default=3, choices=range(1, 5))
    parser.add_argument("--output", type=Path, default=Path("docs/experiments/results/lab4"))
    args = parser.parse_args()
    retriever = PolicyFixtureRetriever(args.corpus)
    rows = [measure(retriever, row, args.limit) for row in load_records(args.dataset)]
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "search.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    metadata = {
        "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
        "corpus_sha256": hashlib.sha256(args.corpus.read_bytes()).hexdigest(),
        "limit": args.limit,
        "llm_calls": 0,
        "all": summarize(rows),
        "by_input_type": {
            kind: summarize([row for row in rows if row["input_type"] == kind])
            for kind in sorted({row["input_type"] for row in rows})
        },
    }
    (args.output / "search.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(metadata["all"], indent=2))


if __name__ == "__main__":
    main()
