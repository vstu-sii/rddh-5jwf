# Demo Day: отдельный стенд и сброс одной командой

Показ в Lab 6 разрешён преподавателем локально (подтверждено владельцем проекта).
Этот инструмент обслуживает только `rddh-demo*` с `APP_ENV=staging` и
`DEMO_ENVIRONMENT=1`. Публичного reset endpoint и общего TRUNCATE нет.

```bash
pip install --require-hashes -r locks/browser.lock
python scripts/demo-seed/seed.py init
python scripts/demo-seed/seed.py start --build
python scripts/demo-seed/seed.py reset
```

Создание `.env.demo` одноразовое; повторный init отказывается перезаписывать секреты.
После подготовки сброс сценария — **одна команда**:

```bash
python scripts/demo-seed/seed.py reset
```

## Доступы и данные

| Актор | Логин | Секрет в своём .env.demo |
| --- | --- | --- |
| Анна, сотрудник | anna.demo@example.test | DEMO_EMPLOYEE_PASSWORD |
| Сергей, сотрудник | sergey.demo@example.test | DEMO_EMPLOYEE_PASSWORD |
| Елена, бухгалтер | elena.demo@example.test | DEMO_ACCOUNTANT_PASSWORD |

Приложение http://localhost:8400, отдельные кабинеты http://localhost:3400 и
http://localhost:3401, Grafana http://localhost:3402/d/rddh-overview. Данные вымышлены;
название компании прямо помечает демонстрационный характер.

Семь расходов: фото английского курса 24 900 ₽ на проверке, спорный курс 12 900 ₽,
одобренный спорт 3 500 ₽, отклонённый ужин 1 800 ₽, смешанный чек 1 200,17 ₽,
ноябрьский курс 9 000 ₽ в реестре и такси без чека 680 ₽. Отдельно есть ноябрьский
реестр на 9 000 ₽. Новая подача фото и декабрьский реестр выполняются во время показа.

Все статусы получаются обычными API-операциями с исходными файлами, worker и
подтверждениями человека. Распознавание не подменяется заранее написанным ответом.
При недоступной Qwen явно работает деградация/ручная проверка.

Для нормального режима после base start запустить установленную модель:
`python -m scripts.demo_seed.model start --gpu --warm`.
Установка проверенного GGUF один раз и проверки реального inference описаны в
[qwen.md](../../docs/demo/qwen.md). Обычная репетиция с обязательным ответом Qwen:
`python -m scripts.demo_seed.rehearse --channel chrome --require-model`.

## Что очищает reset

Worker временно останавливается и возвращается в finally. Владелец данных
expense_store в транзакции очищает расходы, реестры и дневные бюджеты **только
выделенной демо-компании**, сохраняет её пользователей/категории, затем удаляет
только её S3 keys. При незавершённой очистке список ключей сохраняется в локальном
state; команда завершается ошибкой, следующий reset повторяет уборку. SQL и S3
не составляют единую распределённую транзакцию.

Чужие компании, расходы, пользователи и глобальный справочник продавцов не удаляются.
Проверка с реальным чужим sentinel: `python -m scripts.demo_seed.check_reset`.
Оператор выполняет reset перед репетицией, когда выступающий не редактирует заявки.

## Фриз

```bash
python scripts/demo-seed/seed.py freeze --tag v1.0.2-demo.2
python scripts/demo-seed/seed.py status
```

Перед freeze нужны образы, собранные на этом теге через `start --build`.
Фриз сохраняет image IDs, commit, fingerprint и копию Compose/monitoring. С этого
момента `start --build` запрещён; `start` использует сохранённые конфиги и локальные
образы без скачивания. Drift останавливает запуск. Reset данных остаётся разрешён.
Для нового выпуска готовят новый кандидат отдельно; рабочий фриз не снимают во время
демо. Подробности и фактическое время — [freeze.md](../../docs/demo/freeze.md).

Репетиция: `python -m scripts.demo_seed.rehearse --channel chrome --expect-degraded`.
Для Linux убрать channel и установить Chromium: `python -m playwright install chromium`.

На подготовленном Windows-компьютере зависимости уже находятся в `.venv`:
вместо `python` можно вызывать `.venv\Scripts\python.exe` из корня репозитория.
Для первого запуска в новом окружении также выполнить
`python -m playwright install chromium ffmpeg` (для записи резервного видео).
