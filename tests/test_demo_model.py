import hashlib

import pytest

from scripts.demo_seed.model import validate_weights


@pytest.mark.parametrize("corruption", [None, "truncated", "same_size_modified"])
def test_local_model_import_refuses_wrong_weights_before_any_docker_mutation(tmp_path, corruption):
    expected = b"GGUF-pinned-weights"
    layer = {
        "mediaType": "application/vnd.ollama.image.model",
        "size": len(expected),
        "digest": "sha256:" + hashlib.sha256(expected).hexdigest(),
    }
    path = tmp_path / "qwen.gguf"
    actual = expected
    if corruption == "truncated":
        actual = expected[:-1]
    elif corruption == "same_size_modified":
        actual = b"BAD!" + expected[4:]
    path.write_bytes(actual)
    lock = {"manifest": {"layers": [layer]}}
    if corruption:
        with pytest.raises(ValueError, match="size|SHA256"):
            validate_weights(path, lock)
    else:
        assert validate_weights(path, lock) == layer
