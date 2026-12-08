"""Воспроизводимая приёмка живого Compose: python scripts/smoke_prototype.py.

Создаёт синтетические заявки и реестр в тестируемой базе. Не удаляет данные.
LLM может быть недоступна: деградация должна завершаться ручной проверкой.
"""

import argparse
import json
import os
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

import httpx


def synthetic_pdf(text):
    lines = text.splitlines()
    stream = (
        "BT /F1 14 Tf 40 750 Td " + " ".join(f"({line}) Tj 0 -25 Td" for line in lines) + " ET"
    ).encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    data = b"%PDF-1.4\n"
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode()
    data += b"".join(f"{offset:010} 00000 n \n".encode() for offset in offsets[1:])
    data += f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return data


def run(base_url):
    checks = []
    with httpx.Client(base_url=base_url, timeout=45) as client:

        def request(method, path, status=200, **kwargs):
            response = client.request(method, path, **kwargs)
            assert response.status_code == status, (
                method,
                path,
                response.status_code,
                response.text,
            )
            return response

        assert 'id="login-form"' in request("GET", "/").text
        request("GET", "/health/ready")
        request("GET", "/api/expenses", status=401)
        checks.append("UI, readiness, anonymous access denied")
        employee = request(
            "POST",
            "/api/login",
            json={
                "email": "employee@example.test",
                "password": os.getenv("EMPLOYEE_PASSWORD", "demo-password"),
            },
        ).json()
        client.headers["Authorization"] = "Bearer " + employee["token"]
        cats = request("GET", "/api/categories").json()
        request("GET", "/api/registries", status=403)
        request("POST", "/api/expenses", status=415, files={"file": ("fake.png", b"garbage")})
        request(
            "POST",
            "/api/expenses",
            status=413,
            files={"file": ("large.pdf", b"%PDF-" + b"x" * 5_242_880)},
        )
        checks.append("Role permissions, file signature and upload limit")

        case_id = uuid.uuid4().hex
        day = date(2030, 1, 1) + timedelta(days=int(case_id[:8], 16) % 20000)
        pdf = synthetic_pdf(f"Skyeng {case_id} - English course - {day:%d.%m.%Y} - Total: 1200.17")
        expense = request(
            "POST",
            "/api/expenses",
            status=202,
            files={"file": ("receipt.pdf", pdf, "application/pdf")},
        ).json()
        eid = expense["id"]
        request(
            "POST",
            "/api/expenses",
            status=409,
            files={"file": ("copy.pdf", pdf, "application/pdf")},
        )
        deadline = time.monotonic() + 120
        while True:
            detail = request("GET", f"/api/expenses/{eid}").json()
            if detail["status"] == "recognized":
                break
            assert time.monotonic() < deadline, "Worker did not finish within 120 seconds"
            time.sleep(1)
        assert len(detail["runs"]) == 1
        assert detail["amount_kopecks"] == 120017
        assert request("GET", f"/api/expenses/{eid}/file").content == pdf
        checks.append(
            "Upload → queue → worker → model transport → DB; original preserved; duplicate rejected"
        )

        request(
            "POST",
            f"/api/expenses/{eid}/submit",
            json={
                "merchant_raw": "Skyeng",
                "amount_kopecks": 120017,
                "purchased_at": day.isoformat(),
                "category_id": cats[0]["id"],
                "employee_comment": "Synthetic acceptance test",
            },
        )
        request(
            "POST",
            f"/api/expenses/{eid}/decision",
            status=403,
            json={"status": "approved", "reason": "Cannot self approve"},
        )
        missing = request(
            "POST",
            "/api/expenses/no-receipt",
            status=201,
            json={
                "amount_kopecks": 999,
                "purchased_at": day.isoformat(),
                "employee_comment": "Synthetic missing receipt",
            },
        ).json()
        accountant = request(
            "POST",
            "/api/login",
            json={
                "email": "accountant@example.test",
                "password": os.getenv("ACCOUNTANT_PASSWORD", "demo-password"),
            },
        ).json()
        client.headers["Authorization"] = "Bearer " + accountant["token"]
        request(
            "POST",
            f"/api/expenses/{missing['id']}/decision",
            status=409,
            json={"status": "approved", "reason": "No document"},
        )
        request(
            "POST",
            f"/api/expenses/{eid}/decision",
            status=422,
            json={"status": "rejected", "reason": ""},
        )
        request(
            "POST",
            f"/api/expenses/{eid}/decision",
            json={"status": "approved", "reason": "Original receipt checked"},
        )
        request(
            "POST",
            f"/api/expenses/{eid}/decision",
            status=409,
            json={"status": "approved", "reason": "Repeated decision"},
        )
        period = {"period_start": day.isoformat(), "period_end": day.isoformat()}
        reg = request("POST", "/api/registries", status=201, json=period).json()
        assert reg["total_kopecks"] == 120017
        detail_reg = request("GET", f"/api/registries/{reg['id']}").json()
        assert len(detail_reg["items"]) == 2
        assert sum(i["amount_kopecks"] for i in detail_reg["items"] if i["included"]) == 120017
        request("POST", "/api/registries", status=409, json=period)
        assert "120017" in request("GET", f"/api/registries/{reg['id']}/csv").text
        detail = request("GET", f"/api/expenses/{eid}").json()
        assert detail["status"] == "in_registry"
        assert [h["to_status"] for h in detail["history"]][-2:] == ["approved", "in_registry"]
        checks.append(
            "Employee confirmation → accountant approval → exact registry total, exclusions and CSV"
        )
        return {
            "expense_id": eid,
            "registry_id": reg["id"],
            "checks": checks,
            "recognition": {
                k: detail["runs"][0][k]
                for k in ("degraded", "t_total_ms", "tokens_in", "tokens_out", "llm_model")
            },
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--report", type=Path, default=Path("reports/prototype-smoke.json"))
    args = parser.parse_args()
    result = run(args.url)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
