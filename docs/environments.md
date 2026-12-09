# Окружения Lab 4

Все окружения используют одну систему из `compose.yml`. Для staging и production
подключаются `compose.monitoring.yml` и соответствующий override. Требуется Docker
Compose 2.24.4+ (тег `!override`), Docker Engine, Python 3.11 с `python-dotenv`.

| Настройка | Dev | Staging | Production |
| --- | --- | --- | --- |
| Compose | `compose.yml` | base + monitoring + staging | base + monitoring + production |
| `APP_ENV` | dev | staging | prod |
| Проект | стандартный локальный | `rddh-staging` | `rddh-production` |
| Данные/секреты | локальные | отдельные | отдельные |
| API/UI | локальные порты | loopback, offset 100 | loopback, offset 200 в примере |
| Образы при выпуске | dev build | SHA | тот же SHA |
| Проверка модели | Qwen по профилю | Qwen по профилю | та же Qwen по профилю |
| Метрики/логи/трейсы | Jaeger в base | полный Grafana-стек | тот же стек |

Имена volumes автоматически включают имя проекта. Переключение env-файла без смены
проекта **не изолирует данные**. В CI используется собственный проект на одноразовой VM.

## Поднять staging

```bash
python scripts/init_environment.py --environment staging --output .env.staging --port-offset 100
docker compose --env-file .env.staging -p rddh-staging -f compose.yml -f compose.monitoring.yml -f compose.staging.yml up -d --build --wait --wait-timeout 300
```

Генератор создаёт секреты один раз и отказывается перезаписывать файл. `.env.*`
исключены из git. Пароли демо-аккаунтов применяются только при первом seed БД;
изменение env не меняет существующие пароли PostgreSQL, приложения или Grafana.

| Интерфейс | Staging URL |
| --- | --- |
| Приложение через API | http://localhost:8100 |
| Кабинеты | http://localhost:3100 и http://localhost:3101 |
| Grafana | http://localhost:3102/d/rddh-overview |
| Prometheus | http://localhost:9190 |
| Alertmanager | http://localhost:9193 |
| Jaeger | http://localhost:16786 |

Логин Grafana — `GRAFANA_USER`, пароль — `GRAFANA_PASSWORD` из своего `.env.staging`.
У приложения логины `employee@example.test`, `accountant@example.test`, пароли —
`EMPLOYEE_PASSWORD`, `ACCOUNTANT_PASSWORD`. Секреты в отчёты не копировать.

## Поднять production с теми же файлами

```bash
python scripts/init_environment.py --environment prod --output .env.production --port-offset 200
docker compose --env-file .env.production -p rddh-production -f compose.yml -f compose.monitoring.yml -f compose.production.yml up -d --build --wait --wait-timeout 300
```

Для настоящего выпуска вместо `--build` используется [deploy.py](../scripts/deploy.py)
с готовыми образами. Для публикации необходим собственный хост и HTTPS reverse proxy
на loopback API. Мониторинг/БД/S3/Redis напрямую в интернет не публикуются.

## Модель

По умолчанию модель не скачивается; недоступность явно переводит расход на ручную
проверку. Для реальной Qwen в нужном проекте запустите отдельно:

```bash
docker compose --env-file .env.staging -p rddh-staging -f compose.yml -f compose.monitoring.yml -f compose.staging.yml --profile local-llm up -d llm_runtime
docker compose --env-file .env.staging -p rddh-staging -f compose.yml -f compose.monitoring.yml -f compose.staging.yml --profile local-llm run --rm model_init
```

Загрузка требует места под модель (~5 ГБ) и ресурсов инференса. Не задавайте
`COMPOSE_PROFILES=local-llm` для CD с `--wait`: `model_init` — одноразовая задача;
её нужно успешно выполнить до приёмки настоящего инференса. Без профиля CD сохраняет
уже запущенный runtime. Автоматической смены модели на облачный сервис нет.

## Остановка и данные

Повторный `up`, deploy и rollback сохраняют volumes. Остановка: та же команда Compose
с `stop`. `down -v` допустим только для одноразового CI, он удаляет данные. Перед
обновлением production оператор делает резервную копию PostgreSQL и S3. Миграции
0003/0004 расширяют схему; обратное удаление таблиц при rollback не выполняется.
