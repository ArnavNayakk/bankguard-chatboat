#!/usr/bin/env bash
# Deploys the checked-out commit on the server with Docker Compose, and rolls back if it is not healthy.
# Runs ON the EC2 instance, from the repository folder. Called by .github/workflows/cd.yml over SSH (after
# `git checkout <sha>`), or by hand:
#   cd ~/bankguard && git fetch && git checkout --force <sha> && bash scripts/deploy_ec2.sh <sha>
# First run on a fresh Ubuntu instance: installs the compose/buildx plugins if missing (needs passwordless sudo,
# the EC2 Ubuntu default), and creates .env with a random admin token if there is none. The token stays on the
# server and is never printed (CI logs can be public): read it there with `grep ADMIN_TOKEN ~/bankguard/.env`.
# An optional docker-compose.override.yml (e.g. HTTPS with Caddy) is picked up automatically by compose.
set -euo pipefail

DOCKER=(docker)

# Everything runs inside main(), which bash reads completely before executing it: a rollback checks out an
# older commit (replacing this very file on disk), and that must not change the script while it runs.
main() {
  local sha="${1:?commit sha}" previous
  [[ "$sha" =~ ^[0-9a-f]{7,40}$ ]] || { echo "refusing unexpected commit id: $sha" >&2; return 2; }
  cd "$(dirname "$0")/.."
  prepare_docker
  ensure_env

  previous="$(cat .deployed-sha 2>/dev/null || true)"
  echo "deploying $sha (previous: ${previous:-none})"
  git checkout -q --force "$sha"
  # `up` exits non-zero when the new backend never turns healthy (the frontend depends on it). That must not
  # stop the script: the health check below decides, and a failure triggers the rollback.
  compose up -d --build --remove-orphans || echo "compose up reported a failure for $sha" >&2

  if healthy; then
    echo "$sha" > .deployed-sha
    "${DOCKER[@]}" image prune -f >/dev/null   # dangling layers from earlier builds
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

prepare_docker() {  # docker usable (directly or via sudo), with the compose and buildx plugins
  if ! docker info >/dev/null 2>&1; then
    if sudo -n docker info >/dev/null 2>&1; then
      DOCKER=(sudo -n docker)
      sudo -n usermod -aG docker "$(id -un)" 2>/dev/null || true   # takes effect from the next login
      echo "note: using sudo for docker on this run ($(id -un) added to the docker group for next logins)"
    else
      echo "docker is not usable by $(id -un), and passwordless sudo is not available" >&2
      return 1
    fi
  fi
  if ! "${DOCKER[@]}" compose version >/dev/null 2>&1 || ! "${DOCKER[@]}" buildx version >/dev/null 2>&1; then
    echo "installing the docker compose and buildx plugins"
    sudo -n apt-get update -qq
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker-compose-v2 docker-buildx >/dev/null
  fi
  "${DOCKER[@]}" compose version >/dev/null || { echo "docker compose is not available" >&2; return 1; }
}

ensure_env() {  # first deployment: a .env with a random admin token, demo mode, UI on port 80
  [ -f .env ] && return 0
  local token
  token="$(tr -dc 'a-f0-9' < /dev/urandom | head -c 48 || true)"
  cp .env.example .env
  sed -i "s|^BANKGUARD_ADMIN_TOKEN=.*|BANKGUARD_ADMIN_TOKEN=${token}|; s|^BANKGUARD_APP_ENV=.*|BANKGUARD_APP_ENV=demo|" .env
  grep -q '^BANKGUARD_UI_PORT=' .env || echo "BANKGUARD_UI_PORT=80" >> .env
  chmod 600 .env
  echo "first deployment: created .env with a random admin token (on the server: grep ADMIN_TOKEN $(pwd)/.env)"
}

compose() { "${DOCKER[@]}" compose -p bankguard "$@"; }

healthy() {  # backend container healthy AND the API answers through nginx, within ~3 minutes
  local state
  for _ in $(seq 1 60); do
    state="$("${DOCKER[@]}" inspect -f '{{.State.Health.Status}}' bankguard-backend-1 2>/dev/null || true)"
    if [ "$state" = "healthy" ] && compose exec -T frontend wget -qO- http://127.0.0.1:8080/health/ready 2>/dev/null \
        | grep -q '"ready"'; then
      return 0
    fi
    sleep 3
  done
  return 1
}

main "$@"; exit
