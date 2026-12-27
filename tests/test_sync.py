import contextlib
import hashlib
import io
import os
import unittest
from unittest import mock

from savesync.backup import list_backups
from savesync.cli import main
from savesync.replace import delete_save, pending, recover
from savesync.scan import TEMP_PREFIX, hash_folder, scan_savedata
from savesync.state import load_history, state_path

from .helpers import make_save, temp_dir


class Crash(BaseException):
    pass


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_dir(self)
        self.new_world("0")
        for patch in (
            mock.patch("savesync.cli.ppsspp_running", return_value=False),
            mock.patch("savesync.session.volume_id", return_value="TEST-0001"),
            mock.patch("savesync.cli.suggest_psp", return_value=[]),
            mock.patch("savesync.cli.suggest_pc", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def new_world(self, name):
        self.psp = self.tmp / name / "card" / "PSP" / "SAVEDATA"
        self.pc = self.tmp / name / "ppsspp" / "PSP" / "SAVEDATA"
        self.psp.mkdir(parents=True)
        self.pc.mkdir(parents=True)
        data = str(self.tmp / name / "data")
        patch = mock.patch.dict(os.environ, {"XDG_DATA_HOME": data, "LOCALAPPDATA": data})
        patch.start()
        self.addCleanup(patch.stop)

    def sync(self, *args, answers=None):
        """Run sync --apply. answers: replies on a terminal, None: no terminal."""
        out = io.StringIO()
        stdin = mock.Mock()
        stdin.isatty.return_value = answers is not None
        replies = mock.Mock(side_effect=[*(answers or []), EOFError])
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
            mock.patch("sys.stdin", stdin),
            mock.patch("builtins.input", replies),
        ):
            code = main(["sync", "--psp", str(self.psp), "--pc", str(self.pc), "--apply",
                         *args])
        return code, out.getvalue()

    def play(self, root, content, name="SAVE"):
        (root / name / "DATA.BIN").write_bytes(content)

    def content(self, root, name="SAVE"):
        path = root / name / "DATA.BIN"
        return path.read_bytes() if path.exists() else None

    def both(self, name="SAVE"):
        return self.content(self.psp, name), self.content(self.pc, name)

    def backups(self):
        return [(b.folder / "DATA.BIN").read_bytes() for b in list_backups()[0]]

    def synced(self, content=b"v1"):
        make_save(self.psp, "SAVE", content)
        self.assertEqual(self.sync()[0], 0)

    def test_round_trip(self):
        self.synced()
        self.assertEqual(self.both(), (b"v1", b"v1"))
        self.play(self.pc, b"v2")
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(self.both(), (b"v2", b"v2"))
        self.play(self.psp, b"v3")
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(self.both(), (b"v3", b"v3"))
        self.assertEqual(sorted(self.backups()), [b"v1", b"v2"])
        history = load_history(state_path("TEST-0001", self.psp, self.pc))
        self.assertEqual(history, {"SAVE": hash_folder(self.pc / "SAVE")[0]})

    def test_dry_run_writes_nothing(self):
        make_save(self.psp, "SAVE")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["sync", "--psp", str(self.psp), "--pc", str(self.pc)])
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out.getvalue())
        self.assertEqual(os.listdir(self.pc), [])
        self.assertFalse((self.tmp / "0" / "data").exists())

    def test_conflict(self):
        cases = [
            ((), None, 1, (b"a", b"b")),
            ((), ["s"], 1, (b"a", b"b")),
            ((), ["x", "1"], 0, (b"a", b"a")),
            ((), ["2"], 0, (b"b", b"b")),
            (("--prefer-psp",), None, 0, (b"a", b"a")),
            (("--prefer-pc",), None, 0, (b"b", b"b")),
        ]
        for i, (args, answers, code, expected) in enumerate(cases):
            with self.subTest(args=args, answers=answers):
                self.new_world(f"c{i}")
                make_save(self.psp, "SAVE", b"a")
                make_save(self.pc, "SAVE", b"b")
                self.assertEqual(self.sync(*args, answers=answers)[0], code)
                self.assertEqual(self.both(), expected)
                lost = {b"a", b"b"} - set(expected)
                self.assertEqual(set(self.backups()), lost)
                self.assertEqual(self.sync()[0], code)

    def test_stop_asking_still_copies_the_rest(self):
        for name in ("A", "B"):
            make_save(self.psp, name, b"a")
            make_save(self.pc, name, b"b")
        make_save(self.psp, "NEW", b"n")
        self.assertEqual(self.sync(answers=["q", "1"])[0], 1)
        self.assertEqual(self.both("A"), (b"a", b"b"))
        self.assertEqual(self.both("B"), (b"a", b"b"))
        self.assertEqual(self.both("NEW"), (b"n", b"n"))

    def test_deletion_is_never_automatic(self):
        import shutil

        for side in ("psp", "pc"):
            for args, answers, expected in (
                ((), None, 1), (("--prefer-psp",), None, 1), (("--prefer-pc",), None, 1),
                ((), ["1"], 2), ((), ["2"], 0),
            ):
                with self.subTest(side=side, args=args, answers=answers):
                    self.new_world(f"{side}{args}{answers}".translate(
                        str.maketrans("", "", "'\"[]() ,-")))
                    self.synced()
                    shutil.rmtree(getattr(self, side) / "SAVE")
                    code, _ = self.sync(*args, answers=answers)
                    self.assertEqual(code, 1 if expected == 1 else 0)
                    left = [c for c in self.both() if c is not None]
                    self.assertEqual(left, [b"v1"] * expected)
                    if expected == 0:
                        self.assertEqual(self.backups(), [b"v1"])
                        self.assertEqual(
                            load_history(state_path("TEST-0001", self.psp, self.pc)), {})

    def test_firmware_folder_is_never_synced(self):
        make_save(self.psp, "ARK_01234", b"new")
        make_save(self.pc, "ARK_01234", b"old")
        self.sync("--prefer-pc")
        self.sync("ARK_01234", "--prefer-pc")
        self.assertEqual(self.both("ARK_01234"), (b"new", b"old"))

    def test_warns_if_ppsspp_is_running(self):
        make_save(self.psp, "SAVE")
        with mock.patch("savesync.cli.ppsspp_running", return_value=True):
            self.assertIn("PPSSPP is running", self.sync()[1])

    def test_conflict_shows_what_the_game_wrote(self):
        make_save(self.psp, "SAVE", b"a", SAVEDATA_TITLE="Slot 1",
                  SAVEDATA_DETAIL="Chapter 3\r\nTime 04:10\x1b")
        make_save(self.pc, "SAVE", b"b")
        _, out = self.sync(answers=["s"])
        self.assertIn("Slot 1", out)
        self.assertIn("Chapter 3 · Time 04:10?", out)

    def test_only_named_saves(self):
        make_save(self.psp, "A")
        make_save(self.psp, "B")
        self.assertEqual(self.sync("a")[0], 0)
        self.assertEqual(os.listdir(self.pc), ["A"])
        self.assertEqual(self.sync("NOPE")[0], 1)

    def test_unknown_card_copies_but_keeps_no_history(self):
        with mock.patch("savesync.session.volume_id", return_value=None):
            self.synced()
            self.play(self.pc, b"v2")
            self.assertEqual(self.sync()[0], 1)
        self.assertEqual(self.both(), (b"v1", b"v2"))

    def test_card_copies_on_one_disk_have_their_own_history(self):
        self.synced(b"progress")
        self.psp = self.tmp / "copy" / "PSP" / "SAVEDATA"
        make_save(self.psp, "SAVE", b"ancient")
        code, out = self.sync()
        self.assertEqual(code, 1)
        self.assertIn("no sync history", out)
        self.assertEqual(self.both(), (b"ancient", b"progress"))

    def test_history_of_a_real_card_does_not_depend_on_the_mount_point(self):
        paths = set()
        for name in ("one", "two"):
            card = self.tmp / name
            with mock.patch("os.path.ismount", lambda p, c=card: p == c):
                paths.add(state_path("CARD", card / "PSP" / "SAVEDATA", self.pc))
        self.assertEqual(len(paths), 1)
        # The file name used by the first versions: their history must stay valid.
        pair = f"CARD\0{os.path.normcase(self.pc)}".encode()
        self.assertEqual(paths.pop().stem, hashlib.sha256(pair).hexdigest()[:32])

    def test_ctrl_c_is_reported_without_a_traceback(self):
        make_save(self.psp, "SAVE", b"v1")
        with mock.patch("savesync.replace.copy_folder", side_effect=KeyboardInterrupt):
            code, out = self.sync()
        self.assertEqual(code, 130)
        self.assertIn("interrupted", out)
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(self.both(), (b"v1", b"v1"))

    def test_damaged_history_is_kept_aside(self):
        self.synced()
        path = state_path("TEST-0001", self.psp, self.pc)
        path.write_text("{")
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(list(load_history(path)), ["SAVE"])
        self.assertEqual(path.with_suffix(".bad").read_text(), "{")

    def test_target_changed_after_scan(self):
        self.synced()
        self.play(self.psp, b"v2")
        real = scan_savedata

        def scan(root):
            result = real(root)
            if root == self.pc:
                self.play(self.pc, b"played")
            return result

        with mock.patch("savesync.session.scan_savedata", scan):
            code, out = self.sync()
        self.assertEqual(code, 1)
        self.assertIn("changed since", out)
        self.assertEqual(self.both(), (b"v2", b"played"))

    def test_card_removed_stops(self):
        for name in ("A", "B", "C"):
            make_save(self.pc, name)

        def gone(*args):
            self.psp.rename(self.psp.with_name("GONE"))
            raise OSError(5, "I/O error")

        with mock.patch("savesync.replace.copy_folder", gone):
            code, out = self.sync()
        self.assertEqual(code, 2)
        self.assertEqual(out.count("FAILED"), 1)
        self.psp.with_name("GONE").rename(self.psp)
        self.assertEqual(self.sync()[0], 0)
        self.assertEqual(sorted(os.listdir(self.psp)), ["A", "B", "C"])

    def test_crash_at_every_step(self):
        step = 0
        while True:
            step += 1
            self.new_world(f"s{step}")
            self.synced()
            self.play(self.pc, b"v2")
            count = 0

            def hook(label):
                nonlocal count
                count += 1
                if count == step:
                    raise Crash

            with contextlib.ExitStack() as stack:
                for module in ("fsops", "backup", "replace"):
                    stack.enter_context(mock.patch(f"savesync.{module}.checkpoint", hook))
                try:
                    self.sync()
                    break
                except Crash:
                    pass
            with self.subTest(step=step):
                self.assertEqual(self.content(self.pc), b"v2")
                self.assertEqual(self.sync()[0], 0)
                self.assertEqual(self.both(), (b"v2", b"v2"))
                self.assertEqual(os.listdir(self.psp), ["SAVE"])
        self.assertGreater(step, 8)

    def test_crash_while_deleting(self):
        for label in ("journal written", "old moved", "half", "old removed"):
            with self.subTest(label):
                self.new_world(label)
                folder = make_save(self.psp, "SAVE", b"v1")
                digest = hash_folder(folder)[0]

                def hook(current):
                    if current == "old moved" and label == "half":
                        old = next(self.psp.glob(f"{TEMP_PREFIX}old-*"))
                        (old / "PARAM.SFO").unlink()
                        raise Crash
                    if current == label:
                        raise Crash

                with mock.patch("savesync.replace.checkpoint", hook):
                    with self.assertRaises(Crash):
                        delete_save(self.psp, "SAVE", "PSP", digest)
                recover(self.psp)
                self.assertEqual(pending(self.psp), [])
                expected = ["SAVE"] if label == "journal written" else []
                self.assertEqual(os.listdir(self.psp), expected)
                self.assertEqual(self.backups(), [b"v1"])


if __name__ == "__main__":
    unittest.main()
