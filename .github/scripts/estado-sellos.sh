#!/usr/bin/env bash
# Prepara la carpeta de estado del vivo ($1) como worktree de la rama `sellos`.
# Si la rama no existe aún en origin, la crea huérfana (solo la escribe Actions).
set -euo pipefail
dir="${1:-_estado}"
git config --global user.name "marea-vivo[bot]"
git config --global user.email "marea-vivo@users.noreply.github.com"
if git ls-remote --exit-code --heads origin sellos >/dev/null; then
  git fetch -q origin sellos:refs/remotes/origin/sellos
  git worktree add -q -B sellos "$dir" origin/sellos
else
  git worktree add -q --detach "$dir"
  git -C "$dir" checkout -q --orphan sellos
  git -C "$dir" rm -rq --cached . || true
  find "$dir" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
fi
