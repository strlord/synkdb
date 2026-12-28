# synkdb

Keeps the KeePass vaults in `~/vaults` in step with a folder on [Koofr](https://koofr.eu), on
Linux and macOS. It can also keep encrypted backups on [Backblaze B2](https://www.backblaze.com).
It is one Python file with no dependencies outside the standard library, except the `age` program
if you use Backblaze.

synkdb only compares and copies the encrypted files. It never sees your master password.

This is a personal project. It has tests, but nobody has audited its security, so keep your own
backups of your vaults. Koofr is the only sync service it is made for.

## Set up

It runs on Fedora 45, Debian 13, macOS, and newer versions of these.

You need Python 3.10 or newer with TLS 1.3 support, KeePassXC (only for merging), and a Koofr app
password from **Preferences > Password > App passwords**. Use a separate one for each computer.

| | First install |
|---|---|
| Fedora | `sudo dnf install libsecret libnotify` |
| Debian | `sudo apt install libsecret-tools libnotify-bin` |
| macOS | `brew install python` (Apple's own Python may lack TLS 1.3) |

Then, on any of them:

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

## Backblaze backups (optional)

Every changed vault is encrypted with [age](https://age-encryption.org) and uploaded to Backblaze.
This only goes one way: synkdb never reads anything back from there. Your computers hold only the
public key, so they can't open the backups either. Vault names stay readable.

1. **Install age:** `sudo dnf install age`, `sudo apt install age` or `brew install age`.
2. **Make a key pair,** once:

   | Made on | Command |
   |---|---|
   | macOS | `age-keygen -o synkdb-key.txt` |
   | Fedora | `age-keygen -pq -o synkdb-key.txt` |

   This makes a post-quantum key. To use one for backups from Debian 13, its age also needs
   `age-plugin-pq`: copy that file from the
   [age download](https://github.com/FiloSottile/age/releases) (1.3.2 or newer) to
   `/usr/local/bin`. To avoid that, run `age-keygen -o synkdb-key.txt` on Debian 13 instead. That makes an older kind of key, which works everywhere but isn't post-quantum.
3. **Put `synkdb-key.txt` somewhere safe,** such as a USB stick and a paper copy, and delete it from
   the computer. Without it the backups can't be opened, so don't keep it only inside a vault.
4. **Make a private bucket** on Backblaze that keeps all versions. Turn on Object Lock with a
   default retention if you want old versions protected even from someone with your Backblaze key.
5. **Make an application key** limited to that bucket. With Backblaze's
   [command-line tool](https://github.com/Backblaze/B2_Command_Line_Tool) you can make one that
   can't delete anything: `b2 key create --bucket BUCKET synkdb writeFiles`
6. **Turn it on,** on one or two computers that are used often: `synkdb backblaze`. It asks for the
   age public key, the keyID and the applicationKey. `synkdb backblaze off` turns it off again.

Koofr brings every change to those computers, so the others don't need Backblaze, age or its keys.
Each computer with it on uploads its own copy, so with two you see every change twice.

**Restoring:** download the `.age` file from the Backblaze website, then run:

```bash
age -d -i synkdb-key.txt -o Work.kdbx Work.kdbx.age
```

Try this once after turning it on.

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
- **App password and Backblaze key:** kept in the desktop keyring (Linux) or login Keychain
  (macOS), never in a file.
- **Limits:** if two computers upload within about a second of each other, the later one wins. The
  other version stays in that computer's vault or backups.

To report a security problem, use **Security > Report a vulnerability** on GitHub instead of a
public issue.

## Troubleshooting

- Linux log: `journalctl --user -u synkdb`
- macOS log: `~/Library/Logs/synkdb.log`
- Remove the background job: `synkdb uninstall`

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The merge tests need `keepassxc-cli` and the restore tests need `age`. They are
skipped without them.

## License

[MIT + No Capture License 1.1](LICENSE) (`LicenseRef-MITNC-1.1`). It gives MIT-style permissions,
including commercial use, to everyone except the "Excluded Parties" it defines: certain AI
developers and those acting for them. That makes synkdb source-available, not open source as the
OSI defines it.
