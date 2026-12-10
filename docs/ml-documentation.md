# AI-часть RDDH · эксплуатация и воспроизведение

## Контур категоризации Demo Day

Фоновый [worker](../backend/worker.py) извлекает текст из PDF или получает OCR для изображения. Он передаёт внутреннему [LLM-адаптеру](../backend/llm_adapter.py) `expense_id`, `user_id`, `company_id`, текст документа, исходного продавца и допустимые категории из контекста задачи. Адаптер проверяет внутреннюю авторизацию, резервирует бюджет в `expense_store` и отправляет Qwen первые 4 000 символов текста, продавца и справочник категорий. [Схема ответа](../schemas/llm-categorize.json) требует `merchant_canonical`, `category`, `confidence` и `needs_review`. [Валидатор](../app/llm_validation.py) сверяет категорию со справочником и проверяет соответствие продавца исходному тексту и условия ручной проверки. Сумма, дата и статус принадлежат приложению. После ответа worker сопоставляет категорию с ID из той же задачи.

| Параметр или версия | Значение |
| --- | --- |
| Модель Demo Day | `qwen2.5:7b-instruct`, Ollama manifest и SHA-256 слоя весов в [locks/model.json](../locks/model.json) |
| Основной промпт | [`delivery-categorize-v1`](../ml/receipt_prompt.py), отправляется во внутреннем `/categorize` |
| Правила деградации | `delivery-fallback-v1` и `policy-keywords-v1`, ручная проверка с подсказкой при однозначном совпадении правил |
| Параметры запроса | `temperature=0`, `response_format=json_object`, `LLM_MAX_OUTPUT_TOKENS=150`, `LLM_TIMEOUT_SECONDS=30` по умолчанию |
| Попытки и квота | До двух попыток на временный сбой, отдельное резервирование на каждую попытку, списание по usage или по резерву при неизвестном usage |
| Порог ручной проверки | `confidence < 0.85`, также `confidence == 1.0`, несоответствие продавца, маркеры инъекции, длинный исходный текст или флаг модели |
| Наблюдаемость | `trace_id`, `t_classify_ms`, токены, счётчики вызовов и деградации. `LLM_TRACE_CAPTURE_CONTENT=0` по умолчанию |

После фикса Lab 5 пустой или пробельный текст уходит на ручную проверку с причиной `receipt_text_missing` до резервирования бюджета. [Артефакт после фикса](experiments/results/lab5/last-mile-model.json) относится к ветке AI. Тег `v1.0.1-rc.1` фиксирует замер до этого изменения.

Релизная интеграция описана в [compose.yml](../compose.yml) и [документе Delivery](release.md). В отчёте по модели приведены измерения для адаптера от готового текста. Для SC-01 от загрузки файла нужны OCR, очередь и БД, как в [замере Delivery](load-testing.md).

## Экспериментальный AI API и инструменты

| Версия или компонент | Где задан и когда вызывается |
| --- | --- |
| `categorize-guardrailed-v1` | `build_messages` в [BaselinePipeline](../ml/models/baseline.py), опорный промпт для Lab 3 |
| `categorize-guardrailed-v2` | [Текст v2](../ml/prompts_v2/categorize-v2.txt), тот же контракт `categorization-v1` |
| `categorize-guardrailed-v2-compact` | [Compact builder](../ml/prompts_v2/__init__.py), убирает ID и пустые поля из контекста |
| Кэш | [AnswerCache](../ml/models/answer_cache.py), до 128 записей на 300 с на процесс. Ключ включает компанию, политику, модель, промпт, схему и сообщения. После попадания применяются правила ручной проверки |
| Поиск политики | `Retriever.search(company_id, policy_version, query, limit)` возвращает список `SearchDocument(doc_id, text, source, score)`. По умолчанию выключен. В ablation используются синтетический корпус и `limit=3` |
| `lookup_merchant_alias` | Один разрешённый запрос чтения для исходного алиаса. Хост `create_ai_app` передаёт справочник. Требуются `ai:categorize` и `ai:merchant-alias:read`. На входе `alias` до 160 символов, чтение по `(company_id, policy_version, normalized_alias)`. При `found` в промпт передаётся подтверждённое имя. Дедлайны по умолчанию 5 с на выбор вызова и 200 мс на чтение. [Полный контракт](../ml/tools/README.md) |

Экспериментальный [API `/v1/ai/categorize`](../backend/routers/ai.py) собирается отдельно через `create_ai_app`. Его промпты, поиск, кэш и справочник алиасов используются в экспериментах и требуют явного подключения хостом. Текущий Compose направляет worker во внутренний `/categorize`. Результат эксперимента по валидированному кэшу показывает экономию на повторе в одном процессе. Точность на боевом потоке и стоимость вызова справочника требуют отдельного измерения с рабочими данными.

## Воспроизведение

1. Из корня проекта создайте Python 3.11 venv, активируйте его и выполните `python -m pip install --require-hashes -r locks/dev.lock`.
2. Для исторического замера выполните `git worktree add --detach tmp/lab5-release v1.0.1-rc.1` из корня ветки AI. Скопируйте `scripts/run_lab5_model.py` в `tmp/lab5-release/scripts/` и перейдите в этот checkout. При `--ref` runner сверяет исходники, схему и данные с тегом. Для замера после фикса запускайте runner из ветки AI и уберите `--ref` из команды.
3. Запустите локальный OpenAI-совместимый сервер с закреплёнными весами. Для Ollama используйте [порядок загрузки и проверки digest из Delivery](release.md#настоящая-модель-при-наличии-ресурсов). Для llama.cpp используйте GGUF из слоя `application/vnd.ollama.image.model` и сверьте SHA-256 файла с [lock](../locks/model.json). Точный режим и команда измерения приведены в [отчёте](ml-final-metrics.md).
4. Выполните `python -m scripts.quality.run_evals --dataset docs/quality/golden-dataset/v1.jsonl --provider baseline --subset full --gate --report tmp/lab5-offline.json`. Проверьте отдельно JSON живого прогона по расходам и отчёт по 9 офлайн-метрикам.
5. Для ablation запустите Qwen2.5-7B-Instruct-1M Q8_0 с теми же параметрами, что в [записке эксперимента](experiments/lab5.md). Откройте [ноутбук](experiments/lab5_ablation.ipynb) в Jupyter с Python-ядром, которому доступны зависимости проекта. Ноутбук строит сводку из сохранённого JSON. Для повторного измерения задайте `LAB5_RERUN=1` в окружении ядра.
