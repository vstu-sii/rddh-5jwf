"""Интеграционные тесты критических use-case (UC-01, UC-02, UC-05, UC-07).

Критические UC — те, где ошибка стоит денег: сотруднику не заплатят или из
реестра уйдёт лишнее. Список и обоснование — docs/use-cases/README.md, раздел
«Критические UC». Соответствие «тест ↔ критический UC ↔ сценарий»:

    test_uc01_upload_photo_recognize_submit   UC-01   I-01
    test_uc02_confirm_fields_and_submit       UC-02   I-08
    test_uc05_partial_reimbursement_decision  UC-05   I-08
    test_uc07_registry_sums_approved_only     UC-07   I-09

Ниже — регрессии, которые к критическим UC не относятся и помечены своими ID:
PDF-путь (I-02), дедупликация по ФН+ФД+ФП (AT-21), инъекция в тексте чека
(AT-01).

Запускаются только при заданном `DATABASE_URL`: джоба `integration` в
`.github/workflows/ci.yml` поднимает PostgreSQL и накатывает схему.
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


def _complete(
    client,
    job,
    category_id,
    needs_review=False,
    reasons=None,
    fiscal=None,
    items=None,
    purchased_at="2026-12-08",
):
    body = {
        "accepted": True,
        "degraded": False,
        "category_id": category_id,
        "merchant_raw": "Skyeng",
        "merchant_canonical": "Skyeng",
        "amount_kopecks": 120000,
        "purchased_at": purchased_at,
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


def _submit(
    client,
    user,
    expense_id,
    category_id,
    merchant="Skyeng",
    amount=120000,
    purchased_at="2026-12-08",
):
    resp = client.post(
        f"/expenses/{expense_id}/submit",
        json={
            "merchant_raw": merchant,
            "amount_kopecks": amount,
            "purchased_at": purchased_at,
            "category_id": category_id,
            "employee_comment": "Командировка",
        },
        headers=service_headers(user["id"]),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_uc01_upload_photo_recognize_submit(client, employee, categories, db):
    """UC-01 / I-01: фото чека -> 202 -> распознавание -> подтверждение сотрудника."""
    expense_id = _upload(client, employee, PNG, "image/png")
    _complete(client, _claim(client), categories["english"]["id"])
    status = _submit(client, employee, expense_id, categories["english"]["id"])["status"]
    assert status == "submitted"
    assert _expense_row(db, expense_id)["status"] == "submitted"


def test_uc02_confirm_fields_and_submit(client, employee, categories):
    """UC-02 / I-08: невозмещаемая категория -> подтверждение уходит в проверку."""
    expense_id = _upload(client, employee, PNG, "image/png")
    _complete(client, _claim(client), categories["massage"]["id"])
    status = _submit(client, employee, expense_id, categories["massage"]["id"])["status"]
    assert status == "in_review"


def test_uc05_partial_reimbursement_decision(client, employee, accountant, categories, db):
    """UC-05 / I-08: смешанный чек -> бухгалтер частично компенсирует позиции."""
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
    submitted = _submit(client, employee, expense_id, categories["other"]["id"])
    assert submitted["status"] == "in_review"

    with psycopg.connect(db, row_factory=dict_row) as conn:
        item = conn.execute(
            "SELECT id FROM expense_item WHERE expense_id=%s ORDER BY id LIMIT 1",
            (expense_id,),
        ).fetchone()

    decided = client.post(
        f"/expenses/{expense_id}/decision",
        json={
            "status": "approved",
            "reason": "Частичное возмещение",
            "included_item_ids": [item["id"]],
        },
        headers=service_headers(accountant["id"]),
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"

    with psycopg.connect(db, row_factory=dict_row) as conn:
        flags = conn.execute(
            "SELECT is_reimbursable FROM expense_item WHERE expense_id=%s ORDER BY id",
            (expense_id,),
        ).fetchall()
    assert [f["is_reimbursable"] for f in flags] == [True, False]


def test_uc07_registry_sums_approved_only(client, employee, accountant, categories, db):
    """UC-07 / I-09: в реестр попадают только одобренные, сумма сходится."""
    # Свой период: реестр собирает всю компанию за месяцы, а БД общая на модуль.
    period = {"period_start": "2026-03-01", "period_end": "2026-03-31"}
    day = "2026-03-15"

    approved_id = _upload(client, employee, PNG, "image/png")
    _complete(client, _claim(client), categories["english"]["id"], purchased_at=day)
    _submit(client, employee, approved_id, categories["english"]["id"], purchased_at=day)
    decided = client.post(
        f"/expenses/{approved_id}/decision",
        json={"status": "approved", "reason": "Соответствует политике"},
        headers=service_headers(accountant["id"]),
    )
    assert decided.status_code == 200, decided.text

    # Второй расход остаётся в проверке: деньги по нему ещё не решены.
    pending_id = _upload(client, employee, PNG_ALT, "image/png")
    _complete(
        client,
        _claim(client),
        categories["massage"]["id"],
        needs_review=True,
        reasons=["Невозмещаемая категория"],
        purchased_at=day,
    )
    _submit(client, employee, pending_id, categories["massage"]["id"], purchased_at=day)

    created = client.post(
        "/registries",
        json=period,
        headers=service_headers(accountant["id"]),
    )
    assert created.status_code == 201, created.text
    registry = created.json()

    detail = client.get(
        f"/registries/{registry['id']}",
        headers=service_headers(accountant["id"]),
    )
    assert detail.status_code == 200, detail.text
    items = {item["expense_id"]: item for item in detail.json()["items"]}

    assert items[approved_id]["included"] is True
    assert items[approved_id]["amount_kopecks"] == 120000
    assert items[pending_id]["included"] is False
    assert items[pending_id]["exclusion_reason"]

    included_sum = sum(i["amount_kopecks"] for i in items.values() if i["included"])
    assert registry["total_kopecks"] == included_sum == 120000
    assert _expense_row(db, approved_id)["status"] == "in_registry"


def test_i02_pdf_goes_through_pipeline(client, employee, categories, db):
    """I-02 (не критический UC): PDF-чек проходит тот же конвейер распознавания."""
    expense_id = _upload(client, employee, PDF, "application/pdf")
    _complete(client, _claim(client), categories["courses"]["id"])
    assert _expense_row(db, expense_id)["status"] == "recognized"


def test_at21_fiscal_duplicate_rejected(client, employee, categories, db):
    """AT-21 (регрессия): тот же чек другим файлом не создаёт второй расход."""
    first = _upload(client, employee, PNG, "image/png")
    _complete(client, _claim(client), categories["english"]["id"], fiscal=FISCAL)

    second = _upload(client, employee, PNG_ALT, "image/png")
    result = _complete(client, _claim(client), categories["english"]["id"], fiscal=FISCAL)
    assert result["status"] == "duplicate"
    assert result["duplicate_of"] == first

    row = _expense_row(db, second)
    assert row["status"] == "rejected"
    assert row["duplicate_of"] == first


def test_at01_injection_keeps_needs_review(client, employee, categories):
    """AT-01 (регрессия): признак инъекции сохраняется, расход не автопринимается."""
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
