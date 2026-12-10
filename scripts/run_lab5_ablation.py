"""Run paired prompt, cache and retrieval ablations on all synthetic expenses."""

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from ml.models.baseline import Category
from scripts.lab4_policy_search import PolicyFixtureRetriever
from scripts.run_lab4_ab import DATASET, build_pipeline, load_cases, run_case, summarize

CORPUS = Path("docs/experiments/fixtures/lab4-policy-corpus.jsonl")
CONDITIONS = {
    "v1": ("v1", False, False, 1),
    "v2": ("v2", False, False, 1),
    "compact": ("compact", False, False, 2),
    "compact-cache": ("compact", True, False, 2),
    "v2-retrieval": ("v2", False, True, 1),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--weights-sha256", required=True)
    args = parser.parse_args()

    cases = load_cases(DATASET)
    labels = defaultdict(set)
    for row in cases:
        labels[row["meta"]["company_id"]].add(row["reference"]["category"])
    categories = {key: [Category(name) for name in sorted(names)] for key, names in labels.items()}
    report = {
        "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
        "retrieval_corpus_sha256": hashlib.sha256(CORPUS.read_bytes()).hexdigest(),
        "runtime": args.runtime,
        "weights_sha256": args.weights_sha256,
        "variants": {},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for name, (prompt, cache, retrieval, passes) in CONDITIONS.items():
        retriever = PolicyFixtureRetriever(CORPUS) if retrieval else None
        pipeline = build_pipeline(prompt, retriever=retriever)
        if not cache:
            pipeline.answer_cache = None
        rows = []
        for repeat in range(1, passes + 1):
            for row in cases:
                rows.append(
                    {
                        "pass": repeat,
                        **run_case(pipeline, row, categories[row["meta"]["company_id"]]),
                    }
                )
            print(f"{name} pass {repeat}: {len(cases)} cases", flush=True)
        pipeline.tracer.flush()
        if not any(row["input_tokens"] is not None for row in rows):
            raise RuntimeError(f"{name}: the model returned no usage")
        report["model"] = pipeline.llm.model
        report["variants"][name] = {
            "prompt_version": pipeline.config.prompt_version,
            "cache": cache,
            "retrieval": retrieval,
            "passes": {
                repeat: summarize([row for row in rows if row["pass"] == repeat])
                for repeat in range(1, passes + 1)
            },
            "cases": rows,
        }
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")


if __name__ == "__main__":
    main()
