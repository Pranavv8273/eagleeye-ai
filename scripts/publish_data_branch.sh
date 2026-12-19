#!/usr/bin/env bash
set -euo pipefail

if [[ "$#" -lt 1 ]]; then
  echo "Usage: publish_data_branch.sh <root-level-json-file> [...]" >&2
  exit 2
fi

tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT
files=("$@")

for file in "${files[@]}"; do
  if [[ ! -f "$file" ]]; then
    echo "Missing data snapshot: $file" >&2
    exit 1
  fi
  cp "$file" "$tmpdir/$(basename "$file")"
done

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

# Snapshot files are safely copied to /tmp; clear generated working-tree changes
# before switching away from the main branch.
git reset --hard HEAD
git clean -fd

if git ls-remote --exit-code --heads origin intraday-data >/dev/null 2>&1; then
  git fetch origin intraday-data
  git checkout -B intraday-data origin/intraday-data
else
  git checkout --orphan intraday-data
  git rm -rf . >/dev/null 2>&1 || true
fi

for file in "${files[@]}"; do
  mkdir -p "$(dirname "$file")"
  cp "$tmpdir/$(basename "$file")" "$file"
done

git add -- "${files[@]}"
if git diff --cached --quiet; then
  echo "No data snapshot changes to publish."
  exit 0
fi

git commit -m "Update EagleEye market data snapshots"
for attempt in 1 2 3; do
  if git push origin intraday-data; then
    echo "Published data snapshots to intraday-data."
    exit 0
  fi
  if [[ "$attempt" -lt 3 ]]; then
    echo "Push race detected; rebasing on latest data branch (attempt $attempt)."
    git fetch origin intraday-data
    git rebase origin/intraday-data
  fi
done

echo "Could not publish data snapshots after three attempts." >&2
exit 1
