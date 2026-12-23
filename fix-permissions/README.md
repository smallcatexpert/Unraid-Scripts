# Fix permissions

[`fix_data_permission.sh`](fix_data_permission.sh) resets ownership and permissions after files have been copied or moved or folders have been created manually.

## What changes

Both commands apply recursively to `/mnt/user/data/`.

- Ownership is set to user `nobody` and group `users`.
- Permissions are reset to give everyone read access and the owner and group write access. Directories remain traversable. With GNU chmod, the initial `a=` clears execute bits before `a+rX` runs. Regular files, including previously executable scripts, lose execute permission.

## Run on Unraid

1. Open the script and check the target path in **both** commands. If you use a different share, update both paths and verify that the existing directory is the one you intend to change.
2. Check whether anything in that directory needs different ownership or more restrictive permissions. The script applies the changes immediately and has no dry-run mode.
3. From the repository root, run this as root on the Unraid host.

   ```bash
   bash fix-permissions/fix_data_permission.sh
   ```

Run it manually first and verify ownership, permissions, and access for the services that use the share before scheduling it.
