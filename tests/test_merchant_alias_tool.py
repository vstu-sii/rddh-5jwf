import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from backend.routers.ai import AuthContext, create_ai_app
from ml.models.baseline import BaselineConfig, BaselinePipeline
from ml.tools.merchant_alias import NAME, SCOPE, AliasResult, MerchantAliasTool


@pytest.mark.parametrize(
    ("scopes", "argument", "slow_lookup", "status", "model_calls", "lookup_calls"),
    [
        ({SCOPE}, "  TEST   SHOP ", False, "found", 1, 1),
        ({SCOPE}, "another shop", False, "invalid_call", 1, 0),
        (set(), "test shop", False, "forbidden", 0, 0),
        ({SCOPE}, "test shop", True, "lookup_timeout", 1, 1),
    ],
)
def test_model_tool_checks_authority_and_bounds_lookup(
    scopes, argument, slow_lookup, status, model_calls, lookup_calls
):
    model_requests = []
    store_requests = []

    def model(request):
        body = json.loads(request.content)
        model_requests.append(body)
        assert "company-a" not in request.content.decode()
        assert body["tools"][0]["function"]["name"] == NAME
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "function": {
                                        "name": NAME,
                                        "arguments": json.dumps({"alias": argument}),
                                    },
                                }
                            ]
                        }
                    }
                ]
            },
        )

    async def lookup(company, policy, alias):
        store_requests.append((company, policy, alias))
        if slow_lookup:
            await asyncio.sleep(1)
        return "Test Shop"

    async def run():
        async with httpx.AsyncClient(
            base_url="http://model/v1/", transport=httpx.MockTransport(model)
        ) as client:
            tool = MerchantAliasTool(client, "local-model", lookup, lookup_timeout_s=0.01)
            return await tool.resolve(
                company_id="company-a",
                policy_version="policy-1",
                scopes=frozenset(scopes),
                merchant_raw="test shop",
            )

    result = asyncio.run(run())
    assert result.status == status
    assert result.merchant_canonical == ("Test Shop" if status == "found" else None)
    assert len(model_requests) == model_calls
    assert store_requests == [("company-a", "policy-1", "test shop")] * lookup_calls


@pytest.mark.parametrize("status", ["found", "lookup_timeout"])
def test_ai_api_feeds_tool_result_to_model_or_falls_back(status):
    names = []

    class Categorizer:
        provider = "local"
        model = "test-model"

        def complete(self, *, messages, max_tokens):
            del max_tokens
            payload = json.loads(messages[1]["content"].rsplit("\n", 1)[-1])
            names.append(payload.get("verified_merchant_alias"))
            return json.dumps(
                {
                    "merchant_canonical": names[-1],
                    "category": "Supplies",
                    "subcategory": None,
                    "confidence": 0.95,
                    "needs_review": False,
                    "reason_code": "category_match",
                    "explanation": "Office supplies",
                }
            ), {}

    class Tool:
        async def resolve(self, **kwargs):
            assert kwargs["company_id"] == "company-a"
            return AliasResult(status, "Test Shop" if status == "found" else None)

    service = create_ai_app(
        pipeline=BaselinePipeline(llm=Categorizer(), config=BaselineConfig(max_retries=0)),
        authenticator=lambda _: AuthContext("company-a", frozenset({"ai:categorize", SCOPE})),
        model_readiness=lambda: True,
        merchant_alias_tool=Tool(),
    )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=service), base_url="http://test"
        ) as client:
            response = await client.post(
                "/v1/ai/categorize",
                headers={"Authorization": "Bearer test"},
                json={
                    "request_id": str(uuid4()),
                    "expense_id": "expense",
                    "policy_version": "policy-1",
                    "merchant": {"raw": "test shop", "source": "ocr"},
                    "items": [{"description": "Office supplies"}],
                    "context": {
                        "input_type": "receipt_pdf",
                        "extraction_status": "complete",
                        "quality_flags": [],
                    },
                    "allowed_categories": [
                        {
                            "id": "supplies",
                            "name": "Supplies",
                            "description": "",
                            "subcategories": [],
                        }
                    ],
                },
            )
            assert response.status_code == 200, response.text

    asyncio.run(run())
    assert names == (["Test Shop"] if status == "found" else [None])
