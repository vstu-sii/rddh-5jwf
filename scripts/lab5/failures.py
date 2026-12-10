"""Stop dependencies on isolated staging, assert outcomes, always restore services."""

import argparse
import json
import time
import uuid
from pathlib import Path

import httpx

from scripts.lab5.common import ROOT, Environment, arguments, now, save
from scripts.smoke_prototype import synthetic_pdf


def run(args):
    env = Environment(args.env_file, args.project)
    env.ready()
    fixture = env.seed(1)
    user = fixture["employees"][0]
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    results = []

    def event(phase, case):
        with (output / "fault-events.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps({"at": now(), "phase": phase, "case": case}) + "\n")

    with httpx.Client(
        base_url=env.url, timeout=20, headers={"Authorization": "Bearer " + user["token"]}
    ) as client:

        def recognized():
            data = synthetic_pdf(f"Skyeng {uuid.uuid4().hex}\nEnglish 100.00\nTotal: 100.00")
            response = client.post(
                "/api/expenses", files={"file": ("fault.pdf", data, "application/pdf")}
            )
            assert response.status_code == 202, response.status_code
            expense_id = response.json()["id"]
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                detail = client.get(f"/api/expenses/{expense_id}")
                detail.raise_for_status()
                if detail.json()["status"] == "recognized":
                    return detail.json()
                time.sleep(0.2)
            raise AssertionError("Receipt did not complete with a manual-review result")

        baseline = recognized()
        assert baseline["runs"][0]["degraded"]
        original = client.get(f"/api/expenses/{baseline['id']}/file").content
        for service in (
            "expense_db",
            "expense_store",
            "task_queue",
            "llm_adapter",
            "receipt_files",
        ):
            event("start", service)
            started = time.monotonic()
            result = {"case": service, "started_at": now()}
            try:
                env.compose("stop", service)
                if service in ("expense_db", "expense_store"):
                    response = client.get("/api/expenses")
                    assert response.status_code == 503, response.status_code
                    if service == "expense_db":
                        assert response.headers["Retry-After"] == "3"
                    write = client.post(
                        "/api/expenses/no-receipt",
                        json={
                            "amount_kopecks": 100,
                            "purchased_at": "2035-01-01",
                            "employee_comment": "Must not write while storage is unavailable",
                        },
                    )
                    assert write.status_code == 503
                    assert client.get("/health/ready").status_code == 503
                    result.update(read_http=503, write_http=503, readiness_http=503)
                elif service == "receipt_files":
                    response = client.get(f"/api/expenses/{baseline['id']}/file")
                    assert response.status_code == 503, response.status_code
                    assert client.get("/health/ready").status_code == 503
                    result.update(file_http=503, readiness_http=503)
                else:
                    detail = recognized()
                    assert detail["needs_review"] and detail["runs"][0]["degraded"]
                    assert detail["runs"][0]["error"] or detail["review_reason"]
                    result.update(
                        upload_http=202,
                        terminal_status="recognized",
                        needs_review=True,
                        degraded=True,
                        durable_outbox_completed=service == "task_queue",
                    )
                assert client.get("/health").status_code == 200
                result["liveness_http"] = 200
                result["outage_assertions_seconds"] = time.monotonic() - started
            finally:
                restoring = time.monotonic()
                env.compose("start", service)
                env.ready()
                result["recovery_to_readiness_seconds"] = time.monotonic() - restoring
                # S3 head_bucket may become ready before SeaweedFS volume discovery finishes.
                # Judge recovery by the actual saved object's bytes, not only a green healthcheck.
                deadline = time.monotonic() + 45
                while True:
                    restored = client.get(f"/api/expenses/{baseline['id']}/file")
                    if restored.status_code == 200 and restored.content == original:
                        break
                    assert restored.status_code in (200, 503), restored.status_code
                    assert time.monotonic() < deadline, "Original object did not recover"
                    time.sleep(0.5)
                result["recovery_to_original_seconds"] = time.monotonic() - restoring
                event("end", service)
            assert client.get(f"/api/expenses/{baseline['id']}/file").content == original
            assert client.get(f"/api/expenses/{baseline['id']}").json()["id"] == baseline["id"]
            result["original_and_expense_preserved"] = True
            results.append(result)
            print(json.dumps(result), flush=True)

        event("start", "model_timeout")
        fault_command = ["-f", str(ROOT / "compose.testing.yml"), "--profile", "faults"]
        started = time.monotonic()
        try:
            env.compose(*fault_command, "up", "-d", "--no-deps", "llm_adapter", "model_fault")
            env.internal_ready("llm_adapter")
            before = env.inside("""
import httpx,json
print(json.dumps(httpx.get('http://model_fault:8080/stats').json()))
""")
            response = env.internal(
                "llm_adapter",
                "/categorize",
                {
                    "expense_id": baseline["id"],
                    "user_id": user["id"],
                    "company_id": fixture["company_id"],
                    "merchant_raw": "Skyeng",
                    "document_text": "English course",
                    "categories": ["English"],
                },
            )
            assert response["status"] == 200
            body = response["body"]
            assert body["degraded"] and body["needs_review"]
            assert "model_timeout" in str(body["reasons"])
            after = env.inside("""
import httpx,json
print(json.dumps(httpx.get('http://model_fault:8080/stats').json()))
""")
            assert after["calls"] - before["calls"] == 2
            results.append(
                {
                    "case": "model_timeout",
                    "response_http": 200,
                    "provider_attempts": 2,
                    "timeout_seconds_per_attempt": 1,
                    "degraded": True,
                    "needs_review": True,
                    "measured_seconds_including_recreate": time.monotonic() - started,
                }
            )
        finally:
            env.compose("up", "-d", "--no-deps", "llm_adapter")
            env.internal_ready("llm_adapter")
            env.compose(*fault_command, "stop", "model_fault")
            env.ready()
            event("end", "model_timeout")
        for service in ("expense_db", "expense_store"):
            assert client.get("/api/expenses").status_code == 200
        result = {
            "environment": "isolated-local-staging",
            "cases": results,
            "all_passed": True,
            "ended_at": now(),
            "note": (
                "Real dependencies stopped/restarted; synthetic slow HTTP server tests timeout, "
                "not model quality"
            ),
        }
        save(output / "failures.json", result)


if __name__ == "__main__":
    parser = arguments(argparse.ArgumentParser(description=__doc__))
    parser.add_argument("--output", default="reports/lab5")
    run(parser.parse_args())
