"""Проверка позднего одобрения: расход попадает в реестр как исключённый,
затем одобряется — что происходит со строкой реестра и с деньгами.

Запуск: python scripts/product/uc_validation_late_approval.py
Пишет docs/use-cases/evidence/uc-validation-late-approval-<дата>.json
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8000"
OUT = Path(f"docs/use-cases/evidence/uc-validation-late-approval-{date.today().isoformat()}.json")


def main() -> int:
    s = requests.Session()
    emp = s.post(
        f"{BASE}/api/login", json={"email": "employee@example.test", "password": "demo-password"}, timeout=15
    ).json()["token"]
    acc = s.post(
        f"{BASE}/api/login", json={"email": "accountant@example.test", "password": "demo-password"}, timeout=15
    ).json()["token"]
    ce, ca = {"Authorization": f"Bearer {emp}"}, {"Authorization": f"Bearer {acc}"}
    steps = []

    def rec(action, resp, note=""):
        steps.append(
            {
                "action": action,
                "status_code": resp.status_code,
                "note": note,
                "body": resp.text[:800],
            }
        )
        print(f"{action} -> {resp.status_code} {note}")

    # 1. Расход 2 — in_review (создан скриптом uc_validation.py), покупка 2099-01-01.
    reg = s.post(
        f"{BASE}/api/registries", headers=ca, json={"period_start": "2099-01-01", "period_end": "2099-01-31"}, timeout=30
    )
    rec("реестр за 2099-01 создан до одобрения", reg)
    rid = reg.json()["id"]

    g = s.get(f"{BASE}/api/registries/{rid}", headers=ca)
    rec("строки реестра до одобрения", g, f"items={[(i['expense_id'], i['included'], i['exclusion_reason']) for i in g.json()['items']]}")

    d = s.post(
        f"{BASE}/api/expenses/2/decision",
        headers=ca,
        json={"status": "approved", "reason": "Одобрено после формирования реестра"},
        timeout=15,
    )
    rec("одобрение расхода после создания реестра", d)

    g = s.get(f"{BASE}/api/registries/{rid}", headers=ca)
    body = g.json()
    rec("строки реестра после одобрения", g, f"total={body['total_kopecks']} items={[(i['expense_id'], i['included'], i['exclusion_reason']) for i in body['items']]}")

    e = s.get(f"{BASE}/api/expenses/2", headers=ce)
    rec("статус расхода после одобрения", e, f"status={e.json()['status']}")

    r2 = s.post(f"{BASE}/api/registries", headers=ca, json={"period_start": "2099-01-01", "period_end": "2099-01-31"}, timeout=30)
    rec("повторный реестр за тот же период", r2)

    OUT.write_text(json.dumps(steps, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nEvidence: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
