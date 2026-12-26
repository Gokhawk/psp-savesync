import unittest
from pathlib import Path

from savesync.compare import Action, compare, decide
from savesync.scan import Problem, Save, ScanResult


class DecideTest(unittest.TestCase):
    def test_table(self):
        # (PSP, PC, last sync) -> action
        table = {
            ("a", "a", "a"): Action.NONE,
            ("b", "a", "a"): Action.PSP_TO_PC,
            ("a", "b", "a"): Action.PC_TO_PSP,
            ("b", "b", "a"): Action.RECORD,
            ("b", "c", "a"): Action.CONFLICT,
            ("a", "b", None): Action.CONFLICT,
            ("a", "a", None): Action.RECORD,
            ("a", None, None): Action.PSP_TO_PC,
            (None, "a", None): Action.PC_TO_PSP,
            ("a", None, "a"): Action.DELETED_ON_PC,
            ("b", None, "a"): Action.DELETED_ON_PC,
            (None, "a", "a"): Action.DELETED_ON_PSP,
            (None, "b", "a"): Action.DELETED_ON_PSP,
            (None, None, "a"): Action.RECORD,
        }
        for digests, expected in table.items():
            with self.subTest(digests):
                self.assertIs(decide(*digests)[0], expected)


class CompareTest(unittest.TestCase):
    def test_unreadable_side_is_skipped_not_missing(self):
        good = ScanResult(Path("a"), {"S": Save("S", Path("a/S"), "x", 1)})
        bad = ScanResult(Path("b"), {}, {"S": Problem("S", "damaged")})
        for history in ({}, {"S": "x"}):
            for psp, pc in ((good, bad), (bad, good)):
                self.assertIs(compare(psp, pc, history)[0].action, Action.SKIP)

    def test_matches_names_regardless_of_case(self):
        psp = ScanResult(Path("a"), {"SAVE": Save("SAVE", Path("a/SAVE"), "x", 1)})
        pc = ScanResult(Path("b"), {"SAVE": Save("save", Path("b/save"), "x", 1)})
        decisions = compare(psp, pc, {"SAVE": "x"})
        self.assertEqual([d.action for d in decisions], [Action.NONE])


if __name__ == "__main__":
    unittest.main()
