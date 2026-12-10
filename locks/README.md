# Зафиксированные зависимости Lab 5

| Файл | Назначение |
| --- | --- |
| runtime.lock | 57 прямых/транзитивных Python-пакетов, версии и SHA256 артефактов |
| dev.lock | Runtime + тесты/линтер: 62 пакета |
| browser.lock | Dev + Playwright: 65 пакетов |
| images.json | Digest 12 внешних image references |
| model.json | Qwen2.5:7b-instruct, registry manifest и digest; веса не скачивались |

Lockfiles universal для Python 3.11; платформенные зависимости имеют markers.
Docker устанавливает `runtime.lock` с `--require-hashes`. CI и релизные проверки
используют dev/browser locks. Внешние образы закреплены в `compose.release.yml`;
app/OCR фиксируются image ID и архивом конкретного релиза.

Исходные ограничения остаются в `requirements*.txt`. Обновление выполняется
осознанно, с последующим полным прогоном. Генератор: **uv 0.9.17**:

```bash
python -m pip install uv==0.9.17
uv pip compile requirements.txt --universal --python-version 3.11 --generate-hashes --output-file locks/runtime.lock
uv pip compile requirements-dev.txt --constraint locks/runtime.lock --universal --python-version 3.11 --generate-hashes --output-file locks/dev.lock
uv pip compile requirements-browser.txt --constraint locks/dev.lock --universal --python-version 3.11 --generate-hashes --output-file locks/browser.lock
python scripts/check_locks.py
```

Qwen manifest digest: `sha256:845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`.
`model_init` в release override скачивает прежнюю Qwen и отказывается принимать
изменившийся digest. Проверка без скачивания/инференса:
`python scripts/verify_model.py --url http://<доступный-ollama>:11434`.
Наличие manifest lock не считается проверкой реальных весов или качества модели.
Формат digest из [Ollama `/api/tags`](https://docs.ollama.com/api/tags) нормализуется:
API возвращает hex, registry manifest использует префикс `sha256:`; сравнивается полный хеш.

Python base закреплён digest в Dockerfile; Tesseract устанавливается из фиксированного
Debian snapshot 2025-10-15. Повторяется состав сборки, не заявляется побайтовая
идентичность OCI image: временные метаданные установщиков могут различаться.
