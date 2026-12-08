"""Регрессии сканера: игнорируемый .env, перенос строки и Compose interpolation."""

import subprocess
from pathlib import Path

from scripts.quality import check_dod


def test_secret_checker_distinguishes_placeholders_from_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(check_dod, "REPO_ROOT", tmp_path)
    # Независимо от наличия git проверяем fallback сканера на временной папке.
    key = "EMPLOYEE_" + "PASSWORD"
    (tmp_path / "compose.yml").write_text(
        f"environment:\n  {key}: ${{{key}:-demo-password}}\n"
        "  LLM_API_KEY:\n  LLM_MAX_INPUT_TOKENS: 1000\n",
        encoding="utf-8",
    )
    assert check_dod.check_d10().ok
    (tmp_path / "bad.py").write_text("password" + ' = "' + 'real-password-value"', encoding="utf-8")
    result = check_dod.check_d10()
    assert not result.ok
    assert "real-password-value" not in result.detail
    assert Path("bad.py").name in result.detail


def test_ignored_env_is_skipped_but_tracked_env_is_detected(tmp_path, monkeypatch):
    monkeypatch.setattr(check_dod, "REPO_ROOT", tmp_path)
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / ".gitignore").write_text(".env\n", encoding="utf-8")
    (tmp_path / ".env").write_text("password" + "=" + "private-test-value", encoding="utf-8")
    assert check_dod.check_d10().ok
    subprocess.run(
        ["git", "-C", str(tmp_path), "add", "-f", ".env"], check=True, capture_output=True
    )
    assert not check_dod.check_d10().ok
