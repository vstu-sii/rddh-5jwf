import json
from dataclasses import replace

from ml.models.answer_cache import AnswerCache
from ml.models.baseline import BaselineConfig, BaselinePipeline, Category, ExpenseInput
from ml.prompts_v2 import COMPACT_VERSION, build_compact_messages


class CountingClient:
    provider = "test"
    model = "test"

    def __init__(self):
        self.calls = 0
        self.valid = True

    def complete(self, *, messages, max_tokens):
        self.calls += 1
        answer = {
            "merchant_canonical": "Test Shop",
            "category": "Supplies",
            "subcategory": None,
            "confidence": 0.95,
            "needs_review": False,
            "reason_code": "category_match",
            "explanation": "Office supplies",
        }
        return (json.dumps(answer) if self.valid else "{}"), {
            "input_tokens": 25,
            "output_tokens": 12,
        }


def test_compact_cache_deduplicates_within_tenant_and_policy():
    client = CountingClient()
    pipeline = BaselinePipeline(
        llm=client,
        message_builder=build_compact_messages,
        config=BaselineConfig(prompt_version=COMPACT_VERSION),
        answer_cache=AnswerCache(),
    )
    expense = ExpenseInput("e1", "company-a", "receipt_pdf", "Test Shop", policy_version="v1")
    categories = [Category("Supplies")]
    first = pipeline.run(expense=expense, categories=categories, correlation_id="first")
    repeated = pipeline.run(
        expense=replace(expense, expense_id="e2"), categories=categories, correlation_id="repeat"
    )
    assert client.calls == 1
    assert repeated.category == first.category == "Supplies"
    assert repeated.correlation_id == "repeat"
    assert repeated.metrics["answer"]["cache_hits"] == 1
    assert repeated.metrics["answer"]["input_tokens"] is None
    assert repeated.metrics["answer"]["estimated_cost"] == 0

    pipeline.run(expense=replace(expense, company_id="company-b"), categories=categories)
    pipeline.run(expense=replace(expense, policy_version="v2"), categories=categories)
    assert client.calls == 3


def test_failed_response_does_not_enter_cache():
    client = CountingClient()
    client.valid = False
    pipeline = BaselinePipeline(
        llm=client,
        config=BaselineConfig(schema_repair_retries=0),
        answer_cache=AnswerCache(),
    )
    expense = ExpenseInput("e1", "company-a", "receipt_pdf", "Test Shop")
    categories = [Category("Supplies")]
    assert pipeline.run(expense=expense, categories=categories).needs_review
    client.valid = True
    assert pipeline.run(expense=expense, categories=categories).category == "Supplies"
    assert client.calls == 2
