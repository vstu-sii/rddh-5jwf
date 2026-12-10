# Выпуск Lab 4 и история деплоя Lab 3

## Текущий способ: Compose, staging → production

Публичный URL для Lab 3 разрешено пропустить преподавателем (сообщено владельцем
9 декабря 2026). Инструкция Render ниже сохранена как история, выполнять её для
текущей локальной приёмки не требуется. Платная инфраструктура не создавалась.
Для Lab 4 подготовлен самостоятельный SSH/CD-контур; настоящий удалённый сервер
пока не подключён, поэтому автоматический удалённый выпуск не заявлен выполненным.

### Что делает workflow

В Lab 5 к общему Compose добавлен `compose.release.yml`: внешние images закреплены
digest, сборка app/OCR использует hash-locked Python dependencies. `deploy.py`
подключает overlay для новых релизов и сохраняет исходный рецепт старых при rollback.
Проверенный кандидат, версии и provenance — [release.md](release.md).

1. `Infrastructure` и обычный `CI` проверяют main. Deploy запускается после Infrastructure
   и через GitHub API проверяет успех **обоих** workflows для того же SHA.
2. SHA должен оставаться текущим main; PR/fork-код не получает deploy-секретов.
3. Собираются app/OCR images с тегом SHA, архив с checksum и версия Compose-конфигурации.
4. Один архив доставляется сначала на staging, затем на production. Пересборки на
   сервере нет. Healthchecks и `/version` должны подтвердить выпуск.
5. Неуспешный кандидат возвращает предыдущий успешный манифест. История меняется
   только после успеха. Параллельные изменения защищены lock и Actions concurrency.

`DEPLOY_ENABLED` по умолчанию отсутствует: workflow честно сообщает, что сервер не
настроен. Локальная Infrastructure-приёмка при этом обязательна и продолжает работать.

### Подготовить имеющийся Linux-хост

Нужны SSH, Docker Engine и Compose 2.24.4+, Python 3.11 + venv, место под образы,
PostgreSQL/S3/метрики и модель, если она запускается. У deploy-пользователя должны
быть права на Docker и `/opt/rddh`; это привилегированный технический аккаунт.
Хост, DNS и HTTPS настраивает владелец инфраструктуры. Скрипт их не покупает и не создаёт.

Выполнить на хосте из проверенного checkout (используя выбранного deploy-пользователя):

```bash
sudo install -d -o "$USER" -m 750 /opt/rddh /opt/rddh/shared /opt/rddh/releases /opt/rddh/state
python3 -m venv /opt/rddh/venv
/opt/rddh/venv/bin/pip install python-dotenv==1.0.1
/opt/rddh/venv/bin/python scripts/init_environment.py --environment staging --output /opt/rddh/shared/staging.env --port-offset 100
/opt/rddh/venv/bin/python scripts/init_environment.py --environment prod --output /opt/rddh/shared/production.env --port-offset 200
chmod 600 /opt/rddh/shared/*.env
```

На разных серверах также допустимы эти порты. Секреты env должны оставаться постоянными
для существующей БД. Не пересоздавайте файл при каждом релизе. Профиль настоящей Qwen
подготавливается отдельно по [environments.md](environments.md). Reverse proxy направляет
HTTPS в loopback API нужного окружения; БД и сервисные токены наружу не публикуются.

В GitHub Settings → Environments создать `staging`, `production`. В **каждом** окружении:

| Secret | Откуда |
| --- | --- |
| `DEPLOY_HOST` | DNS/IP подготовленного сервера |
| `DEPLOY_USER` | технический SSH-пользователь |
| `DEPLOY_SSH_KEY` | приватный ключ отдельного deploy-аккаунта |
| `DEPLOY_KNOWN_HOSTS` | проверенная запись host key SSH; fingerprint сверить с сервером |

Парный публичный SSH-ключ добавить в `authorized_keys` сервера. Секреты приложения
живут только в `/opt/rddh/shared`, их Actions не переносит. Требуется исходящий доступ
хоста к image registry для инфраструктурных images; app/OCR приходят в архиве.
Проверка SSH host key обязательна. Затем Repository variables: `DEPLOY_ENABLED=true`.
Если нужна полностью автоматическая поставка, не включать ручное подтверждение
production Environment; при его включении workflow будет ждать reviewer.

После слияния этого workflow в main следующий merge запустит CD. Первый выпуск
также доступен через Actions → Deploy → Run workflow → deploy (ветка main).
Проверить `/version`, readiness, загрузку/решение/реестр и сохранить артефакты.
До подключения хоста данный шаг остаётся незавершённой эксплуатационной активацией.

### Откат одной командой

На сервере, под deploy-пользователем:

```bash
bash /opt/rddh/current/scripts/remote_deploy.sh rollback production
```

Либо Actions → Deploy → Run workflow → rollback → production. Необходимы два успешных
выпуска в истории. Откат использует прежний каталог Compose и image tags, сохраняет
данные. Схема не понижается. Не удаляйте предыдущие каталоги/образы до окончания окна
отката. При аварийном завершении самого deploy-процесса проверьте его отсутствие,
состояние containers и stale `state/deployment.lock` перед ручным снятием lock.

### Репетиция на локальном staging

```bash
python scripts/deploy_rehearsal.py
```

Требует запущенного staging и собранных `rddh-app:dev`, `rddh-ocr:dev`. Проверяет A → B →
rollback A → ошибочный image → восстановление A, сохраняя созданный расход. A/B здесь —
теги одного образа, проверка оркестрации, **не AI A/B-эксперимент**. Состояние хранится
в `.piptmp/lab4-deployment-state/`, отчёт в `reports/lab4/deployment-rehearsal.json`.

## Историческая инструкция Render (Lab 3)

Существующий сервис: `rddh-hello-world`, URL: https://rddh-hello-world.onrender.com.
По состоянию проверки 8 декабря 2026 его `/health` отвечает 200. Новый UI лабы 3
**ещё не опубликован**. Владелец сообщил, что доступ к Render есть через личный кабинет;
управления этим кабинетом у агента нет.

## Что уже подготовлено

Образ из корневого `Dockerfile` содержит API и UI, запускает `app.main:app` на 8000.
OCR собирается отдельным target `ocr`; остальные сервисы используют target `app`.
В `render.yaml` сохранено имя существующего web service, health check теперь
`/health/ready`, добавлены настройки реального хранилища/очереди и ключ сессии.
Это конфигурация публичного шлюза, не обещание поднять весь Compose внутри Render.

## Зависимости перед обновлением Render

На доступном сервере/в существующей инфраструктуре нужен контур из `compose.yml`:
PostgreSQL 16, SeaweedFS, expense_store, Redis, worker, OCR, llm_adapter и Jaeger.
Qwen включается профилем `local-llm`. При её отсутствии работает ручная проверка.
Предварительно выполните локальную приёмку из README.

Старый единственный free web service не содержит эти сервисы. Нужно решение владельца:
разместить контур на имеющемся сервере или создать ресурсы хостинга. Платные сервисы,
диски и БД автоматически не создавались. Базу и S3 нельзя оставлять на эфемерном диске.

Если сохраняется Render как публичный API/UI, его доступ к `expense_store` и Redis должен
идти по защищённому соединению. PostgreSQL/S3 наружу не публикуются. Для одного сервера
проще разместить весь Compose вместе за HTTPS reverse proxy и направить свой домен на него;
это отдельное решение владельца, не выполненный деплой в данной работе.

## Обновить существующий сервис через личный кабинет

1. Убедиться, что изменения прошли PR/CI и находятся в разрешённой к деплою ветке.
   В Render Dashboard открыть **существующий** `rddh-hello-world`, не создавать новый web service.
2. В Settings → Build & Deploy проверить repository/branch. После принятия PR использовать
   `main`; для согласованной приёмки ветки — `lab3-delivery-prototype`.
3. В Environment задать `APP_ENV=prod`, случайный `SESSION_SECRET`, совпадающий с контуром
   `SERVICE_TOKEN`, доступные URL `EXPENSE_STORE_URL` и `REDIS_URL`. Не вставлять значения
   в git. Пароли пользователей задаются в `expense_store` перед первичной инициализацией.
4. Синхронизировать Blueprint либо вручную выставить Health Check Path `/health/ready`.
   До появления настоящего контура этот healthcheck закономерно не пройдёт.
5. Manual Deploy → Deploy latest commit. Дождаться успешного readiness.
6. Проверить публичные `/`, `/assets/app.js`, `/health/ready`, войти сотрудником и пройти
   загрузку → распознавание → подтверждение → решение бухгалтера → реестр.
7. Сохранить дату, commit SHA, скриншот нового UI и результат публичного smoke в отчёте
   `docs/agent-workflow.md`. Пока этого нет, пункт «прототип на проде» остаётся открытым.

Blueprint reference: https://render.com/docs/blueprint-spec.
Текущий Docker CMD использует 8000; Render умеет обнаруживать слушающий web-порт.

## Обновления и откат

`expense_store` автоматически запускает транзакционные миграции перед HTTP.
Для существующей базы лабы 2 применится 0002 без пересоздания данных.
Перед обновлением нужны резервная копия PostgreSQL и сохранные volumes файлов.
Не используйте `docker compose down -v` при обновлении.

Откат кода: Render → Events → предыдущий успешный deploy → Rollback либо предыдущий
образ Compose. Схема этой лабы расширяется новой таблицей; старый код может работать
без её использования. Автоматического удаления новой таблицы при rollback нет.
