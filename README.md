# synkdb

Keeps the KeePass vaults in `~/vaults` in step with a folder on [Koofr](https://koofr.eu), on
Linux and macOS. It is one Python file with no dependencies outside the standard library.

synkdb only compares and copies the encrypted files. It never sees your master password.

## Set up

You need Python 3.9 or newer with TLS 1.3 support, KeePassXC (only for merging), and a Koofr app
password from **Preferences > Password > App passwords**. Use a separate one for each computer.

| | First install |
|---|---|
| Fedora | `sudo dnf install libsecret libnotify` |
| macOS | `brew install python` (Apple's own Python may lack TLS 1.3) |

Then, on either one:

```bash
python3 synkdb setup
~/.local/bin/synkdb status
```

Setup asks for your Koofr email, the vaults folder and the app password, copies the script to
`~/.local/bin/synkdb` and starts the background job. To update, pull and run setup again.

## What it does

| Since the last sync | Result |
|---|---|
| Changed on one side | Copied to the other side |
| Changed on both sides | Nothing is touched; you get a notification |
| Missing on one side | Nothing is touched; you get a notification |
| New on one side | Copied to the other side |

Local changes are uploaded within seconds. Koofr is checked every five minutes.

**Conflicts:** run `synkdb merge NAME.kdbx`. It calls `keepassxc-cli`, which asks for the master
password. For a vault with a key file, add `-- --key-file PATH`. Don't use KeePassXC's Remote Sync
alongside synkdb, because it leaves a different file on each side, which looks like a conflict.

**Deleting a vault:** delete it on every computer and on Koofr. To get a missing copy back, run
`synkdb forget NAME.kdbx`.

**Formats:** only KDBX 4, because older formats can't be checked for damage without the password.

## Optional settings

Add these to `~/.config/synkdb/config.json` only if you want to change the defaults:

```json
"backup_dir": "~/some/folder",
"keep_backups": 30
```

Before a sync replaces a file, the old version goes to the backup folder
(`~/.local/state/synkdb/backups`). `keep_backups` is the number kept for each vault. Changing
`backup_dir` doesn't move existing backups.

## Security

- **Connection:** HTTPS with TLS 1.3 or newer, with the certificate checked. Redirects are not
  followed. With OpenSSL 3.5 or newer, post-quantum key exchange is used when the server supports
  it. Plain HTTP is only accepted for a test server on the same computer.
- **App password:** kept in the desktop keyring (Linux) or login Keychain (macOS), never in a file.
- **Limits:** if two computers upload within about a second of each other, the later one wins. The
  other version stays in that computer's vault or backups.

## Troubleshooting

- Linux log: `journalctl --user -u synkdb`
- macOS log: `~/Library/Logs/synkdb.log`
- Remove the background job: `synkdb uninstall`

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The merge tests need `keepassxc-cli` and are skipped without it.
