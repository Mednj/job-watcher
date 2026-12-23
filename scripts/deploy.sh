#!/usr/bin/env bash
set -Eeuo pipefail
repo_root="$(git rev-parse --show-toplevel)"
export WATCHER_ENV_FILE="${WATCHER_ENV_FILE:-/etc/job-watcher.env}"
[[ -r "$WATCHER_ENV_FILE" ]] || { echo "Missing deployment environment: $WATCHER_ENV_FILE" >&2; exit 2; }
cd "$repo_root"
# Production's public origin, used as the remote MCP OAuth issuer (/mcp). A value in
# the deployment environment file or the shell takes precedence.
if ! grep -qE '^(MCP_PUBLIC_URL|APP_PUBLIC_ORIGIN)=.+' "$WATCHER_ENV_FILE"; then
  export MCP_PUBLIC_URL="${MCP_PUBLIC_URL:-https://job-watcher.yndevs.com}"
fi
compose=(docker compose --project-name job-watcher --env-file "$WATCHER_ENV_FILE" -f compose.yaml)
# Record the current deployment before changing containers; never print resolved config.
echo "Current server addresses: $(hostname -I)"
"${compose[@]}" ps
# Save a consistent database backup before recreating a running deployment.
if [[ -n "$("${compose[@]}" ps --status running -q watcher)" ]]; then
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  # Pin the exact running images, not whichever image currently has the latest tag.
  for service in watcher jobteaser-browser; do
    container=$("${compose[@]}" ps -q "$service")
    [[ -n "$container" ]] || { echo "Missing $service; backup aborted" >&2; exit 1; }
    # .Image is a container image-config digest, which is not always a Docker
    # image reference that can be tagged. Config.Image is the image reference
    # used to start the running container; resolve it to a local image ID before
    # pinning it for rollback.
    previous_image=$(docker inspect --format '{{.Config.Image}}' "$container")
    previous_image_id=$(docker image inspect --format '{{.Id}}' "$previous_image") || {
      echo "Cannot resolve the running $service image ($previous_image); backup aborted" >&2
      exit 1
    }
    docker tag "$previous_image_id" "job-watcher-rollback:$stamp-$service"
  done
  "${compose[@]}" exec -T watcher python - "$stamp" <<'PY'
import hashlib
import json
import os
import pathlib
import sqlite3
import sys

os.umask(0o077)
stamp = sys.argv[1]
root = pathlib.Path('/app/data/backups')
root.mkdir(mode=0o700, exist_ok=True)
path = root / (stamp + '.sqlite3')
source = sqlite3.connect('file:/app/data/jobs.sqlite3?mode=ro', uri=True)
target = sqlite3.connect(path)
source.backup(target)
if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
    raise RuntimeError('Database backup failed integrity validation; deployment aborted')
target.close()
source.close()
path.chmod(0o600)
digest = hashlib.sha256(path.read_bytes()).hexdigest()
metadata = {'database': path.name, 'sha256': digest, 'integrity': 'ok', 'image_tag': stamp}
(root / (stamp + '.json')).write_text(json.dumps(metadata, indent=2))
(root / (stamp + '.compose.yaml')).write_text(
    'services:\n'
    f'  watcher:\n    image: job-watcher-rollback:{stamp}-watcher\n'
    f'  jobteaser-browser:\n    image: job-watcher-rollback:{stamp}-jobteaser-browser\n'
)
print(f'Verified backup: {path.name}; SHA-256 {digest}; rollback image tag {stamp}')
PY
fi
# After a healthy deployment, keep the newest rollback images and database backups and
# drop the older ones. Only this script's own timestamped tags and files are touched:
# never a hand-made one, a running image or a volume. A failure here must not fail the
# deployment.
clean_up() {
  local keep="${ROLLBACK_IMAGES_TO_KEEP:-5}" service old
  for service in watcher jobteaser-browser; do
    old=$(docker image ls job-watcher-rollback --format '{{.Tag}}' \
      | grep -E "^[0-9]{8}T[0-9]{6}Z-$service\$" | sort -r | tail -n "+$((keep + 1))") || true
    for tag in $old; do docker image rm "job-watcher-rollback:$tag" >/dev/null || true; done
  done
  # Build steps unused for 60 days. They are shared with the server's other apps, which
  # are deployed far less often: without them a browser image takes over 20 minutes.
  docker builder prune --force --filter until=1440h | tail -1 || true
  "${compose[@]}" exec -T watcher python - "${BACKUPS_TO_KEEP:-10}" <<'PY' || true
import pathlib
import re
import sys

root = pathlib.Path('/app/data/backups')
keep = max(1, int(sys.argv[1]))
stamps = sorted(
    p.stem for p in root.glob('*.sqlite3') if re.fullmatch(r'\d{8}T\d{6}Z', p.stem)
)
removed = 0
for stamp in stamps[:-keep]:
    for suffix in ('.sqlite3', '.json', '.compose.yaml'):
        (root / (stamp + suffix)).unlink(missing_ok=True)
    removed += 1
print(f'Database backups: removed {removed}, kept {len(stamps) - removed}')
PY
}
"${compose[@]}" up -d --build --force-recreate
for attempt in $(seq 1 150); do
  ready=true
  for service in watcher jobteaser-browser; do
    container=$("${compose[@]}" ps -q "$service")
    [[ -n "$container" ]] || { ready=false; continue; }
    health=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container")
    case "$health" in
      healthy) ;;
      unhealthy|exited|dead) echo "$service deployment failed: $health" >&2; exit 1 ;;
      *) ready=false ;;
    esac
  done
  if [[ "$ready" == true ]]; then
    echo "Deployed $(git rev-parse --short HEAD): both services healthy"
    clean_up || echo "Clean-up skipped" >&2
    exit 0
  fi
  sleep 2
done
echo "Deployment health check timed out" >&2
"${compose[@]}" ps >&2
exit 1
