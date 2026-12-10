import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.demo_seed import cli, environment, freeze
from scripts.demo_seed.environment import DemoEnvironment


def test_demo_reset_refuses_production_or_unmarked_staging(tmp_path):
    with pytest.raises(ValueError, match="dedicated"):
        DemoEnvironment(project="rddh-production")
    path = tmp_path / ".env.demo"
    path.write_text("APP_ENV=prod\nDEMO_ENVIRONMENT=1\n")
    with pytest.raises(ValueError, match="Refusing"):
        DemoEnvironment(path)
    path.write_text("APP_ENV=staging\n")
    with pytest.raises(ValueError, match="Refusing"):
        DemoEnvironment(path)


def test_frozen_demo_blocks_rebuild_before_any_docker_mutation(tmp_path, monkeypatch):
    frozen = tmp_path / "freeze.json"
    frozen.write_text("{}")
    monkeypatch.setattr(cli, "DemoEnvironment", lambda *args: SimpleNamespace(freeze_file=frozen))

    def unexpected(*args, **kwargs):
        raise AssertionError("No Docker mutation allowed")

    monkeypatch.setattr(cli, "execute", unexpected)
    with pytest.raises(RuntimeError, match="frozen"):
        cli.main(["start", "--build"])


def test_frozen_bundle_with_cyrillic_path_on_non_utf8_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(environment, "ROOT", tmp_path)
    env_file = tmp_path / ".env.demo"
    env_file.write_text(
        "APP_ENV=staging\nDEMO_ENVIRONMENT=1\nAPP_PORT=8400\n"
        "APP_IMAGE=demo:fixed\nOCR_IMAGE=ocr:fixed\nRELEASE_ID=demo-fixed\n",
        encoding="utf-8",
    )
    env = DemoEnvironment(env_file)
    bundle = env.state_dir / "замороженный-релиз"
    record = {
        "bundle": str(bundle),
        "environment": {k: env.values[k] for k in ("APP_IMAGE", "OCR_IMAGE", "RELEASE_ID")},
        "images": {},
        "config_sha256": {},
    }
    env.freeze_file.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    original = Path.read_text

    def windows_read(path, encoding=None, **kwargs):
        return original(path, encoding=encoding or "cp1251", **kwargs)

    monkeypatch.setattr(Path, "read_text", windows_read)
    assert str(bundle / "compose.yml") in env.command()
    assert freeze.check(env) == record


@pytest.mark.parametrize("drift", [None, "image", "configuration"])
def test_freeze_detects_image_or_configuration_drift(tmp_path, monkeypatch, drift):
    path = tmp_path / "config.yml"
    path.write_text("services: {}")
    values = {"APP_IMAGE": "demo:immutable", "OCR_IMAGE": "ocr:immutable", "RELEASE_ID": "demo-tag"}
    record = {
        "environment": values,
        "images": {"demo:immutable": "sha256:original"},
        "bundle": str(tmp_path),
        "config_sha256": {"config.yml": hashlib.sha256(path.read_bytes()).hexdigest()},
    }
    frozen = tmp_path / "freeze.json"
    frozen.write_text(json.dumps(record))
    if drift == "configuration":
        path.write_text("services: changed")
    monkeypatch.setattr(
        freeze, "image_id", lambda _: "sha256:changed" if drift == "image" else "sha256:original"
    )
    environment = SimpleNamespace(values=values, freeze_file=frozen)
    if drift:
        with pytest.raises(RuntimeError, match="drift"):
            freeze.check(environment)
    else:
        assert freeze.check(environment) == record
