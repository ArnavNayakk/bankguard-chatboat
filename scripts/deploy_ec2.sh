#!/usr/bin/env bash
# Deploys the checked-out commit on the server with Docker Compose, and rolls back if it is not healthy.
# Runs ON the EC2 instance, from the repository folder. Called by .github/workflows/cd.yml over SSH (after
# `git checkout <sha>`), or by hand:
#   cd ~/bankguard && git fetch && git checkout --force <sha> && bash scripts/deploy_ec2.sh <sha>
# Secrets are not passed in: they stay in .env on the server (created once, see docs/DEPLOY_EC2.md).
# An optional docker-compose.override.yml (e.g. HTTPS with Caddy) is picked up automatically by compose.
set -euo pipefail

# Everything runs inside main(), which bash reads completely before executing it: a rollback checks out an
# older commit (replacing this very file on disk), and that must not change the script while it runs.
main() {
  local sha="${1:?commit sha}" previous
  [[ "$sha" =~ ^[0-9a-f]{7,40}$ ]] || { echo "refusing unexpected commit id: $sha" >&2; return 2; }
  cd "$(dirname "$0")/.."
  [ -f .env ] || { echo "missing $(pwd)/.env: create it once (docs/DEPLOY_EC2.md)" >&2; return 1; }

  previous="$(cat .deployed-sha 2>/dev/null || true)"
  echo "deploying $sha (previous: ${previous:-none})"
  git checkout -q --force "$sha"
  # `up` exits non-zero when the new backend never turns healthy (the frontend depends on it). That must not
  # stop the script: the health check below decides, and a failure triggers the rollback.
  compose up -d --build --remove-orphans || echo "compose up reported a failure for $sha" >&2

  if healthy; then
    echo "$sha" > .deployed-sha
    docker image prune -f >/dev/null   # dangling layers from earlier builds
    echo "deployed $sha: healthy"
    return 0
  fi

  echo "deployment of $sha is NOT healthy" >&2
  compose logs --tail 40 backend >&2 || true
  if [ -n "$previous" ] && [ "$previous" != "$sha" ]; then
    echo "rolling back to $previous" >&2
    git checkout -q --force "$previous"
    compose up -d --build --remove-orphans || true
    if healthy; then echo "rolled back to $previous: healthy" >&2; else echo "rollback is NOT healthy either" >&2; fi
  fi
  return 1
}

compose() { docker compose -p bankguard "$@"; }

healthy() {  # backend container healthy AND the API answers through nginx, within ~3 minutes
  local state
  for _ in $(seq 1 60); do
    state="$(docker inspect -f '{{.State.Health.Status}}' bankguard-backend-1 2>/dev/null || true)"
    if [ "$state" = "healthy" ] && compose exec -T frontend wget -qO- http://127.0.0.1:8080/health/ready 2>/dev/null \
        | grep -q '"ready"'; then
      return 0
    fi
    sleep 3
  done
  return 1
}

main "$@"; exit
