"""Encrypted backups to a fake Backblaze. The last class uses the real age program."""
import json
import os
import platform
import shutil
import unicodedata
import unittest
from unittest import mock

import b2_server
from helpers import AGE_HEADER, BACKUP_PASSWORD, SyncTest, fake_vault, load_script

NAME = "Work vault é.kdbx"
AGE = shutil.which("age")


class B2Test(SyncTest):
    def setUp(self):
        super().setUp()
        self.b2 = b2_server.Server()
        self.addCleanup(lambda: self.b2.stop())
        self.a.env["SYNKDB_B2_URL"] = self.b2.url
        self.a.b2_key.write_text(b2_server.KEY)
        self.a.backup_password.write_text(BACKUP_PASSWORD)
        self.va = self.a.vaults / NAME

    def turn_on(self, since="now"):
        self.a.configure(b2={"key_id": b2_server.KEY_ID, "since": since})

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

    def test_nothing_is_sent_unless_the_copy_opens_again(self):
        for script, expected in (("exit 1", "age failed"), ("cat", "not be opened again"),
                                 ('echo "age-encryption.org/v1"; cat', "not be opened again")):
            with self.subTest(script):
                (self.a.home / "bin/age").write_text(f"#!/bin/sh\n{script}\n")
                self.assertIn(expected, self.save("one"))
        self.assertEqual(self.b2.requests, 0)

    def test_missing_age_is_explained(self):
        synkdb = load_script()
        with mock.patch.dict(os.environ, PATH=str(self.a.vaults)):
            with self.assertRaisesRegex(synkdb.Problem, "age is not installed"):
                synkdb.lock(b"x", BACKUP_PASSWORD)

    def test_setting_it_up_again_uploads_again(self):
        self.save("one")
        self.turn_on("later")
        self.a.sync()
        self.assertEqual(len(self.b2.uploads), 2)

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
    def answer(self, key=b2_server.KEY, password=BACKUP_PASSWORD, again=None):
        lines = [b2_server.KEY_ID, key, password, again or password]
        if platform.system() == "Darwin":           # there, `security` asks for secrets itself
            lines = [b2_server.KEY_ID, again or password]
            self.a.b2_key.write_text(key)
            self.a.backup_password.write_text(password)
        return self.a.run("backblaze", typed="".join(line + "\n" for line in lines))

    def test_turning_on_and_off(self):
        self.a.b2_key.unlink()
        self.a.backup_password.unlink()
        self.assertEqual(self.answer(), 0, self.a.out)
        self.assertIn("vault-backups", self.a.out)
        self.assertNotIn("can also delete", self.a.out)
        for secret in (b2_server.KEY, BACKUP_PASSWORD):
            self.assertNotIn(secret, self.a.config.read_text())
        self.save("one")
        self.assertEqual(len(self.b2.uploads), 1)
        self.assertEqual(self.a.run("backblaze", "off"), 0)
        self.save("two")
        self.assertEqual(len(self.b2.uploads), 1)

    def test_key_that_can_delete_gets_a_warning(self):
        self.b2.capabilities = ["writeFiles", "deleteFiles"]
        self.assertEqual(self.answer(), 0, self.a.out)
        self.assertIn("can also delete", self.a.out)

    def test_mistakes_leave_the_settings_alone(self):
        for answers, expected in (({"key": "wrong"}, "refused the key"),
                                  ({"again": "a typing mistake here"}, "the keyring saved"),
                                  ({"password": "too short"}, "at least 16"),
                                  ({"password": "sechs zufällige Wörter"}, "plain characters")):
            with self.subTest(expected):
                self.assertEqual(self.answer(**answers), 1)
                self.assertIn(expected, self.a.out)
                self.assertNotIn("b2", json.loads(self.a.config.read_text()))

    def test_mistyped_new_password_is_never_used(self):
        self.turn_on()
        self.assertEqual(self.answer(password="a new one with a typo", again="a new one"), 1)
        self.save("one")
        self.assertEqual(self.b2.uploads, [])
        self.assertEqual(self.answer(password="a new one without typos"), 0, self.a.out)
        self.a.sync()
        self.assertIn(b"a new one without typos", self.b2.uploads[0][1])


@unittest.skipUnless(AGE, "needs age")
class RealAge(B2Test):
    def setUp(self):
        super().setUp()
        (self.a.home / "bin/age").unlink()          # the stand-in
        self.turn_on()

    def test_backup_can_be_restored(self):
        self.save("one")
        [(_, locked)] = self.b2.uploads
        self.assertNotIn(b"one", locked)
        synkdb = load_script()
        self.assertEqual(synkdb.age("-d", locked, BACKUP_PASSWORD, 1), fake_vault("one"))
        with self.assertRaisesRegex(synkdb.Problem, "age failed"):
            synkdb.age("-d", locked, "the wrong password", 1)


if __name__ == "__main__":
    unittest.main()
