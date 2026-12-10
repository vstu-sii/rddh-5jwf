"""Validate direct pins against all hash-locked dependency closures and image/model pins."""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def requirements(path):
    pins = {}
    for line in path.read_text().splitlines():
        if line.startswith("-r "):
            pins.update(requirements(path.parent / line[3:]))
        elif line.strip() and not line.startswith("#"):
            match = re.fullmatch(r"([\w-]+)(?:\[[\w,]+\])?==([\w.]+)", line)
            assert match, f"Unpinned direct dependency: {path.name}"
            pins[match[1].lower().replace("_", "-")] = match[2]
    return pins


def check():
    counts = {}
    for name, source in (
        ("runtime", "requirements.txt"),
        ("dev", "requirements-dev.txt"),
        ("browser", "requirements-browser.txt"),
    ):
        text = (ROOT / f"locks/{name}.lock").read_text()
        assert not re.search(r"https?://[^\s]+@", text), "Credentials in dependency lock"
        locked = dict(re.findall(r"^([\w-]+)==([^\s;]+)", text, re.MULTILINE))
        for package, version in requirements(ROOT / source).items():
            assert locked.get(package) == version, f"Regenerate {name}.lock: {package}"
        assert text.count("--hash=sha256:") >= len(locked)
        counts[name] = len(locked)
    images = json.loads((ROOT / "locks/images.json").read_text())
    assert all(re.fullmatch(r"sha256:[a-f0-9]{64}", value) for value in images.values())
    lock = json.loads((ROOT / "locks/model.json").read_text())
    assert lock["model"] == "qwen2.5:7b-instruct"
    assert re.fullmatch(r"sha256:[a-f0-9]{64}", lock["manifest_digest"])
    return {
        "dependency_counts": counts,
        "image_pins": len(images),
        "model": lock["model"],
        "runtime_lock_sha256": hashlib.sha256(
            (ROOT / "locks/runtime.lock").read_bytes()
        ).hexdigest(),
    }


if __name__ == "__main__":
    print(json.dumps(check()))
