#!/usr/bin/env bash
set -euo pipefail
umask 077

state=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
projects=/boot/config/plugins/compose.manager/projects
repo=${COMPOSE_EXPORT_REPO:?Set COMPOSE_EXPORT_REPO to your private GitHub SSH remote}
if [[ ! $repo =~ ^git@github\.com:[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+\.git$ ]]; then
  echo "Expected git@github.com:OWNER/REPOSITORY.git" >&2
  exit 2
fi
if (( $# < 2 )) || [[ $1 != approve && $1 != sync ]]; then
  echo "Usage: bash export.sh approve|sync PROJECT [PROJECT ...]" >&2
  exit 2
fi
mode=$1
shift
for stack in "$@"; do
  if [[ ! $stack =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]]; then
    echo "Invalid project name" >&2
    exit 2
  fi
done
branch=unraid-export

notify=/usr/local/emhttp/webGui/scripts/notify
pending="$state/notified.sha256"
tmp=
stage="preparing the export"

notify_unraid() {
  if ! "$notify" -e "Compose Export" -i "$1" -s "$2" -d "$3"; then
    echo "Could not send Unraid notification: $2" >&2
    return 1
  fi
}

finish_export() {
  local status=$?
  if [[ -n "$tmp" ]]; then
    rm -rf -- "$tmp" || echo "Could not clean up export files." >&2
  fi
  if (( status != 0 )) && [[ -n "$stage" ]]; then
    notify_unraid alert "Compose export failed" \
      "Error while $stage. Check the User Scripts log." || true
  fi
  exit "$status"
}
trap finish_export EXIT

mkdir -p "$state"
exec 9>"$state/export.lock"
flock -n 9 || { echo "Another export is running." >&2; exit 1; }

tmp=$(mktemp -d)
stage="reading Compose files"
mkdir "$tmp/files"
files=()
for stack in "$@"; do
  if [[ -e "$tmp/files/$stack.yaml" ]]; then
    echo "Duplicate project name" >&2
    exit 2
  fi
  source_file="$projects/$stack/docker-compose.yml"
  if [[ ! -s "$source_file" || ! -f "$source_file" || -L "$source_file" ]]; then
    echo "Expected a nonempty regular file at $source_file" >&2
    exit 1
  fi
  cp -- "$source_file" "$tmp/files/$stack.yaml"
  files+=("$stack.yaml")
done

# Hash the same snapshots that will be committed, even if a stack changes mid-run.
(cd "$tmp/files" && sha256sum -- "${files[@]}") > "$tmp/checksums"

# Approval covers both the reviewed content and its destination.
printf 'destination %s\n' "$repo" >> "$tmp/checksums"

stage="scanning Compose files locally"
blocked="$state/blocked.sha256"
scan_status=0
docker run --rm --pull=never --network none --read-only --cap-drop ALL \
  --user "$(id -u):$(id -g)" --security-opt no-new-privileges \
  --mount "type=bind,src=$tmp/files,dst=/scan,readonly" \
  compose-export-scanner:local > "$tmp/report" || scan_status=$?

# Only forward locations from the known snapshots to Unraid and User Scripts.
if (( scan_status == 3 )); then
  locations=$(awk -F: 'NR==FNR {split($0,a," "); allowed[a[2]]=1; next}
    NF==2 && ($1 in allowed) && $2 ~ /^[0-9]+$/ && !seen[$0]++ {print}' "$tmp/checksums" "$tmp/report")
  if [[ -n "$locations" ]]; then
    printf 'Compose scan blocked the export. Check these files and lines:\n%s\n' "$locations" >&2
    if ! cmp -s "$tmp/checksums" "$blocked"; then
      summary=$(head -n 5 <<< "$locations" | paste -sd ',')
      if notify_unraid alert "Compose export blocked" \
        "Check $summary for credentials or invalid YAML. See User Scripts for all locations."; then
        install -m 600 "$tmp/checksums" "$blocked.new"
        mv -- "$blocked.new" "$blocked"
      fi
    fi
    stage=
    exit 1
  fi
fi
if (( scan_status != 0 )) || [[ $(<"$tmp/report") != "Scan passed" ]]; then
  echo "Local scanner failed. Check Docker and rebuild compose-export-scanner:local." >&2
  exit 1
fi
rm -f -- "$blocked"

stage="checking Compose approvals"
case "$mode" in
  approve)
    install -m 600 "$tmp/checksums" "$state/approved.sha256.new"
    mv -- "$state/approved.sha256.new" "$state/approved.sha256"
    rm -f -- "$pending"
    echo "Approved the current Compose files."
    exit 0
    ;;
  sync)
    if ! cmp -s "$tmp/checksums" "$state/approved.sha256"; then
      approved="$state/approved.sha256"
      if [[ ! -e "$approved" ]]; then
        approved=/dev/null
      fi
      changed=$(awk 'FILENAME == ARGV[1] { seen[$0] = 1; next }
                     !($0 in seen) { print ($1 == "destination" ? "destination" : $2) }' "$approved" "$tmp/checksums" | paste -sd ',')
      echo "Approval required for $changed. Review the files and rerun approve with the same projects." >&2
      if ! cmp -s "$tmp/checksums" "$pending"; then
        if notify_unraid warning "Compose approval required" \
          "Review $changed on Unraid, then rerun approve with the same projects."; then
          install -m 600 "$tmp/checksums" "$pending.new"
          mv -- "$pending.new" "$pending"
        fi
      fi
      # An approval stop is expected and already has its own warning.
      stage=
      exit 1
    fi
    rm -f -- "$pending"
    ;;
  *)
    echo "Invalid mode" >&2
    exit 2
    ;;
esac

export COMPOSE_STATE="$state"
export GIT_SSH_COMMAND='ssh -i "$COMPOSE_STATE/github_deploy_key" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$COMPOSE_STATE/known_hosts"'

stage="cloning the GitHub repository"
git clone --quiet --no-tags "$repo" "$tmp/repo"
stage="preparing the export branch"
cd "$tmp/repo"
if git show-ref --verify --quiet "refs/remotes/origin/$branch"; then
  git switch --quiet --track "origin/$branch"
else
  git switch --quiet -c "$branch" origin/main
fi

for file in "${files[@]}"; do
  install -m 644 -- "$tmp/files/$file" "$file"
done
git add -- "${files[@]}"
changed=$(git diff --cached --name-only -- "${files[@]}" | paste -sd ',')
if [[ -z "$changed" ]]; then
  echo "Compose export is already up to date."
  exit 0
fi

stage="committing $changed"
git -c user.name='Unraid Compose Export' \
    -c user.email='unraid-compose-export@users.noreply.github.com' \
    commit -m 'Sync reviewed Unraid Compose files' -- "${files[@]}"
stage="pushing $changed to $branch"
git push origin "HEAD:refs/heads/$branch"
notify_unraid normal "Compose export pushed" "Updated $changed on GitHub branch $branch." || true
