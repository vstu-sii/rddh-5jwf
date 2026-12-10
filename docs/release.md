# Версия Demo Day — Delivery Lab 5

Кандидат релиза: **`v1.0.1-rc.1`**. Он фиксирует новую поставку Delivery; существующий
`v1.0.0`, на котором Quality провёл предыдущий прогон, не перемещается и не удаляется.
Итоги проверок нового кандидата — [delivery/lab5](delivery/lab5/README.md).
Тег указывает на `f8440c75c50b21a7c9e4ee33f44a3cf30836d0f8`; отдельный прогон этого
checkout прошёл 6/6 quality-gates, 104 теста и 9/9 offline eval gates.

## Зафиксированный состав

- Python 3.11.14 slim-bookworm с digest, runtime/dev/browser lockfiles с хешами.
- Внешние контейнеры — digest references из `compose.release.yml`.
- Tesseract — фиксированный Debian snapshot 2025-10-15, версия записывается в image.
- Прежняя Qwen2.5:7b-instruct — manifest и digest в `locks/model.json`; init проверяет
  совпадение digest. Реальные веса в локальной приёмке не загружались.
- `scripts/release_manifest.py` записывает commit, отпечаток runtime-исходников,
  хеши locks, реально установленные Python-пакеты и image IDs.

Это воспроизводимость исходников и состава. Побайтовая идентичность образов после
новой сборки не обещается. Для точного восстановления образов используется архив
`docker save` с checksum из workflow Deploy; релиз не пересобирается на хосте.

## Сборка и проверка кандидата

В чистом checkout выбранного тега:

```bash
git checkout v1.0.1-rc.1
python -m venv .venv
# Активировать .venv своей оболочкой
pip install --require-hashes -r locks/dev.lock
python scripts/check_locks.py
docker build --target app -t rddh-app:lab5 .
docker build --target ocr -t rddh-ocr:lab5 .
python -m scripts.lab5.init
docker compose --env-file .env.lab5 -p rddh-lab5 -f compose.yml -f compose.monitoring.yml -f compose.release.yml -f compose.staging.yml up -d --no-build --wait --wait-timeout 300
python -m scripts.release_manifest --ref v1.0.1-rc.1
python -m scripts.quality.release_run --ref v1.0.1-rc.1 --output-dir reports/lab5/release-checks
```

`release_run` использует отдельный checkout тега. Новый `--output-dir` сохраняет
исторические отчёты Quality по v1.0.0. Для aact в quality-gates нужен Node 22 и
доступ к npm; CI устанавливает Node явно. Полный golden baseline/offline и набор
атак проверяют контракт/защиту, не заменяют измерения настоящей Qwen.

Workflow **Reliability** работает на PR/main и тегах `v*-rc.*`: ставит locked deps,
гоняет регрессию/evals/атаки, собирает pinned Compose, выполняет короткую нагрузку,
настоящие отказы и записывает provenance. Его короткая нагрузка не заменяет полный
локальный поиск предела: там меньше образцов и ступеней.

## Настоящая модель при наличии ресурсов

```bash
docker compose --env-file .env.lab5 -p rddh-lab5 -f compose.yml -f compose.monitoring.yml -f compose.release.yml -f compose.staging.yml --profile local-llm up -d llm_runtime
docker compose --env-file .env.lab5 -p rddh-lab5 -f compose.yml -f compose.monitoring.yml -f compose.release.yml -f compose.staging.yml --profile local-llm run --rm model_init
```

Init загружает веса и проверяет digest; при несовпадении завершается ошибкой. Только
после успешной проверки можно подписывать цифры как относящиеся к закреплённой Qwen.
Одноразовый init не включается в CD `up --wait`; действует порядок из environments.md.

## Эксплуатационные границы

Дневные бюджеты в `.env.lab5` повышены **только для синтетической нагрузки**. Лимиты
production не менялись. Удалённый production/неделя его uptime не подтверждены:
сервер не подключён. Выпуск в имеющийся SSH-контур и откат описаны в [deploy.md](deploy.md).
Релизный кандидат предназначен для воспроизводимой приёмки и решения команды о демо.
