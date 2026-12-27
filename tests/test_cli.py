import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from savesync.cli import clean, main
from savesync.paths import PathError, resolve_savedata
from savesync.scan import scan_savedata
from savesync.state import StateError, load_history, state_path

from .helpers import make_save, temp_dir


def snapshot(root):
    return {
        str(p): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
        for p in root.rglob("*")
    }


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_dir(self)
        self.psp = self.tmp / "card" / "PSP" / "SAVEDATA"
        self.pc = self.tmp / "ppsspp" / "PSP" / "SAVEDATA"
        self.psp.mkdir(parents=True)
        self.pc.mkdir(parents=True)
        env = {"XDG_DATA_HOME": str(self.tmp / "d"), "LOCALAPPDATA": str(self.tmp / "d")}
        for patch in (
            mock.patch.dict(os.environ, env),
            mock.patch("savesync.cli.ppsspp_running", return_value=False),
            mock.patch("savesync.session.volume_id", return_value="TEST-0001"),
            # Never look at the real machine.
            mock.patch("savesync.cli.suggest_psp", return_value=[self.psp]),
            mock.patch("savesync.cli.suggest_pc", return_value=[self.pc]),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def status(self, *extra):
        return self.run_cli(
            "status", "--psp", self.tmp / "card", "--pc", self.tmp / "ppsspp", *extra
        )

    def write_history(self, text):
        path = state_path("TEST-0001", self.psp, self.pc)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_status_uses_history_and_writes_nothing(self):
        make_save(self.psp, "CHANGED", b"old")
        make_save(self.pc, "SAME")
        make_save(self.psp, "SAME")
        saves = {k: s.digest for k, s in scan_savedata(self.psp).saves.items()}
        make_save(self.pc, "CHANGED", b"new")
        make_save(self.psp, "NEW")
        self.write_history(json.dumps({"version": 1, "saves": saves}))
        before = snapshot(self.tmp)
        code, out, err = self.status()
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"PC -> PSP +CHANGED")
        self.assertRegex(out, r"PSP -> PC +NEW")
        self.assertNotIn("SAME", out)
        self.assertIn("SAME", self.status("--all")[1])
        self.assertEqual(snapshot(self.tmp), before)

    def test_unknown_card_ignores_history(self):
        make_save(self.psp, "SAVE", b"old")
        make_save(self.pc, "SAVE", b"new")
        digest = scan_savedata(self.psp).saves["SAVE"].digest
        self.write_history(json.dumps({"version": 1, "saves": {"SAVE": digest}}))
        for volume in (None, "TEST-0002"):
            with mock.patch("savesync.session.volume_id", return_value=volume):
                self.assertRegex(self.status()[1], r"CONFLICT +SAVE")

    def test_damaged_history_warns(self):
        make_save(self.psp, "SAVE", b"old")
        make_save(self.pc, "SAVE", b"new")
        for text in ("{", "[]", '{"version": 9}', '{"version": 1, "saves": {"SAVE": 1}}'):
            with self.subTest(text):
                path = self.write_history(text)
                with self.assertRaises(StateError):
                    load_history(path)
                code, out, err = self.status()
                self.assertEqual(code, 0)
                self.assertIn("CONFLICT", out)
                self.assertIn("warning", err)

    def test_skipped_save_sets_exit_code(self):
        (make_save(self.psp, "SAVE") / "PARAM.SFO").unlink()
        code, out, _ = self.status()
        self.assertEqual(code, 1)
        self.assertIn("SKIPPED", out)
        code, out, _ = self.run_cli("scan", "--psp", self.psp)
        self.assertEqual(code, 1)

    def test_missing_option_only_suggests(self):
        code, out, err = self.run_cli("status")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("found: --psp", err)

    def test_same_folder_is_refused(self):
        code, _, err = self.run_cli("status", "--psp", self.psp, "--pc", self.psp)
        self.assertEqual(code, 2)
        self.assertIn("separate", err)

    def test_resolve_savedata(self):
        for path in (self.tmp / "card", self.tmp / "card" / "PSP", self.psp):
            self.assertEqual(resolve_savedata(path), self.psp)
        portable = self.tmp / "portable" / "memstick" / "PSP" / "SAVEDATA"
        portable.mkdir(parents=True)
        self.assertEqual(resolve_savedata(self.tmp / "portable"), portable)
        with self.assertRaises(PathError):
            resolve_savedata(self.tmp)
        with mock.patch("pathlib.Path.expanduser", side_effect=RuntimeError):
            with self.assertRaises(PathError):
                resolve_savedata(Path("~nobody/card"))

    def test_untrusted_title_is_cleaned(self):
        make_save(self.psp, "SAVE", title="A\x1b[2J\nB\u202eC")
        _, out, _ = self.run_cli("scan", "--psp", self.psp)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)
        self.assertEqual(clean("a\nb\x07"), "a b?")


if __name__ == "__main__":
    unittest.main()
