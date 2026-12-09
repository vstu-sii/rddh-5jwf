import json
from unittest.mock import Mock

import pytest

from ml.models.baseline import BaselinePipeline, Category, ExpenseInput, ProviderError
from ml.tracing.langfuse_tracer import LLMTraceRecorder


@pytest.mark.parametrize("capture_content", [False, True])
def test_pipeline_traces_provider_and_schema_retries(
    monkeypatch: pytest.MonkeyPatch, capture_content: bool
):
    prompts = []

    class Client:
        provider = "local"
        model = "test-model"

        def complete(self, *, messages, max_tokens):
            prompts.append(messages)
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
    monkeypatch.setenv("LLM_TRACE_CAPTURE_CONTENT", "1" if capture_content else "0")
    monkeypatch.setattr("ml.models.baseline.time.sleep", lambda _: None)
    events = []
    tracer = LLMTraceRecorder(sink=events.append)
    langfuse = Mock()
    tracer.langfuse = langfuse
    pipeline = BaselinePipeline(llm=Client(), tracer=tracer)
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
    starts = langfuse.start_observation.call_args_list
    observation = langfuse.start_observation.return_value
    updates = observation.update.call_args_list
    assert len(starts) == len(updates) == observation.end.call_count == 3
    if capture_content:
        outputs = [event["output"] for event in events]
        assert outputs[:2] == [None, "invalid JSON"]
        assert json.loads(outputs[2])["category"] == "Training"
        assert [event["input"] for event in events] == prompts
        assert prompts[0] == prompts[1] != prompts[2]
        assert [call.kwargs["input"] for call in starts] == prompts
        assert [call.kwargs["output"] for call in updates] == outputs
    else:
        assert all({"input", "output"}.isdisjoint(event) for event in events)
        assert all("input" not in call.kwargs for call in starts)
        assert all("output" not in call.kwargs for call in updates)
