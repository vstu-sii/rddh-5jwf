# Локальная Qwen в демонстрационном приложении

Веса для модели — `qwen2.5:7b-instruct`, GGUF Q4_K_M, 4 683 073 952 байта.
SHA256: `2bada8a7450677000f678be90653b85d364de7db25eb5ea54136ada5f3933730`.
Точный manifest, шаблон, system и лицензия зафиксированы в `locks/model.json`.
Импорт сохраняет исходный digest manifest: не создаёт другую модель с тем же именем.

## Подготовка один раз

Из корня проекта, при запущенном Docker Desktop и подготовленном `.env.demo`:

```powershell
.\.venv\Scripts\python.exe scripts/demo-seed/seed.py start
.\.venv\Scripts\python.exe -m scripts.demo_seed.model install --gpu --warm --weights 'D:\VS\qwen2.5-7b-instruct-q4_k_m.gguf'
```

Можно указать другой путь к тому же файлу. До Docker проверяются размер и SHA256.
Большой GGUF передаётся с диска потоково, остальные слои скачиваются с официального
реестра с проверкой TLS и каждого digest. Manifest публикуется после всех слоёв.
При прерывании можно повторить install: готовые проверенные слои используются повторно.
Файлы весов и секреты в Git не добавляются.

## Последующие запуски

```powershell
.\.venv\Scripts\python.exe scripts/demo-seed/seed.py start
.\.venv\Scripts\python.exe -m scripts.demo_seed.model start --gpu --warm
.\.venv\Scripts\python.exe -m scripts.demo_seed.model verify
.\.venv\Scripts\python.exe scripts/demo-seed/seed.py reset
.\.venv\Scripts\python.exe -m scripts.demo_seed.preflight --require-freeze --backup docs/demo/media
```

Установленные веса сохраняются в отдельном volume `rddh-demo_ollama-models`.
`--gpu` создаёт дополнительный конфиг `.piptmp/rddh-demo/model-runtime.yml`,
который открывает runtime доступ к NVIDIA GPU и держит модель в памяти 30 минут
после последнего запроса. `--warm` выполняет короткий настоящий запрос заранее:
первичная загрузка/компиляция может превышать HTTP timeout приложения.
Базовый замороженный bundle и
прикладные образы не пересобираются. Для CPU убрать `--gpu`; его задержка здесь
не измерена. Сетевой доступ при работе установленной модели не требуется.

Приложение http://localhost:8400, Grafana http://localhost:3402/d/rddh-overview.
Сумма/дата извлекаются приложением, категория предлагается Qwen; подтверждение
сотрудника и решение бухгалтера сохраняются. `needs_review=true` само по себе
не означает отказ модели: важны provider/model, degraded и фактические токены.

## Проверка реального вызова из UI

```powershell
.\.venv\Scripts\python.exe -m scripts.demo_seed.rehearse --channel chrome --require-model --output reports/lab6/qwen/rehearsal
```

Команда сначала сбрасывает демо-данные, затем выполняет настоящий браузерный путь.
Успех требует `llm_provider=local`, `llm_model=qwen2.5:7b-instruct`, `degraded=false`
и положительных usage input/output. Также проверяются исходный файл, 403/404,
история, частичное одобрение и декабрьский реестр 29 400 ₽. После прогона снова
выполнить reset перед ручным показом.

GitHub Demo CI проверяет резервный режим без загруженной модели; локальный запуск
с `--require-model` отдельно проверяет интеграцию с настоящими весами. Наличие
модели в каталоге не заменяет успешный вызов из приложения.

Видео в `docs/demo/media/` остаётся записью ранее проверенного режима деградации:
это резерв при недоступной модели, а не запись текущего ответа Qwen.
Исторический `freeze.json` сохраняет состояние на момент фриза 10 декабря;
последующая активация модели фиксируется отдельным протоколом.
