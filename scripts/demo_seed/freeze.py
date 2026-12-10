import hashlib
import json
import shutil
from pathlib import Path

from scripts.demo_seed.environment import execute, git
from scripts.lab5.common import ROOT, now, save
from scripts.release_manifest import RUNTIME_SOURCES, fingerprint

CONFIG_FILES = (
    "compose.yml",
    "compose.monitoring.yml",
    "compose.release.yml",
    "compose.staging.yml",
)


def model_state(environment):
    locked = json.loads((ROOT / "locks/model.json").read_text(encoding="utf-8"))
    catalog = environment.inside(
        """
import httpx,json
try:
    r=httpx.get('http://llm_runtime:11434/api/tags',timeout=2)
    r.raise_for_status()
    print(json.dumps({'reachable':True,'models':r.json()['models']}))
except httpx.HTTPError:
    print(json.dumps({'reachable':False,'models':[]}))
""",
        service="llm_adapter",
    )
    found = next((m for m in catalog["models"] if m["name"] == locked["model"]), None)
    if found and found["digest"].removeprefix("sha256:") != locked["manifest_digest"].removeprefix(
        "sha256:"
    ):
        raise RuntimeError("Qwen weights differ from the pinned digest")
    return {
        "model": locked["model"],
        "manifest_digest": locked["manifest_digest"],
        "catalog_reachable": catalog["reachable"],
        "weights_verified": bool(found),
    }


def image_id(image):
    return execute(["docker", "image", "inspect", image, "--format", "{{.Id}}"])


def check(environment):
    record = json.loads(environment.freeze_file.read_text(encoding="utf-8"))
    for key in ("APP_IMAGE", "OCR_IMAGE", "RELEASE_ID"):
        if environment.values[key] != record["environment"][key]:
            raise RuntimeError(
                "Frozen demo environment changed; restore the recorded image/version"
            )
    for image, digest in record["images"].items():
        if image_id(image) != digest:
            raise RuntimeError("Frozen image tag drift detected; refusing to start")
    bundle = Path(record["bundle"])
    for relative, digest in record["config_sha256"].items():
        if hashlib.sha256((bundle / relative).read_bytes()).hexdigest() != digest:
            raise RuntimeError("Frozen configuration bundle drift detected")
    return record


def freeze(environment, tag):
    if environment.freeze_file.exists():
        record = check(environment)
        if record["tag"] != tag:
            raise RuntimeError("Demo is already frozen on a different tag")
        return record
    revision = git("rev-parse", f"{tag}^{{commit}}")
    if revision != git("rev-parse", "HEAD"):
        raise RuntimeError("Freeze must select the checked out release tag")
    if git("diff", "--name-only", "HEAD", "--", *RUNTIME_SOURCES, *CONFIG_FILES):
        raise RuntimeError("Cannot freeze modified runtime/configuration")
    if git("ls-files", "--others", "--exclude-standard", "--", *RUNTIME_SOURCES, *CONFIG_FILES):
        raise RuntimeError("Cannot freeze untracked runtime/configuration")
    source = fingerprint()
    images = {}
    for key in ("APP_IMAGE", "OCR_IMAGE"):
        image = environment.values[key]
        labels = json.loads(
            execute(["docker", "image", "inspect", image, "--format", "{{json .Config.Labels}} "])
        )
        if (
            labels.get("org.opencontainers.image.revision") != revision
            or labels.get("rddh.source.sha256") != source
        ):
            raise RuntimeError("Build the selected commit with demo start --build before freezing")
        images[image] = image_id(image)
    environment.ready()
    bundle = environment.state_dir / "releases" / revision
    bundle.mkdir(parents=True, exist_ok=True)
    for name in CONFIG_FILES:
        shutil.copy2(ROOT / name, bundle / name)
    shutil.copytree(ROOT / "monitoring", bundle / "monitoring", dirs_exist_ok=True)
    (bundle / "frontend").mkdir(exist_ok=True)
    shutil.copy2(ROOT / "frontend/nginx.conf", bundle / "frontend/nginx.conf")
    hashes = {
        p.relative_to(bundle).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(bundle.rglob("*"))
        if p.is_file()
    }
    record = {
        "tag": tag,
        "commit": revision,
        "frozen_at": now(),
        "source_sha256": source,
        "images": images,
        "bundle": str(bundle),
        "config_sha256": hashes,
        "environment": {k: environment.values[k] for k in ("APP_IMAGE", "OCR_IMAGE", "RELEASE_ID")},
        "date": "2026-12-11",
        "date_status": "tentative; time not confirmed",
        "public_url_waived_for_lab6": True,
        "full_24h_freeze_confirmed": False,
        "model_state": model_state(environment),
        "config_bundle_activated": False,
    }
    save(environment.freeze_file, record)
    return record
