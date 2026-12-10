"""Verify the local video fallback opens offline, decodes frames and meets the 2–5 min target."""

import argparse
import hashlib
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from scripts.lab5.common import save

PLAYER = """<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>РДДХ — резерв демо</title>
<style>body{margin:24px;background:#101b32;color:#edf2ff;font:18px system-ui}
video{display:block;width:min(1280px,96vw);max-height:78vh;background:#000;border-radius:12px}
p{max-width:1000px;line-height:1.5}a{color:#a9c9ff}</style>
<h1>РДДХ: локальная запись рабочего сценария</h1>
<p>Резерв при недоступной сети или стенде. Это запись с локального демо-окружения,
не текущий ответ модели и не публичный прод. Решение о компенсации принимает бухгалтер.</p>
<video id="backup" controls preload="auto" src="demo-backup.webm"></video>
<p>Начать воспроизведение — кнопка ▶. Файл работает без интернета и приложения.</p>
</html>"""


def verify(folder, channel=None, require_duration=True):
    folder = Path(folder).resolve()
    media = folder / "demo-backup.webm"
    if not media.is_file():
        raise FileNotFoundError("Record the demo video before declaring Plan B ready")
    (folder / "index.html").write_text(PLAYER, encoding="utf-8")
    with sync_playwright() as play:
        browser = play.chromium.launch(channel=channel)
        context = browser.new_context(offline=True, viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        started = time.monotonic()
        page.goto((folder / "index.html").as_uri())
        page.wait_for_function("document.getElementById('backup').readyState >= 2", timeout=3000)
        opened = time.monotonic() - started
        duration = page.locator("video").evaluate("v=>v.duration")
        page.locator("video").evaluate("v=>{v.currentTime=2;v.muted=true;return v.play()}")
        page.wait_for_function("document.getElementById('backup').currentTime>2.1", timeout=3000)
        page.locator("video").evaluate("v=>v.pause()")
        page.screenshot(path=str(folder / "offline-player.png"), full_page=True)
        browser.close()
    result = {
        "offline": True,
        "first_decoded_frame_seconds": opened,
        "duration_seconds": duration,
        "bytes": media.stat().st_size,
        "sha256": hashlib.sha256(media.read_bytes()).hexdigest(),
        "duration_in_2_to_5_minutes": 120 <= duration <= 300,
        "playback_verified": True,
    }
    save(folder / "backup-check.json", result)
    assert opened <= 3, "Video backup opens too slowly"
    if require_duration:
        assert 120 <= duration <= 300, "Record a real 2–5 minute walkthrough"
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", default="docs/demo/media")
    parser.add_argument("--channel", default="")
    parser.add_argument("--short-ci", action="store_true")
    args = parser.parse_args()
    print(json.dumps(verify(args.folder, args.channel or None, not args.short_ci)))
