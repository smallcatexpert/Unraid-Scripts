#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 1 ]]; then
    echo "Usage: bash backup.sh /absolute/path/to/unifi.env" >&2
    exit 2
fi
env_file=$(realpath -- "$1")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
# Never publish from the public examples tree or an unapproved checkout.
if [[ -n $(git rev-parse --show-prefix) ]]; then
    echo "Install this package at the root of a dedicated private repository" >&2
    exit 1
fi
approved=$(git config --local --get unifi.backupRemote || true)
if [[ -z $approved || $(git remote get-url --all origin) != "$approved" ||
      $(git remote get-url --push --all origin) != "$approved" ]]; then
    echo "Check private origin and configure unifi.backupRemote locally" >&2
    exit 1
fi
export GIT_TERMINAL_PROMPT=0
exec 9>.unifi-job.lock
if ! flock -n 9; then
    echo "Another backup job is already running" >&2
    exit 1
fi

branch=$(git symbolic-ref --quiet --short HEAD)
if [[ -n $(git status --porcelain -- . ':(exclude)backup/configuration.json' ':(exclude)backup/SUMMARY.md' ':(exclude)backup/FIREWALL_RULES.md') ]]; then
    echo "Use a dedicated checkout with no changes outside the generated backup files" >&2
    exit 1
fi

git fetch origin "refs/heads/$branch"
remote_tip=$(git rev-parse FETCH_HEAD)
if ! git merge-base --is-ancestor "$remote_tip" HEAD; then
    git merge --ff-only "$remote_tip"
fi

python3 export_unifi.py --env-file "$env_file"
backup_files=(backup/configuration.json backup/SUMMARY.md backup/FIREWALL_RULES.md)
git add -- "${backup_files[@]}"
if ! git diff --cached --quiet -- "${backup_files[@]}"; then
    git commit --only -m "Back up UniFi Network configuration" -- "${backup_files[@]}"
fi

# Retry an unpublished backup commit even when the current snapshot is identical.
if [[ $(git rev-parse HEAD) != "$remote_tip" ]]; then
    git push origin "HEAD:refs/heads/$branch"
else
    echo "No configuration changes"
fi
