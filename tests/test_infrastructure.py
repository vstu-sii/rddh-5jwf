import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import llm_adapter
from backend.guards.policy import assert_no_payment_fields, require_role
from backend.observability import JsonFormatter
from scripts import check_release_ci, deploy


@pytest.mark.parametrize(
    "mode", ["quota_denied", "ledger_down", "settle_down", "authority", "unknown_usage"]
)
def test_budget_fail_closed_and_no_model_authority(monkeypatch, mode):
    original = httpx.AsyncClient
    provider_calls = []
    settlements = []
    reservations = []

    def handler(request):
        data = json.loads(request.content)
        if request.url.path == "/limits/reserve":
            reservations.append(data["tokens"])
            if mode == "ledger_down":
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={
                    "allowed": mode != "quota_denied",
                    "reason": "daily_tokens",
                    "reservation_id": "test-id",
                },
            )
        if request.url.path.endswith("/settle"):
            settlements.append(data["actual_tokens"])
            return httpx.Response(503 if mode == "settle_down" else 200, json={"status": "settled"})
        provider_calls.append(request)
        payload = {
            "merchant_canonical": "Skyeng",
            "category": "English",
            "confidence": 0.95,
            "needs_review": False,
        }
        if mode == "authority":
            payload["status"] = "approved"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(payload)}}],
                "usage": {}
                if mode == "unknown_usage"
                else {"prompt_tokens": 20, "completion_tokens": 10},
            },
        )

    monkeypatch.setattr(
        llm_adapter.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    response = TestClient(llm_adapter.app).post(
        "/categorize",
        headers={"X-Service-Token": "local-internal-change-me"},
        json={
            "merchant_raw": "Skyeng",
            "document_text": "English course",
            "categories": ["English"],
            "expense_id": 1,
            "user_id": 1,
            "company_id": 1,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert all(value >= 150 for value in reservations)
    if mode in ("quota_denied", "ledger_down"):
        assert not provider_calls
    else:
        assert len(provider_calls) == 1
        assert settlements == ([None] if mode == "unknown_usage" else [30])
    if mode != "unknown_usage":
        assert result["needs_review"] and result["degraded"]
    assert "status" not in result


def test_guard_blocks_application_owned_fields_and_wrong_role():
    assert not assert_no_payment_fields({"category": "English", "amount_kopecks": 1})
    assert assert_no_payment_fields({"category": "English"})
    with pytest.raises(HTTPException) as error:
        require_role({"id": 1, "role": "employee"}, "accountant", "approve")
    assert error.value.status_code == 403


def test_json_log_does_not_include_exception_contents():
    secret = "sensitive-value-in-exception"
    try:
        raise ValueError(secret)
    except ValueError:
        import sys

        record = logging.LogRecord(
            "service", logging.ERROR, "module", 1, "Request failed", (), sys.exc_info()
        )
    payload = JsonFormatter().format(record)
    assert secret not in payload
    assert json.loads(payload)["exception_type"] == "ValueError"


def test_failed_candidate_restores_previous_release_without_advancing_state(tmp_path, monkeypatch):
    state = tmp_path / "staging.json"
    previous = {"release": "a"}
    state.write_text(json.dumps({"history": [previous]}))
    calls = []

    def apply(manifest, wait_timeout):
        calls.append(manifest["release"])
        if manifest["release"] == "b":
            raise RuntimeError("Candidate unhealthy")

    monkeypatch.setattr(deploy, "apply", apply)
    args = SimpleNamespace(
        state_dir=str(tmp_path),
        environment="staging",
        action="deploy",
        release="b",
        app_image="rddh-app:b",
        ocr_image="rddh-ocr:b",
        env_file=".env.staging",
        project=None,
        wait_timeout=2,
    )
    with pytest.raises(RuntimeError):
        deploy.run(args)
    assert calls == ["b", "a"]
    assert json.loads(state.read_text())["history"] == [previous]
    assert not (tmp_path / "deployment.lock").exists()


def test_deployment_lock_serializes_mutations(tmp_path):
    with deploy.deployment_lock(tmp_path):
        with pytest.raises(FileExistsError), deploy.deployment_lock(tmp_path):
            pass
        assert (tmp_path / "deployment.lock").exists()
    assert not (tmp_path / "deployment.lock").exists()


@pytest.mark.parametrize("mode", ["success", "failed_ci", "superseded", "fork_only"])
def test_release_gate_requires_both_exact_main_checks(monkeypatch, mode):
    revision = "a" * 40
    monkeypatch.setenv("GH_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/repo")
    monkeypatch.setattr(check_release_ci.time, "sleep", lambda _: None)
    requests = []

    class Response:
        def __init__(self, data):
            self.data = json.dumps(data).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return self.data

    def open_url(request, timeout):
        requests.append(request.full_url)
        if "/branches/main" in request.full_url:
            return Response({"commit": {"sha": "b" * 40 if mode == "superseded" else revision}})
        return Response(
            {
                "workflow_runs": [
                    {
                        "head_sha": revision,
                        "head_branch": "feature" if mode == "fork_only" else "main",
                        "conclusion": "failure"
                        if mode == "failed_ci" and "ci.yml" in request.full_url
                        else "success",
                    }
                ]
            }
        )

    monkeypatch.setattr(check_release_ci.urllib.request, "urlopen", open_url)
    if mode == "success":
        check_release_ci.check(revision)
        assert any("ci.yml/runs" in url for url in requests)
        assert any("infrastructure.yml/runs" in url for url in requests)
    else:
        with pytest.raises(RuntimeError):
            check_release_ci.check(revision)
