"""Собирает реестр посчитанных метрик из фактического прогона evals.

Зачем: таблица «посчитано сейчас» в `docs/quality/metrics-status.md` не должна
писаться руками. Руками написанное число нельзя проверить, а непроверяемое
число — это обещание, а не измерение. Поэтому блок таблицы в документе и
машиночитаемый `metrics-status.json` генерируются из прогона, а `--check`
падает, если они разошлись с фактическими значениями.

Запуск (из корня репозитория):
    python -m scripts.quality.build_metrics_status
    python -m scripts.quality.build_metrics_status --check
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from scripts.quality import run_evals

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET = REPO_ROOT / "docs" / "quality" / "golden-dataset" / "v1.jsonl"
STATUS_MD = REPO_ROOT / "docs" / "quality" / "metrics-status.md"
STATUS_JSON = REPO_ROOT / "docs" / "quality" / "metrics-status.json"
REPORT = REPO_ROOT / "docs" / "quality" / "evals" / "lab3-baseline-full.json"

BLOCK_BEGIN = "<!-- metrics:begin -->"
BLOCK_END = "<!-- metrics:end -->"


def collect() -> tuple[dict[str, run_evals.GateSpec], run_evals.EvalReport]:
    gates = run_evals.load_gates()
    report = run_evals.run(DATASET, "baseline", "", subset="full")
    return gates, report


def limit_text(spec: run_evals.GateSpec) -> str:
    sign = "≥" if spec.direction == "min" else "≤"
    return f"{sign} {spec.target:g}"


def gate_text(spec: run_evals.GateSpec, subset: str) -> str:
    sign = "≥" if spec.direction == "min" else "≤"
    gate = spec.gate.get(subset)
    if gate is None:
        return "—"
    return f"{sign} {gate:g}"


def target_met(spec: run_evals.GateSpec, value: float) -> bool:
    if spec.direction == "min":
        return value >= spec.target
    return value <= spec.target


def verdict_text(spec: run_evals.GateSpec, value: float) -> str:
    if target_met(spec, value):
        return "цель достигнута"
    gap = abs(value - spec.target) * 100
    return f"разрыв {gap:.0f} п.п."


def render_block(gates: dict[str, run_evals.GateSpec], report: run_evals.EvalReport) -> str:
    lines = [
        BLOCK_BEGIN,
        "| Критерий | Метрика | Значение | Цель | Гейт | Итог |",
        "|---|---|---|---|---|---|",
    ]
    for key, spec in gates.items():
        value = report.metrics.get(key)
        if value is None or value != value:
            continue
        lines.append(
            f"| {spec.source} | `{key}` | {value:.4f} | {limit_text(spec)} "
            f"| {gate_text(spec, report.subset)} | {verdict_text(spec, value)} |"
        )
    # Паритет входов (SC-02): по строке на каждый тип входа. Свёрнутая в одно
    # число метрика прячет именно тот разрыв, ради которого её меряют.
    for input_type, stats in sorted(report.per_input_type.items()):
        lines.append(
            f"| SC-02 | `per_input_type.{input_type}` | top1 {stats['category_top1']:.3f} "
            f"(n={stats['n']}) | ≥ 0.8 | — | предварительно, по подмножествам |"
        )
    lines.append(BLOCK_END)

    # Этот текст живёт рядом с блоком: числа без указания, откуда они, не
    # доказывают ничего. Держим их вместе, чтобы правка блока не отрывалась
    # от пояснения.
    return "\n".join(lines)


def build_payload(
    gates: dict[str, run_evals.GateSpec], report: run_evals.EvalReport, computed_at: str
) -> dict:
    metrics = {}
    for key, spec in gates.items():
        value = report.metrics.get(key)
        measured = None if value is None or value != value else round(value, 4)
        metrics[key] = {
            "criterion": spec.source,
            "value": measured,
            "target": spec.target,
            "gate": spec.gate.get(report.subset),
            "direction": spec.direction,
            "gate_passed": run_evals.gate_passed(spec, value, report.subset),
            "target_met": None if measured is None else target_met(spec, value),
        }
    return {
        "schema": 1,
        "computed_at": computed_at,
        "provider": "baseline",
        "dataset": str(DATASET.relative_to(REPO_ROOT)).replace("\\", "/"),
        "records": len(report.cases),
        "subset": report.subset,
        "report": str(REPORT.relative_to(REPO_ROOT)).replace("\\", "/"),
        "comment": (
            "Сгенерировано scripts/quality/build_metrics_status.py из прогона evals. "
            "Правки руками затираются; --check в CI падает при расхождении."
        ),
        "metrics": metrics,
    }


def replace_block(markdown: str, block: str) -> str:
    start = markdown.find(BLOCK_BEGIN)
    end = markdown.find(BLOCK_END)
    if start == -1 or end == -1:
        raise SystemExit(f"В {STATUS_MD} нет маркеров {BLOCK_BEGIN} … {BLOCK_END}")
    return markdown[:start] + block + markdown[end + len(BLOCK_END) :]


def current_payload() -> dict:
    try:
        return json.loads(STATUS_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def check(gates: dict[str, run_evals.GateSpec], report: run_evals.EvalReport) -> int:
    problems: list[str] = []

    expected_block = render_block(gates, report)
    markdown = STATUS_MD.read_text(encoding="utf-8")
    if expected_block not in markdown:
        problems.append("таблица в metrics-status.md расходится с прогоном")

    stored = current_payload().get("metrics", {})
    for key in gates:
        value = report.metrics.get(key)
        measured = None if value is None or value != value else round(value, 4)
        if key not in stored:
            problems.append(f"{key}: нет в metrics-status.json")
        elif stored[key].get("value") != measured:
            problems.append(f"{key}: в json {stored[key].get('value')}, в прогоне {measured}")

    if problems:
        for problem in problems:
            print(f"РАСХОЖДЕНИЕ: {problem}", file=sys.stderr)
        print("Пересоберите: python -m scripts.quality.build_metrics_status", file=sys.stderr)
        return 1
    print(f"Реестр метрик совпадает с прогоном ({len(gates)} метрик).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Реестр посчитанных метрик из прогона evals")
    parser.add_argument("--check", action="store_true", help="только сверить, не писать")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args(argv)

    gates, report = collect()
    if args.check:
        return check(gates, report)

    block = render_block(gates, report)
    markdown = replace_block(STATUS_MD.read_text(encoding="utf-8"), block)
    STATUS_MD.write_text(markdown, encoding="utf-8")
    STATUS_JSON.write_text(
        json.dumps(build_payload(gates, report, args.date), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Обновлено: {STATUS_MD.name}, {STATUS_JSON.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
