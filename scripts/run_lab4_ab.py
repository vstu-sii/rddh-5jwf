"""Run prompt comparisons on the synthetic expense golden set."""

import argparse
import csv
import hashlib
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from ml.models.answer_cache import AnswerCache
from ml.models.baseline import (
    BaselineConfig,
    BaselinePipeline,
    Category,
    ExpenseInput,
)
from ml.prompts_v2 import COMPACT_VERSION, VERSION, build_compact_messages, build_v2_messages
from scripts.lab4_policy_search import PolicyFixtureRetriever

DATASET = Path("docs/quality/golden-dataset/v1.jsonl")
VARIANTS = ("v1", "v2", "compact")


def expand_batch(row):
    inp = row["input"]
    documents = re.findall(
        r"^файл (\d+) \((фото|PDF)[^)]*\):[ 	]*(.*)$",
        inp.get("ocr_text") or "",
        flags=re.MULTILINE,
    )
    items = inp.get("items") or []
    merchants = (row["reference"].get("merchant_canonical") or "").split(" + ")
    if (
        sorted(kind for _, kind, _ in documents) != ["PDF", "фото"]
        or len(items) != len(documents)
        or len(merchants) != len(documents)
    ):
        raise ValueError(f"{row['id']}: нужна разметка двух файлов, фото и PDF")

    for index, ((number, kind, description), item, merchant) in enumerate(
        zip(documents, items, merchants, strict=True), start=1
    ):
        if int(number) != index or not item["name"].endswith(f"({kind})"):
            raise ValueError(f"{row['id']}: порядок файлов не совпадает с разметкой")
        is_photo = kind == "фото"
        text = description if is_photo else (inp.get("pdf_text") or "")
        yield {
            **row,
            "id": f"{row['id']}-{'photo' if is_photo else 'pdf'}",
            "batch_id": row["id"],
            "input": {
                "type": "receipt_photo" if is_photo else "receipt_pdf",
                "ocr_text" if is_photo else "pdf_text": text,
                "merchant_raw": (
                    description.partition(",")[0] if is_photo else text.splitlines()[0]
                )
                if text.strip()
                else None,
            },
            "reference": {
                "category": item["category"],
                "merchant_canonical": merchant if merchant != "нечитаемо" else None,
            },
            "meta": {**row["meta"], "capture_condition": "not_applicable", "edge_case": "none"},
        }


def load_records(path):
    records = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    if not records or any(not row["source"].startswith("synthetic_") for row in records):
        raise ValueError("The committed experiment accepts only synthetic evaluation records.")
    return records


def load_cases(path):
    return [
        case
        for row in load_records(path)
        for case in (expand_batch(row) if row["input"]["type"] == "mixed_batch" else (row,))
    ]


def expense_from_case(row):
    inp, meta = row["input"], row["meta"]
    raw_text = {
        "receipt_photo": inp.get("ocr_text") or "",
        "receipt_pdf": inp.get("pdf_text") or "",
        "mixed_batch": "\n".join(filter(None, (inp.get("ocr_text"), inp.get("pdf_text")))),
    }[inp["type"]]
    condition = meta.get("capture_condition")
    return ExpenseInput(
        expense_id=row["id"],
        company_id=str(meta["company_id"]),
        input_type=inp["type"],
        merchant_raw=inp.get("merchant_raw") or None,
        item_descriptions=(raw_text[:4000],) if raw_text.strip() else (),
        extraction_status="complete" if raw_text.strip() else "partial",
        extraction_flags=(
            (f"capture_condition:{condition}",)
            if condition not in {None, "clear", "not_applicable"}
            else ()
        ),
        policy_version=str(meta.get("policy_version", "golden-eval")),
        is_mixed_basket=meta.get("edge_case") == "mixed_receipt",
        has_receipt=meta.get("edge_case") != "no_receipt",
    )


def run_case(pipeline, row, categories):
    expense = expense_from_case(row)
    ref = row["reference"]
    result = pipeline.run(expense=expense, categories=categories)
    metrics = result.metrics["answer"]
    failed = result.reason_code == "other" and result.confidence == 0 and result.needs_review
    return {
        "case_id": row["id"],
        "company_id": expense.company_id,
        "input_type": expense.input_type,
        "prompt_version": result.prompt_version,
        "expected_category": ref["category"],
        "category": result.category,
        "category_match": not failed and result.category == ref["category"],
        "expected_merchant": ref["merchant_canonical"],
        "merchant": result.merchant_canonical,
        "merchant_match": (
            not failed and result.merchant_canonical == ref["merchant_canonical"]
            if ref["merchant_canonical"] is not None
            else None
        ),
        "review": result.needs_review,
        "failure": failed,
        "reason_code": result.reason_code,
        **metrics,
        **{f"search_{key}": value for key, value in result.metrics["search"].items()},
    }


def build_pipeline(variant, retriever=None, search_limit=3):
    config = BaselineConfig(
        max_retries=0, retrieval_enabled=retriever is not None, retrieval_limit=search_limit
    )
    if variant == "v1":
        return BaselinePipeline(config=config, retriever=retriever)
    if variant == "compact":
        config.prompt_version = COMPACT_VERSION
        return BaselinePipeline(
            config=config,
            retriever=retriever,
            message_builder=build_compact_messages,
            answer_cache=AnswerCache(),
        )
    config.prompt_version = VERSION
    return BaselinePipeline(config=config, retriever=retriever, message_builder=build_v2_messages)


def summarize(rows):
    result = {}
    for segment in ("all", "receipt_photo", "receipt_pdf"):
        subset = [r for r in rows if segment == "all" or r["input_type"] == segment]
        latency = sorted(r["latency_ms"] for r in subset)
        result[segment] = {
            "n": len(subset),
            "failures": sum(r["failure"] for r in subset),
            "category_matches": sum(r["category_match"] for r in subset),
            "merchant_matches": sum(r["merchant_match"] is True for r in subset),
            "merchant_n": sum(r["merchant_match"] is not None for r in subset),
            "review": sum(r["review"] for r in subset),
            "calls": sum(r["calls"] for r in subset),
            "cache_hits": sum(r["cache_hits"] for r in subset),
            "retries": sum(r["retries"] for r in subset),
            "attempt_errors": sum(r["errors"] for r in subset),
            "input_tokens": sum(r["input_tokens"] or 0 for r in subset),
            "output_tokens": sum(r["output_tokens"] or 0 for r in subset),
            "rows_with_usage": sum(
                r["input_tokens"] is not None and r["output_tokens"] is not None for r in subset
            ),
            "p95_ms": latency[math.ceil(len(latency) * 0.95) - 1] if latency else None,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--output", type=Path, default=Path("docs/experiments/results/lab4"))
    parser.add_argument("--variants", nargs="+", choices=VARIANTS, default=("v1", "v2"))
    parser.add_argument("--passes", type=int, default=1)
    parser.add_argument("--runtime", default="unspecified")
    parser.add_argument("--policy-corpus", type=Path)
    parser.add_argument("--search-limit", type=int, default=3, choices=range(1, 5))
    args = parser.parse_args()
    if args.passes < 1:
        parser.error("--passes must be positive")
    cases = load_cases(args.dataset)
    labels = defaultdict(set)
    for row in cases:
        labels[str(row["meta"]["company_id"])].add(row["reference"]["category"])
    allowed = {key: [Category(name) for name in sorted(names)] for key, names in labels.items()}
    retriever = PolicyFixtureRetriever(args.policy_corpus) if args.policy_corpus else None
    args.output.mkdir(parents=True, exist_ok=True)
    for variant in args.variants:
        pipeline = build_pipeline(variant, retriever=retriever, search_limit=args.search_limit)
        rows = []
        for repeat in range(1, args.passes + 1):
            for index, row in enumerate(cases, 1):
                rows.append(
                    {
                        "pass": repeat,
                        **run_case(pipeline, row, allowed[str(row["meta"]["company_id"])]),
                    }
                )
                if index % 10 == 0 or index == len(cases):
                    print(f"{variant} pass {repeat}: {index}/{len(cases)}", flush=True)
        pipeline.tracer.flush()
        if not any(row["input_tokens"] is not None for row in rows):
            raise RuntimeError(
                "The model returned no usage. Check the endpoint and model settings."
            )
        artifact = f"{variant}-with-search" if retriever is not None else variant
        with (args.output / f"{artifact}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        metadata = {
            "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
            "runtime": args.runtime,
            "model": pipeline.llm.model,
            "response_format": "json_object",
            "prompt_version": pipeline.config.prompt_version,
            "max_output_tokens": pipeline.config.max_output_tokens,
            "max_retries": pipeline.config.max_retries,
            "schema_repair_retries": pipeline.config.schema_repair_retries,
            "segments": summarize(rows),
            "passes": {
                repeat: summarize([row for row in rows if row["pass"] == repeat])
                for repeat in range(1, args.passes + 1)
            },
        }
        if args.policy_corpus:
            metadata["search"] = {
                "corpus_sha256": hashlib.sha256(args.policy_corpus.read_bytes()).hexdigest(),
                "limit": args.search_limit,
                "calls": sum(row["search_calls"] for row in rows),
                "errors": sum(row["search_errors"] for row in rows),
                "documents_returned": sum(row["search_documents_returned"] for row in rows),
            }
        (args.output / f"{artifact}.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
