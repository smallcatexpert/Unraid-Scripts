# Unraid Scripts

Small maintenance scripts for an Unraid server.

## Scripts

| Script | What it does |
| --- | --- |
| [Compose export](compose-export/README.md) | Scan selected Compose Manager projects and push approved YAML to a private review branch. |
| [UniFi backup](unifi-backup/README.md) | Save a network snapshot, summary and firewall guide in a dedicated private repository. |
| [Fix permissions](fix-permissions/README.md) | Recursively resets ownership and permissions on the Unraid data share. Useful after copying or moving files or creating folders manually. |

Read each setup guide before scheduling a job. Keep keys and backups outside this public checkout. The recursive permissions reset can remove execute permission from regular files across the share.

## License and credits

See the [MIT license](LICENSE). Credit for any scripts adapted from other sources belongs to their original authors.
