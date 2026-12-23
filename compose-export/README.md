# Export Compose Manager projects

Export selected Unraid Compose Manager projects to a **private GitHub repository** for review. Each project contributes only its standard `docker-compose.yml`, saved as `PROJECT.yaml`. Overrides, environment files, volumes and application data need separate backups.

## Install

1. Create a dedicated private destination with an initial commit on `main`. Confirm its visibility yourself. The script cannot verify it. Use a BuildKit-enabled Docker installation, Bash, Git with `switch`, OpenSSH, `flock`, `awk` and GNU core utilities on Unraid.
2. From this repository's root, build the scanner and install the script in a private persistent directory outside Git. The build downloads Python and PyYAML. Repeat the build and script install after updates while scheduled jobs are paused.

```bash
docker build -t compose-export-scanner:local compose-export
state=/mnt/user/appdata/scripts/compose-export
install -d -m 700 "$state"
install -m 700 compose-export/export.sh "$state/export.sh"
cd "$state"
```

   If your build requires a custom trust store, add `--secret id=ca_bundle,src=/path/to/trusted-ca-bundle.crt` to the build command. Docker mounts it only for dependency installation.

3. On first install, generate a dedicated SSH key. Keep the private file on protected storage. Add only the contents of `github_deploy_key.pub` as a write-enabled deploy key on the private destination. Unattended jobs need an unlocked key.

```bash
ssh-keygen -t ed25519 -f github_deploy_key -N ''
ssh -T -i ./github_deploy_key -o IdentitiesOnly=yes -o UserKnownHostsFile="$PWD/known_hosts" git@github.com
```

Verify the [GitHub host fingerprint](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) before accepting it. Successful GitHub SSH authentication can return status 1.

## Review and schedule

Replace the remote and example project names. Names must match directories under `/boot/config/plugins/compose.manager/projects`, start with a letter or digit and contain only letters, digits, dots, underscores or hyphens. Inspect each file for sensitive content first. The offline scanner checks YAML and common credential patterns. It cannot catch every secret.

```bash
cd /mnt/user/appdata/scripts/compose-export
export COMPOSE_EXPORT_REPO=git@github.com:OWNER/PRIVATE-REPO.git
bash export.sh approve photos books
bash export.sh sync photos books
```

Approval records the destination and file hashes locally. **Schedule only the following sync job** in User Scripts with the same remote, projects and order.

```bash
#!/bin/bash
export COMPOSE_EXPORT_REPO=git@github.com:OWNER/PRIVATE-REPO.git
bash /mnt/user/appdata/scripts/compose-export/export.sh sync photos books
```

A changed selection, destination or file stops sync until you review and approve again. A blocked scan reports locations without values. Check the job log and Unraid notifications. A clean sync pushes changed files to `unraid-export`. Review the diff, open a PR against `main` and delete the export branch after merging. Remove obsolete YAML manually when dropping projects.

To recover, back up the current project, review the selected revision, restore the YAML to the matching project and supply its private settings separately. Validate with `docker compose config --quiet` before redeploying manually.
