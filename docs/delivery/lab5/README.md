# Lab 5 — Delivery: Testing Deliverables

Дата: 10 декабря 2026. Ветка `lab5-delivery-testing`. Поставка роли Delivery;
продуктовые измерения, ablation и отчёты других ролей не объявляются её результатом.

| Шаг методички | Поставка | Статус |
| --- | --- | --- |
| Нагрузка | [load-testing.md](../../load-testing.md), load.py, CSV/JSON | полный mixed PDF/photo прогон, обе границы найдены |
| Отказы | [failure-scenarios.md](../../failure-scenarios.md), failures.py | 6 реальных сценариев, исходные записи/файлы сохранены |
| Версия | [release.md](../../release.md), locks/, compose.release.yml | candidate v1.0.1-rc.1; исторический v1.0.0 сохранён |
| Надёжность | [reliability.md](../../reliability.md), JSONL/JSON, screenshot | 17,31 минуты реального локального наблюдения; удалённая неделя не измерена |

Код: PostgreSQL/S3 failures → 503 и Retry-After; backend 5xx не раскрываются клиенту;
мутации автоматически не повторяются. Таймауты DB/S3 заданы явно. Версии Python,
транзитивных зависимостей, base/infra images и Qwen manifest закреплены. Скачивание
другой версии Qwen не проходит bootstrap digest check. Платные ресурсы не создавались.

Прогоны создают отдельные синтетические компании. Поиск аппаратного предела идёт с
повышенными бюджетами только в env стенда; production policy не меняется. Отказы
выполняются только в rddh-lab5*, без удаления volumes, с восстановлением в finally.

## Как показать

1. Открыть load-testing.md: профиль, ступени, p95, первый нарушенный порог и план.
2. Открыть CSV: 400 завершённых загрузок, 50/50 фото/PDF на каждой ступени, не только HTTP 202.
3. `python -m scripts.lab5.failures`: показать 503 при DB down, Redis outbox,
   degraded/needs_review, две timeout-попытки и чтение исходного файла после старта S3.
4. Grafana http://localhost:3302/d/rddh-overview, свои credentials из `.env.lab5`:
   6 exporters, p95, события `dependency.unavailable`, ноль firing в финальном snapshot.
5. Показать release tag, locks и workflow Reliability; пройти короткую проверку с
   `--recognition-samples 8`. Полный regression/evals/attack прогон кандидата —
   [release-checks/](release-checks/) после фиксации тега; CI artifacts привязаны к SHA.

## Границы сдачи

Измерен стенд, а не публичный production. 17 минут не объявляются неделей uptime.
Все модельные сценарии в этом прогоне используют отказ настоящего провайдера и
деградацию: веса Qwen не скачаны, latency/throughput живой Qwen неизвестны.
Ручное подтверждение сотрудником и решение бухгалтера остаются обязательными.
Прежние отчёты Quality по v1.0.0 остаются историческими; новый тег проверяется отдельно.
