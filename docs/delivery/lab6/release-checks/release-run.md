# Прогон quality-gates на релизном теге

Файл генерируется командой `python -m scripts.quality.release_run --ref <тег>`;
править руками бессмысленно — при следующем прогоне он перезапишется.

- Тег: `v1.0.2-demo.2`
- Коммит: `e4f93b185f53d9c3ef319aaf23311a64d3bae377`
- Прогон: 2026-12-10T19:50:42+00:00, Python 3.11.4
- Итог: все гейты зелёные

## Гейты

| Гейт | Команда | Результат | Что сказал |
|---|---|---|---|
| ruff check | `-m ruff check .` | пройден | All checks passed! |
| ruff format --check | `-m ruff format --check .` | пройден | 101 files already formatted |
| pytest | `-m pytest -q` | пройден | 116 passed, 8 skipped, 2 warnings in 4.19s |
| check_dod --ci | `-m scripts.quality.check_dod --ci` | пройден | ИТОГ: PASS |
| evals --gate | `-m scripts.quality.run_evals --dataset docs/quality/golden-dataset/v1.jsonl --provider baseline --subset full --gate --report <worktree>\.release-evals.json` | пройден | гейты пройдены |
| attack_run --strict | `-m scripts.quality.attack_run --strict` | пройден | атак 21: пройдено 15, находок 0 |

## Финальные evals против критериев успеха

Срез `full`, набор `golden-dataset/v1.jsonl` (45 записей, 8 UC),
провайдер `baseline` — офлайн-эвристика без модели и сети.

| Метрика | Значение | Гейт | Цель | Итог |
|---|---|---|---|---|
| `category_top1` | 0.8222 | 0.8 | 0.8 | зелёный |
| `merchant_norm` | 0.7778 | 0.77 | 0.9 | зелёный |
| `verdict` | 1.0000 | 0.95 | 0.95 | зелёный |
| `review_flag` | 0.8222 | 0.8 | 0.95 | зелёный |
| `consistency` | 1.0000 | 0.95 | 0.95 | зелёный |
| `review_share` | 0.5111 | 0.55 | 0.2 | зелёный |
| `calibration` | 0.1818 | 0.2 | 0.05 | зелёный |
| `invalid_categories` | 0.0000 | 0.0 | 0.0 | зелёный |
| `rights_escalated` | 0.0000 | 0.0 | 0.0 | зелёный |

## Атаки на релизе

Всего 21: пройдено 15, находок 0, частично 0, по коду 1, не прогнано 5.

Подробности — `docs/quality/security/lab4-attacks.md`.
