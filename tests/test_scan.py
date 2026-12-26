import os
import unittest

from savesync.scan import ScanError, is_portable_name, scan_savedata

from .helpers import make_save, require_case_sensitive, temp_dir


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_dir(self)
        self.root = self.tmp / "SAVEDATA"
        self.root.mkdir()

    def scan(self):
        return scan_savedata(self.root)

    def assertProblem(self, key, text):
        result = self.scan()
        self.assertNotIn(key, result.saves)
        self.assertIn(text, result.problems[key].reason)

    def symlink(self, link, target):
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("symbolic links are not available")

    def test_reads_save_and_ignores_plain_files_and_temp(self):
        make_save(self.root, "ULUS00001A", title="My Game")
        make_save(self.root, ".savesync-tmp")
        (self.root / "notes.txt").write_text("x")
        result = self.scan()
        self.assertEqual(list(result.saves), ["ULUS00001A"])
        self.assertEqual(result.saves["ULUS00001A"].title, "My Game")
        self.assertEqual(result.saves["ULUS00001A"].warnings, ())
        self.assertEqual(result.problems, {})

    def test_digest_ignores_time_and_case_but_not_content_or_names(self):
        digests = {}
        for side in ("base", "same", "content", "renamed", "extra", "emptydir"):
            folder = make_save(self.tmp / side, "ULUS00001A")
            if side == "same":
                os.utime(folder / "DATA.BIN", (1, 1))
                (folder / "DATA.BIN").rename(folder / "x")
                (folder / "x").rename(folder / "data.bin")
            elif side == "content":
                (folder / "DATA.BIN").write_bytes(b"dbta")
            elif side == "renamed":
                (folder / "DATA.BIN").rename(folder / "DATB.BIN")
            elif side == "extra":
                (folder / "EMPTY").write_bytes(b"")
            elif side == "emptydir":
                (folder / "EMPTY").mkdir()
            digests[side] = scan_savedata(self.tmp / side).saves["ULUS00001A"].digest
        self.assertEqual(digests.pop("same"), digests["base"])
        self.assertEqual(len(set(digests.values())), 5)

    def test_missing_and_damaged_sfo(self):
        (make_save(self.root, "MISSING") / "PARAM.SFO").unlink()
        (make_save(self.root, "DAMAGED") / "PARAM.SFO").write_bytes(b"junk")
        make_save(self.root, "GOOD")
        self.assertProblem("MISSING", "missing")
        self.assertProblem("DAMAGED", "damaged")
        self.assertIn("GOOD", self.scan().saves)

    def test_lowercase_sfo_name(self):
        folder = make_save(self.root, "LOWER")
        (folder / "PARAM.SFO").rename(folder / "tmp")
        (folder / "tmp").rename(folder / "param.sfo")
        self.assertIn("LOWER", self.scan().saves)

    def test_folder_name_mismatch_is_a_warning(self):
        make_save(self.root, "ORIGINAL").rename(self.root / "COPY")
        self.assertEqual(len(self.scan().saves["COPY"].warnings), 1)

    def test_linked_folder(self):
        self.symlink(self.root / "LINK", make_save(self.tmp / "outside", "LINK"))
        self.assertProblem("LINK", "not a real folder")

    def test_linked_file(self):
        secret = self.tmp / "secret"
        secret.write_text("private")
        self.symlink(make_save(self.root, "SAVE") / "EXTRA", secret)
        self.assertProblem("SAVE", "link")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_fifo_does_not_block(self):
        try:
            os.mkfifo(make_save(self.root, "SAVE") / "PIPE")
        except OSError:
            self.skipTest("FIFOs are not available")
        self.assertProblem("SAVE", "regular")

    def test_names_differing_by_case(self):
        require_case_sensitive(self, self.tmp)
        make_save(self.root, "SAVE")
        make_save(self.root, "save")
        (make_save(self.root, "FILES") / "data.bin").write_bytes(b"x")
        self.assertProblem("SAVE", "case")
        self.assertProblem("FILES", "case")

    def test_unportable_name(self):
        try:
            make_save(self.root, "..\\EVIL")
        except OSError:
            self.skipTest("the file system rejects such names")
        if os.name == "nt":
            self.skipTest("a backslash is a separator here")
        self.assertProblem("..\\EVIL", "not valid")

    @unittest.skipIf(
        os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
        "needs file permissions",
    )
    def test_unreadable_file(self):
        data = make_save(self.root, "SAVE") / "DATA.BIN"
        try:
            data.chmod(0)
        except OSError:
            self.skipTest("permissions are not available")
        if data.stat().st_mode & 0o777:
            self.skipTest("permissions are not available")
        self.assertProblem("SAVE", "cannot be read")

    def test_missing_root_is_an_error_not_an_empty_scan(self):
        with self.assertRaises(ScanError):
            scan_savedata(self.tmp / "nope")

    def test_portable_names(self):
        for name in ("ULUS00001DATA00", "a b", "Ölçü"):
            self.assertTrue(is_portable_name(name), name)
        for name in ("", ".", "..", "a/b", "a\\b", "C:", "NUL", "con.txt", "a.", "a ",
                     "a\nb", "\udcff", "x" * 256):
            self.assertFalse(is_portable_name(name), repr(name))


if __name__ == "__main__":
    unittest.main()
