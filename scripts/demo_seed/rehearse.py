"""Timed real-browser demo rehearsal; optional honest local video, no simulated AI replies."""

import argparse
import hashlib
import json
import re
import struct
import time
import uuid
import zlib
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

from scripts.demo_seed.data import reset
from scripts.demo_seed.environment import ACCOUNTS, DemoEnvironment
from scripts.lab5.common import ROOT, now, save


def fresh_photo():
    png = (ROOT / "scripts/demo-seed/fixtures/skyeng.png").read_bytes()
    chunk = b"tEXt" + b"Comment\0" + uuid.uuid4().hex.encode()
    return (
        png[:-12]
        + struct.pack(">I", len(chunk) - 4)
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
        + png[-12:]
    )


def run(args):
    env = DemoEnvironment(args.env_file, args.project)
    env.ready()
    version = httpx.get(env.url + "/version").json()
    frozen = (
        json.loads(env.freeze_file.read_text(encoding="utf-8"))
        if env.freeze_file.exists()
        else None
    )
    data = reset(env)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    errors = []
    uploaded = []
    chapters = []
    start = time.monotonic()
    started = now()
    with sync_playwright() as play:
        browser = play.chromium.launch(channel=args.channel or None)
        options = {"viewport": {"width": 1440, "height": 1000}}
        if args.record:
            options.update(
                record_video_dir=str(output / "raw-video"),
                record_video_size={"width": 1440, "height": 1000},
            )
        context = browser.new_context(**options)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))

        def uploaded_response(response):
            if (
                response.request.method == "POST"
                and response.url.endswith("/api/expenses")
                and response.status == 202
            ):
                uploaded.append(response.json()["id"])

        page.on("response", uploaded_response)
        page.goto(env.url)

        def chapter(text):
            chapters.append({"second": round(time.monotonic() - start, 2), "text": text})
            if args.record:
                page.evaluate(
                    """text => {
                    let box=document.getElementById('demo-caption');
                    if(!box){box=document.createElement('div');box.id='demo-caption';
                        box.style='position:fixed;bottom:18px;left:24px;right:24px;z-index:99999;'+
                            'padding:14px 20px;background:#101b32;color:white;border-radius:12px;'+
                            'font:18px sans-serif;box-shadow:0 4px 30px #0003;pointer-events:none';
                    }
                    const host=document.querySelector('dialog[open]')||document.body;
                    host.append(box);
                    box.textContent='Локальная демонстрация · '+text;
                }""",
                    text,
                )
                page.wait_for_timeout(args.pace * 1000)

        def login(who):
            page.locator('[name="email"]').fill(ACCOUNTS[who]["email"])
            key = "DEMO_ACCOUNTANT_PASSWORD" if who == "accountant" else "DEMO_EMPLOYEE_PASSWORD"
            page.locator('[name="password"]').fill(env.values[key])
            page.get_by_role("button", name="Войти в кабинет").click()
            expect(page.locator("#workspace")).to_be_visible()

        chapter(
            "Резервный режим: Qwen недоступна, решение проверяет человек"
            if args.expect_degraded
            else "Сотрудник видит расходы, статусы и причины решений"
        )
        login("anna")
        expect(
            page.locator(f'tr[data-expense="{data["cases"]["no-receipt"]["id"]}"]')
        ).to_be_visible()
        chapter("Анна подаёт чек на курс английского — 24 900 ₽")
        page.screenshot(path=str(output / "01-employee.png"), full_page=True)
        page.locator("#add-expense").click()
        photo = fresh_photo()
        page.locator('input[type="file"]').set_input_files(
            {"name": "english-receipt.png", "mimeType": "image/png", "buffer": photo}
        )
        chapter("Фото отправляется в приложение; оригинал сохраняется")
        page.get_by_role("button", name="Загрузить и распознать").click()
        expect(page.locator("#modal")).not_to_be_visible(timeout=45000)
        assert len(uploaded) == 1
        expense_id = uploaded[0]
        row = page.locator(f'tr[data-expense="{expense_id}"]')
        expect(row.locator(".badge")).to_have_text("Проверьте поля", timeout=120000)
        chapter("Распознанные поля проверяет сотрудник. Автоодобрения нет")
        row.click()
        expect(page.locator("#confirm-form")).to_be_visible()
        page.locator('#confirm-form [name="merchant_raw"]').fill("Skyeng")
        page.locator('#confirm-form [name="amount"]').fill("24900.00")
        page.locator('#confirm-form [name="purchased_at"]').fill("2026-12-10")
        page.locator('#confirm-form [name="category_id"]').select_option(
            str(data["categories"]["english"])
        )
        chapter("Категория — из политики компании; сумму и дату подтверждает человек")
        page.screenshot(path=str(output / "02-confirm.png"), full_page=True)
        page.get_by_role("button", name="Подтвердить и отправить").click()
        expect(page.locator("#modal")).not_to_be_visible()
        expect(row.locator(".badge")).to_have_text("На проверке")
        chapter("Заявка передана бухгалтеру, сотрудник видит новый статус")
        page.locator("#logout").click()
        login("accountant")
        chapter("Бухгалтер видит очередь сотрудников и принимает решения с основанием")
        page.locator(f'tr[data-expense="{expense_id}"]').click()
        page.locator('[name="reason"]').fill("Курс английского входит в политику компенсации")
        page.get_by_role("button", name="Одобрить", exact=True).click()
        expect(page.locator("#modal")).not_to_be_visible()
        chapter("Курс одобрен. История хранит автора и время решения")
        mixed_id = data["cases"]["mixed-pending"]["id"]
        page.locator(f'tr[data-expense="{mixed_id}"]').click()
        expect(page.locator('input[name="item"]')).to_have_count(2)
        page.locator('input[name="item"]').nth(1).uncheck()
        page.locator('[name="reason"]').fill("Курс компенсируется, подарочная кружка исключена")
        chapter("Смешанный чек: компенсируем курс 1 000 ₽, исключаем кружку 200,17 ₽")
        page.screenshot(path=str(output / "03-partial.png"), full_page=True)
        page.get_by_role("button", name="Одобрить", exact=True).click()
        expect(page.locator("#modal")).not_to_be_visible()
        page.locator("#registry-nav").click()
        page.locator("#add-expense").click()
        page.locator('[name="period_start"]').fill("2026-12-01")
        page.locator('[name="period_end"]').fill("2026-12-31")
        chapter("Собираем декабрьский реестр из принятых решений")
        page.get_by_role("button", name="Сформировать реестр").click()
        expect(page.locator("#modal-title")).to_contain_text("Реестр №")
        expect(page.locator("#modal .detail-amount")).to_contain_text(re.compile(r"29\s400"))
        chapter("Итого 29 400 ₽: курс 24 900, спорт 3 500, часть смешанного чека 1 000")
        with page.expect_download() as download:
            page.get_by_role("button", name="Скачать CSV").click()
        csv = Path(download.value.path()).read_text(encoding="utf-8-sig")
        assert "2490000" in csv and "350000" in csv and "100000" in csv
        page.screenshot(path=str(output / "04-registry.png"), full_page=True)
        chapter("CSV содержит суммы в копейках и причины исключений. Перевода денег здесь нет")
        page.locator("#close-modal").click()
        page.locator("#logout").click()
        login("anna")
        expect(page.locator(f'tr[data-expense="{expense_id}"] .badge')).to_have_text("В реестре")
        chapter("Анна видит результат в приложении и не спрашивает статус в переписке")
        page.locator(f'tr[data-expense="{expense_id}"]').click()
        expect(page.locator(".timeline")).to_contain_text("Бухгалтер")
        chapter("Можно восстановить путь заявки по истории. Модель не распоряжается деньгами")
        page.screenshot(path=str(output / "05-history.png"), full_page=True)
        page.locator("#close-modal").click()
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate(
            "document.body.scrollWidth <= innerWidth"
        ), "Mobile horizontal overflow"
        page.screenshot(path=str(output / "06-mobile.png"), full_page=True)
        if args.record:
            page.set_viewport_size({"width": 1440, "height": 1000})
        chapter("Работают мобильный веб, ручная проверка и прозрачные решения бухгалтера")
        video = page.video if args.record else None
        context.close()
        if video:
            video.save_as(str(output / "demo-backup.webm"))
        browser.close()
    anna = env.login("anna")["token"]
    sergey = env.login("sergey")["token"]
    with httpx.Client(base_url=env.url, timeout=15) as client:
        detail = client.get(
            f"/api/expenses/{expense_id}", headers={"Authorization": "Bearer " + anna}
        ).json()
        other = client.get(
            f"/api/expenses/{expense_id}", headers={"Authorization": "Bearer " + sergey}
        )
        assert other.status_code == 404
        owned = client.post(
            f"/api/expenses/{expense_id}/decision",
            headers={"Authorization": "Bearer " + anna},
            json={"status": "approved", "reason": "Must remain forbidden"},
        )
        assert owned.status_code == 403
        original = client.get(
            f"/api/expenses/{expense_id}/file", headers={"Authorization": "Bearer " + anna}
        )
        assert hashlib.sha256(original.content).digest() == hashlib.sha256(photo).digest()
    assert not errors, errors
    if args.expect_degraded:
        assert detail["runs"][0]["degraded"], "Expected an actual model failure/manual fallback"
    if args.require_model:
        run = detail["runs"][0]
        assert run["llm_provider"] == "local" and run["llm_model"] == "qwen2.5:7b-instruct"
        assert not run["degraded"], "Actual Qwen inference failed or response was invalid"
        assert run["tokens_in"] > 0 and run["tokens_out"] > 0, "Model usage must be real"
    result = {
        "started_at": started,
        "ended_at": now(),
        "elapsed_seconds": time.monotonic() - start,
        "scope": "Delivery technical rehearsal, not a spoken presentation rehearsal",
        "url": env.url,
        "version": version,
        "frozen_tag": frozen["tag"] if frozen else None,
        "frozen_commit": frozen["commit"] if frozen else None,
        "expense_id": expense_id,
        "registry_total_kopecks": 2940000,
        "source": "ocr",
        "model_run": {
            k: detail["runs"][0][k]
            for k in (
                "llm_provider",
                "llm_model",
                "degraded",
                "tokens_in",
                "tokens_out",
                "t_total_ms",
            )
        },
        "employee_cannot_approve": True,
        "other_employee_hidden": True,
        "original_preserved": True,
        "javascript_errors": errors,
        "chapters": chapters,
        "video_recorded": args.record,
    }
    save(output / "rehearsal.json", result)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "elapsed_seconds",
                    "registry_total_kopecks",
                    "model_run",
                    "javascript_errors",
                )
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.demo")
    parser.add_argument("--project", default="rddh-demo")
    parser.add_argument("--output", default="reports/lab6/rehearsal")
    parser.add_argument("--channel", default="")
    parser.add_argument("--record", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--expect-degraded", action="store_true")
    mode.add_argument("--require-model", action="store_true")
    parser.add_argument("--pace", type=float, default=9)
    run(parser.parse_args())
