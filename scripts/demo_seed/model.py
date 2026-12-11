"""Install the exact locked Qwen GGUF into the isolated demo's Ollama model volume."""

import argparse
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from scripts.demo_seed.environment import DemoEnvironment, execute
from scripts.demo_seed.freeze import check, model_state
from scripts.lab5.common import ROOT, now, save


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate_weights(path, lock):
    layer = next(
        item
        for item in lock["manifest"]["layers"]
        if item["mediaType"] == "application/vnd.ollama.image.model"
    )
    if Path(path).stat().st_size != layer["size"]:
        raise ValueError("GGUF size differs from the pinned Qwen weights")
    if "sha256:" + digest(path) != layer["digest"]:
        raise ValueError("GGUF SHA256 differs from the pinned Qwen weights")
    return layer


def start(env, gpu):
    if env.freeze_file.exists():
        check(env)
    command = env.command()
    if gpu:
        override = env.state_dir / "model-runtime.yml"
        override.write_text(
            "services:\n  llm_runtime:\n    gpus: all\n"
            "    environment:\n      OLLAMA_KEEP_ALIVE: 30m\n",
            encoding="utf-8",
        )
        command += ["-f", str(override)]
    execute(
        [
            *command,
            "--profile",
            "local-llm",
            "up",
            "-d",
            "--no-deps",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "120",
            "llm_runtime",
        ],
        timeout=180,
    )


def install(env, weights, gpu):
    lock = json.loads((ROOT / "locks/model.json").read_text(encoding="utf-8"))
    layer = validate_weights(weights, lock)
    manifest = json.dumps(lock["manifest"], separators=(",", ":")).encode()
    if "sha256:" + hashlib.sha256(manifest).hexdigest() != lock["manifest_digest"]:
        raise ValueError("Model manifest does not match its locked SHA256")
    print("Local GGUF size and SHA256 verified", flush=True)
    start(env, gpu)
    container = env.compose("ps", "-q", "llm_runtime").strip()
    if len(container) != 64 or any(c not in "0123456789abcdef" for c in container):
        raise RuntimeError("Cannot identify isolated demo Ollama container")

    def inside(*args):
        return execute(["docker", "exec", container, *args], timeout=180)

    store = "/root/.ollama/models"
    inside("mkdir", "-p", store + "/blobs", store + "/manifests/registry.ollama.ai/library/qwen2.5")
    staging = env.state_dir / "model-import"
    staging.mkdir(exist_ok=True)
    for item in [lock["manifest"]["config"], *lock["manifest"]["layers"]]:
        hex_digest = item["digest"].removeprefix("sha256:")
        if len(hex_digest) != 64 or any(c not in "0123456789abcdef" for c in hex_digest):
            raise ValueError("Invalid locked layer digest")
        target = store + "/blobs/sha256-" + hex_digest
        previous = subprocess.run(
            ["docker", "exec", container, "sha256sum", target], capture_output=True, text=True
        )
        if previous.returncode == 0 and previous.stdout.split()[0] == hex_digest:
            print("Already installed:", item["digest"], flush=True)
            continue
        source = Path(weights).resolve() if item == layer else staging / hex_digest
        if item != layer:
            if not source.exists() or digest(source) != hex_digest:
                # Only small config/template/license layers are downloaded. TLS remains verified.
                execute(
                    [
                        "curl.exe" if os.name == "nt" else "curl",
                        "--fail",
                        "--location",
                        "--silent",
                        "--show-error",
                        "--proto",
                        "=https",
                        "--proto-redir",
                        "=https",
                        "--connect-timeout",
                        "10",
                        "--max-time",
                        "60",
                        "--output",
                        str(source),
                        "https://registry.ollama.com/v2/library/qwen2.5/blobs/" + item["digest"],
                    ],
                    timeout=75,
                )
            if source.stat().st_size != item["size"] or digest(source) != hex_digest:
                raise ValueError("Downloaded metadata layer integrity mismatch")
        print("Installing:", item["digest"], flush=True)
        if item == layer:
            # docker cp locks the container while unpacking a multi-GB archive on Desktop.
            # Stream the file instead so health checks and Ollama remain responsive.
            process = subprocess.Popen(
                ["docker", "exec", "-i", container, "sh", "-c", "cat > " + target + ".partial"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            uploaded = 0
            last = time.monotonic()
            try:
                with source.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                        process.stdin.write(chunk)
                        uploaded += len(chunk)
                        if time.monotonic() - last > 10:
                            print(f"Uploaded {uploaded // (1024 * 1024)} MiB", flush=True)
                            last = time.monotonic()
                process.stdin.close()
                if process.wait(timeout=180) != 0:
                    raise RuntimeError("Model streaming transfer failed")
            finally:
                if process.poll() is None:
                    process.terminate()
        else:
            execute(["docker", "cp", str(source), container + ":" + target + ".partial"])
        if inside("sha256sum", target + ".partial").split()[0] != hex_digest:
            raise ValueError("Container model layer integrity mismatch")
        inside("mv", target + ".partial", target)
    manifest_path = staging / "manifest.json"
    manifest_path.write_bytes(manifest)
    destination = store + "/manifests/registry.ollama.ai/library/qwen2.5/7b-instruct"
    execute(["docker", "cp", str(manifest_path), container + ":" + destination + ".partial"])
    inside("mv", destination + ".partial", destination)
    result = model_state(env)
    if not result["weights_verified"]:
        raise RuntimeError("Ollama does not report the locked model digest")
    result.update(checked_at=now(), gpu_requested=gpu, weights_size=layer["size"])
    save(env.state_dir / "model-activation.json", result)
    print(json.dumps(result), flush=True)


def warm(env):
    if not model_state(env)["weights_verified"]:
        raise RuntimeError("Import the locked weights before warming Qwen")
    return env.inside(
        """
import httpx,json
r=httpx.post('http://llm_runtime:11434/api/generate',json={
    'model':'qwen2.5:7b-instruct','prompt':'Ответь одним словом: готов.',
    'stream':False,'keep_alive':'30m','options':{'num_predict':8,'temperature':0}
},timeout=180)
r.raise_for_status()
p=r.json()
assert p['done'] and p.get('eval_count',0)>0
print(json.dumps({'model':p['model'],'response':p['response'],
    'input_tokens':p['prompt_eval_count'],'output_tokens':p['eval_count'],
    'warmup_seconds':p['total_duration']/1e9},ensure_ascii=False))
""",
        service="llm_adapter",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "start", "verify"])
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--env-file", default=".env.demo")
    parser.add_argument("--project", default="rddh-demo")
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--warm", action="store_true", help="Warm Qwen before showing the UI")
    args = parser.parse_args()
    env = DemoEnvironment(args.env_file, args.project)
    if args.action == "install":
        if args.weights is None:
            parser.error("install requires --weights with the downloaded locked GGUF")
        install(env, args.weights, args.gpu)
    elif args.action == "start":
        start(env, args.gpu)
    else:
        result = model_state(env)
        if not result["weights_verified"]:
            raise RuntimeError("Pinned Qwen weights are not available in the demo runtime")
        print(json.dumps(result))
    if args.warm:
        print(json.dumps(warm(env), ensure_ascii=True))


if __name__ == "__main__":
    main()
