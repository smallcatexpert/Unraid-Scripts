# Working on Unraid-Scripts

## Repository checks and documentation

Maintain the root script index and each affected script README together. Document arguments, prerequisites, installation, supported versions, configuration, usage examples and scheduling. Describe affected shares, permissions, container dependencies, deployment, backups and restoration. If a script manages containers, inventory additions, replacements and removals with images, ports, mounts, networks and environment requirements.

For `fix-permissions/fix_data_permission.sh`, compare both recursive targets, owner, group and symbolic mode against the guide. Run `bash -n fix-permissions/fix_data_permission.sh`. Test permission expressions only on temporary files and directories, including an executable file. Never run the share-wide script as a test.

## Keep public examples in sync

Before every PR, check both packages against the latest default branches of the maintainer’s private source repositories when available. Use fresh read-only checkouts. Never require private access for running the tools or their tests. If unavailable, state which comparisons are pending and do not mark the baselines current.

| Source repository | Source paths | Public package |
| --- | --- | --- |
| `docker-compose` | `scripts/compose-export/export.sh`, `scripts/compose-export/Dockerfile`, `scripts/check_compose.py` | `compose-export/` |
| `unifi-config` | `backup.sh`, `export_unifi.py`, `tests/test_export.py` | `unifi-backup/` |

From this repository root, set COMPOSE_SOURCE and UNIFI_SOURCE to absolute paths to those clean checkouts. These checks detect changes to the source files since the last review.

```bash
public_root=$PWD
(cd "${COMPOSE_SOURCE:?}" && sha256sum -c "$public_root/compose-export/upstream.sha256")
(cd "${UNIFI_SOURCE:?}" && sha256sum -c "$public_root/unifi-backup/upstream.sha256")
```

Review source directories for new dependencies and compare each listed file privately with its public counterpart, even when the checksums pass. Port relevant fixes, tests and documentation in the same PR. Preserve configurable projects, destination-bound approval, optional build CA support and the UniFi recovery link, checkout and remote guards. Record deliberate differences and flag public fixes that should go back to the source. Update only the reviewed source hashes after verifying parity. Never blindly copy directories or automate publication.

Keep private repository URLs, credentials, local settings, real stack files, gateway data, snapshots, generated guides and deployment details out of public commits and PR descriptions. Use synthetic fixtures. Scan staged additions with redacted output before pushing.

Run Bash syntax checks for both wrappers, build the scanner per its README and run these suites separately with Python 3.10+ and PyYAML 6.0.3 for the Compose tests. Do not run live exports or pushes as tests.

```bash
bash -n compose-export/export.sh
bash -n unifi-backup/backup.sh
python3 -B -m unittest discover -s compose-export -v
(cd unifi-backup && python3 -B -m unittest discover -s tests -v)
```

## Every pull request

For every pull request, review README.md and all affected documentation against the proposed source and configuration. Update them in the same PR whenever functionality, configuration, dependencies, architecture or usage changes. Never change working settings just to match prose.

Remove obsolete claims and distinguish plans from implemented behavior. Keep the README concise and organized. Use inventory tables where useful and link longer guides separately. Never expose credentials, tokens, passwords, API keys or other secrets in examples, diffs, logs or PRs.

Before completion, verify paths, links and examples, run the relevant checks above and review the staged diff for secrets. Run `git diff --cached --check`. In the PR description summarize documentation updates or briefly explain why none were needed. Report checks and any validation gaps.
