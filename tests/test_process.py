import unittest
from unittest import mock

from savesync import process


class ProcessTest(unittest.TestCase):
    def test_names(self):
        for names, expected in (
            (["bash", "PPSSPPSDL"], True), (["PPSSPPWindows64.exe"], True),
            (["ppsspp"], True), (["PPSSPPHeadless"], False), ([], False),
            (["not-ppsspp"], False),
        ):
            with (
                mock.patch.object(process, "_linux_names", return_value=names),
                mock.patch.object(process, "_windows_names", return_value=names),
            ):
                self.assertIs(process.ppsspp_running(), expected, names)

    def test_real_check_does_not_fail(self):
        self.assertIsInstance(process.ppsspp_running(), bool)


if __name__ == "__main__":
    unittest.main()
