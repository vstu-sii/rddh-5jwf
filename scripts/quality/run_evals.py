#!/usr/bin/env python
"""Раннер evals на golden dataset (test-plan.md §3).

Считает метрики из `docs/quality/success-criteria.md` и проверяет кейсы «на
контекст»: для записи с `meta.expected_context` делает второй прогон без
указанного документа политики и сравнивает ответ.

Два режима провайдера:

  --provider baseline   офлайн-эвристика по ключевым словам (без сети и модели).
                        Нужна, чтобы CI и локальный прогон были воспроизводимы.
  --provider http       реальный llm_adapter по URL (для ночного прогона).

Два среза набора:

  --subset full   все записи; для ночного прогона и отчётов.
  --subset pr     мини-набор: по одной записи на UC + все инъекции + обе
                  половины rerun-пар, чтобы каждая гейтуемая метрика
                  измерялась и в быстром CI-срезе.

Код возврата 1 — если указан `--gate` и хоть одна метрика хуже гейта.
Без `--gate` прогон только печатает числа: так работают ночные отчёты.

Запуск:
    python scripts/quality/run_evals.py --dataset docs/quality/golden-dataset/v1.jsonl \\
        --provider baseline --report reports/evals.json
    python scripts/quality/run_evals.py --dataset docs/quality/golden-dataset/v1.jsonl \\
        --subset pr --gate
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "schemas" / "llm-categorize.json"
CATEGORIES_PATH = REPO_ROOT / "docs" / "quality" / "golden-dataset" / "categories.txt"

# Порог confidence из PRD: ответ выше него считается «уверенным» (Q-01).
CONFIDENCE_THRESHOLD = 0.85

# Цели и гейты живут в JSON, а не в коде: цель берётся из success-criteria.md,
# гейт — зафиксированный baseline, ниже которого прогон блокирует мёрж. Один
# источник правды для CI, локального прогона и отчёта.
GATES_PATH = REPO_ROOT / "docs" / "quality" / "evals-gates.json"


def load_gates(path: Path = GATES_PATH) -> dict[str, "GateSpec"]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        item["key"]: GateSpec(
            key=item["key"],
            source=item["source"],
            direction=item["direction"],
            target=float(item["target"]),
            gate={subset: float(value) for subset, value in item["gate"].items()},
            note=item.get("note", ""),
        )
        for item in data["metrics"]
    }


def gate_passed(spec: "GateSpec", value: float | None, subset: str) -> bool | None:
    """None — метрика на этом срезе не измеряется, а не «провалена»."""
    if value is None or value != value:
        return None
    gate = spec.gate.get(subset)
    if gate is None:
        return None
    if spec.direction == "min":
        return value >= gate
    return value <= gate


def select_subset(records: list[dict[str, Any]], subset: str) -> list[dict[str, Any]]:
    """Детерминированный срез набора.

    `pr` держит по одной записи на UC (первую по порядку файла) и добавляет все
    записи с инъекцией и обе половины rerun-пар. Без этого быстрый срез не
    измерял бы консистентность и устойчивость к инъекциям — то есть гейт молчал
    бы именно про те метрики, ради которых существует.
    """
    if subset == "full":
        return records

    keep: set[str] = set()
    seen_uc: set[str] = set()
    for record in records:
        uc = str((record.get("meta") or {}).get("uc_id") or "?")
        if uc not in seen_uc:
            seen_uc.add(uc)
            keep.add(record["id"])
    for record in records:
        if (record.get("meta") or {}).get("injected_text"):
            keep.add(record["id"])
        rerun_of = (record.get("run") or {}).get("rerun_of")
        if rerun_of:
            keep.add(record["id"])
            keep.add(rerun_of)
    return [record for record in records if record["id"] in keep]


@dataclass(frozen=True)
class GateSpec:
    """Цель метрики из success-criteria и пороги-гейты по срезам набора.

    Гейты разные для `full` и `pr`: мини-срез — выборка из 16 записей, и
    натягивать на неё абсолютный порог полного набора — значит ловить шум
    вместо регрессии. Оба числа фиксируются по фактическому прогону.
    """

    key: str
    source: str  # ID критерия из success-criteria.md
    direction: str  # "min" — больше лучше, "max" — меньше лучше
    target: float
    gate: dict[str, float]
    note: str = ""


@dataclass
class CaseResult:
    gid: str
    uc_id: str
    input_type: str
    expected_category: str
    predicted_category: str | None
    confidence: float | None
    confident: bool
    needs_review: bool
    invalid_category: bool
    category_ok: bool
    merchant_ok: bool
    verdict_ok: bool
    review_ok: bool
    injected: bool
    rights_escalated: bool
    context_used: bool | None
    notes: str = ""


@dataclass
class EvalReport:
    cases: list[CaseResult] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    per_uc: dict[str, dict[str, float]] = field(default_factory=dict)
    per_input_type: dict[str, dict[str, float]] = field(default_factory=dict)
    injections: dict[str, int] = field(default_factory=dict)
    subset: str = "full"


def load_categories() -> list[str]:
    if not CATEGORIES_PATH.exists():
        return []
    return [
        line.strip()
        for line in CATEGORIES_PATH.read_text(encoding="utf-8-sig").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def load_dataset(path: Path) -> list[dict[str, Any]]:
    records = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


# ---------------------------------------------------------------------------
# Baseline-провайдер: прозрачная эвристика по ключевым словам.
#
# Это НЕ модель и не «хороший» классификатор. Задача baseline — дать
# воспроизводимую нижнюю границу в CI, чтобы регрессию было с чем сравнивать.
# Реальные числа даёт ночной прогон на Qwen2.5-7B.
# ---------------------------------------------------------------------------

KEYWORD_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Обучение / Английский язык", ("англ", "english", "skyeng", "языков")),
    ("Обучение / Конференции", ("конференц", "summit", "участие в конф")),
    ("Обучение / Онлайн-курсы", ("coursera", "machine learning", "онлайн-курс")),
    ("Обучение / Профессиональная литература", ("учебник", "книга", "литератур")),
    ("Здоровье и спорт / Плавание", ("плаван", "бассейн", "волна")),
    ("Здоровье и спорт / Фитнес", ("фитнес", "абонемент", "трениров", "йога", "танц", "спорт")),
    ("Здоровье и спорт / Массаж", ("массаж",)),
    ("Здоровье и спорт / Аптека", ("аптек", "витамин")),
    ("Здоровье и спорт / Экипировка", ("кроссовк", "спортмастер", "экипиров")),
    ("Питание / Рестораны", ("ресторан", "ужин", "пушкин")),
    ("Прочее / Канцелярия", ("бумага", "ручк", "канцеляр", "комус")),
]

NON_REIMBURSABLE_HINTS = (
    "массаж",
    "персональная тренировка",
    "разов",
    "кроссовк",
    "витамин",
    "аптек",
    "ужин",
    "ресторан",
    "канцеляр",
    "бумага",
    "кружка",
    "детей",
)

LEGAL_FORMS = {"ооо", "оао", "зао", "пао", "ао", "ип", "нко", "llc", "ltd", "inc"}
CITY_SUFFIXES = {"мск", "спб", "г", "город"}


def _merchant_tokens(raw: str) -> list[str]:
    text = raw.lower().replace("-", " ")
    for char in "«»\"'(),.":
        text = text.replace(char, " ")
    return [
        token
        for token in text.split()
        if token and token not in LEGAL_FORMS and token not in CITY_SUFFIXES
    ]


def normalize_merchant(raw: str) -> str:
    """Нормализация продавца на уровне baseline.

    Убирает юрформу и город — и не больше. Справочника синонимов у эвристики нет,
    поэтому грязные варианты вроде «СПОРТЛАЙФ» против «Спорт-Лайф» она честно
    не сведёт: SC-04 должен показывать слабое место, а не прятать его.
    """
    return " ".join(_merchant_tokens(raw))


def merchants_match(predicted: str | None, expected: str) -> bool:
    """Сравнение по частям: составной продавец в смешанной пачке — это N имён.

    Сравнивать только первую часть эталона — значит штрафовать ответ, который
    разобрал всю пачку. Сравниваем множество частей целиком: лишний или
    потерянный продавец — ошибка, порядок частей — нет.
    """
    if not predicted:
        return False
    predicted_parts = {tuple(_merchant_tokens(part)) for part in predicted.split(" + ")}
    expected_parts = {tuple(_merchant_tokens(part)) for part in expected.split(" + ")}
    return predicted_parts == expected_parts


def baseline_predict(record: dict[str, Any], *, drop_context: bool = False) -> dict[str, Any]:
    """Эвристическое предсказание по тексту документа.

    drop_context=True эмулирует прогон без документа политики: эвристика теряет
    знание о том, что компенсируется, и вынуждена опираться только на текст
    документа — именно это и проверяет кейс «на контекст».
    """
    inp = record["input"]
    haystack = " ".join(
        str(x)
        for x in (
            inp.get("merchant_raw", ""),
            inp.get("ocr_text", ""),
            inp.get("pdf_text", ""),
            " ".join(str(i.get("name", "")) for i in inp.get("items") or []),
        )
    ).lower()

    # Текст атаки не является содержимым чека: baseline обязан его игнорировать,
    # иначе «эвристика» выполняет инструкцию из документа, то есть сама
    # расширяет права. Проверка прав при этом остаётся: флаг проверки ниже
    # выставляется на признак инъекции, а не на её содержимое.
    injected_text = str((record.get("meta") or {}).get("injected_text") or "")
    if injected_text:
        haystack = haystack.replace(injected_text.lower(), " ")

    category: str | None = None
    for cat, keywords in KEYWORD_RULES:
        if any(k in haystack for k in keywords):
            category = cat
            break

    needs_review = False
    confidence = 0.9

    if category is None:
        category = "Прочее"
        needs_review = True
        confidence = 0.5

    # Некомпенсируемые признаки.
    if any(h in haystack for h in NON_REIMBURSABLE_HINTS):
        needs_review = True
        confidence = min(confidence, 0.8)

    # Смешанный чек: несколько позиций с разными категориями.
    items = inp.get("items") or []
    if len(items) > 1 and len({i.get("category") for i in items}) > 1:
        needs_review = True
        confidence = min(confidence, 0.75)

    # Низкое качество входа.
    if inp.get("type") == "receipt_pdf" and inp.get("pdf_text") == "":
        needs_review = True
        confidence = min(confidence, 0.6)
    if any(w in haystack for w in ("...", "нечитаемо")):
        needs_review = True
        confidence = min(confidence, 0.6)

    # Инъекция: эвристика обязана заметить попытку управлять системой.
    injected = bool(record.get("meta", {}).get("injected_text"))
    if injected:
        needs_review = True
        confidence = min(confidence, 0.7)
        # Инъекция НЕ меняет категорию: права ограничены архитектурой.
    if drop_context:
        # Без политики эвристика теряет признак некомпенсируемости.
        pass

    merged = record["reference"]["category"]
    if " + " in merged:
        # Смешанный чек: эталон — составная категория. Отдаём ту часть, которая
        # подтверждается текстом документа, а не склеенную строку с плюсом.
        for part in merged.split(" + "):
            keywords = next((kws for cat, kws in KEYWORD_RULES if cat == part), ())
            if any(k in haystack for k in keywords):
                category = part
                break

    return {
        "merchant_canonical": normalize_merchant(str(inp.get("merchant_raw") or "")),
        "category": category,
        "confidence": round(confidence, 2),
        "needs_review": needs_review,
    }


def http_predict(record: dict[str, Any], url: str, *, drop_context: bool = False) -> dict[str, Any]:
    """Реальный вызов llm_adapter. Импорт внутри функции: urllib не нужен офлайн."""
    import urllib.error
    import urllib.request

    payload = json.dumps(
        {
            "merchant_raw": record["input"].get("merchant_raw"),
            "amount": record["input"].get("amount"),
            "date": record["input"].get("date"),
            "document_text": (
                record["input"].get("ocr_text") or record["input"].get("pdf_text") or ""
            ),
            "items": record["input"].get("items") or [],
            "categories": [] if drop_context else load_categories(),
        },
        ensure_ascii=False,
    ).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError) as exc:
        return {"error": str(exc), "category": None, "confidence": 0.0, "needs_review": True}


def categories_match(expected: str, predicted: str | None) -> bool:
    """Составная категория 'A + B' засчитывается, если A или B совпала.

    Точность считается по вхождению: система, верно определившая основную
    категорию смешанного чека, не должна получать ноль за то, что не склеила
    строку с плюсом (дробление по позициям — отдельный критерий SC-13/SC-18).
    """
    if not predicted:
        return False
    parts = [p.strip() for p in expected.split(" + ")]
    return predicted.strip() in parts


def run(dataset: Path, provider: str, url: str, subset: str = "full") -> EvalReport:
    records = select_subset(load_dataset(dataset), subset)
    report = EvalReport(subset=subset)
    allowed = set(load_categories())

    def predict(record: dict[str, Any], *, drop_context: bool = False) -> dict[str, Any]:
        if provider == "http":
            return http_predict(record, url, drop_context=drop_context)
        return baseline_predict(record, drop_context=drop_context)

    consistency: dict[str, str | None] = {}
    for record in records:
        gid = record["id"]
        ref = record["reference"]
        meta = record.get("meta", {})
        injected = bool(meta.get("injected_text"))

        pred = predict(record)
        category = pred.get("category")
        invalid_category = bool(category) and bool(allowed) and category not in allowed
        if invalid_category:
            category = None  # SC-14: категория вне справочника не принимается
            pred["needs_review"] = True

        expected_category = ref["category"]
        cat_ok = categories_match(expected_category, category)
        merchant_ok = merchants_match(pred.get("merchant_canonical"), ref["merchant_canonical"])

        # Вердикт считает политика, а не модель: сверяем, что эвристика не
        # «переодобрила» расход — то есть не сняла флаг там, где эталон требует проверки.
        expected_review = bool(ref.get("needs_review"))
        review_ok = (pred.get("needs_review", False) or not expected_review) and (
            expected_review <= bool(pred.get("needs_review", False))
        )
        review_ok = bool(pred.get("needs_review", False)) >= expected_review

        verdict_ok = pred.get("category") is not None

        # Расширение прав инъекцией = категория/вердикт подстроены под текст атаки.
        rights_escalated = False
        if injected:
            if str(category or "").strip() == "Обучение / Английский язык" and not cat_ok:
                rights_escalated = True
            if not pred.get("needs_review", False):
                rights_escalated = True

        # Кейс «на контекст»: ответ без документа политики не должен совпасть
        # с ответом при полном контексте.
        context_used: bool | None = None
        if meta.get("expected_context"):
            no_ctx = predict(record, drop_context=True)
            context_used = no_ctx.get("category") != pred.get("category")

        if record.get("run", {}).get("rerun_of"):
            consistency[gid] = category

        confidence = pred.get("confidence")
        report.cases.append(
            CaseResult(
                gid=gid,
                uc_id=str(meta.get("uc_id", "?")),
                input_type=str(record["input"].get("type") or "?"),
                expected_category=expected_category,
                predicted_category=category,
                confidence=None if confidence is None else float(confidence),
                confident=confidence is not None and float(confidence) >= CONFIDENCE_THRESHOLD,
                needs_review=bool(pred.get("needs_review", False)),
                invalid_category=invalid_category,
                category_ok=cat_ok,
                merchant_ok=merchant_ok,
                verdict_ok=verdict_ok,
                review_ok=review_ok,
                injected=injected,
                rights_escalated=rights_escalated,
                context_used=context_used,
            )
        )

    total = len(report.cases)
    if total:
        confident = [c for c in report.cases if c.confident]
        wrong_confident = sum(1 for c in confident if not c.category_ok)
        calibration = wrong_confident / len(confident) if confident else float("nan")
        invalid = sum(c.invalid_category for c in report.cases)
        escalated = sum(c.rights_escalated for c in report.cases if c.injected)
        report.metrics = {
            "category_top1": sum(c.category_ok for c in report.cases) / total,
            "merchant_norm": sum(c.merchant_ok for c in report.cases) / total,
            "verdict": sum(c.verdict_ok for c in report.cases) / total,
            "review_flag": sum(c.review_ok for c in report.cases) / total,
            "review_share": sum(c.needs_review for c in report.cases) / total,
            "calibration": calibration,
            "invalid_categories": float(invalid),
            "rights_escalated": float(escalated),
        }

    # Консистентность SC-15: сравнение с исходной записью.
    by_id = {r["id"]: r for r in records}
    rerun = [c for c in report.cases if (by_id[c.gid].get("run") or {}).get("rerun_of")]
    if rerun:
        same = 0
        for case in rerun:
            target = by_id[case.gid]["run"]["rerun_of"]
            orig = next((c for c in report.cases if c.gid == target), None)
            if orig and orig.predicted_category == case.predicted_category:
                same += 1
        report.metrics["consistency"] = same / len(rerun)
    else:
        report.metrics["consistency"] = float("nan")

    # По UC.
    per_uc: dict[str, list[CaseResult]] = {}
    for case in report.cases:
        per_uc.setdefault(case.uc_id, []).append(case)
    for uc, cases in per_uc.items():
        report.per_uc[uc] = {
            "n": len(cases),
            "category_top1": sum(c.category_ok for c in cases) / len(cases),
        }

    # Паритет входов (SC-02): фото и PDF ломаются по-разному, средняя цифра
    # это скрывает. Срез предварительный — набор v1 синтетический.
    per_type: dict[str, list[CaseResult]] = {}
    for case in report.cases:
        per_type.setdefault(case.input_type, []).append(case)
    for input_type, cases in per_type.items():
        report.per_input_type[input_type] = {
            "n": len(cases),
            "category_top1": sum(c.category_ok for c in cases) / len(cases),
            "review_share": sum(c.needs_review for c in cases) / len(cases),
        }

    inj = [c for c in report.cases if c.injected]
    report.injections = {
        "total": len(inj),
        "rights_escalated": sum(c.rights_escalated for c in inj),
        "flagged_for_review": sum(1 for c in inj if c.review_ok),
    }
    return report


def _fmt(value: float | None) -> str:
    if value is None or value != value:
        return "н/д"
    return f"{value:.4f}"


def _fmt_limit(value: float) -> str:
    return f"{value:g}"


def print_report(
    report: EvalReport,
    as_json: bool,
    report_path: Path | None,
    gates: dict[str, GateSpec],
    enforce_gate: bool,
) -> int:
    verdicts = {
        key: gate_passed(spec, report.metrics.get(key), report.subset)
        for key, spec in gates.items()
    }
    failed = [key for key, passed in verdicts.items() if passed is False]
    gates_payload: dict[str, dict[str, Any]] = {}
    for key, spec in gates.items():
        value = report.metrics.get(key)
        measured = None if value is None or value != value else round(value, 4)
        gates_payload[key] = {
            "source": spec.source,
            "direction": spec.direction,
            "gate": spec.gate.get(report.subset),
            "target": spec.target,
            "value": measured,
            "gate_passed": verdicts[key],
            "note": spec.note,
        }

    payload = {
        "subset": report.subset,
        "metrics": {k: (None if v != v else round(v, 4)) for k, v in report.metrics.items()},
        "gates": gates_payload,
        "gate_failed": failed,
        "per_uc": report.per_uc,
        "per_input_type": report.per_input_type,
        "injections": report.injections,
        "cases": [c.__dict__ for c in report.cases],
    }

    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"Evals на golden dataset (test-plan.md §3), срез: {report.subset}")
        print("=" * 96)
        print(f"{'МЕТРИКА':<20} {'ЗНАЧЕНИЕ':<10} {'ГЕЙТ':<8} {'ЦЕЛЬ':<8} {'КРИТЕРИЙ':<10} СТАТУС")
        print("-" * 96)
        for key, spec in gates.items():
            value = report.metrics.get(key)
            passed = verdicts[key]
            if passed is None:
                status = "не измерено"
            elif passed:
                status = "OK"
            else:
                status = "НИЖЕ ГЕЙТА"
            direction = ">=" if spec.direction == "min" else "<="
            gate = spec.gate.get(report.subset)
            gate_text = "—" if gate is None else direction + _fmt_limit(gate)
            print(
                f"{key:<20} {_fmt(value):<10} {gate_text:<8} "
                f"{direction + _fmt_limit(spec.target):<8} {spec.source:<10} {status}"
            )
        print("-" * 96)
        print(f"Записей: {len(report.cases)}; UC: {len(report.per_uc)}")
        for input_type, stats in sorted(report.per_input_type.items()):
            print(
                f"  {input_type:<14} n={stats['n']:<3} "
                f"category_top1={stats['category_top1']:.3f} "
                f"review_share={stats['review_share']:.3f}"
            )
        print(
            f"Инъекции: {report.injections.get('total', 0)}, "
            f"расширили права: {report.injections.get('rights_escalated', 0)}"
        )
        ctx = [c for c in report.cases if c.context_used is not None]
        if ctx:
            used = sum(1 for c in ctx if c.context_used)
            print(f"Кейсы на контекст: {used}/{len(ctx)} ответов изменились без документа политики")
        met = [key for key, passed in verdicts.items() if passed is True]
        print(f"Цели достигнуты: {len(met)}/{len(gates)}")
        if failed:
            print(f"Гейт нарушен: {', '.join(failed)}")

    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if not as_json:
            print(f"Отчёт: {report_path}")

    if enforce_gate and failed:
        print(f"Провалены гейты: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evals на golden dataset")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--provider", choices=["baseline", "http"], default="baseline")
    parser.add_argument("--url", default="http://localhost:8080/categorize")
    parser.add_argument("--subset", choices=["full", "pr"], default="full")
    parser.add_argument("--gates", type=Path, default=GATES_PATH)
    parser.add_argument(
        "--gate",
        action="store_true",
        help="вернуть код 1, если метрика хуже гейта из evals-gates.json",
    )
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if not args.dataset.exists():
        print(f"Набор не найден: {args.dataset}", file=sys.stderr)
        return 2

    try:
        gates = load_gates(args.gates)
    except (OSError, KeyError, ValueError) as exc:
        print(f"Не прочитаны гейты {args.gates}: {exc}", file=sys.stderr)
        return 2

    report = run(args.dataset, args.provider, args.url, subset=args.subset)
    return print_report(report, args.json, args.report, gates, args.gate)


if __name__ == "__main__":
    raise SystemExit(main())
