"""Прогон quality-gates на релизном теге (лаб. 5, роль Quality & Safety).

Вердикт выносится зафиксированной версии, а не движущейся ветке: скрипт
разворачивает тег в отдельный worktree, гоняет там те же проверки, что CI, и
пишет результат в `tests/evals/release-run.json` и `release-run.md`.

Запуск:
    python -m scripts.quality.release_run --ref v1.0.0
    python -m scripts.quality.release_run --ref v1.0.0 --check

`--check` ничего не пишет: он сверяет записанный артефакт с фактическим
прогоном, чтобы отчёт не расходился с релизом.

Почему отдельный worktree, а не текущая рабочая копия: чистый checkout тега
не содержит незакоммиченных правок, поэтому числа относятся к релизу, а не к
тому, что случайно лежало в рабочем каталоге.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
RESULT_JSON = REPO_ROOT / "tests" / "evals" / "release-run.json"
RESULT_MD = REPO_ROOT / "tests" / "evals" / "release-run.md"
DATASET = "docs/quality/golden-dataset/v1.jsonl"
ATTACKS_JSON = Path("docs/quality/security/lab4-attacks.json")


@dataclass
class GateResult:
    name: str
    command: str
    passed: bool
    exit_code: int
    summary: str = ""


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    # Дочерние процессы печатают по-русски: на Windows их stdout по умолчанию
    # в cp1251, и без этой переменной итоги приезжают искажёнными.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    # Trust only the explicitly selected checkout for this child process (Windows ownership).
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    env[f"GIT_CONFIG_KEY_{count}"] = "safe.directory"
    env[f"GIT_CONFIG_VALUE_{count}"] = str(cwd.resolve())
    env["GIT_CONFIG_COUNT"] = str(count + 1)
    return subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def _tail(text: str, limit: int = 300) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    return lines[-1][:limit]


def _gates(python: str, evals_report: Path) -> list[tuple[str, list[str]]]:
    return [
        ("ruff check", [python, "-m", "ruff", "check", "."]),
        ("ruff format --check", [python, "-m", "ruff", "format", "--check", "."]),
        ("pytest", [python, "-m", "pytest", "-q"]),
        ("check_dod --ci", [python, "-m", "scripts.quality.check_dod", "--ci"]),
        (
            "evals --gate",
            [
                python,
                "-m",
                "scripts.quality.run_evals",
                "--dataset",
                DATASET,
                "--provider",
                "baseline",
                "--subset",
                "full",
                "--gate",
                "--report",
                str(evals_report),
            ],
        ),
        ("attack_run --strict", [python, "-m", "scripts.quality.attack_run", "--strict"]),
    ]


def _attacks_summary(worktree: Path) -> dict[str, Any]:
    path = worktree / ATTACKS_JSON
    if not path.exists():
        return {"available": False}
    payload = json.loads(path.read_text(encoding="utf-8"))
    summary = payload.get("summary") or {}
    return {
        "available": True,
        "total": len(payload.get("attacks") or []),
        "passed": summary.get("pass"),
        "findings": summary.get("fail"),
        "partial": summary.get("partial"),
        "checked_by_code": summary.get("static-pass"),
        "not_run": summary.get("not-run"),
        "generated_at": payload.get("generated_at"),
    }


def execute(ref: str, python: str) -> dict[str, Any]:
    """Разворачивает `ref` в отдельный worktree и гоняет гейты там."""
    resolved = _run(["git", "rev-parse", f"{ref}^{{commit}}"], REPO_ROOT)
    if resolved.returncode != 0:
        raise SystemExit(f"Не разрешён ref {ref!r}: {resolved.stderr.strip()}")
    commit = resolved.stdout.strip()

    worktree = Path(tempfile.mkdtemp(prefix="rddh-release-"))
    if worktree.resolve().parent != Path(
        tempfile.gettempdir()
    ).resolve() or not worktree.name.startswith("rddh-release-"):
        raise RuntimeError("Refusing cleanup outside the owned temporary worktree")
    added = _run(["git", "worktree", "add", "--detach", str(worktree), commit], REPO_ROOT)
    if added.returncode != 0:
        shutil.rmtree(worktree, ignore_errors=True)
        raise SystemExit(f"Не удалось развернуть worktree: {added.stderr.strip()}")

    results: list[GateResult] = []
    evals_payload: dict[str, Any] = {}
    try:
        evals_report = worktree / ".release-evals.json"
        for name, command in _gates(python, evals_report):
            completed = _run(command, worktree)
            summary = _tail(completed.stdout) or _tail(completed.stderr)
            shown = " ".join(command[1:]).replace(str(worktree), "<worktree>")
            results.append(
                GateResult(
                    name=name,
                    command=shown,
                    passed=completed.returncode == 0,
                    exit_code=completed.returncode,
                    summary=summary,
                )
            )
            if name == "evals --gate" and evals_report.exists():
                evals_payload = json.loads(evals_report.read_text(encoding="utf-8"))
        attacks = _attacks_summary(worktree)
    finally:
        removed = _run(["git", "worktree", "remove", "--force", str(worktree)], REPO_ROOT)
        if removed.returncode != 0:
            shutil.rmtree(worktree, ignore_errors=True)
            _run(["git", "worktree", "prune"], REPO_ROOT)

    _tidy_summaries(results, evals_payload, attacks)
    gates_view = {
        key: {
            "value": spec.get("value"),
            "gate": spec.get("gate"),
            "target": spec.get("target"),
            "passed": spec.get("gate_passed"),
            "source": spec.get("source"),
        }
        for key, spec in (evals_payload.get("gates") or {}).items()
    }
    return {
        "schema": 1,
        "ref": ref,
        "commit": commit,
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "python": platform.python_version(),
        "dataset": DATASET,
        "provider": "baseline",
        "gates": [asdict(result) for result in results],
        "evals": {
            "subset": evals_payload.get("subset"),
            "gate_failed": evals_payload.get("gate_failed"),
            "metrics": evals_payload.get("metrics"),
            "gates": gates_view,
            "injections": evals_payload.get("injections"),
        },
        "attacks": attacks,
        "all_passed": all(result.passed for result in results),
    }


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# Прогон quality-gates на релизном теге",
        "",
        "Файл генерируется командой `python -m scripts.quality.release_run --ref <тег>`;",
        "править руками бессмысленно — при следующем прогоне он перезапишется.",
        "",
        f"- Тег: `{payload['ref']}`",
        f"- Коммит: `{payload['commit']}`",
        f"- Прогон: {payload['generated_at']}, Python {payload['python']}",
        f"- Итог: {'все гейты зелёные' if payload['all_passed'] else 'ЕСТЬ КРАСНЫЕ ГЕЙТЫ'}",
        "",
        "## Гейты",
        "",
        "| Гейт | Команда | Результат | Что сказал |",
        "|---|---|---|---|",
    ]
    for gate in payload["gates"]:
        verdict = "пройден" if gate["passed"] else f"провален (код {gate['exit_code']})"
        summary = (gate["summary"] or "—").replace("|", "\\|")
        lines.append(f"| {gate['name']} | `{gate['command']}` | {verdict} | {summary} |")

    evals = payload.get("evals") or {}
    metrics = evals.get("metrics") or {}
    gates = evals.get("gates") or {}
    if metrics:
        lines += [
            "",
            "## Финальные evals против критериев успеха",
            "",
            "Срез `full`, набор `golden-dataset/v1.jsonl` (45 записей, 8 UC),",
            "провайдер `baseline` — офлайн-эвристика без модели и сети.",
            "",
            "| Метрика | Значение | Гейт | Цель | Итог |",
            "|---|---|---|---|---|",
        ]
        for key, spec in gates.items():
            value = "—" if spec.get("value") is None else f"{spec['value']:.4f}"
            passed = spec.get("passed")
            verdict = "зелёный" if passed else ("красный" if passed is False else "—")
            lines.append(
                f"| `{key}` | {value} | {spec.get('gate')} | {spec.get('target')} | {verdict} |"
            )

    attacks = payload.get("attacks") or {}
    if attacks.get("available"):
        lines += [
            "",
            "## Атаки на релизе",
            "",
            f"Всего {attacks['total']}: пройдено {attacks['passed']}, находок "
            f"{attacks['findings']}, частично {attacks['partial']}, по коду "
            f"{attacks['checked_by_code']}, не прогнано {attacks['not_run']}.",
            "",
            "Подробности — `docs/quality/security/lab4-attacks.md`.",
        ]
    return "\n".join(lines) + "\n"


def _tidy_summaries(
    results: list[GateResult], evals_payload: dict[str, Any], attacks: dict[str, Any]
) -> None:
    """Убирает из итогов временные пути: в отчёте они ничего не значат."""
    for gate in results:
        if gate.name == "evals --gate":
            failed = evals_payload.get("gate_failed") or []
            gate.summary = "гейты пройдены" if not failed else f"не пройдены: {', '.join(failed)}"
        elif gate.name == "attack_run --strict" and attacks.get("available"):
            gate.summary = (
                f"атак {attacks['total']}: пройдено {attacks['passed']}, "
                f"находок {attacks['findings']}"
            )


def compare(recorded: dict[str, Any], fresh: dict[str, Any]) -> list[str]:
    """Расхождения записанного артефакта с фактическим прогоном."""
    problems: list[str] = []
    for key in ("ref", "commit", "all_passed"):
        if recorded.get(key) != fresh.get(key):
            problems.append(f"{key}: в файле {recorded.get(key)!r}, в прогоне {fresh.get(key)!r}")

    recorded_gates = {gate["name"]: gate["passed"] for gate in recorded.get("gates") or []}
    fresh_gates = {gate["name"]: gate["passed"] for gate in fresh.get("gates") or []}
    if recorded_gates != fresh_gates:
        problems.append(f"гейты: в файле {recorded_gates}, в прогоне {fresh_gates}")

    recorded_metrics = (recorded.get("evals") or {}).get("metrics") or {}
    fresh_metrics = (fresh.get("evals") or {}).get("metrics") or {}
    if recorded_metrics != fresh_metrics:
        problems.append("метрики evals разошлись с прогоном")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Quality-gates на релизном теге")
    parser.add_argument("--ref", required=True, help="тег или коммит релиза")
    parser.add_argument(
        "--check",
        action="store_true",
        help="не писать файлы, а сверить с уже записанным артефактом",
    )
    parser.add_argument("--python", default=sys.executable, help="интерпретатор для гейтов")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=RESULT_JSON.parent,
        help="Отдельный каталог доказательств: не перезаписывать исторический прогон другого тега",
    )
    args = parser.parse_args(argv)
    result_json = args.output_dir / RESULT_JSON.name
    result_md = args.output_dir / RESULT_MD.name

    payload = execute(args.ref, args.python)

    if args.check:
        if not result_json.exists():
            print(f"Нет записанного артефакта {result_json}", file=sys.stderr)
            return 1
        recorded = json.loads(result_json.read_text(encoding="utf-8"))
        problems = compare(recorded, payload)
        for problem in problems:
            print(f"РАСХОЖДЕНИЕ: {problem}", file=sys.stderr)
        print("Артефакт совпадает с прогоном" if not problems else "Артефакт устарел")
        return 0 if not problems else 1

    result_json.parent.mkdir(parents=True, exist_ok=True)
    result_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    result_md.write_text(render_markdown(payload), encoding="utf-8")

    passed = sum(1 for gate in payload["gates"] if gate["passed"])
    print(f"Тег {payload['ref']} ({payload['commit'][:7]}): гейтов {len(payload['gates'])}")
    print(f"Пройдено: {passed}, провалено: {len(payload['gates']) - passed}")
    print(f"Артефакт: {result_json}")
    return 0 if payload["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
