from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_root_serves_working_ui():
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert 'id="login-form"' in response.text


def test_api_requires_session():
    assert client.get("/api/expenses").status_code == 401


def test_health_returns_ok():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
