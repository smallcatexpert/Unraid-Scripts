# Working on Unraid-Scripts

## Repository checks and documentation

Maintain the root script index and each affected script README together. Document arguments, prerequisites, installation, supported versions, configuration, usage examples and scheduling. Describe affected shares, permissions, container dependencies, deployment, backups and restoration. If a script manages containers, inventory additions, replacements and removals with images, ports, mounts, networks and environment requirements.

For `fix-permissions/fix_data_permission.sh`, compare both recursive targets, owner, group and symbolic mode against the guide. Run `bash -n fix-permissions/fix_data_permission.sh`. Test permission expressions only on temporary files and directories, including an executable file. Never run the share-wide script as a test.

## Every pull request

For every pull request, review README.md and all affected documentation against the proposed source and configuration. Update them in the same PR whenever functionality, configuration, dependencies, architecture or usage changes. Never change working settings just to match prose.

Remove obsolete claims and distinguish plans from implemented behavior. Keep the README concise and organized. Use inventory tables where useful and link longer guides separately. Never expose credentials, tokens, passwords, API keys or other secrets in examples, diffs, logs or PRs.

Before completion, verify paths, links and examples, run the relevant checks above and review the staged diff for secrets. Run `git diff --cached --check`. In the PR description summarize documentation updates or briefly explain why none were needed. Report checks and any validation gaps.
