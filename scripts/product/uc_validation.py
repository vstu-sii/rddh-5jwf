"""Сквозной прогон UC-01..UC-07 на живом прототипе (lab 3, роль Product).

Запуск: python scripts/product/uc_validation.py [base_url]
Пишет docs/use-cases/evidence/uc-validation-<дата>.json — доказательства по каждому шагу.
"""
from __future__ import annotations

import io
import json
import sys
import time
import uuid
from datetime import date
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
OUT = Path(f"docs/use-cases/evidence/uc-validation-{date.today().isoformat()}.json")
EVIDENCE: list[dict] = []
RUN = uuid.uuid4().hex[:8]


def _redact(value):
    """Убирает секреты из сохраняемых тел ответов (токены в evidence не нужны)."""
    if isinstance(value, dict):
        return {k: ("<redacted>" if k in {"token", "password"} else _redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def step(uc: str, action: str, resp, note: str = "", ms: float | None = None, body=None):
    entry = {
        "uc": uc,
        "action": action,
        "request_id": RUN,
        "status_code": resp.status_code if resp is not None else None,
        "latency_ms": round(ms, 1) if ms is not None else None,
        "note": note,
        "body": _redact(body if body is not None else _safe(resp)),
    }
    EVIDENCE.append(entry)
    print(f"[{uc}] {action} -> {entry['status_code']} {('%.1f ms' % ms) if ms else ''} {note}")
    return entry


def _safe(resp):
    if resp is None:
        return None
    try:
        data = resp.json()
    except Exception:
        return resp.text[:500]
    return data


def timed(fn):
    t0 = time.perf_counter()
    try:
        r = fn()
    except Exception as exc:  # noqa: BLE001 - evidence, not silence
        return None, (time.perf_counter() - t0) * 1000, repr(exc)
    return r, (time.perf_counter() - t0) * 1000, None


def make_png(text_lines: list[str], path: Path) -> bytes:
    img = Image.new("RGB", (900, 520), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 30)
    except Exception:
        font = ImageFont.load_default()
    y = 30
    for line in text_lines:
        d.text((30, y), line, fill="black", font=font)
        y += 55
    img.save(path, format="PNG")
    return path.read_bytes()


def make_pdf(text_lines: list[str]) -> bytes:
    """Минимальный валидный PDF с текстовым слоем."""
    content_parts = ["BT", "/F1 14 Tf", "16 TL", "40 780 Td"]
    for line in text_lines:
        safe = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        content_parts.append(f"({safe}) Tj T*")
    content_parts.append("ET")
    stream = "\n".join(content_parts).encode("cp1251", "replace")
    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs)+1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    )
    return bytes(out)


def login(email: str, password: str) -> tuple[str, requests.Session]:
    s = requests.Session()
    r = s.post(f"{BASE}/api/login", json={"email": email, "password": password}, timeout=15)
    step("AUTH", f"login {email}", r)
    r.raise_for_status()
    return r.json()["token"], s


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def wait_recognized(s: requests.Session, token: str, expense_id: str, timeout_s: float = 90):
    deadline = time.time() + timeout_s
    last = None
    t0 = time.time()
    while time.time() < deadline:
        r = s.get(f"{BASE}/api/expenses/{expense_id}", headers=auth_headers(token), timeout=15)
        last = r
        if r.status_code != 200:
            time.sleep(1)
            continue
        st = r.json().get("status")
        if st != "processing":
            return r, (time.time() - t0) * 1000
        time.sleep(1.5)
    return last, (time.time() - t0) * 1000


def main() -> int:
    emp_token, emp = login("employee@example.test", "demo-password")
    acc_token, acc = login("accountant@example.test", "demo-password")
    ce = auth_headers(emp_token)
    ca = auth_headers(acc_token)

    # ---------- UC-01: загрузка документа ----------
    cat_resp = emp.get(f"{BASE}/api/categories", headers=ce, timeout=15)
    step("UC-01", "GET /api/categories", cat_resp)
    cats = cat_resp.json()
    cat = next((c for c in cats if c.get("is_reimbursable")), cats[0])
    cat2 = next((c for c in cats if c["id"] != cat["id"]), cats[-1])

    png_bytes = make_png(
        [
            f"Yazykovoy tsentr Lingva {RUN}",
            "Data: 15.09.2026",
            "Kurs angliyskogo yazyka",
            "Itogo: 1 000,00",
        ],
        Path(f"tmp/receipt_{RUN}.png"),
    )
    pdf_bytes = make_pdf(
        [
            "Yazykovoy tsentr Lingva",
            f"Chek {RUN}",
            "Data: 15.09.2026",
            "Kurs angliyskogo yazyka",
            "Itogo: 1 000,00",
        ]
    )

    r, ms, err = timed(
        lambda: emp.post(
            f"{BASE}/api/expenses", headers=ce, files={"file": (f"receipt_{RUN}.png", png_bytes, "image/png")}, timeout=30
        )
    )
    step("UC-01", "upload PNG (первый раз)", r, err or "", ms)
    png_exp = r.json()["id"] if r is not None and r.status_code < 300 else None

    r, ms, err = timed(
        lambda: emp.post(
            f"{BASE}/api/expenses", headers=ce, files={"file": (f"receipt_{RUN}.png", png_bytes, "image/png")}, timeout=30
        )
    )
    step("UC-01", "upload PNG повторно (дубль по sha256)", r, err or "", ms)

    r, ms, err = timed(
        lambda: emp.post(
            f"{BASE}/api/expenses", headers=ce, files={"file": (f"receipt_{RUN}.pdf", pdf_bytes, "application/pdf")}, timeout=30
        )
    )
    step("UC-01", "upload PDF", r, err or "", ms)
    pdf_exp = r.json()["id"] if r is not None and r.status_code < 300 else None

    r, ms, err = timed(
        lambda: emp.post(
            f"{BASE}/api/expenses", headers=ce, files={"file": ("note.txt", b"hello " + RUN.encode(), "text/plain")}, timeout=30
        )
    )
    step("UC-01", "upload TXT (неподдерживаемый тип)", r, err or "", ms)

    big = b"\x89PNG\r\n\x1a\n" + b"0" * (5_242_881 - 8)
    r, ms, err = timed(
        lambda: emp.post(
            f"{BASE}/api/expenses", headers=ce, files={"file": ("big.png", big, "image/png")}, timeout=60
        )
    )
    step("UC-01", "upload PNG >5 МБ", r, err or "", ms)

    r, ms, err = timed(
        lambda: emp.post(
            f"{BASE}/api/expenses/no-receipt",
            headers=ce,
            json={"amount_kopecks": 50000, "purchased_at": "2026-09-16", "employee_comment": f"Такси без чека {RUN}"},
            timeout=15,
        )
    )
    step("UC-01", "POST /no-receipt (заявка без чека)", r, err or "", ms)
    nr_exp = r.json()["id"] if r is not None and r.status_code < 300 else None

    # ---------- UC-02/UC-03: распознавание, проверка, отправка ----------
    for label, exp_id in (("PNG", png_exp), ("PDF", pdf_exp)):
        if not exp_id:
            continue
        r, ms = wait_recognized(emp, emp_token, exp_id)
        body = _safe(r) or {}
        step(
            "UC-02",
            f"ожидание распознавания {label}",
            r,
            f"review_reason={body.get('review_reason')!r} needs_review={body.get('needs_review')} prod={body.get('merchant_raw')!r} amount={body.get('amount_kopecks')} date={body.get('purchased_at')}",
            ms,
        )

    if png_exp:
        r = emp.get(f"{BASE}/api/expenses/{png_exp}", headers=ce, timeout=15)
        cur = r.json()
        r, ms, err = timed(
            lambda: emp.post(
                f"{BASE}/api/expenses/{png_exp}/submit",
                headers=ce,
                json={
                    "merchant_raw": cur.get("merchant_raw") or "Yazykovoy tsentr Lingva",
                    "amount_kopecks": cur.get("amount_kopecks") or 100000,
                    "purchased_at": cur.get("purchased_at") or "2026-09-15",
                    "category_id": cat["id"],
                    "employee_comment": f"Отправка после проверки полей {RUN}",
                },
                timeout=15,
            )
        )
        step("UC-02", "submit с изменённой категорией (ожидаем in_review)", r, err or "", ms)

        r, ms, err = timed(
            lambda: emp.post(
                f"{BASE}/api/expenses/{png_exp}/submit",
                headers=ce,
                json={
                    "merchant_raw": "Yazykovoy tsentr Lingva",
                    "amount_kopecks": 100000,
                    "purchased_at": "2026-09-15",
                    "category_id": cat["id"],
                },
                timeout=15,
            )
        )
        step("UC-02", "повторный submit той же заявки (ожидаем 409)", r, err or "", ms)

    if pdf_exp:
        r, ms, err = timed(
            lambda: emp.post(
                f"{BASE}/api/expenses/{pdf_exp}/submit",
                headers=ce,
                json={
                    "merchant_raw": "Yazykovoy tsentr Lingva",
                    "amount_kopecks": 100000,
                    "purchased_at": "2026-09-15",
                    "category_id": 999999,
                },
                timeout=15,
            )
        )
        step("UC-02", "submit с чужой категорией (ожидаем 422)", r, err or "", ms)

    # ---------- UC-05: решение бухгалтера ----------
    if png_exp:
        r, ms, err = timed(
            lambda: acc.post(
                f"{BASE}/api/expenses/{png_exp}/decision",
                headers=ca,
                json={"status": "approved", "reason": "ok"},
                timeout=15,
            )
        )
        step("UC-05", "approve с основанием короче 3 символов (ожидаем 422)", r, err or "", ms)

        r, ms, err = timed(
            lambda: acc.post(
                f"{BASE}/api/expenses/{png_exp}/decision",
                headers=ca,
                json={"status": "approved", "reason": "Курс английского, программа обучения"},
                timeout=15,
            )
        )
        step("UC-05", "approve с основанием", r, err or "", ms)

        r, ms, err = timed(
            lambda: acc.post(
                f"{BASE}/api/expenses/{png_exp}/decision",
                headers=ca,
                json={"status": "rejected", "reason": "Повторно отклоняем"},
                timeout=15,
            )
        )
        step("UC-05", "повторное решение по той же заявке (ожидаем 409)", r, err or "", ms)

    if nr_exp:
        r, ms, err = timed(
            lambda: acc.post(
                f"{BASE}/api/expenses/{nr_exp}/decision",
                headers=ca,
                json={"status": "rejected", "reason": "Нет подтверждающего документа"},
                timeout=15,
            )
        )
        step("UC-05", "reject заявки без чека", r, err or "", ms)

    if pdf_exp:
        r = emp.get(f"{BASE}/api/expenses/{pdf_exp}", headers=ce, timeout=15)
        step("UC-05", "состояние PDF-заявки до решения", r, "")

    # ---------- UC-06: реестр ----------
    r, ms, err = timed(
        lambda: acc.post(
            f"{BASE}/api/registries",
            headers=ca,
            json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
            timeout=30,
        )
    )
    step("UC-06", "создание реестра за сентябрь", r, err or "", ms)
    reg_id = r.json()["id"] if r is not None and r.status_code < 300 else None

    r, ms, err = timed(
        lambda: acc.post(
            f"{BASE}/api/registries",
            headers=ca,
            json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
            timeout=30,
        )
    )
    step("UC-06", "повторный реестр за тот же период (ожидаем 409)", r, err or "", ms)

    r, ms, err = timed(
        lambda: acc.post(
            f"{BASE}/api/registries",
            headers=ca,
            json={"period_start": "2026-10-31", "period_end": "2026-10-01"},
            timeout=30,
        )
    )
    step("UC-06", "реестр с концом периода раньше начала (ожидаем 422)", r, err or "", ms)

    if reg_id:
        r = acc.get(f"{BASE}/api/registries/{reg_id}", headers=ca, timeout=15)
        body = _safe(r) or {}
        rows = body.get("rows") or body.get("items") or []
        included = [x for x in rows if x.get("included")]
        total = sum(x.get("amount_kopecks") or 0 for x in included)
        step(
            "UC-06",
            "GET реестра",
            r,
            f"rows={len(rows)} included={len(included)} sum(included)={total} registry.total={body.get('total_kopecks')}",
        )

        r = acc.get(f"{BASE}/api/registries/{reg_id}/csv", headers=ca, timeout=15)
        step("UC-06", "CSV-экспорт", r, f"content-type={r.headers.get('content-type')} first={r.text.splitlines()[:2] if r.text else ''}")

    r = acc.get(f"{BASE}/api/registries", headers=ca, timeout=15)
    step("UC-06", "GET список реестров", r)

    # ---------- UC-07: статусы и выплата ----------
    if png_exp:
        r, ms, err = timed(
            lambda: acc.post(
                f"{BASE}/api/expenses/{png_exp}/decision",
                headers=ca,
                json={"status": "approved", "reason": "Проверка перехода из in_registry"},
                timeout=15,
            )
        )
        step("UC-07", "решение по заявке в реестре (проверка перехода в reimbursed)", r, err or "", ms)

    r = acc.get(f"{BASE}/api/expenses", headers=ca, timeout=15)
    step("UC-07", "список заявок бухгалтера", r, "")

    # ---------- UC-04: период/дедлайн ----------
    r = emp.get(f"{BASE}/api/expenses", headers=ce, timeout=15)
    step("UC-04", "GET /api/expenses (наличие периода/дедлайна в модели)", r, "ищем поля period/deadline/submission")

    OUT.write_text(json.dumps({"base": BASE, "run": RUN, "steps": EVIDENCE}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nEvidence: {OUT} ({len(EVIDENCE)} steps)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
