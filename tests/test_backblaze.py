"""Encrypted backups to a fake Backblaze. The last class uses the real age program."""
import json
import platform
import shutil
import subprocess
import unicodedata
import unittest

import b2_server
from helpers import AGE_HEADER, SyncTest, fake_vault

NAME = "Work vault é.kdbx"
AGE, KEYGEN = shutil.which("age"), shutil.which("age-keygen")


class B2Test(SyncTest):
    def setUp(self):
        super().setUp()
        self.b2 = b2_server.Server()
        self.addCleanup(lambda: self.b2.stop())
        self.a.env["SYNKDB_B2_URL"] = self.b2.url
        self.a.b2_key.write_text(b2_server.KEY)
        self.va = self.a.vaults / NAME

    def turn_on(self, recipient="age1test"):
        self.a.configure(b2={"key_id": b2_server.KEY_ID, "recipient": recipient})

    def save(self, text):
        self.va.write_bytes(fake_vault(text))
        return self.a.sync()


class Backups(B2Test):
    def setUp(self):
        super().setUp()
        self.turn_on()

    def test_each_change_is_uploaded_once(self):
        self.save("one")
        used = self.b2.requests
        self.a.sync()
        self.a.sync()
        self.assertEqual(self.b2.requests, used)
        self.save("two")
        name = unicodedata.normalize("NFC", NAME) + ".age"
        self.assertEqual(self.b2.uploads, [(name, AGE_HEADER + fake_vault("one")),
                                           (name, AGE_HEADER + fake_vault("two"))])
        self.a.run("status")
        self.assertIn("in sync; on Backblaze", self.a.out)
        self.va.write_bytes(fake_vault("three"))
        self.a.run("status")
        self.assertIn("not yet on Backblaze", self.a.out)

    def test_off_by_default(self):
        self.a.configure(b2=None)
        self.save("one")
        self.a.run("status")
        self.assertNotIn("Backblaze", self.a.out)
        self.assertEqual(self.b2.requests, 0)

    def test_backblaze_trouble_does_not_stop_koofr(self):
        for fault, notes in (((503, "service_unavailable"), 0), ((403, "cap_exceeded"), 1)):
            with self.subTest(fault):
                self.b2.fail_upload = fault
                self.save(f"text {fault}")
                self.a.sync()
                self.assertEqual(self.server.files[NAME], fake_vault(f"text {fault}"))
                self.assertEqual(len(self.a.notes()), notes)
        self.b2.fail_upload = None
        self.a.sync()
        self.assertEqual(len(self.b2.uploads), 1)

    def test_koofr_trouble_does_not_stop_backblaze(self):
        self.server.stop()
        self.assertIn("Koofr can't be reached", self.save("one"))
        self.assertEqual(len(self.b2.uploads), 1)
        self.server.start(self.server.port)

    def test_offline_is_quiet_and_catches_up(self):
        self.b2.stop()
        self.assertIn("Backblaze can't be reached", self.save("one"))
        self.assertEqual(self.a.notes(), [])
        self.b2.start(self.b2.port)
        self.a.sync()
        self.assertEqual(len(self.b2.uploads), 1)

    def test_damaged_vaults_are_not_uploaded(self):
        self.va.write_bytes(fake_vault("one")[:-20])
        self.a.sync()
        self.assertEqual(self.b2.uploads, [])

    def test_nothing_is_sent_when_encryption_fails(self):
        (self.a.home / "bin/age").write_text("#!/bin/sh\ncat\nexit 1\n")
        self.assertIn("could not encrypt", self.save("one"))
        (self.a.home / "bin/age").write_text("#!/bin/sh\ncat\n")
        self.assertIn("could not encrypt", self.a.sync())
        self.assertEqual(self.b2.requests, 0)

    def test_wide_keys_are_refused(self):
        self.b2.buckets = None
        self.assertIn("limited to one bucket", self.save("one"))
        self.b2.buckets, self.b2.capabilities = [{"id": "bucket1", "name": None}], ["readFiles"]
        self.assertIn("not allowed to upload", self.a.sync())
        self.assertEqual(self.b2.uploads, [])

    def test_name_prefix_of_the_key_is_used(self):
        self.b2.prefix = "laptop/"
        self.save("one")
        self.assertTrue(self.b2.uploads[0][0].startswith("laptop/Work"))


class Command(B2Test):
    def answer(self, *lines):
        return self.a.run("backblaze", typed="".join(line + "\n" for line in lines))

    def test_turning_on_and_off(self):
        if platform.system() != "Darwin":         # there, `security` asks for the key itself
            self.a.b2_key.unlink()
        self.assertEqual(self.answer("age1test", b2_server.KEY_ID, b2_server.KEY), 0, self.a.out)
        self.assertIn("vault-backups", self.a.out)
        self.assertNotIn("can also delete", self.a.out)
        self.assertNotIn(b2_server.KEY, self.a.config.read_text())
        self.save("one")
        self.assertEqual(len(self.b2.uploads), 1)
        self.assertEqual(self.a.run("backblaze", "off"), 0)
        self.save("two")
        self.assertEqual(len(self.b2.uploads), 1)

    def test_key_that_can_delete_gets_a_warning(self):
        self.b2.capabilities = ["writeFiles", "deleteFiles"]
        self.assertEqual(self.answer("age1test", b2_server.KEY_ID, b2_server.KEY), 0, self.a.out)
        self.assertIn("can also delete", self.a.out)

    def test_mistakes_leave_the_settings_alone(self):
        for lines, expected in ((("AGE-SECRET-KEY-1ABC",), "private key"),
                                (("-o",), "must start with age1"),
                                (("age1test", b2_server.KEY_ID, "wrong"), "refused the key")):
            with self.subTest(expected):
                if len(lines) == 3:
                    self.a.b2_key.write_text("wrong")
                self.assertEqual(self.answer(*lines), 1)
                self.assertIn(expected, self.a.out)
                self.assertNotIn("b2", json.loads(self.a.config.read_text()))


@unittest.skipUnless(AGE and KEYGEN, "needs age")
class RealAge(B2Test):
    def setUp(self):
        super().setUp()
        (self.a.home / "bin/age").unlink()          # the stand-in
        self.identity = self.a.home / "key.txt"
        subprocess.run([KEYGEN, "-o", self.identity], check=True, capture_output=True)
        self.recipient = subprocess.run([KEYGEN, "-y", self.identity], check=True,
                                        capture_output=True, text=True).stdout.strip()

    def test_backup_can_be_restored(self):
        self.turn_on(self.recipient)
        self.save("one")
        [(_, sealed)] = self.b2.uploads
        self.assertNotIn(b"one", sealed)
        opened = subprocess.run([AGE, "-d", "-i", self.identity], input=sealed,
                                capture_output=True, check=True).stdout
        self.assertEqual(opened, fake_vault("one"))

    def test_bad_public_key(self):
        self.turn_on("age1nonsense")
        self.assertIn("could not encrypt", self.save("one"))
        self.assertEqual(self.b2.requests, 0)


if __name__ == "__main__":
    unittest.main()
