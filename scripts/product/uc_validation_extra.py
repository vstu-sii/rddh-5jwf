"""Дополнительные проверки прототипа: RBAC, границы, история, пустой реестр."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8000"
EV: list[dict] = []


def _body(r):
    if r is None:
        return None
    if r.headers.get("content-type", "").startswith("application/json"):
        return r.json()
    return r.text[:300]


def rec(uc, action, r, note=""):
    status = r.status_code if r is not None else None
    EV.append(
        {
            "uc": uc,
            "action": action,
            "status_code": status,
            "note": note,
            "body": _body(r),
        }
    )
    print(f"[{uc}] {action} -> {status} {note}")


def login(sess, email: str) -> str:
    r = sess.post(
        f"{BASE}/api/login",
        json={"email": email, "password": "demo-password"},
        timeout=15,
    )
    return r.json()["token"]


def history_rows(body) -> list:
    return [
        (h.get("from_status"), h.get("to_status"), h.get("actor_kind"), bool(h.get("at")))
        for h in body.get("history", [])
    ]


def main():
    s = requests.Session()
    emp = login(s, "employee@example.test")
    acc = login(s, "accountant@example.test")
    ce = {"Authorization": f"Bearer {emp}"}
    ca = {"Authorization": f"Bearer {acc}"}

    rec(
        "RBAC",
        "сотрудник: GET /api/expenses (только свои)",
        s.get(f"{BASE}/api/expenses", headers=ce, timeout=15),
    )
    rec(
        "RBAC",
        "сотрудник: POST /decision (ожидаем 403)",
        s.post(
            f"{BASE}/api/expenses/1/decision",
            headers=ce,
            json={"status": "approved", "reason": "test"},
            timeout=15,
        ),
    )
    rec(
        "RBAC",
        "бухгалтер: POST /api/expenses загрузка (ожидаем 403)",
        s.post(
            f"{BASE}/api/expenses",
            headers=ca,
            files={"file": ("x.png", b"\x89PNG\r\n\x1a\nx", "image/png")},
            timeout=15,
        ),
    )
    rec(
        "RBAC",
        "без токена: GET /api/expenses (ожидаем 401/403)",
        s.get(f"{BASE}/api/expenses", timeout=15),
    )

    # история после решения и реестра
    r = s.get(f"{BASE}/api/expenses/1", headers=ce, timeout=15)
    body = r.json()
    note = (
        f"status={body.get('status')} flagged_at={body.get('flagged_at')} "
        f"decided_at={body.get('decided_at')} history={history_rows(body)}"
    )
    rec("UC-03", "история расхода 1 (in_registry)", r, note)
    unsubmitted = s.get(f"{BASE}/api/expenses/2", headers=ce, timeout=15)
    rec(
        "UC-03",
        "история расхода 2 (recognized, не отправлен)",
        unsubmitted,
        f"status={unsubmitted.json().get('status')}",
    )

    # пустой реестр
    r = s.post(
        f"{BASE}/api/registries",
        headers=ca,
        json={"period_start": "2026-01-01", "period_end": "2026-01-31"},
        timeout=30,
    )
    total = r.json().get("total_kopecks") if r.status_code < 300 else "-"
    rec("UC-06", "пустой реестр за январь (ожидаем 201 без строк)", r, f"total={total}")

    # частичное одобрение без позиций
    partial = {
        "status": "approved",
        "reason": "Частично: только курс",
        "included_item_ids": [1],
    }
    r = s.post(
        f"{BASE}/api/expenses/2/decision",
        headers=ca,
        json=partial,
        timeout=15,
    )
    rec("UC-02", "частичное одобрение included_item_ids на заявке без позиций", r)

    # границы формы submit
    future = {
        "merchant_raw": "X",
        "amount_kopecks": 100,
        "purchased_at": "2099-01-01",
        "category_id": 8,
        "employee_comment": "будущая дата",
    }
    r = s.post(f"{BASE}/api/expenses/2/submit", headers=ce, json=future, timeout=15)
    rec("UC-02", "submit с датой покупки 2099 год (валидация будущего)", r)

    # ровно 5 МБ
    exactly = b"\x89PNG\r\n\x1a\n" + b"a" * (5 * 1024 * 1024 - 8)
    r = s.post(
        f"{BASE}/api/expenses",
        headers=ce,
        files={"file": ("exact5.png", exactly, "image/png")},
        timeout=60,
    )
    rec("UC-01", "upload ровно 5 242 880 байт", r)

    # 0 байт
    r = s.post(
        f"{BASE}/api/expenses",
        headers=ce,
        files={"file": ("empty.png", b"", "image/png")},
        timeout=15,
    )
    rec("UC-01", "upload 0-байтного файла", r)

    # пачка: 3 файла за один запрос
    batch = [
        ("files", (f"b{i}.png", b"\x89PNG\r\n\x1a\n" + bytes([i]) * 200, "image/png"))
        for i in range(3)
    ]
    r = s.post(f"{BASE}/api/expenses", headers=ce, files=batch, timeout=30)
    rec("UC-03", "upload трёх файлов в одном запросе (пачка)", r)

    # удаление
    r = s.delete(f"{BASE}/api/expenses/2", headers=ce, timeout=15)
    rec("UC-02", "DELETE /api/expenses/2 (удаление неподанного)", r)

    # отметка выплаты
    r = s.post(f"{BASE}/api/registries/1/pay", headers=ca, json={}, timeout=15)
    rec("UC-07", "POST /api/registries/1/pay (отметить выплаченным)", r)
    r = s.get(f"{BASE}/api/registries/1", headers=ca, timeout=15)
    reg = r.json()
    rec(
        "UC-07",
        "реестр 1: status/sent_at",
        r,
        f"status={reg.get('status')} sent_at={reg.get('sent_at')}",
    )

    # массовое утверждение: сколько запросов нужно на N заявок (нет эндпоинта)
    r = s.get(f"{BASE}/api/openapi.json", timeout=15)
    paths = sorted(r.json().get("paths", {})) if r.status_code == 200 else []
    rec("UC-06", "перечень эндпоинтов API", r, ", ".join(paths))

    day = date.today().isoformat()
    out = Path(f"docs/use-cases/evidence/uc-validation-extra-{day}.json")
    out.write_text(json.dumps(EV, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nEvidence: {out} ({len(EV)} steps)")


if __name__ == "__main__":
    main()
