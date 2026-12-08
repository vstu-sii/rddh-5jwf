import json

import pytest

from ml.models.baseline import BaselinePipeline, Category, ExpenseInput, ProviderError
from ml.tracing.langfuse_tracer import LLMTraceRecorder


def test_pipeline_traces_provider_and_schema_retries(monkeypatch: pytest.MonkeyPatch):
    class Client:
        provider = "local"
        model = "test-model"

        def complete(self, **kwargs):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

    replies = iter(
        [
            ProviderError("provider failure", retryable=True, status_code=503),
            ("invalid JSON", {"input_tokens": 20, "output_tokens": 2}),
            (
                json.dumps(
                    {
                        "merchant_canonical": "Merchant",
                        "category": "Training",
                        "subcategory": None,
                        "confidence": 0.9,
                        "needs_review": False,
                        "reason_code": "category_match",
                        "explanation": "Matched.",
                    }
                ),
                {"input_tokens": 30, "output_tokens": 10},
            ),
        ]
    )
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.setattr("ml.models.baseline.time.sleep", lambda _: None)
    events = []
    pipeline = BaselinePipeline(llm=Client(), tracer=LLMTraceRecorder(sink=events.append))
    result = pipeline.run(
        expense=ExpenseInput("expense", "company", "receipt_photo", "Merchant"),
        categories=[Category(name="Training")],
        correlation_id="request-123",
    )

    assert result.correlation_id == "request-123"
    assert result.category == "Training"
    assert result.metrics["answer"]["input_tokens"] == 50
    assert [event["attempt"] for event in events] == [1, 2, 3]
    assert [event["error_type"] for event in events] == [
        "ProviderError",
        "OutputContractError",
        None,
    ]
    assert [event["http_status"] for event in events] == [503, None, None]
    assert [event["output_tokens"] for event in events] == [None, 2, 10]
    assert all(event["correlation_id"] == result.correlation_id for event in events)
    assert all(event["latency_ms"] >= 0 for event in events)
    assert "Merchant" not in json.dumps(events)
