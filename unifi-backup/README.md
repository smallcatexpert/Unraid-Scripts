# UniFi Network configuration backup

Use the local UniFi Network Integration API to capture available networks, VLANs, firewall zones, policies and ordering, DNS policies and traffic matching lists. The exporter makes GET requests and generates `backup/configuration.json`, `backup/SUMMARY.md` and `backup/FIREWALL_RULES.md`. Coverage depends on the installed API and permissions.

**Keep snapshots private.** Addresses, names, rule details and free text can remain after sensitive fields are filtered. Keep a separate UniFi OS backup for recovery. These files support comparison and manual reconstruction and cannot be imported as a console restore.

## Install in a dedicated private checkout

Use Linux with Python 3.10 or newer (standard library), Git, Bash, OpenSSH, `realpath`, `flock` and a filesystem supporting `renameat2` directory exchange. If an Unraid user share rejects directory exchange, use the direct backing pool path consistently.

1. Create a new private Git repository with an initial commit. Clone it on protected persistent storage. Configure Git author identity and unattended SSH access for the job user with a verified host key and a repository-specific write deploy key.
2. Copy the **contents** of this folder, including `.gitignore`, into that checkout's root. Commit and push just the tool files there before the first export. Keep unrelated files out of `backup/`. The script replaces the generated directory.
3. Create a least-privilege local key in Network under **Settings → Integrations**. From the private checkout, create the settings file once, outside Git.

```bash
install -m 600 .env.example ../unifi.env
```

Edit the file privately. Use plain `NAME=value` lines without shell quotes. Set `UNIFI_URL` to the bare HTTPS console origin and `UNIFI_API_KEY` to the key. Set `UNIFI_SITE` to an ID, name or internal reference for multiple sites. Use `UNIFI_CA_BUNDLE` for a private CA and leave `UNIFI_INSECURE=0` to verify TLS. Set `UNIFI_SKIP_NETWORK_REFERENCES=1` only if the optional references endpoint fails on the initial export.

## Inspect before publishing

```bash
python3 export_unifi.py --env-file ../unifi.env
python3 export_unifi.py --check-docs
```

Review all three generated files locally for sensitive text. Fix any issues before enabling Git publication. Use `--refresh-docs` to regenerate the guides from the local JSON. Keep annotations elsewhere.

Verify the fetch and push URLs and confirm the remote is private. Replace the placeholder with the exact approved URL. The wrapper checks URL equality and checkout location. It cannot determine remote visibility.

```bash
git remote -v
git config --local unifi.backupRemote git@github.com:OWNER/PRIVATE-REPO.git
bash backup.sh "$(realpath ../unifi.env)"
```

The wrapper fetches, fast-forwards when needed, exports again and pushes the current branch directly, including pending commits. Use a dedicated checkout with no unrelated work. After testing manually, schedule the following in Unraid User Scripts with your actual paths.

```bash
#!/bin/bash
bash /mnt/user/appdata/unifi/repo/backup.sh /mnt/user/appdata/unifi/unifi.env
```

Pause scheduling for upgrades. Copy reviewed tool changes only, preserve the external settings and local Git configuration, and rerun `python3 -m unittest discover -s tests -v` before resuming.

## Recovery

Use the console’s restore workflow with a compatible UniFi OS backup. Preserve a fresh backup before replacing settings. Compare the restored networks, zones, DNS policies and rule order against the snapshot from the desired revision. If reconstructing manually, check the JSON for exact match criteria and verify access from each affected network. Keep a local management path available throughout recovery.
