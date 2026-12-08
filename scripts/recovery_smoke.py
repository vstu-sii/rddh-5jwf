"""Проверяет durable outbox без Redis и сохранность после перезапуска store.

Запускайте только на локальном/CI Compose проекта: на время останавливает Redis.
Данные не удаляет; в finally включает очередь обратно.
"""

import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import httpx
from smoke_prototype import synthetic_pdf


def compose(*args):
    subprocess.run(["docker", "compose", *args], check=True, capture_output=True)


def run():
    with httpx.Client(base_url="http://localhost:8000", timeout=40) as client:
        login = client.post(
            "/api/login",
            json={
                "email": "employee@example.test",
                "password": os.getenv("EMPLOYEE_PASSWORD", "demo-password"),
            },
        )
        login.raise_for_status()
        client.headers["Authorization"] = "Bearer " + login.json()["token"]
        data = synthetic_pdf(f"Recovery {uuid.uuid4().hex}\n08.12.2026\nTotal: 333.17")
        try:
            compose("stop", "task_queue")
            response = client.post("/api/expenses", files={"file": ("receipt.pdf", data)})
            assert response.status_code == 202, response.text
            eid = response.json()["id"]
            deadline = time.monotonic() + 120
            while True:
                response = client.get(f"/api/expenses/{eid}")
                response.raise_for_status()
                if response.json()["status"] == "recognized":
                    break
                assert time.monotonic() < deadline, "Durable outbox did not recover task"
                time.sleep(1)
        finally:
            compose("start", "task_queue")
        compose("exec", "-T", "expense_store", "python", "-m", "backend.migrate")
        compose("restart", "expense_store")
        deadline = time.monotonic() + 60
        while True:
            response = client.get(f"/api/expenses/{eid}")
            if response.status_code == 200:
                break
            assert time.monotonic() < deadline, "Store did not recover"
            time.sleep(1)
        detail = response.json()
        assert detail["amount_kopecks"] == 33317
        assert len(detail["runs"]) == 1
        assert client.get(f"/api/expenses/{eid}/file").content == data
        result = {
            "expense_id": eid,
            "redis_outage_recovered": True,
            "store_restart_preserved_original": True,
            "recognition_runs": 1,
        }
        Path("reports/recovery.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result))


if __name__ == "__main__":
    run()
