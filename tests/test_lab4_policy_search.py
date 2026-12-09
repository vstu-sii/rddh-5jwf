import json
from unittest.mock import Mock

from ml.models.baseline import Category
from scripts.lab4_policy_search import CORPUS, PolicyFixtureRetriever
from scripts.run_lab4_ab import DATASET, build_pipeline, load_records, run_case
from scripts.run_lab4_search import measure


def test_policy_search_filters_company_and_policy_version():
    retriever = PolicyFixtureRetriever(CORPUS)

    def search(company, version):
        return retriever.search(
            company_id=company, policy_version=version, query="языковая школа", limit=3
        )

    assert [doc.source_id for doc in search("company_02", "golden-eval")] == [
        "policy.company_02.education"
    ]
    assert [doc.version for doc in search("company_01", "golden-eval")] == ["golden-eval"]
    assert [doc.version for doc in search("company_01", "archive")] == ["archive"]
    assert search("unknown-company", "golden-eval") == []
    assert search("company_02", "archive") == []


def test_recall_uses_all_policy_labels_for_mixed_batch():
    retriever = PolicyFixtureRetriever(CORPUS)
    record = next(row for row in load_records(DATASET) if row["id"] == "gs-025")

    top_one = measure(retriever, record, limit=1)
    top_three = measure(retriever, record, limit=3)
    assert top_one["recall_at_k"] == 0.5
    assert top_three["recall_at_k"] == 1.0


def test_grounded_ab_sends_found_policy_and_reports_search_separately():
    pipeline = build_pipeline("v2", retriever=PolicyFixtureRetriever(CORPUS))
    record = load_records(DATASET)[0]
    category = record["reference"]["category"]
    output = {
        "merchant_canonical": None,
        "category": category,
        "subcategory": None,
        "confidence": 0.95,
        "needs_review": False,
        "reason_code": "category_match",
        "explanation": "Language course",
    }
    pipeline.llm = Mock(provider="test", model="test")
    pipeline.llm.complete.return_value = (json.dumps(output), {"input_tokens": 70})

    row = run_case(pipeline, record, [Category(category)])
    assert row["search_calls"] == row["calls"] == 1
    assert row["input_tokens"] == 70
    message = pipeline.llm.complete.call_args.kwargs["messages"][1]["content"]
    payload = json.loads(message.rsplit("\n", 1)[-1])
    assert payload["retrieved_context"][0]["source_id"] == "policy.company_01.education"
