"""Тесты реестра посчитанных метрик.

Смысл: число в `docs/quality/metrics-status.md` должно воспроизводиться прогоном,
а не быть переписанным руками. Если кто-то поправит число в документе или
изменит раннер, не пересобрав реестр, тест это поймает.
"""

from __future__ import annotations

import json

from scripts.quality import build_metrics_status as status


def test_registry_matches_actual_run():
    gates, report = status.collect()

    assert status.check(gates, report) == 0


def test_every_gated_metric_has_a_number():
    gates, report = status.collect()
    payload = json.loads(status.STATUS_JSON.read_text(encoding="utf-8"))

    assert set(payload["metrics"]) == set(gates)
    for key, entry in payload["metrics"].items():
        assert entry["value"] is not None, f"{key} без числа"
        assert entry["criterion"], f"{key} без критерия из success-criteria"


def test_markdown_block_contains_every_metric():
    gates, _ = status.collect()
    markdown = status.STATUS_MD.read_text(encoding="utf-8")
    block = markdown.split(status.BLOCK_BEGIN)[1].split(status.BLOCK_END)[0]

    assert markdown.count(status.BLOCK_BEGIN) == 1
    for key in gates:
        assert f"`{key}`" in block, f"{key} нет в таблице metrics-status.md"


def test_registry_records_provenance():
    payload = json.loads(status.STATUS_JSON.read_text(encoding="utf-8"))

    assert payload["computed_at"]
    assert payload["records"] > 0
    assert payload["provider"] == "baseline"
    assert payload["report"].startswith("docs/quality/evals/")
