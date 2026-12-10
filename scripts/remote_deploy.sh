#!/usr/bin/env bash
set -euo pipefail
# Called by GitHub Actions on a pre-provisioned Linux Docker host.
mode="${1:?deploy or rollback}"
environment="${2:?staging or production}"
release="${3:-}"
case "$environment" in staging|production) ;; *) exit 2 ;; esac
case "$mode" in deploy|rollback) ;; *) exit 2 ;; esac
base=/opt/rddh
state="$base/state"
env_file="$base/shared/$environment.env"
test -r "$env_file"
if [[ "$mode" == rollback ]]; then
  exec "$base/venv/bin/python" "$base/current/scripts/deploy.py" rollback \
    --environment "$environment" --state-dir "$state"
fi
[[ "$release" =~ ^[a-f0-9]{40}$ ]]
directory="$base/releases/$release"
cd "$directory"
sha256sum --check images.sha256
gzip -dc images.tar.gz | docker load
# Pull infra images at the exact tags from the release's Compose files.
docker compose --env-file "$env_file" -p "rddh-$environment" \
  -f compose.yml -f compose.monitoring.yml -f compose.release.yml -f "compose.$environment.yml" pull --ignore-buildable
"$base/venv/bin/python" scripts/deploy.py deploy --environment "$environment" --state-dir "$state" \
  --env-file "$env_file" --release "$release" --app-image "rddh-app:$release" --ocr-image "rddh-ocr:$release"
ln -sfn "$directory" "$base/current"
