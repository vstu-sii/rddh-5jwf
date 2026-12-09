"""Приёмка реального UI. pip install -r requirements-browser.txt.

Использует системный Chrome (Windows) или установленный Playwright Chromium (CI).
Создаёт синтетический смешанный чек, частичную компенсацию и реестр.
"""

import argparse
import json
import os
import re
import uuid
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from smoke_prototype import synthetic_pdf


def run(url, artifacts, channel):
    case = uuid.uuid4().hex
    day = date(2030, 1, 1) + timedelta(days=int(case[:8], 16) % 20000)
    artifacts.mkdir(parents=True, exist_ok=True)
    errors = []
    uploaded = []

    def record_upload(response):
        if response.request.method == "POST" and response.url.endswith("/api/expenses"):
            if response.status == 202:
                uploaded.append(response.json()["id"])

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=channel, headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("response", record_upload)
        page.goto(url)
        page.locator('[name="email"]').fill("employee@example.test")
        page.locator('[name="password"]').fill(os.getenv("EMPLOYEE_PASSWORD", "demo-password"))
        page.get_by_role("button", name="Войти в кабинет").click()
        expect(page.locator("#workspace")).to_be_visible()
        page.locator("#add-expense").click()
        pdf = synthetic_pdf(
            f"Skyeng {case}\nEnglish course 1000.00\nMug 200.17\n" f"{day:%d.%m.%Y}\nTotal: 1200.17"
        )
        receipt_page = context.new_page()
        receipt_page.set_viewport_size({"width": 700, "height": 800})
        receipt_page.set_content(
            '<div style="font:30px monospace;padding:35px;line-height:1.8">'
            f"Skyeng photo {case[:8]}<br>English course<br>{day:%d.%m.%Y}<br>Total: 1200.17</div>"
        )
        photo = receipt_page.screenshot()
        receipt_page.close()
        page.locator('input[type="file"]').set_input_files(
            [
                {
                    "name": "mixed-receipt.pdf",
                    "mimeType": "application/pdf",
                    "buffer": pdf,
                },
                {"name": "receipt.png", "mimeType": "image/png", "buffer": photo},
            ]
        )
        page.get_by_role("button", name="Загрузить и распознать").click()
        expect(page.locator("#modal")).not_to_be_visible(timeout=45000)
        assert len(uploaded) == 2
        eid, photo_id = uploaded
        row = page.locator(f'tr[data-expense="{eid}"]')
        expect(row.locator(".badge")).to_have_text("Проверьте поля", timeout=120000)
        photo_row = page.locator(f'tr[data-expense="{photo_id}"]')
        expect(photo_row.locator(".badge")).to_have_text("Проверьте поля", timeout=120000)
        photo_detail = page.evaluate(
            """async id => {
            const response = await fetch('/api/expenses/' + id, {
                headers: {Authorization: 'Bearer ' + sessionStorage.getItem('rddh-token')}
            });
            return response.json();
        }""",
            photo_id,
        )
        assert photo_detail["amount_kopecks"] == 120017
        assert photo_detail["runs"][0]["source"] == "ocr"
        page.screenshot(path=str(artifacts / "01-employee-list.png"), full_page=True)
        row.click()
        page.locator('#confirm-form [name="category_id"]').select_option(index=1)
        page.locator('#confirm-form [name="merchant_raw"]').fill("Skyeng")
        page.screenshot(path=str(artifacts / "02-confirm-fields.png"), full_page=True)
        page.get_by_role("button", name="Подтвердить и отправить").click()
        expect(page.locator("#modal")).not_to_be_visible()
        expect(page.locator(f'tr[data-expense="{eid}"] .badge')).to_have_text("На проверке")
        page.locator("#logout").click()
        page.locator('[name="email"]').fill("accountant@example.test")
        page.locator('[name="password"]').fill(os.getenv("ACCOUNTANT_PASSWORD", "demo-password"))
        page.get_by_role("button", name="Войти в кабинет").click()
        expect(page.locator("#registry-nav")).to_be_visible()
        page.locator(f'tr[data-expense="{eid}"]').click()
        expect(page.locator('input[name="item"]')).to_have_count(2)
        page.locator('input[name="item"]').nth(1).uncheck()
        page.locator('textarea[name="reason"]').fill("Курс компенсируется; кружка исключена")
        page.screenshot(path=str(artifacts / "03-accountant-decision.png"), full_page=True)
        page.get_by_role("button", name="Одобрить", exact=True).click()
        expect(page.locator("#modal")).not_to_be_visible()
        page.locator("#registry-nav").click()
        page.locator("#add-expense").click()
        page.locator('[name="period_start"]').fill(day.isoformat())
        page.locator('[name="period_end"]').fill(day.isoformat())
        page.get_by_role("button", name="Сформировать реестр").click()
        expect(page.locator("#modal-title")).to_contain_text("Реестр №")
        expect(page.locator("#modal .detail-amount")).to_contain_text(re.compile(r"1\s000"))
        with page.expect_download() as download:
            page.get_by_role("button", name="Скачать CSV").click()
        assert "100000" in Path(download.value.path()).read_text(encoding="utf-8-sig")
        page.screenshot(path=str(artifacts / "04-registry.png"), full_page=True)
        page.locator("#close-modal").click()
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=str(artifacts / "05-mobile.png"), full_page=True)
        assert page.evaluate("document.body.scrollWidth <= innerWidth"), "Horizontal overflow"
        assert not errors, errors
        browser.close()
    return {
        "expense_id": int(eid),
        "photo_expense_id": photo_id,
        "ocr_amount_kopecks": 120017,
        "partial_registry_kopecks": 100000,
        "javascript_errors": errors,
        "screenshots": 5,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:3000")
    parser.add_argument("--artifacts", type=Path, default=Path("reports/browser"))
    parser.add_argument("--channel", default=None)
    args = parser.parse_args()
    result = run(args.url, args.artifacts, args.channel)
    (args.artifacts / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
