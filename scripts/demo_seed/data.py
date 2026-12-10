import json
import time

import httpx

from scripts.demo_seed.environment import ACCOUNTS, MARKER
from scripts.lab5.common import ROOT, now, save
from scripts.smoke_prototype import synthetic_pdf


def reset(environment):
    environment.ready()
    pending_path = environment.state_dir / "pending-cleanup.json"
    config = {
        "marker": MARKER,
        "accounts": ACCOUNTS,
        "employee_password": environment.values["DEMO_EMPLOYEE_PASSWORD"],
        "accountant_password": environment.values["DEMO_ACCOUNTANT_PASSWORD"],
        "pending_keys": (
            json.loads(pending_path.read_text(encoding="utf-8")) if pending_path.exists() else []
        ),
    }
    source = (ROOT / "scripts/demo_seed/store_seed.py").read_text(encoding="utf-8")
    source += "\nimport json\nprint(json.dumps(reset(" + repr(config) + "),ensure_ascii=False))\n"
    running = environment.compose("ps", "--status", "running", "--services").splitlines()
    if "recognition_worker" not in running:
        raise RuntimeError("Start the complete demo environment before resetting it")
    try:
        environment.compose("stop", "recognition_worker")
        state = environment.inside(source)
        save(pending_path, state["pending_keys"])
        if state["pending_keys"]:
            raise RuntimeError("Demo S3 cleanup incomplete; run reset again when storage recovers")
    finally:
        environment.compose("start", "recognition_worker")
    tokens = {who: environment.login(who)["token"] for who in ACCOUNTS}
    cases = {}
    with httpx.Client(base_url=environment.url, timeout=45) as client:

        def request(who, method, path, **kwargs):
            response = client.request(
                method, path, headers={"Authorization": "Bearer " + tokens[who]}, **kwargs
            )
            response.raise_for_status()
            return response.json()

        def receipt(
            slug, who, merchant, amount, day, category, status, *, mixed=False, photo=False
        ):
            text = (
                f"{merchant}\nEnglish course 1000.00\nGift mug 200.17\nTotal: 1200.17"
                if mixed
                else f"{merchant}\n{day[8:10]}.{day[5:7]}.{day[:4]}\nTotal: {amount/100:.2f}"
            )
            data = (
                (ROOT / "scripts/demo-seed/fixtures/skyeng.png").read_bytes()
                if photo
                else synthetic_pdf(text)
            )
            response = request(
                who,
                "POST",
                "/api/expenses",
                files={
                    "file": (
                        f"{slug}.png" if photo else f"{slug}.pdf",
                        data,
                        "image/png" if photo else "application/pdf",
                    )
                },
            )
            expense_id = response["id"]
            deadline = time.monotonic() + 120
            while True:
                row = request(who, "GET", f"/api/expenses/{expense_id}")
                if row["status"] == "recognized":
                    break
                assert time.monotonic() < deadline, f"Worker did not finish {slug}"
                time.sleep(0.25)
            if status != "recognized":
                request(
                    who,
                    "POST",
                    f"/api/expenses/{expense_id}/submit",
                    json={
                        "merchant_raw": merchant,
                        "amount_kopecks": amount,
                        "purchased_at": day,
                        "category_id": state["categories"][category],
                        "employee_comment": (
                            "Демо: синтетическая заявка, реквизиты подтверждены сотрудником"
                        ),
                    },
                )
            if status in ("approved", "rejected", "in_registry"):
                request(
                    "accountant",
                    "POST",
                    f"/api/expenses/{expense_id}/decision",
                    json={
                        "status": "rejected" if status == "rejected" else "approved",
                        "reason": "Личные расходы на питание не входят в политику"
                        if status == "rejected"
                        else "Обучение и спорт входят в политику компании",
                    },
                )
            cases[slug] = {
                "id": expense_id,
                "owner": who,
                "expected_status": status,
                "amount_kopecks": amount,
                "category": category,
                "source": "photo" if photo else "pdf",
            }

        receipt(
            "english-photo",
            "anna",
            "Skyeng",
            2490000,
            "2026-12-10",
            "english",
            "recognized",
            photo=True,
        )
        receipt(
            "disputed", "anna", "Business English", 1290000, "2026-12-09", "english", "in_review"
        )
        receipt(
            "fitness-approved", "sergey", "World Class", 350000, "2026-12-08", "fitness", "approved"
        )
        receipt(
            "dinner-rejected", "anna", "Family Dinner", 180000, "2026-12-07", "food", "rejected"
        )
        receipt(
            "mixed-pending",
            "anna",
            "Skyeng English",
            120017,
            "2026-12-10",
            "english",
            "in_review",
            mixed=True,
        )
        receipt(
            "november-registry",
            "sergey",
            "English course",
            900000,
            "2026-11-15",
            "english",
            "in_registry",
        )
        missing = request(
            "anna",
            "POST",
            "/api/expenses/no-receipt",
            json={
                "amount_kopecks": 68000,
                "purchased_at": "2026-12-06",
                "employee_comment": (
                    "Демо: такси без подтверждающего документа, не включать в выплату"
                ),
            },
        )
        cases["no-receipt"] = {
            "id": missing["id"],
            "owner": "anna",
            "expected_status": "no_receipt",
            "amount_kopecks": 68000,
        }
        registry = request(
            "accountant",
            "POST",
            "/api/registries",
            json={"period_start": "2026-11-01", "period_end": "2026-11-30"},
        )
        assert registry["total_kopecks"] == 900000
        state.update(
            {
                "cases": cases,
                "registry_id": registry["id"],
                "seeded_at": now(),
                "scenario": "7 expenses, 3 accounts, 1 prior-period registry",
            }
        )
        save(environment.state_dir / "data.json", state)
        return state
