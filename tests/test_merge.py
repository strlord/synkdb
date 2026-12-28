"""Merging real vaults with keepassxc-cli. fixtures/blank.kdbx is empty; its password is "test"."""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import SyncTest

BLANK = Path(__file__).with_name("fixtures") / "blank.kdbx"
APP = "/Applications/KeePassXC.app/Contents/MacOS/keepassxc-cli"
CLI = shutil.which("keepassxc-cli") or (APP if os.path.exists(APP) else None)


def cli(*args):
    return subprocess.run([CLI, *map(str, args)], input="test\n", capture_output=True, text=True,
                          check=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}).stdout


@unittest.skipUnless(CLI, "needs keepassxc-cli")
class Merging(SyncTest):
    def setUp(self):
        super().setUp()
        self.va, self.vb = self.a.vaults / "work.kdbx", self.b.vaults / "work.kdbx"
        self.va.write_bytes(BLANK.read_bytes())
        for computer in (self.a, self.b, self.a):
            computer.sync()
        cli("add", self.va, "from a")
        cli("add", self.vb, "from b")
        self.a.sync()
        self.b.sync()

    def test_merge_keeps_both_edits_and_reaches_the_other_computer(self):
        self.assertEqual(self.b.run("merge", "work.kdbx", typed="test\n"), 0, self.b.out)
        self.assertEqual(self.server.files["work.kdbx"], self.vb.read_bytes())
        self.a.sync()
        self.assertEqual(self.va.read_bytes(), self.vb.read_bytes())
        entries = cli("ls", self.va)
        self.assertIn("from a", entries)
        self.assertIn("from b", entries)
        self.assertEqual([p.name for p in self.b.vaults.iterdir()], ["work.kdbx"])
        self.assertGreaterEqual(len(self.b.backups()), 2)
        self.assertEqual(self.b.sync(), "")

    def test_wrong_password_changes_nothing(self):
        ours, theirs = self.vb.read_bytes(), self.server.files["work.kdbx"]
        self.assertEqual(self.b.run("merge", "work.kdbx", typed="wrong\n"), 1)
        self.assertEqual(self.vb.read_bytes(), ours)
        self.assertEqual(self.server.files["work.kdbx"], theirs)


if __name__ == "__main__":
    unittest.main()
