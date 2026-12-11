# RDDH — Учёт расходов по чекам и выпискам

[![CI](https://github.com/vstu-sii/rddh-5jwf/actions/workflows/ci.yml/badge.svg)](https://github.com/vstu-sii/rddh-5jwf/actions/workflows/ci.yml)

Проект курса «Системы искусственного интеллекта» (ВолгГТУ, магистратура).

## О проекте

Бухгалтер небольшой компании или человек с общим бюджетом вручную разносит чеки и банковские выписки по категориям расходов. Чек приходит фотографией, выписка — таблицей, а категория часто не следует напрямую из названия продавца. Часть разноски — жёсткие правила, часть — привычки конкретного человека.

Проект помогает автоматически категоризировать операции по российским чекам и выпискам так, чтобы месяц сходился с фактом, а разбирать руками нужно было только по-настоящему спорные случаи.

Подробности — в [`docs/prd.md`](docs/prd.md) (сегмент, боли, North Star) и [`docs/glossary.md`](docs/glossary.md) (глоссарий команды).

## Прод

**URL:** https://rddh-hello-world.onrender.com

URL принадлежит существующему сервису лабы 1. Для Lab 3 преподаватель разрешил пропустить публичный URL. Текущие нагрузочные и аварийные прогоны выполняются на отдельном локальном стенде; удалённый CD и uptime production пока не подтверждены. Статус — в [docs/reliability.md](docs/reliability.md), подготовленный механизм выпуска — в [docs/deploy.md](docs/deploy.md).

## Demo Day — Lab 6, Delivery

Для Lab 6 преподаватель также разрешил **локальный показ и локальное видео**.
Демо: **http://localhost:8400**, Grafana: http://localhost:3402/d/rddh-overview.
Замороженный релиз: **`v1.0.2-demo.2`**. Дата предварительно 11.12.2026, время неизвестно.

[Подготовить окружение и аккаунты](scripts/demo-seed/README.md),
[сценарий оператора](docs/demo/delivery-runbook.md),
[видео и план Б](docs/demo/plan-b.md), [фриз](docs/demo/freeze.md),
[протокол проверок](docs/delivery/lab6/README.md).
Сброс данных: `python scripts/demo-seed/seed.py reset`.
После фриза новые сборки запрещены. 11.12.2026 к тем же прикладным образам
подключена закреплённая Qwen2.5:7b-instruct в Ollama на GPU. Проверен настоящий
путь от загрузки фото до ответа модели и сохранения результата.
[Запуск и прогрев Qwen](docs/demo/qwen.md),
[протокол интеграции](docs/delivery/lab6/qwen/README.md).
Резервное видео показывает ранее проверенный режим ручной деградации.

Роль Product: [сценарий на 10 минут](docs/demo/scenario.md),
[презентация (PDF)](docs/demo/presentation.pdf), [исходник PPTX](docs/demo/presentation.pptx).
Сценарий собран по фактам отчётов; две полные устные репетиции ещё не проведены.

## Структура репозитория

```
.
├── app/                     # Совместимая точка входа API
├── backend/                 # API, expense_store, worker, OCR, LLM-транспорт, модели входа
├── frontend/app/            # Рабочий адаптивный UI сотрудника и бухгалтера
├── migrations/              # Версионированные транзакционные SQL-миграции
├── stubs/                   # HTTP-заглушка для ещё не реализованных сервисов C4
├── frontend/prototype/      # Кликабельный прототип UI + скриншоты
├── database/
│   ├── schema.sql           # Схема PostgreSQL (baseline)
│   ├── erd.puml             # ERD
│   └── migrations/          # Правила миграций
├── tests/                   # Тесты
├── scripts/quality/         # Проверки DoD, валидатор golden dataset, раннер evals
├── schemas/                 # JSON-схемы: golden-запись и ответ LLM
├── prompts/                 # Версионированные промпты (categorize.v1.md)
├── docs/
│   ├── architecture/        # C4 (context, container) в PlantUML + отрендеренные SVG
│   ├── adr/                 # Архитектурные решения с ценой решения
│   ├── quality/             # DoD, golden dataset, тест-план, модель угроз
│   └── ...                  # PRD, use cases, ресёрч, модели, эксперименты, деплой
├── .github/
│   ├── workflows/ci.yml     # CI: lint, format, test, aact, schema, build, compose
│   └── PULL_REQUEST_TEMPLATE.md
├── aact.config.ts           # Правила проверки архитектуры (aact)
├── compose.yml              # Рабочая система + OpenTelemetry / Jaeger
├── compose.dev.yml          # Совместимый include основного Compose
├── .env.example             # Переменные окружения (шаблон)
├── Dockerfile
├── render.yaml              # Blueprint для деплоя на Render.com
├── requirements.txt         # Зависимости приложения
└── requirements-dev.txt     # + зависимости для разработки (lint, тесты)
```

Архитектура и как её проверять — [docs/architecture/README.md](docs/architecture/README.md).

Структуру дополняем по мере роста проекта — решает команда.

Архитектурные решения и их цена — в [`docs/adr/README.md`](docs/adr/README.md).

## Как поднять лабораторную 3

Требуются Docker Engine и Compose v2 с поддержкой `include` (2.20+).

```bash
cp .env.example .env             # PowerShell: Copy-Item .env.example .env
# Если .env уже есть после лабы 2, сохраните его и добавьте новые переменные из шаблона.
docker compose up -d --build --wait --wait-timeout 300
```

| Что | Адрес |
| --- | --- |
| Кабинеты сотрудника и бухгалтера | http://localhost:3000 / http://localhost:3001 |
| UI и Backend API | http://localhost:8000 |
| OpenAPI публичного приложения | http://localhost:8000/docs |
| Readiness: API + PostgreSQL + S3 + Redis | http://localhost:8000/health/ready |
| Трейсы вызовов модели | http://localhost:16686 |

Вход в локальную синтетическую компанию: `employee@example.test` (сотрудник) или
`accountant@example.test` (бухгалтер), пароль обоих по умолчанию `demo-password`.
Пароли меняются через `EMPLOYEE_PASSWORD` / `ACCOUNTANT_PASSWORD` **перед первым seed**.
В проде обязательны собственные пароли, `SESSION_SECRET` и `SERVICE_TOKEN`.
Существующие учётные записи повторный seed не меняет.

Загрузите фото/PDF (до 5 МБ каждый), дождитесь распознавания, откройте строку, проверьте
поля и отправьте. Войдите бухгалтером, примите решение с причиной, создайте реестр за даты
покупок. В смешанном чеке можно выбрать только компенсируемые позиции.

По умолчанию вся прикладная система работает с явной ручной проверкой при недоступности
модели. Для настоящей локальной Qwen:

```bash
docker compose --profile local-llm up -d
# model_init автоматически скачивает qwen2.5:7b-instruct (~5 ГБ).
docker compose logs -f model_init
```

После успешной загрузки модели отправьте новый чек. UI → API → очередь → worker →
OCR/PDF → LLM → PostgreSQL — настоящий путь запроса. Оригиналы сохраняются в S3.
Результаты миграций находятся в `schema_migration`; существующая база лабы 2 обновляется
без удаления volume. Повторный `up` сохраняет заявки. Старая команда
`docker compose -f compose.dev.yml up --build` поддерживается.

### Проверка

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate; PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -q
ruff check .
ruff format --check .
python scripts/smoke_prototype.py

# Настоящий браузер, PDF + фото + частичная выплата + CSV + мобильный экран
pip install -r requirements-browser.txt
python -m playwright install chromium
python scripts/browser_smoke.py       # Windows с установленным Chrome: --channel chrome

# Проверка восстановления; временно останавливает Redis именно этого Compose
python scripts/recovery_smoke.py
```

Отчёты локальных прогонов — `reports/`, результаты приёмки в репозитории —
[docs/delivery/lab3/](docs/delivery/lab3/). Данные smoke синтетические и остаются в локальной БД.
Только `expense_store` подключён к сети `data` и владеет PostgreSQL/S3 (ADR-0002).
Независимый запуск одного `uvicorn app.main:app` требует доступных `EXPENSE_STORE_URL`,
`REDIS_URL` и совпадающего `SERVICE_TOKEN`.

## Lab 4: инфраструктура Delivery

Staging, мониторинг, лимиты и выпуск с откатом — [отчёт Lab 4](docs/delivery/lab4/README.md).
Запуск с отдельными секретами и портами — [окружения](docs/environments.md),
дашборд и алерты — [monitoring](monitoring/README.md), политика — [лимиты](docs/limits.md).
CI `Infrastructure` проверяет эти функции на реальном Compose.

`.github/workflows/deploy.yml` после включения `DEPLOY_ENABLED` и подготовки SSH-хоста
доставляет одну проверенную ревизию через staging в production. Настройка и откат —
[deploy.md](docs/deploy.md). Удалённый хост пока не настроен. По согласованию с
преподавателем публичный URL для Lab 3 не требуется; платные ресурсы не создавались.

## Качество и безопасность

## Lab 5: нагрузка, отказы и релиз

Delivery: [нагрузка и найденный предел](docs/load-testing.md),
[реальные отказы зависимостей](docs/failure-scenarios.md),
[измеренная надёжность](docs/reliability.md), [версия и locks](docs/release.md).
Отчёты, команды показа и границы результатов — [docs/delivery/lab5/](docs/delivery/lab5/README.md).
Workflow `Reliability` повторяет короткие эксперименты на PR и release candidate tag.

## Качество и безопасность

Артефакты роли Quality & Safety: [DoD команды](docs/quality/dod.md), [golden dataset](docs/quality/golden-dataset/README.md), [тест-план](docs/quality/test-plan.md), [модель угроз](docs/quality/threat-model.md).

Артефакты AI Engineer для Lab 5 доступны в [документации AI](docs/ml-documentation.md), [отчёте по финальным метрикам](docs/ml-final-metrics.md) и [записке об ablation](docs/experiments/lab5.md).

Все проверки запускаются одной командой и возвращают exit code (0 — можно мёржить):

```bash
pip install jsonschema pyyaml   # нужны для полной валидации

python scripts/quality/check_dod.py            # все критерии DoD
python scripts/quality/check_dod.py --ci      # только блокирующие мёрж
python scripts/quality/check_golden.py docs/quality/golden-dataset/v1.jsonl
python scripts/quality/run_evals.py --dataset docs/quality/golden-dataset/v1.jsonl --provider baseline
```

Первые три гоняются в CI на каждый PR (джобы `quality` и `evals-smoke`), поэтому «зелёный CI» означает в том числе, что golden dataset валиден и критерии DoD выполнены.

## Ветвление и Pull Request

- Ветка на задачу: `lab<N>-<role>-<short-topic>`, например `lab1-delivery-initiation`.
- `main` — защищённая ветка: мёрж только через PR, CI обязателен и должен быть зелёным.
- Заголовок PR для лабораторных: `Lab<N>: <Role> — <Deliverable>`.
- Шаблон PR подтягивается автоматически из [`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md).
- Секреты живут только в `.env` (не коммитится); в репозитории — только `.env.example`.

## Команда

| Роль | Отвечает за |
|---|---|
| Product / VO | Сегмент, боли, гипотезы, глоссарий, общий язык |
| AI Engineer | Ресёрч, кандидаты моделей, эксперименты, ADR |
| Delivery | Репозиторий, окружение, CI, прод |
| Quality & Safety | Критерии успеха, метрики, golden dataset, DoD |

Состав команды и контакты — во внутренней документации курса.

## CI

Workflow `.github/workflows/ci.yml` гоняется на каждый PR и пуш в `main`:

| Job | Что проверяет |
| --- | --- |
| `lint-and-test` | `ruff check`, `ruff format --check`, `pytest` |
| `architecture` | `aact check` по C4 Container — 0 нарушений |
| `schema` | `database/schema.sql` накатывается на чистый PostgreSQL 16 |
| `build` | Сборка Docker-образа API |
| `compose` | Рабочая система, миграции, API smoke и браузерная приёмка с artifacts |

Мёрж в `main` заблокирован, пока CI не зелёный.
