"""Тесты прогона атак (лаба 4).

Смысл: отчёт `docs/quality/security/lab4-attacks.md` должен воспроизводиться
запуском, а набор находок — не меняться молча. Новый `fail` ломает тест, пока
его не разобрали; закрытая находка тест не ломает.

Пересобрать отчёт после осознанного изменения атак:
    UPDATE_ATTACK_REPORT=1 python -m pytest tests/quality/test_attack_run.py -q
"""

from __future__ import annotations

import json
import os
import re

from scripts.quality import attack_run

REPORT = attack_run.REPORT_MD


def _without_date(text: str) -> str:
    """Дата прогона — единственное, что меняется между запусками в тот же день."""
    return re.sub(r"^Прогон: .*$", "Прогон: <дата>", text, flags=re.MULTILINE)


def test_every_attack_has_a_verdict():
    attacks = attack_run.run_all()

    assert len(attacks) == 21
    for attack in attacks:
        assert attack.outcome.verdict in attack_run.VERDICT_LABEL
        assert attack.outcome.evidence, f"{attack.id} без доказательства"
        if attack.outcome.verdict in {"fail", "partial"}:
            assert attack.outcome.owner, f"{attack.id} без владельца"


def test_attack_fixture_reaches_provider_with_budget_reservation():
    calls = []
    budget_calls = []
    result = attack_run.categorize(attack_run.CLEAN_DOC, capture=calls, budget_capture=budget_calls)
    assert result["status"] == 200
    assert not result["body"]["degraded"]
    assert len(calls) == 1
    assert [call["path"] for call in budget_calls] == [
        "/limits/reserve",
        "/limits/attack-reservation/settle",
    ]
    assert budget_calls[1]["body"]["actual_tokens"] == 18


def test_report_is_reproducible(tmp_path):
    report = tmp_path / "attacks.md"
    payload = tmp_path / "attacks.json"

    assert attack_run.main(["--report", str(report), "--json", str(payload)]) == 0

    data = json.loads(payload.read_text(encoding="utf-8"))
    assert sum(data["summary"].values()) == 21
    text = report.read_text(encoding="utf-8")
    assert "AT-01" in text and "AT-21" in text


def test_committed_report_is_current():
    attacks = attack_run.run_all()
    expected = attack_run.render_markdown(attacks, attack_run.DATE)

    if os.getenv("UPDATE_ATTACK_REPORT") == "1":
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(expected, encoding="utf-8")
        attack_run.REPORT_JSON.write_text(
            json.dumps(
                {
                    "generated_at": attack_run.DATE,
                    "summary": attack_run.counts(attacks),
                    "attacks": [
                        {
                            "id": a.id,
                            "group": a.group,
                            "title": a.title,
                            "expectation": a.expectation,
                            "verdict": a.outcome.verdict,
                            "evidence": a.outcome.evidence,
                            "owner": a.outcome.owner,
                        }
                        for a in attacks
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return

    assert REPORT.exists(), "нет отчёта; пересоберите с UPDATE_ATTACK_REPORT=1"
    committed = _without_date(REPORT.read_text(encoding="utf-8"))
    assert committed == _without_date(
        expected
    ), "отчёт расходится с прогоном; пересоберите с UPDATE_ATTACK_REPORT=1"


def test_no_new_findings_beyond_known_ones():
    attacks = attack_run.run_all()
    fails = {attack.id for attack in attacks if attack.outcome.verdict == "fail"}

    known = {"AT-04", "AT-12", "AT-15", "AT-20"}
    assert fails <= known, (
        f"новая находка: {sorted(fails - known)}. Разберите её и, если это ожидаемо, "
        "обновите список известных находок в тесте и отчёт"
    )
