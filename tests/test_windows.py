import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class WindowsTest(unittest.TestCase):
    def test_drives_and_documents(self):
        from savesync import windows

        for drive in windows.drives():
            self.assertRegex(str(drive), r"^[D-Z]:\\$")
        self.assertTrue(windows.documents().is_dir())

    def test_volume_id(self):
        from savesync.volume import volume_id

        first = volume_id(Path(tempfile.gettempdir()))
        self.assertRegex(first, r"^[0-9A-F]{4}-[0-9A-F]{4}$")
        self.assertEqual(first, volume_id(Path(tempfile.gettempdir())))


if __name__ == "__main__":
    unittest.main()
