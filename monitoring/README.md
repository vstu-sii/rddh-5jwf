# Мониторинг RDDH

Запуск — [environments.md](../docs/environments.md). В Grafana provisioned четыре
источника: Prometheus, Loki, Jaeger, Alertmanager; дашборд `rddh-overview`.

| Столп | Путь |
| --- | --- |
| Метрики | API/store/worker/OCR/LLM/audit exporter → Prometheus, каждые 10 секунд |
| Логи | JSON → ограниченные файлы app-logs → Alloy → Loki |
| Трейсы | OpenTelemetry + tracecontext HTTP → Jaeger → Grafana |
| Алерты | Prometheus rules → Alertmanager webhook → audit sink → Loki |

Дашборд показывает шесть exporters, HTTP p95, дневные бюджеты, реальные usage токены,
отказы, деградацию, журналы и таблицу трейсов LLM. В логе есть `trace_id` со ссылкой
в Jaeger. Выберите trace в таблице для просмотра общей цепочки. Попытки LLM отмечают
провайдера/модель, время, usage, retry и причину ошибки; содержимое документов по
умолчанию не экспортируется (`LLM_TRACE_CAPTURE_CONTENT=0`). Логи HTTP используют
шаблоны маршрутов; query strings, пароли и исключения с payload не записываются.

## Проверить

```bash
python scripts/infrastructure_smoke.py
python scripts/monitoring_preview.py --channel chrome  # Windows с установленным Chrome
```

Первый скрипт создаёт синтетическую компанию, проверяет права, конкурентный бюджет,
рестарт, 429, деградацию и настоящую доставку алертов. Не вызывает платного провайдера.
Второй использует Playwright, входит в Grafana, проверяет ошибки datasource/JavaScript
и сохраняет screenshot. На Linux установите Chromium (`python -m playwright install chromium`)
и уберите `--channel chrome`. Отчёты — `reports/lab4/`, секреты туда не выгружаются.

## Алерты и реакция

| Алерт | Условие | Реакция |
| --- | --- | --- |
| RddhTokenBudgetWarning | дневной максимум ≥80%, 10 с | проверить тестовый/аномальный пользовательский расход |
| RddhTokenBudgetCritical | ≥90%, 10 с | проверить деградацию и доступность ручной проверки |
| RddhProviderUsageOverrun | usage превысил резерв | проверить токенизацию, не повышать лимит вслепую |
| RddhServiceDown | exporter недоступен 30 с | проверить health/logs соответствующего сервиса |
| RddhWorkerStalled | нет успешного цикла worker | проверить очередь, store, OCR и LLM |

Audit sink хранит последние 200 событий в памяти и пишет их в Loki; `/events` требует
service token. Внешняя почта/мессенджер не настроены. После рестарта sink память пуста,
история остаётся в Loki. Promtool проверяет синтаксис правил и ожидаемые срабатывания
в `prometheus/alerts.test.yml`, также это делает Infrastructure CI.

## Практические ограничения

Prometheus/Loki хранят семь суток на диске одного хоста; Jaeger — в памяти и теряет
историю при рестарте. Все порты мониторинга привязаны к localhost, Grafana требует
пароль. Alloy читает только журналы приложения, Docker socket не монтируется.
PostgreSQL/Redis/S3 не имеют отдельных инфраструктурных exporters: их доступность
видна через readiness и прикладной контур. HA, долговечные трейсы и резервное
копирование мониторинга не заявлены. Эти ограничения отражены в ADR-0004.
