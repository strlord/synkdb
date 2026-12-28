"""A fake computer with its own home folder, for running synkdb against the test server."""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import b2_server
import dav_server

SCRIPT = Path(__file__).resolve().parent.parent / "synkdb"
BACKUP_PASSWORD = "six random words go right here"
AGE_HEADER = b"age-encryption.org/v1\n" + BACKUP_PASSWORD.encode() + b"\n"    # the stand-in's
STUB = """#!/bin/sh
case "$*" in *"$TEST_B2_KEY_ID"*) TEST_PASSWORD_FILE="$TEST_B2_KEY_FILE" ;;
  *"backup password"*) TEST_PASSWORD_FILE="$TEST_BACKUP_FILE" ;; esac
ask() { printf "$1: " >/dev/tty; read -r answer </dev/tty; }
case "$(basename "$0") $1" in
  "secret-tool store") cat > "$TEST_PASSWORD_FILE" ;;
  "secret-tool lookup"|"security find-generic-password") cat "$TEST_PASSWORD_FILE" ;;
  "security add-generic-password") ;;
  "age -p") ask Enter; ask Confirm; echo "age-encryption.org/v1"; echo "$answer"; cat ;;
  "age -d") ask Enter; read -r _; read -r right; [ "$answer" = "$right" ] || exit 1; cat ;;
  *) for last; do :; done; echo "$*" >> "$TEST_NOTES_FILE" ;;
esac
"""


def load_script():
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("synkdb", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("synkdb", loader))
    loader.exec_module(module)
    return module


def fake_vault(text):
    """A file with a valid KDBX 4 outer structure, but no real contents."""
    header = bytes.fromhex("03d9a29a67fb4bb500000400") + b"\0" + (4).to_bytes(4, "little") + b"\r\n\r\n"
    data = text.encode() * 20
    return (header + hashlib.sha256(header).digest() + bytes(32)
            + bytes(32) + len(data).to_bytes(4, "little") + data + bytes(36))


class Computer:
    def __init__(self, root, name, server):
        self.home = Path(root) / name
        self.vaults = self.home / "vaults"
        self.vaults.mkdir(parents=True)
        self.config = self.home / ".config/synkdb/config.json"
        self.state = self.home / ".local/state/synkdb"
        self.password = self.home / "password"
        self.password.write_text(dav_server.PASSWORD)
        self.b2_key = self.home / "b2-key"
        self.backup_password = self.home / "backup-password"
        self.notes_file = self.home / "notes"
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        for tool in ("secret-tool", "security", "notify-send", "osascript", "age"):
            (bin_dir / tool).write_text(STUB)
            (bin_dir / tool).chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.home),
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "TEST_PASSWORD_FILE": str(self.password),
                    "TEST_B2_KEY_ID": b2_server.KEY_ID,
                    "TEST_B2_KEY_FILE": str(self.b2_key),
                    "TEST_BACKUP_FILE": str(self.backup_password),
                    "TEST_NOTES_FILE": str(self.notes_file),
                    "SYNKDB_SETTLE": "0", "QT_QPA_PLATFORM": "offscreen"}
        self.configure(url=server.url)

    def configure(self, **changes):
        cfg = {"folder": "archives/vaults", "user": dav_server.USER}
        if self.config.exists():
            cfg = json.loads(self.config.read_text())
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps({**cfg, **changes}))

    def run(self, *args, typed=""):
        done = subprocess.run([sys.executable, str(SCRIPT), *args], env=self.env, input=typed,
                              capture_output=True, text=True, timeout=60)
        self.out = done.stdout + done.stderr
        if "Traceback" in self.out:
            raise AssertionError(self.out)
        return done.returncode

    def sync(self):
        self.run("sync")
        return self.out

    def notes(self):
        return self.notes_file.read_text().splitlines() if self.notes_file.exists() else []

    def backups(self, folder=None):
        return sorted((folder or self.state / "backups").glob("*/*.kdbx"))


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.server = dav_server.Server()
        self.addCleanup(lambda: self.server.stop())
        self.a = Computer(tmp.name, "a", self.server)
        self.b = Computer(tmp.name, "b", self.server)
