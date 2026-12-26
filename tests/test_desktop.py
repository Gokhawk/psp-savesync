import os
import sys
import unittest
from unittest import mock

from savesync import chooser, shortcut

from .helpers import temp_dir


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class DesktopTest(unittest.TestCase):
    def test_shortcut_is_created_and_removed(self):
        root = temp_dir(self)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(root)}):
            path = shortcut.install()
            self.assertEqual(path.parent, root / "applications")
            self.assertIn("-m savesync gui", path.read_text(encoding="utf-8"))
            shortcut.remove()
            shortcut.remove()
            self.assertFalse(path.exists())

    def test_exec_is_escaped(self):
        with mock.patch.object(sys, "executable", '/a b/$x"%f\\y'):
            line = next(x for x in shortcut.desktop_entry().splitlines() if "Exec=" in x)
        self.assertEqual(line, r'Exec="/a b/\\$x\\"%%f\\\\y" -m savesync gui')
        with mock.patch.object(sys, "executable", "/a\nExec=evil"):
            with self.assertRaises(shortcut.ShortcutError):
                shortcut.desktop_entry()

    def test_chooser_prefers_the_desktop(self):
        for desktop, tools, expected in (
            ("KDE", {"kdialog", "zenity"}, "kdialog"), ("KDE", {"zenity"}, "zenity"),
            ("GNOME", {"kdialog", "zenity"}, "zenity"), ("KDE", set(), None),
        ):
            with (
                mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": desktop}),
                mock.patch("shutil.which", lambda name: name if name in tools else None),
            ):
                command = chooser.native_command("Title", "/")
                self.assertEqual(command and command[0], expected)


if __name__ == "__main__":
    unittest.main()
