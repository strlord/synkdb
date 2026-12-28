import importlib.machinery
import importlib.util
import json
import os
import platform
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import SCRIPT, SyncTest, fake_vault

NAME = "Work vault é.kdbx"


def load_script():
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("synkdb", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("synkdb", loader))
    loader.exec_module(module)
    return module


class Syncing(SyncTest):
    def setUp(self):
        super().setUp()
        self.va, self.vb = self.a.vaults / NAME, self.b.vaults / NAME
        self.va.write_bytes(fake_vault("one"))
        for computer in (self.a, self.b, self.a):
            computer.sync()

    def remote(self):
        return self.server.files[NAME]

    def test_new_vaults_go_both_ways(self):
        self.server.files["home.kdbx"] = fake_vault("home")
        self.a.sync()
        self.assertEqual((self.a.vaults / "home.kdbx").read_bytes(), fake_vault("home"))
        self.assertEqual(self.vb.read_bytes(), fake_vault("one"))
        self.assertEqual(self.vb.stat().st_mode & 0o777, 0o600)

    def test_nothing_to_do_is_silent(self):
        self.assertEqual(self.a.sync(), "")
        self.assertEqual(self.a.notes(), [])

    def test_edit_reaches_the_other_computer_and_is_backed_up(self):
        self.va.write_bytes(fake_vault("two"))
        self.a.sync()
        self.b.sync()
        self.assertEqual(self.vb.read_bytes(), fake_vault("two"))
        self.assertEqual([p.read_bytes() for p in self.b.backups()], [fake_vault("one")])

    def test_conflict_changes_nothing_and_notifies_once(self):
        self.va.write_bytes(fake_vault("from a"))
        self.vb.write_bytes(fake_vault("from b"))
        self.a.sync()
        self.b.sync()
        self.b.sync()
        self.assertEqual(self.vb.read_bytes(), fake_vault("from b"))
        self.assertEqual(self.remote(), fake_vault("from a"))
        self.assertEqual(len(self.b.notes()), 1)
        self.b.run("status")
        self.assertIn("both sides", self.b.out)

    def test_same_name_without_history_is_a_conflict(self):
        self.server.files["new.kdbx"] = fake_vault("theirs")
        (self.a.vaults / "New.kdbx").write_bytes(fake_vault("ours"))
        self.assertIn("both here and on Koofr", self.a.sync())
        self.assertEqual(self.server.files["new.kdbx"], fake_vault("theirs"))

    def test_deletions_are_not_synced(self):
        self.vb.unlink()
        self.b.sync()
        self.assertIn(NAME, self.server.files)
        self.assertFalse(self.vb.exists())
        self.assertIn("gone", self.b.notes()[-1])
        self.b.run("forget", NAME)
        self.b.sync()
        self.assertTrue(self.vb.exists())
        del self.server.files[NAME]
        self.a.sync()
        self.assertTrue(self.va.exists())
        self.assertNotIn(NAME, self.server.files)

    def test_deleted_everywhere_is_forgotten(self):
        self.va.unlink()
        del self.server.files[NAME]
        self.a.sync()
        self.assertEqual(json.loads((self.a.state / "state.json").read_text())["vaults"], {})

    def test_missing_or_empty_vaults_folder_leaves_koofr_alone(self):
        away = self.a.home / "away"
        self.a.vaults.rename(away)
        self.assertIn("does not exist", self.a.sync())
        self.a.vaults.mkdir()
        self.a.sync()
        self.assertEqual(self.remote(), fake_vault("one"))

    def test_damaged_and_old_files_are_not_synced(self):
        good = fake_vault("two")
        self.server.files[NAME] = good[:len(good) // 2]
        self.assertIn("Not syncing", self.a.sync())
        self.assertEqual(self.va.read_bytes(), fake_vault("one"))
        self.server.files[NAME] = fake_vault("one")
        self.va.write_bytes(good[:-20])
        self.assertIn("Not syncing", self.a.sync())
        self.assertEqual(self.remote(), fake_vault("one"))
        self.va.write_bytes(good[:10] + b"\x03\x00" + good[12:])
        self.assertIn("KDBX 4", self.a.sync())

    def test_offline_is_quiet_and_catches_up(self):
        self.server.stop()
        self.va.write_bytes(fake_vault("two"))
        self.assertIn("can't be reached", self.a.sync())
        self.assertEqual(self.a.notes(), [])
        self.server.start(self.server.port)
        self.a.sync()
        self.assertEqual(self.remote(), fake_vault("two"))

    def test_interrupted_upload_is_repaired(self):
        cut = []

        def cut_first_upload(method, name, body):
            if method == "PUT" and not cut:
                cut.append(name)
                self.server.files[name] = body[:len(body) // 2]
                return "drop"

        for name in (NAME, "brand new.kdbx"):
            cut.clear()
            self.server.fault = cut_first_upload
            (self.a.vaults / name).write_bytes(fake_vault("two"))
            self.a.sync()
            self.assertNotEqual(self.server.files[name], fake_vault("two"))
            self.b.sync()
            self.assertEqual(self.vb.read_bytes(), fake_vault("one"))
            self.a.sync()
            self.assertEqual(self.server.files[name], fake_vault("two"))
            self.server.files[NAME] = fake_vault("one")
            self.va.write_bytes(fake_vault("one"))
            self.a.sync()

    def test_edit_after_an_interrupted_upload_is_not_a_conflict(self):
        def cut_off(method, name, body):
            if method == "PUT":
                self.server.fault = None
                self.server.files[name] = body[:len(body) // 2]
                return "drop"

        def lose_the_answer(method, name, body):
            if method == "PUT":
                self.server.fault = None
                self.server.files[name] = body
                return "drop"

        for number, fault in enumerate((cut_off, lose_the_answer)):
            with self.subTest(fault.__name__):
                self.server.fault = fault
                self.va.write_bytes(fake_vault(f"sent {number}"))
                self.a.sync()
                self.va.write_bytes(fake_vault(f"newer {number}"))
                self.a.sync()
                self.assertEqual(self.remote(), fake_vault(f"newer {number}"))
                self.assertEqual(self.a.notes(), [])

    def test_undo_after_an_unconfirmed_upload_is_kept(self):
        def lose_the_answer(method, name, body):
            if method == "PUT":
                self.server.fault = None
                self.server.files[name] = body
                return "drop"

        self.server.fault = lose_the_answer
        self.va.write_bytes(fake_vault("two"))
        self.a.sync()
        self.va.write_bytes(fake_vault("one"))
        self.a.sync()
        self.assertEqual(self.va.read_bytes(), fake_vault("one"))
        self.assertEqual(self.remote(), fake_vault("one"))

    def test_old_format_on_koofr_is_never_replaced_as_an_interrupted_upload(self):
        old = fake_vault("old")[:10] + b"\x03\x00" + fake_vault("old")[12:]

        def drop(method, name, body):
            if method == "PUT":
                self.server.fault = None
                self.server.files[name] = old
                return "drop"

        self.server.fault = drop
        self.va.write_bytes(fake_vault("two"))
        self.a.sync()
        self.assertIn("KDBX 4", self.a.sync())
        self.assertEqual(self.remote(), old)

    def test_damaged_history_is_safe(self):
        for text in ("", "[]", '{"vaults": 3}'):
            with self.subTest(text):
                (self.a.state / "state.json").write_text(text)
                self.assertIn("damaged", self.a.sync())
                self.assertEqual(self.a.sync(), "")
        (self.a.state / "state.json").write_text("")
        self.va.write_bytes(fake_vault("two"))
        self.assertIn("both here and on Koofr", self.a.sync())
        self.assertEqual(self.remote(), fake_vault("one"))

    def test_change_on_koofr_just_before_an_upload_is_kept(self):
        self.a.sync()
        self.va.write_bytes(fake_vault("ours"))

        def someone_else_saves(method, name, body):
            if method == "GET":
                self.server.fault = None
                self.server.files[name] = fake_vault("theirs")

        self.server.fault = someone_else_saves
        self.a.sync()
        self.assertEqual(self.remote(), fake_vault("theirs"))
        self.assertEqual(self.va.read_bytes(), fake_vault("ours"))

    def test_wrong_password_and_folder(self):
        self.a.password.write_text("wrong")
        self.a.sync()
        self.a.sync()
        self.assertEqual(len(self.a.notes()), 1)
        self.a.password.write_text("app password")
        self.a.configure(folder="nope")
        self.assertIn("not found", self.a.sync())

    def test_only_one_sync_at_a_time(self):
        import fcntl
        with open(self.a.state / "lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIn("another sync", self.a.sync())


class Settings(SyncTest):
    def edit(self, text):
        (self.a.vaults / NAME).write_bytes(fake_vault(text))
        self.a.sync()
        self.a.sync()

    def test_backup_overrides(self):
        self.a.configure(backup_dir="~/elsewhere", keep_backups=2)
        for text in ("1", "2", "3", "4", "5"):
            self.edit(text)
        kept = [p.read_bytes() for p in self.a.backups(self.a.home / "elsewhere")]
        self.assertEqual(kept, [fake_vault("3"), fake_vault("4")])
        self.assertEqual(self.a.backups(), [])

    def test_bad_settings_stop_the_sync(self):
        good = {"backup_dir": "~/ok", "keep_backups": 5}
        for bad in ({"backup_dir": "~/vaults"}, {"backup_dir": "~/vaults/old"},
                    {"backup_dir": "relative"}, {"backup_dir": 3},
                    {"keep_backups": 0}, {"keep_backups": "5"}, {"keep_backups": True}):
            with self.subTest(bad):
                self.a.configure(**{**good, **bad})
                self.edit("x")
                self.assertIn(next(iter(bad)), self.a.out)
                self.assertEqual(self.server.files, {})

    def test_setup_keeps_overrides_and_checks_the_folder(self):
        self.a.configure(keep_backups=7)
        self.assertEqual(self.a.run("setup", "--no-service", typed="\n\napp password\n"), 0, self.a.out)
        self.assertEqual(json.loads(self.a.config.read_text())["keep_backups"], 7)
        self.assertEqual(self.a.run("setup", "--no-service", typed="\nwrong\napp password\n"), 1)
        self.assertIn("not found", self.a.out)

    def test_plain_http_is_refused_except_locally(self):
        self.a.configure(url="http://example.org/dav")
        self.assertIn("https://", self.a.sync())


class Connection(unittest.TestCase):
    """What the TLS settings accept, against real local TLS servers."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cert, self.key = Path(tmp.name, "cert.pem"), Path(tmp.name, "key.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                        "-keyout", self.key, "-out", self.cert], check=True, capture_output=True)
        self.synkdb = load_script()

    def attempt(self, maximum, trusted=True):
        import socket
        import threading
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(self.cert, self.key)
        server.maximum_version = maximum
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def answer():
            conn, _ = listener.accept()
            try:
                with server.wrap_socket(conn, server_side=True) as tls:
                    tls.recv(65536)
                    tls.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                conn.close()

        threading.Thread(target=answer, daemon=True).start()
        dav = self.synkdb.Dav(f"https://localhost:{listener.getsockname()[1]}", "v", "u", "p")
        if trusted:
            dav.tls.load_verify_locations(self.cert)
        return dav.get("x.kdbx")

    def test_tls13_works(self):
        self.assertIsNone(self.attempt(ssl.TLSVersion.TLSv1_3))

    def test_tls12_is_refused(self):
        with self.assertRaisesRegex(self.synkdb.Problem, "TLS 1.3"):
            self.attempt(ssl.TLSVersion.TLSv1_2)

    def test_untrusted_certificate_is_refused(self):
        with self.assertRaisesRegex(self.synkdb.Problem, "certificate"):
            self.attempt(ssl.TLSVersion.TLSv1_3, trusted=False)


class BackgroundJob(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.synkdb = load_script()

    @unittest.skipUnless(shutil.which("systemd-analyze"), "needs systemd")
    def test_systemd_units_are_valid(self):
        files = []
        for name, text in self.synkdb.unit_files().items():
            (self.tmp / name).write_text(text.replace(str(self.synkdb.BIN), "/bin/true"))
            files.append(str(self.tmp / name))
        done = subprocess.run(["systemd-analyze", "--user", "verify", *files],
                              env={**os.environ, "XDG_RUNTIME_DIR": str(self.tmp)},
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    @unittest.skipUnless(platform.system() == "Darwin", "needs macOS")
    def test_launchd_file_is_valid(self):
        path = self.tmp / "synkdb.plist"
        path.write_bytes(self.synkdb.plist_bytes())
        subprocess.run(["plutil", "-lint", path], check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
