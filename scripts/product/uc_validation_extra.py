"""Дополнительные проверки прототипа: RBAC, границы, история, пустой реестр."""
from __future__ import annotations

import json
import sys
import time
from datetime import date
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8000"
EV: list[dict] = []


def rec(uc, action, r, note=""):
    EV.append({"uc": uc, "action": action, "status_code": r.status_code if r is not None else None, "note": note,
               "body": (r.json() if r is not None and r.headers.get("content-type", "").startswith("application/json") else (r.text[:300] if r else None))})
    print(f"[{uc}] {action} -> {r.status_code if r is not None else None} {note}")


def main():
    s = requests.Session()
    emp = s.post(f"{BASE}/api/login", json={"email": "employee@example.test", "password": "demo-password"}, timeout=15).json()["token"]
    acc = s.post(f"{BASE}/api/login", json={"email": "accountant@example.test", "password": "demo-password"}, timeout=15).json()["token"]
    ce, ca = {"Authorization": f"Bearer {emp}"}, {"Authorization": f"Bearer {acc}"}

    rec("RBAC", "сотрудник: GET /api/expenses (только свои)", s.get(f"{BASE}/api/expenses", headers=ce, timeout=15))
    rec("RBAC", "сотрудник: POST /decision (ожидаем 403)", s.post(f"{BASE}/api/expenses/1/decision", headers=ce, json={"status": "approved", "reason": "test"}, timeout=15))
    rec("RBAC", "бухгалтер: POST /api/expenses загрузка (ожидаем 403)", s.post(f"{BASE}/api/expenses", headers=ca, files={"file": ("x.png", b"\x89PNG\r\n\x1a\nx", "image/png")}, timeout=15))
    rec("RBAC", "без токена: GET /api/expenses (ожидаем 401/403)", s.get(f"{BASE}/api/expenses", timeout=15))

    # история после решения и реестра
    r = s.get(f"{BASE}/api/expenses/1", headers=ce, timeout=15)
    body = r.json()
    rec("UC-03", "история расходa 1 (in_registry)", r,
        f"status={body.get('status')} flagged_at={body.get('flagged_at')} decided_at={body.get('decided_at')} "
        f"history={[(h.get('from_status'), h.get('to_status'), h.get('actor_kind'), bool(h.get('at'))) for h in body.get('history', [])]}")
    rec("UC-03", "история расходa 2 (recognized, не отправлен)", s.get(f"{BASE}/api/expenses/2", headers=ce, timeout=15),
        f"status={body.get('status')}")

    # пустой реестр
    r = s.post(f"{BASE}/api/registries", headers=ca, json={"period_start": "2026-01-01", "period_end": "2026-01-31"}, timeout=30)
    rec("UC-06", "пустой реестр за январь (ожидаем 201 без строк)", r, f"total={r.json().get('total_kopecks') if r.status_code < 300 else '-'}")

    # частичное одобрение без позиций
    r = s.post(f"{BASE}/api/expenses/2/decision", headers=ca, json={"status": "approved", "reason": "Частично: только курс", "included_item_ids": [1]}, timeout=15)
    rec("UC-02", "частичное одобрение included_item_ids на заявке без позиций", r)

    # границы формы submit
    r = s.post(f"{BASE}/api/expenses/2/submit", headers=ce, json={"merchant_raw": "X", "amount_kopecks": 100, "purchased_at": "2099-01-01", "category_id": 8, "employee_comment": "будущая дата"}, timeout=15)
    rec("UC-02", "submit с датой покупки 2099 год (валидация будущего)", r)

    # ровно 5 МБ
    exactly = b"\x89PNG\r\n\x1a\n" + b"a" * (5 * 1024 * 1024 - 8)
    r = s.post(f"{BASE}/api/expenses", headers=ce, files={"file": ("exact5.png", exactly, "image/png")}, timeout=60)
    rec("UC-01", "upload ровно 5 242 880 байт", r)

    # 0 байт
    r = s.post(f"{BASE}/api/expenses", headers=ce, files={"file": ("empty.png", b"", "image/png")}, timeout=15)
    rec("UC-01", "upload 0-байтного файла", r)

    # пачка: 3 файла за один запрос
    files = [("files", (f"b{i}.png", b"\x89PNG\r\n\x1a\n" + bytes([i]) * 200, "image/png")) for i in range(3)]
    r = s.post(f"{BASE}/api/expenses", headers=ce, files=files, timeout=30)
    rec("UC-03", "upload трёх файлов в одном запросе (пачка)", r)

    # удаление
    r = s.delete(f"{BASE}/api/expenses/2", headers=ce, timeout=15)
    rec("UC-02", "DELETE /api/expenses/2 (удаление неподанного)", r)

    # отметка выплаты
    r = s.post(f"{BASE}/api/registries/1/pay", headers=ca, json={}, timeout=15)
    rec("UC-07", "POST /api/registries/1/pay (отметить выплаченным)", r)
    r = s.get(f"{BASE}/api/registries/1", headers=ca, timeout=15)
    rec("UC-07", "реестр 1: status/sent_at", r, f"status={r.json().get('status')} sent_at={r.json().get('sent_at')}")

    # массовое утверждение: сколько запросов нужно на N заявок (нет эндпоинта)
    r = s.get(f"{BASE}/api/openapi.json", timeout=15)
    paths = sorted(r.json().get("paths", {})) if r.status_code == 200 else []
    rec("UC-06", "перечень эндпоинтов API", r, ", ".join(paths))

    Path(f"docs/use-cases/evidence/uc-validation-extra-{date.today().isoformat()}.json").write_text(json.dumps(EV, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nEvidence: docs/use-cases/evidence/uc-validation-extra-{date.today().isoformat()}.json ({len(EV)} steps)")


if __name__ == "__main__":
    main()
