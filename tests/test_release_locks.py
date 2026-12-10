import json

import httpx
import pytest

from scripts import check_locks, verify_model


def test_release_locks_cover_current_direct_dependencies():
    assert check_locks.check()["dependency_counts"]["runtime"] > 0


@pytest.mark.parametrize("matches", [True, False])
@pytest.mark.parametrize("prefix", ["", "sha256:"])
def test_model_verification_refuses_weight_drift(monkeypatch, matches, prefix):
    lock = json.loads((verify_model.ROOT / "locks/model.json").read_text())
    payload = {
        "models": [
            {
                "name": lock["model"],
                "digest": prefix + lock["manifest_digest"].removeprefix("sha256:")
                if matches
                else prefix + "changed",
            }
        ]
    }
    monkeypatch.setattr(
        verify_model.httpx,
        "get",
        lambda url, timeout: httpx.Response(200, request=httpx.Request("GET", url), json=payload),
    )
    if matches:
        assert verify_model.verify("http://local.invalid", lock)["verified"]
    else:
        with pytest.raises(RuntimeError, match="changed"):
            verify_model.verify("http://local.invalid", lock)
