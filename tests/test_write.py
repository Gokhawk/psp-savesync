import contextlib
import io
import json
import os
import unittest
from unittest import mock

from savesync import fsops
from savesync.backup import (
    CHOSEN_NAME,
    backups_dir,
    create_backup,
    default_backups_dir,
    delete_backup,
    list_backups,
    outdated,
    verify_backup,
)
from savesync.cli import main
from savesync.fsops import WriteError, exclusive_lock
from savesync.replace import pending, recover, replace_save
from savesync.session import delete_backups, move_backups_to
from savesync.scan import TEMP_PREFIX, hash_folder, scan_savedata
from savesync.state import data_dir

from .helpers import make_save, require_case_sensitive, temp_dir


class Crash(BaseException):
    """Like a power cut: no error handler in the code may catch it."""


class WriteTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_dir(self)
        self.new_world("0")

    def new_world(self, name):
        """A fresh card and data directory."""
        self.root = self.tmp / name / "card" / "PSP" / "SAVEDATA"
        self.root.mkdir(parents=True)
        data = str(self.tmp / name / "data")
        patch = mock.patch.dict(os.environ, {"XDG_DATA_HOME": data, "LOCALAPPDATA": data})
        patch.start()
        self.addCleanup(patch.stop)
        self.source = make_save(self.tmp / name / "source", "SAVE", b"new")
        self.digest = hash_folder(self.source)[0]

    def temps(self):
        return [n for n in os.listdir(self.root) if n.startswith(TEMP_PREFIX)]

    def content(self, name="SAVE"):
        return (self.root / name / "DATA.BIN").read_bytes()

    def replace(self):
        return replace_save(self.source, self.digest, self.root, "SAVE", "PSP")

    @contextlib.contextmanager
    def crash_at(self, step):
        """Crash at the given checkpoint number; yields the labels passed."""
        labels = []

        def hook(label):
            labels.append(label)
            if len(labels) == step:
                raise Crash

        with contextlib.ExitStack() as stack:
            for module in ("fsops", "backup", "replace"):
                stack.enter_context(mock.patch(f"savesync.{module}.checkpoint", hook))
            yield labels


class BackupTest(WriteTestCase):
    def test_backup_is_verified_and_reused(self):
        backup, created = create_backup(self.source, "PSP", "Game")
        self.assertTrue(created)
        verify_backup(backup)
        self.assertEqual(list_backups(), ([backup], []))
        self.assertEqual(create_backup(self.source, "PC"), (backup, False))
        # A damaged backup must not count as an existing one.
        (backup.folder / "DATA.BIN").write_bytes(b"bad")
        with self.assertRaises(WriteError):
            verify_backup(backup)
        self.assertTrue(create_backup(self.source, "PSP")[1])

    def test_damaged_manifest_is_reported(self):
        backup, _ = create_backup(self.source, "PSP")
        for text in ("{", "[]", "{}", '{"version": 1, "name": "../x"}'):
            (backup.path / "manifest.json").write_text(text)
            self.assertEqual(list_backups(), ([], [backup.id]))

    def test_interrupted_backup_is_not_listed(self):
        with self.crash_at(1), self.assertRaises(Crash):
            create_backup(self.source, "PSP")
        self.assertEqual(list_backups(), ([], []))
        self.assertEqual(len(os.listdir(backups_dir())), 1)

    def make_backups(self, *contents, name="SAVE"):
        for content in contents:
            (self.source / "DATA.BIN").write_bytes(content)
            folder = self.source.with_name(name)
            self.source = self.source.rename(folder)
            create_backup(self.source, "PSP")

    def test_outdated_keeps_the_newest_of_each_save(self):
        self.make_backups(b"1", b"2", b"3")
        self.make_backups(b"1", name="OTHER")
        backups = list_backups()[0]
        old = [(b.folder / "DATA.BIN").read_bytes() for b in outdated(backups, 1)]
        self.assertEqual(old, [b"1", b"2"])
        self.assertEqual(outdated(backups, 3), [])
        with self.assertRaises(ValueError):
            outdated(backups, 0)

    def test_reused_backup_counts_as_the_newest(self):
        self.make_backups(b"1", b"2", b"1")
        backups = list_backups()[0]
        order = [(b.folder / "DATA.BIN").read_bytes() for b in backups]
        self.assertEqual(order, [b"2", b"1"])
        self.assertEqual(outdated(backups, 1), backups[:1])

    def test_backup_of_the_first_versions_is_dated_by_its_name(self):
        backup, _ = create_backup(self.source, "PSP")
        path = backup.path / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for stamp in (None, 5, "soon"):
            path.write_text(json.dumps({**data, "last_used": stamp}), encoding="utf-8")
            (found,) = list_backups()[0]
            self.assertEqual(found.stamp, backup.id[:15])

    def test_interrupted_deletion_is_finished_later(self):
        self.make_backups(b"1", b"2")
        first, second = list_backups()[0]
        with self.crash_at(1), self.assertRaises(Crash):
            delete_backup(first)
        self.assertEqual(list_backups(), ([second], []))
        self.assertEqual(list(delete_backups([])), [])
        self.assertEqual(os.listdir(backups_dir()), [second.id])

    def test_chosen_folder(self):
        self.make_backups(b"1")
        disk = self.tmp / "disk"
        disk.mkdir()
        place = move_backups_to(disk, [self.root])
        self.assertEqual((place, backups_dir()), (disk / CHOSEN_NAME,) * 2)
        self.assertEqual(list_backups(), ([], []))
        self.make_backups(b"2")
        self.assertEqual(list_backups()[0][0].path.parent, place)
        # Choosing the folder itself must not nest another one in it.
        self.assertEqual(move_backups_to(place, []), place)
        # An unplugged drive: no backup elsewhere, and so no overwritten save.
        place.rename(self.tmp / "unplugged")
        make_save(self.root, "SAVE", b"old")
        with self.assertRaisesRegex(WriteError, "cannot be found"):
            self.replace_with_current_source()
        self.assertEqual(self.content(), b"old")
        self.assertFalse(place.exists())
        self.assertEqual(move_backups_to(None, []), default_backups_dir())
        self.assertEqual(len(list_backups()[0]), 1)

    def replace_with_current_source(self):
        digest = hash_folder(self.source)[0]
        return replace_save(self.source, digest, self.root, "SAVE", "PSP")

    def test_refused_backup_folders(self):
        card = self.root.parent.parent
        with mock.patch("os.path.ismount", lambda p: p == card):
            for folder in (card, card / "PSP", self.root):
                with self.assertRaisesRegex(WriteError, "on the card"):
                    move_backups_to(folder, [self.root])
        with self.assertRaises(OSError):
            move_backups_to(self.tmp / "missing", [])
        make_save(self.root, "SAVE", b"old")
        with self.crash_at(5), self.assertRaises(Crash):
            self.replace()
        with self.assertRaisesRegex(WriteError, "interrupted"):
            move_backups_to(self.tmp, [])
        self.assertEqual(backups_dir(), default_backups_dir())

    def test_bad_copy_is_detected(self):
        with mock.patch("savesync.fsops._copy_file", lambda s, t: t.write_bytes(b"?")):
            with self.assertRaises(WriteError):
                create_backup(self.source, "PSP")
        self.assertEqual(list_backups(), ([], []))


class ReplaceTest(WriteTestCase):
    def assertClean(self):
        self.assertEqual(self.temps(), [])
        self.assertEqual(pending(self.root), [])

    def test_create_and_replace(self):
        self.assertEqual(self.replace(), (None, True))
        self.assertEqual(self.content(), b"new")
        (self.root / "SAVE" / "DATA.BIN").write_bytes(b"old")
        previous, finished = self.replace()
        self.assertTrue(finished)
        self.assertEqual((previous.folder / "DATA.BIN").read_bytes(), b"old")
        self.assertEqual(self.content(), b"new")
        self.assertClean()

    def test_keeps_existing_folder_case(self):
        require_case_sensitive(self, self.tmp)
        make_save(self.root, "save", b"old")
        self.replace()
        self.assertEqual(os.listdir(self.root), ["save"])

    def test_crash_at_every_step(self):
        for had_old in (True, False):
            step = 0
            while True:
                step += 1
                self.new_world(f"{had_old}-{step}")
                if had_old:
                    make_save(self.root, "SAVE", b"old")
                with self.crash_at(step) as labels:
                    try:
                        self.replace()
                        break
                    except Crash:
                        pass
                with self.subTest(had_old=had_old, step=step, at=labels[-1]):
                    if had_old:
                        copies = [p.read_bytes() for p in self.root.glob("*/DATA.BIN")]
                        saved = [
                            (b.folder / "DATA.BIN").read_bytes() for b in list_backups()[0]
                        ]
                        self.assertIn(b"old", copies + saved)
                    recover(self.root)
                    self.assertClean()
                    if had_old:
                        self.assertIn(self.content(), (b"old", b"new"))
                    self.assertEqual(scan_savedata(self.root).problems, {})
                    self.replace()
                    self.assertEqual(self.content(), b"new")
            self.assertGreater(step, 4)

    def test_crash_during_recovery(self):
        for step in (1, 2, 3):
            self.new_world(f"r{step}")
            make_save(self.root, "SAVE", b"old")
            self.crash_after("old moved")
            with self.crash_at(step), self.assertRaises(Crash):
                recover(self.root)
            recover(self.root)
            self.assertClean()
            self.assertEqual(self.content(), b"old")

    def crash_after(self, label):
        def hook(current):
            if current == label:
                raise Crash

        with mock.patch("savesync.replace.checkpoint", hook):
            with self.assertRaises(Crash):
                self.replace()

    def test_recovery_keeps_progress_made_after_the_crash(self):
        for label in ("old moved", "new in place"):
            with self.subTest(label):
                self.new_world(label)
                make_save(self.root, "SAVE", b"old")
                self.crash_after(label)
                if label == "old moved":
                    make_save(self.root, "SAVE")
                (self.root / "SAVE" / "DATA.BIN").write_bytes(b"played")
                recover(self.root)
                self.assertEqual(self.content(), b"played")
                self.assertClean()

    def test_recovery_keeps_old_if_its_backup_is_gone(self):
        make_save(self.root, "SAVE", b"old")
        self.crash_after("new in place")
        backup = list_backups()[0][0]
        (backup.folder / "DATA.BIN").unlink()
        with self.assertRaises(WriteError):
            recover(self.root)
        self.assertEqual(len(self.temps()), 1)

    def test_backup_needed_for_recovery_is_not_deleted(self):
        make_save(self.root, "SAVE", b"old")
        self.crash_after("new in place")
        backup = list_backups()[0][0]
        self.assertIsNotNone(dict(delete_backups([backup]))[backup])
        recover(self.root)
        self.assertIsNone(dict(delete_backups([backup]))[backup])
        self.assertEqual(list_backups(), ([], []))

    def test_recovery_uses_new_copy_if_old_vanished(self):
        make_save(self.root, "SAVE", b"old")
        self.crash_after("old moved")
        old = next(self.root.glob(f"{TEMP_PREFIX}old-*"))
        fsops.remove_folder(old)
        recover(self.root)
        self.assertEqual(self.content(), b"new")
        self.assertClean()

    def test_failed_rename_rolls_back(self):
        make_save(self.root, "SAVE", b"old")
        real = os.rename

        def rename(src, dst):
            if f"{TEMP_PREFIX}new" in str(src):
                raise PermissionError(13, "in use")
            real(src, dst)

        with mock.patch("os.rename", rename), self.assertRaises(PermissionError):
            self.replace()
        self.assertEqual(self.content(), b"old")
        self.assertClean()

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_short_lock_by_another_program_is_waited_out(self):
        make_save(self.root, "SAVE", b"old")
        real, calls = os.rename, []

        def rename(src, dst):
            calls.append(src)
            if len(calls) % 3:
                raise PermissionError(13, "in use")
            real(src, dst)

        with mock.patch("os.rename", rename):
            self.assertTrue(self.replace()[1])
        self.assertEqual(self.content(), b"new")

    def test_refuses_without_touching_anything(self):
        make_save(self.root, "SAVE", b"old")
        usage = mock.Mock(free=1000)
        with mock.patch("savesync.fsops.shutil.disk_usage", return_value=usage):
            with self.assertRaisesRegex(WriteError, "space"):
                self.replace()
        for name in ("../SAVE", "", ".savesync-x"):
            with self.assertRaises(WriteError):
                replace_save(self.source, self.digest, self.root, name, "PSP")
        with self.assertRaises(WriteError):  # source differs from its digest
            replace_save(self.source, "0" * 64, self.root, "SAVE", "PSP")
        self.assertEqual(self.content(), b"old")
        self.assertClean()

    def test_refuses_linked_save(self):
        outside = make_save(self.tmp / "outside", "SAVE", b"private")
        try:
            (self.root / "SAVE").symlink_to(outside)
        except OSError:
            self.skipTest("symbolic links are not available")
        with self.assertRaises(WriteError):
            self.replace()
        self.assertEqual((outside / "DATA.BIN").read_bytes(), b"private")

    def test_lock_is_exclusive(self):
        with exclusive_lock(data_dir()), self.assertRaises(WriteError):
            with exclusive_lock(data_dir()):
                pass


class CommandTest(WriteTestCase):
    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([str(a) for a in args])
        return code, out.getvalue()

    def test_dry_run_is_the_default(self):
        make_save(self.root, "SAVE", b"old")
        code, out = self.run_cli("backup", "--psp", self.root)
        self.assertEqual(code, 0)
        self.assertIn("would back up", out)
        self.assertFalse(data_dir().exists())

        self.run_cli("backup", "--psp", self.root, "--apply")
        (self.root / "SAVE" / "DATA.BIN").write_bytes(b"lost")
        backup = list_backups()[0][0]
        code, out = self.run_cli("restore", backup.id, "--psp", self.root)
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out)
        self.assertEqual(self.content(), b"lost")

        code, _ = self.run_cli("restore", backup.id, "--psp", self.root, "--apply")
        self.assertEqual(code, 0)
        self.assertEqual(self.content(), b"old")
        self.assertEqual(len(list_backups()[0]), 2)

    def test_restore_over_damaged_save(self):
        make_save(self.root, "SAVE", b"good")
        self.run_cli("backup", "--psp", self.root, "--apply")
        backup = list_backups()[0][0]
        (self.root / "SAVE" / "PARAM.SFO").write_bytes(b"junk")
        code, _ = self.run_cli("restore", backup.id, "--psp", self.root, "--apply")
        self.assertEqual(code, 0)
        self.assertEqual(scan_savedata(self.root).problems, {})

    def test_backs_up_folder_without_sfo(self):
        (make_save(self.root, "GTA", b"homebrew") / "PARAM.SFO").unlink()
        self.assertIn("would back up", self.run_cli("backup", "--psp", self.root)[1])
        self.assertEqual(self.run_cli("backup", "--psp", self.root, "gta", "--apply")[0], 0)
        backup = list_backups()[0][0]
        (self.root / "GTA" / "DATA.BIN").write_bytes(b"lost")
        self.run_cli("restore", backup.id, "--psp", self.root, "--apply")
        self.assertEqual(self.content("GTA"), b"homebrew")

    def test_prune_and_verify(self):
        make_save(self.root, "SAVE", b"1")
        for content in (b"1", b"2", b"3"):
            (self.root / "SAVE" / "DATA.BIN").write_bytes(content)
            self.run_cli("backup", "--psp", self.root, "--apply")
        self.assertEqual(self.run_cli("verify")[0], 0)
        self.assertIn("Dry run", self.run_cli("prune", "--keep", "1")[1])
        self.assertEqual(len(list_backups()[0]), 3)
        self.assertEqual(self.run_cli("prune", "--keep", "1", "--apply")[0], 0)
        (left,) = list_backups()[0]
        self.assertEqual((left.folder / "DATA.BIN").read_bytes(), b"3")
        (left.folder / "DATA.BIN").write_bytes(b"x")
        code, out = self.run_cli("verify")
        self.assertEqual(code, 1)
        self.assertIn(left.id, out)
        with self.assertRaises(SystemExit):
            self.run_cli("prune", "--keep", "0")

    def test_errors(self):
        make_save(self.root, "SAVE")
        self.assertEqual(self.run_cli("restore", "../x", "--psp", self.root)[0], 2)
        code, out = self.run_cli("backup", "--psp", self.root, "NOPE", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("no such save", out)

    def test_status_warns_about_interrupted_write(self):
        make_save(self.root, "SAVE", b"old")
        with self.crash_at(5), self.assertRaises(Crash):
            self.replace()
        self.assertTrue(pending(self.root))
        pc = self.tmp / "pc" / "SAVEDATA"
        pc.mkdir(parents=True)
        self.assertIn("interrupted", self.run_cli("status", "--psp", self.root, "--pc", pc)[1])


if __name__ == "__main__":
    unittest.main()
