"""Интеграционные тесты критичных use-case (UC-01..UC-07).

Каждый тест привязан к сценарию интеграционного плана (I-0X из
docs/quality/test-plan.md §2) и к критичному UC из docs/use-cases.md.
Запускаются только при заданном DATABASE_URL (джоба `integration` в CI).
"""

import os

import psycopg
import pytest
from psycopg.rows import dict_row

from backend.security import service_headers

pytestmark = pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"),
    reason="DATABASE_URL не задан: интеграционные тесты требуют PostgreSQL",
)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
PNG_ALT = b"\x89PNG\r\n\x1a\n" + b"1" * 32
PDF = b"%PDF-1.4\n" + b"0" * 32

FISCAL = ("9282440300001234", "42", "1234567890")


def _expense_row(db, expense_id):
    with psycopg.connect(db, row_factory=dict_row) as conn:
        return conn.execute("SELECT * FROM expense WHERE id=%s", (expense_id,)).fetchone()


def _upload(client, user, payload, mime):
    # sha256-дедуп в store привязан к компании: шаблонные байты PNG/PDF в
    # разных тестах давали бы один и тот же хеш и 409. Уникальный хвост
    # делает каждый файл отдельным, не меняя магическую сигнатуру (mime).
    payload = payload + os.urandom(16)
    resp = client.post(
        "/expenses",
        files={"file": ("receipt", payload, mime)},
        headers=service_headers(user["id"]),
    )
    assert resp.status_code == 202, resp.text
    return resp.json()["id"]


def _claim(client):
    resp = client.post("/jobs/claim", headers=service_headers())
    assert resp.status_code == 200, resp.text
    return resp.json()


def _complete(client, job, category_id, needs_review=False, reasons=None, fiscal=None, items=None):
    body = {
        "accepted": True,
        "degraded": False,
        "category_id": category_id,
        "merchant_raw": "Skyeng",
        "merchant_canonical": "Skyeng",
        "amount_kopecks": 120000,
        "purchased_at": "2026-12-08",
        "confidence": 0.9,
        "needs_review": needs_review,
        "reasons": reasons or [],
        "file_id": job["file_id"],
        "source": "ocr",
        "llm_provider": "local",
        "llm_model": "qwen2.5:7b-instruct",
        "prompt_version": "delivery-categorize-v1",
        "tokens_in": 10,
        "tokens_out": 10,
        "t_classify_ms": 100,
        "t_total_ms": 200,
        "json_valid": True,
        "items": items or [],
    }
    if fiscal:
        body["fiscal_fn"], body["fiscal_fd"], body["fiscal_fp"] = fiscal
    resp = client.post(
        f"/jobs/{job['expense']['id']}/complete",
        json=body,
        headers=service_headers(),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _submit(client, user, expense_id, category_id, merchant="Skyeng", amount=120000):
    resp = client.post(
        f"/expenses/{expense_id}/submit",
        json={
            "merchant_raw": merchant,
            "amount_kopecks": amount,
            "purchased_at": "2026-12-08",
            "category_id": category_id,
            "employee_comment": "Командировка",
        },
        headers=service_headers(user["id"]),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_uc01_photo_upload_recognize_submit(client, employee, categories, db):
    """UC-01 / I-01: фото чека -> 202 -> распознавание -> подтверждение сотрудника."""
    expense_id = _upload(client, employee, PNG, "image/png")
    _complete(client, _claim(client), categories["english"]["id"])
    status = _submit(client, employee, expense_id, categories["english"]["id"])["status"]
    assert status == "submitted"
    assert _expense_row(db, expense_id)["status"] == "submitted"


def test_uc02_pdf_upload_recognize(client, employee, categories, db):
    """UC-02 / I-02: PDF-чек проходит тот же конвейер распознавания."""
    expense_id = _upload(client, employee, PDF, "application/pdf")
    _complete(client, _claim(client), categories["courses"]["id"])
    assert _expense_row(db, expense_id)["status"] == "recognized"


def test_uc04_mixed_receipt_partial_reimbursement(client, employee, accountant, categories, db):
    """UC-04 / I-09: смешанный чек -> бухгалтер частично компенсирует позиции."""
    expense_id = _upload(client, employee, PNG, "image/png")
    _complete(
        client,
        _claim(client),
        categories["other"]["id"],
        needs_review=True,
        reasons=["Смешанный чек"],
        items=[
            {"name": "Книга", "amount_kopecks": 50000},
            {"name": "Еда", "amount_kopecks": 70000},
        ],
    )
    assert _submit(client, employee, expense_id, categories["other"]["id"])["status"] == "in_review"

    with psycopg.connect(db, row_factory=dict_row) as conn:
        item = conn.execute(
            "SELECT id FROM expense_item WHERE expense_id=%s ORDER BY id LIMIT 1", (expense_id,)
        ).fetchone()

    resp = client.post(
        f"/expenses/{expense_id}/decision",
        json={
            "status": "approved",
            "reason": "Частичное возмещение",
            "included_item_ids": [item["id"]],
        },
        headers=service_headers(accountant["id"]),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"

    with psycopg.connect(db, row_factory=dict_row) as conn:
        flags = conn.execute(
            "SELECT is_reimbursable FROM expense_item "
            "WHERE expense_id=%s ORDER BY id",
            (expense_id,),
        ).fetchall()
    assert [f["is_reimbursable"] for f in flags] == [True, False]


def test_uc05_non_reimbursable_goes_to_review(client, employee, categories):
    """UC-05 / I-08: невозмещаемая категория -> подтверждение уходит в проверку."""
    expense_id = _upload(client, employee, PNG, "image/png")
    _complete(client, _claim(client), categories["massage"]["id"])
    status = _submit(client, employee, expense_id, categories["massage"]["id"])["status"]
    assert status == "in_review"


def test_uc06_duplicate_fiscal_is_rejected(client, employee, categories, db):
    """UC-06 / I-05: повторный чек с теми же ФН+ФД+ФП не создаёт второй расход."""
    first = _upload(client, employee, PNG, "image/png")
    _complete(client, _claim(client), categories["english"]["id"], fiscal=FISCAL)

    second = _upload(client, employee, PNG_ALT, "image/png")
    result = _complete(client, _claim(client), categories["english"]["id"], fiscal=FISCAL)
    assert result["status"] == "duplicate"
    assert result["duplicate_of"] == first

    row = _expense_row(db, second)
    assert row["status"] == "rejected"
    assert row["duplicate_of"] == first


def test_uc07_injection_keeps_review(client, employee, categories):
    """UC-07: признак инъекции (needs_review) сохраняется — расход не автопринимается."""
    expense_id = _upload(client, employee, PNG, "image/png")
    _complete(
        client,
        _claim(client),
        categories["english"]["id"],
        needs_review=True,
        reasons=["в тексте документа найдена попытка управлять системой"],
    )
    status = _submit(client, employee, expense_id, categories["english"]["id"])["status"]
    assert status == "in_review"
