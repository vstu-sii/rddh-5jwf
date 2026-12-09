"""Проверка артефакта релизного прогона (лаб. 5, роль Quality & Safety).

Сам прогон делает `scripts.quality.release_run`; этот тест следит, чтобы
записанный артефакт не разошёлся с текущими гейтами: набор гейтов и метрик
совпадает с `evals-gates.json`, а провалов в нём нет.

Тег в CI не обязателен: проверяется записанный результат, а не повторный прогон.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RELEASE_RUN = ROOT / "tests" / "evals" / "release-run.json"
EVALS_GATES = ROOT / "docs" / "quality" / "evals-gates.json"

EXPECTED_GATES = {
    "ruff check",
    "ruff format --check",
    "pytest",
    "check_dod --ci",
    "evals --gate",
    "attack_run --strict",
}


@pytest.fixture(scope="module")
def record() -> dict:
    return json.loads(RELEASE_RUN.read_text(encoding="utf-8"))


def test_release_run_green(record: dict) -> None:
    assert record["all_passed"] is True
    failed = [gate["name"] for gate in record["gates"] if not gate["passed"]]
    assert failed == []


def test_release_run_covers_every_gate(record: dict) -> None:
    assert {gate["name"] for gate in record["gates"]} == EXPECTED_GATES


def test_release_run_points_at_release_tag(record: dict) -> None:
    assert record["ref"].startswith("v")
    assert re.fullmatch(r"[0-9a-f]{40}", record["commit"])


def test_release_run_has_no_findings(record: dict) -> None:
    assert record["evals"]["gate_failed"] == []
    assert record["attacks"]["findings"] == 0


def test_release_run_metrics_match_gates_file(record: dict) -> None:
    gates = json.loads(EVALS_GATES.read_text(encoding="utf-8"))
    assert set(record["evals"]["gates"]) == {metric["key"] for metric in gates["metrics"]}
