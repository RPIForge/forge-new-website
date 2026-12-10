#!/bin/bash
# Update the production stack on the VM to the latest commit of a branch.
#
#   ./deploy/deploy.sh            # deploys master
#   ./deploy/deploy.sh some-branch
#
# Run by .github/workflows/deploy.yml over SSH, but works by hand too.
#
# Throws away any local edits to tracked files in this checkout: the VM should
# only ever run what is in git. The untracked .env.prod files are kept.
#
# Everything is inside main() so bash reads the whole script before running
# it: `git checkout` below can replace this very file mid-run.

main() {
  set -euo pipefail

  local branch="${1:-master}"
  local compose_file="docker-compose.prod.yml"

  cd "$(dirname "$0")/.."

  for f in backend/.env.prod database/.env.prod; do
    if [ ! -f "$f" ]; then
      echo "Missing $f - see the header of $compose_file" >&2
      exit 1
    fi
  done

  echo "==> Fetching $branch"
  git fetch --prune origin "$branch"
  git checkout -f -B "$branch" "origin/$branch"
  echo "==> Now at $(git log -1 --format='%h %s')"

  # The VM has Docker 19.03 with standalone docker-compose (no `docker compose`).
  echo "==> Building and restarting containers"
  docker-compose -f "$compose_file" up -d --build --remove-orphans

  echo "==> Removing unused images"
  docker image prune -f

  docker-compose -f "$compose_file" ps
  echo "==> Deploy finished"
}

main "$@"
exit
