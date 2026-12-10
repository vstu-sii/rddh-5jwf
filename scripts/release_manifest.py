"""Capture exact commit, runtime source fingerprint, locks and actually built image IDs."""

import argparse
import hashlib
import json
import subprocess

from scripts.lab5.common import ROOT, now, save

RUNTIME_SOURCES = (
    "app",
    "backend",
    "migrations",
    "schemas",
    "frontend/app",
    "ml/receipt_prompt.py",
)


def run(command):
    if command[0] == "git":
        command = ["git", "-c", f"safe.directory={ROOT.as_posix()}", *command[1:]]
    return subprocess.run(
        command, cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def fingerprint():
    digest = hashlib.sha256()
    for source in RUNTIME_SOURCES:
        source_path = ROOT / source
        paths = [source_path] if source_path.is_file() else sorted(source_path.rglob("*"))
        for path in paths:
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                digest.update(path.relative_to(ROOT).as_posix().encode())
                digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()


def main(args):
    commit = run(["git", "rev-parse", "HEAD"])
    if args.ref:
        assert (
            run(["git", "rev-parse", f"{args.ref}^{{commit}}"]) == commit
        ), "Checkout the selected tag first"
    source_dirty = bool(
        run(
            [
                "git",
                "diff",
                "--name-only",
                "HEAD",
                "--",
                *RUNTIME_SOURCES,
            ]
        )
    )
    images = {}
    for image in ("rddh-app:lab5", "rddh-ocr:lab5"):
        images[image] = json.loads(
            run(["docker", "image", "inspect", image, "--format", "{{json .Id}} "])
        )
    packages = json.loads(
        run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "rddh-app:lab5",
                "python",
                "-c",
                "import importlib.metadata as m,json; "
                "print(json.dumps({d.metadata['Name']:d.version for d in m.distributions()}))",
            ]
        )
    )
    result = {
        "captured_at": now(),
        "commit": commit,
        "ref": args.ref,
        "runtime_source_sha256": fingerprint(),
        "runtime_source_modified_since_commit": source_dirty,
        "images": images,
        "runtime_packages": packages,
        "locks": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((ROOT / "locks").glob("*"))
            if p.is_file()
        },
        "docker_host": json.loads(
            run(["docker", "info", "--format", '{"cpus":{{.NCPU}},"memory_bytes":{{.MemTotal}}}'])
        ),
        "build_reproducibility": (
            "pinned source/dependencies/base/snapshot; OCI digest byte identity is not claimed"
        ),
    }
    save(args.output, result)
    print(
        json.dumps(
            {key: result[key] for key in ("commit", "ref", "runtime_source_sha256", "images")}
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref")
    parser.add_argument("--output", default="reports/lab5/release-manifest.json")
    main(parser.parse_args())
