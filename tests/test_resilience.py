import httpx
import psycopg
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from backend import main, store
from scripts.lab5.common import Environment, percentile
from scripts.lab5.reliability import overlaps_fault


@pytest.mark.parametrize("error", [psycopg.OperationalError, psycopg.InterfaceError])
def test_store_database_outage_is_retryable_and_does_not_expose_dsn(monkeypatch, error):
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused.invalid/unused")

    def unavailable(*args, **kwargs):
        raise error("sensitive-do-not-expose")

    monkeypatch.setattr(store.psycopg, "connect", unavailable)
    response = TestClient(store.app).get(
        "/health", headers={"X-Service-Token": "local-internal-change-me"}
    )
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "3"
    assert "sensitive" not in response.text


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_public_api_normalizes_dependency_5xx_without_retrying_mutations(monkeypatch, status):
    original = httpx.AsyncClient
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"detail": "private backend exception"})

    monkeypatch.setattr(
        main.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    response = TestClient(main.app).post(
        "/api/login", json={"email": "employee@example.test", "password": "secret"}
    )
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "3"
    assert "private" not in response.text
    assert len(calls) == 1


def test_fault_harness_refuses_other_projects():
    with pytest.raises(ValueError, match="isolated"):
        Environment(project="rddh-production")


def test_nearest_rank_tail_does_not_interpolate():
    assert percentile([1, 2, 3, 100], 0.95) == 100
    assert percentile([], 0.95) is None


def test_s3_temporary_error_is_a_safe_503(monkeypatch):
    from unittest.mock import Mock

    conn = Mock()
    storage = Mock()
    storage.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "InternalError", "Message": "private-s3-details"}}, "HeadBucket"
    )
    monkeypatch.setitem(store.app.dependency_overrides, store.connection, lambda: conn)
    monkeypatch.setattr(store, "s3", lambda: storage)
    response = TestClient(store.app).get(
        "/health", headers={"X-Service-Token": "local-internal-change-me"}
    )
    assert response.status_code == 503
    assert "private-s3-details" not in response.text


def test_request_finishing_after_planned_outage_still_overlaps_it():
    window = [("2026-12-10T10:00:00+00:00", "2026-12-10T10:00:10+00:00")]
    assert overlaps_fault({"at": "2026-12-10T10:00:11+00:00", "ms": 2000}, window)
    assert not overlaps_fault({"at": "2026-12-10T10:00:12+00:00", "ms": 500}, window)
