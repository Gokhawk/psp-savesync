import gc
import inspect as pyinspect
import os
import re
import shutil
import struct
import time
import unittest
import zlib
from unittest import mock

from savesync import compare as compare_module
from savesync import gui, gui_text
from savesync.backup import list_backups
from savesync.compare import Action
from savesync.scan import scan_savedata
from savesync.settings import (
    load_language,
    load_pc_path,
    save_language,
    save_pc_path,
)
from savesync.state import data_dir
from savesync.sync import Choice

from .helpers import make_save, temp_dir


def png(width, height):
    def chunk(kind, data):
        crc = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    row = b"\0" + b"\x30\x60\xc0" * width
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * min(height, 600))) + chunk(b"IEND", b""))


class TextTest(unittest.TestCase):
    def test_tables_match(self):
        self.assertEqual(gui_text.EN.keys(), gui_text.TR.keys())
        for key, english in gui_text.EN.items():
            fields = re.compile(r"\{\w+\}")
            self.assertEqual(sorted(fields.findall(english)),
                             sorted(fields.findall(gui_text.TR[key])), key)
        self.assertLessEqual(set(Action), gui_text.EN.keys())

    def test_every_decision_reason_is_translated(self):
        source = pyinspect.getsource(compare_module.decide)
        reasons = set(re.findall(r'Action\.\w+, "([^"]+)"', source))
        reasons |= set(re.findall(r'"(the other [^"]+)"', source))
        self.assertGreater(len(reasons), 8)
        self.assertLessEqual(reasons, gui_text.TR_CORE.keys())


class IconTest(unittest.TestCase):
    def test_only_sane_icons_are_read(self):
        root = temp_dir(self)
        folder = make_save(root, "SAVE")
        save = scan_savedata(root).saves["SAVE"]
        self.assertIsNone(gui.read_icon(None))
        self.assertIsNone(gui.read_icon(save))
        for data, ok in ((png(144, 80), True), (png(60000, 60000), False),
                         (b"junk" * 20, False), (b"", False),
                         (png(1, 1) + b"\0" * gui.MAX_ICON_BYTES, False)):
            (folder / "ICON0.PNG").write_bytes(data)
            self.assertEqual(gui.read_icon(save) is not None, ok)


@unittest.skipIf(gui.tk is None, "needs Tkinter")
class WindowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_dir(self)
        self.psp = self.tmp / "card" / "PSP" / "SAVEDATA"
        self.pc = self.tmp / "ppsspp" / "PSP" / "SAVEDATA"
        self.psp.mkdir(parents=True)
        self.pc.mkdir(parents=True)
        data = str(self.tmp / "data")
        self.box = mock.Mock()
        for patch in (
            mock.patch.dict(os.environ, {"XDG_DATA_HOME": data, "LOCALAPPDATA": data}),
            mock.patch("savesync.session.volume_id", return_value="TEST-0001"),
            mock.patch("savesync.gui.CARD_CHECK_SECONDS", 3600),
            mock.patch("savesync.gui.ppsspp_running", return_value=False),
            mock.patch("savesync.gui.suggest_psp", return_value=[self.psp]),
            mock.patch("savesync.gui.suggest_pc", return_value=[self.pc]),
            mock.patch("savesync.gui.dialogs", self.box),
            mock.patch("savesync.gui.native_command", return_value=None),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        try:
            self.root = gui.tk.Tk()
        except gui.tk.TclError:
            self.skipTest("needs a display")
        self.root.withdraw()
        gui.theme.apply(self.root)
        self.app = gui.App(self.root, "tr")
        self.addCleanup(self.close)

    def close(self):
        # Free Tk objects here: a later worker thread must not collect them.
        self.app.close()
        del self.app, self.root
        gc.collect()

    def wait(self):
        end = time.monotonic() + 30
        while self.app.busy:
            self.assertLess(time.monotonic(), end, "the worker did not finish")
            self.root.update()
            time.sleep(0.005)

    def compare(self):
        self.app.compare()
        self.wait()

    def sync(self, confirm=True):
        self.box.askokcancel.return_value = confirm
        self.app.sync()
        self.wait()

    def content(self, root, name="SAVE"):
        path = root / name / "DATA.BIN"
        return path.read_bytes() if path.exists() else None

    def test_compare_writes_nothing_and_lists_saves(self):
        folder = make_save(self.psp, "NEW", title="Yeni")
        (folder / "ICON0.PNG").write_bytes(png(144, 80))
        make_save(self.psp, "SAME")
        make_save(self.pc, "SAME")
        self.compare()
        self.assertEqual(self.app.tree.get_children(), ("NEW",))
        self.assertEqual(self.app.images["NEW"].width(), 72)
        self.app.show_all.set(True)
        self.app._fill()
        self.assertEqual(self.app.tree.get_children(), ("NEW", "SAME"))
        self.assertEqual(os.listdir(self.pc), ["SAME"])
        self.assertFalse((self.tmp / "data").exists())

    def test_sync_needs_confirmation(self):
        make_save(self.psp, "SAVE", b"v1")
        self.compare()
        self.sync(confirm=False)
        self.assertIsNone(self.content(self.pc))
        self.sync()
        self.assertEqual(self.content(self.pc), b"v1")
        self.assertIs(self.app.shown["SAVE"].action, Action.NONE)

    def test_undecided_conflict_is_left_alone(self):
        make_save(self.psp, "SAVE", b"a")
        make_save(self.pc, "SAVE", b"b")
        self.compare()
        self.sync()
        self.assertEqual((self.content(self.psp), self.content(self.pc)), (b"a", b"b"))

        # Ticking a conflict asks for the side instead of guessing it.
        with mock.patch.object(self.app.menu, "tk_popup") as popup:
            self.app.toggle("SAVE")
        self.assertTrue(popup.called)
        self.assertIsNone(self.app.choices["SAVE"])
        self.assertEqual(self.app.menu.index("end"), 2)
        self.app.menu.invoke(1)
        self.assertIs(self.app.choices["SAVE"], Choice.USE_PC)
        self.sync()
        self.assertEqual((self.content(self.psp), self.content(self.pc)), (b"b", b"b"))
        self.assertEqual(len(self.app.backup_tree.get_children()), 1)

    def test_only_ticked_saves_are_synced(self):
        for name in ("A", "B"):
            make_save(self.psp, name, b"v1")
        self.compare()
        self.assertIn("(2)", self.app.sync_button.cget("text"))
        self.app.toggle("A")
        self.assertIn("(1)", self.app.sync_button.cget("text"))
        self.sync()
        self.assertEqual(os.listdir(self.pc), ["B"])
        self.app.toggle("A")
        self.assertIs(self.app.choices["A"], Choice.SKIP)
        self.app.toggle("A")
        self.sync()
        self.assertEqual(self.content(self.pc, "A"), b"v1")

    def test_equal_saves_need_no_sync(self):
        make_save(self.psp, "SAVE")
        make_save(self.pc, "SAVE")
        self.compare()
        self.sync()  # records the history
        self.app.show_all.set(True)
        self.app._fill()
        self.assertEqual(str(self.app.sync_button.cget("state")), "disabled")
        self.assertEqual(self.app.tree.set("SAVE", "todo"), "gerek yok")
        self.assertIn("Eşitlenecek kayıt yok", self.app.details.get())
        self.app.tree.selection_set("SAVE")
        self.root.update()
        self.assertIn("Eşitlenecek kayıt yok", self.app.details.get())

    def test_back_up_only_ticked_saves(self):
        for name in ("EQUAL", "OTHER"):
            make_save(self.psp, name)
            make_save(self.pc, name)
        make_save(self.psp, "SAVE", b"a")
        make_save(self.pc, "SAVE", b"b")
        (make_save(self.psp, "GTA") / "PARAM.SFO").unlink()
        self.compare()
        self.app.set_choice(["SAVE"], Choice.USE_PSP)
        self.app.toggle("EQUAL")
        self.app.toggle("GTA")
        self.assertIn("(3)", self.app.backup_ticked_button.cget("text"))
        # A tick on an equal save never makes it part of the sync.
        self.assertIn("(1)", self.app.sync_button.cget("text"))
        self.box.askokcancel.return_value = False
        self.app.backup_ticked()
        self.assertEqual(list_backups()[0], [])
        self.box.askokcancel.return_value = True
        self.app.search.set("nothing")
        self.app.backup_ticked()
        self.wait()
        self.assertIn("görünmeyen", self.box.askokcancel.call_args[0][1])
        self.assertEqual(sorted((b.name, b.side) for b in list_backups()[0]), [
            ("EQUAL", "PSP"), ("GTA", "PSP"), ("SAVE", "PC"), ("SAVE", "PSP"),
        ])
        self.assertEqual((self.content(self.psp), self.content(self.pc)), (b"a", b"b"))
        self.assertFalse(self.box.showwarning.called)
        self.app.untick_all()
        self.assertEqual(self.app._ticked_keys(), [])
        self.app.toggle("OTHER")
        for root in (self.psp, self.pc):
            shutil.rmtree(root / "OTHER")
        self.app.backup_ticked()
        self.wait()
        self.assertIn("OTHER: kayıt artık yok", self.box.showwarning.call_args[0][1])

    def test_buttons_for_all_saves(self):
        make_save(self.psp, "NEW")
        for name in ("X1", "X2"):
            make_save(self.psp, name, b"a")
            make_save(self.pc, name, b"b")
        self.compare()
        self.app.search.set("X1")
        self.app.choose_all(Choice.USE_PC)
        self.assertEqual(self.app.choices, {
            "NEW": Choice.USE_PSP, "X1": Choice.USE_PC, "X2": None,
        })
        self.app.search.set("X2")
        self.app.untick_all()
        self.assertEqual(self.app.choices, {"NEW": Choice.SKIP, "X1": None, "X2": None})

    def test_plain_clicks(self):
        make_save(self.psp, "A")
        make_save(self.psp, "B")
        self.compare()
        self.root.deiconify()
        self.root.update()
        tree = self.app.tree
        x, y, _w, h = tree.bbox("A", "#0")

        def click(tree, x, y):
            tree.event_generate("<Button-1>", x=x, y=y)
            tree.event_generate("<ButtonRelease-1>", x=x, y=y)
            self.root.update()

        click(tree, x + 15, y + h // 2)
        self.assertIs(self.app.choices["A"], Choice.SKIP)
        click(tree, x + 200, y + h // 2)  # the name only shows the details
        self.assertIs(self.app.choices["A"], Choice.SKIP)
        with mock.patch.object(self.app.menu, "tk_popup") as popup:
            x, y, _w, h = tree.bbox("B", "todo")
            click(tree, x + 10, y + h // 2)
        self.assertTrue(popup.called)

        self.box.askokcancel.return_value = True
        self.app.backup("PSP")
        self.wait()
        self.app.tabs.select(1)
        self.root.update()
        tree = self.app.backup_tree
        rows = tree.get_children()
        for row in rows:
            x, y, _w, h = tree.bbox(row, "game")
            click(tree, x + 10, y + h // 2)
        self.assertEqual(set(tree.selection()), set(rows))
        click(tree, x + 10, y + h // 2)
        self.assertEqual(tree.selection(), rows[:1])

    def test_change_after_compare_is_not_overwritten(self):
        make_save(self.psp, "SAVE", b"v1")
        self.compare()
        self.sync()
        (self.psp / "SAVE" / "DATA.BIN").write_bytes(b"v2")
        self.compare()
        (self.pc / "SAVE" / "DATA.BIN").write_bytes(b"played")
        self.sync()
        self.assertEqual(self.content(self.pc), b"played")
        self.assertIn("SAVE", self.box.showwarning.call_args[0][1])
        self.assertIs(self.app.shown["SAVE"].action, Action.CONFLICT)

    def test_restore(self):
        make_save(self.psp, "SAVE", b"a")
        make_save(self.pc, "SAVE", b"b")
        self.compare()
        self.app.set_choice(["SAVE"], Choice.USE_PSP)
        self.sync()
        backup = list_backups()[0][0]
        self.app.backup_tree.selection_set(backup.id)
        self.app.restore("PC")
        self.wait()
        self.assertEqual(self.content(self.pc), b"b")
        self.assertEqual(self.content(self.psp), b"a")

    def test_card_is_followed(self):
        make_save(self.psp, "SAVE")
        card = str(self.psp)
        self.compare()
        self.app._update_cards([])
        self.assertEqual(self.app.psp_path.get(), "")
        self.assertIsNone(self.app.session)
        self.app.busy = True
        self.app._update_cards([card])
        self.assertEqual(self.app.psp_path.get(), "")
        self.app.busy = False
        self.app._update_cards([card])
        self.assertEqual(self.app.psp_path.get(), card)
        self.app.psp_path.set("/chosen/by/hand")
        self.app._update_cards([])
        self.app._update_cards([card])
        self.assertEqual(self.app.psp_path.get(), "/chosen/by/hand")

    def test_running_ppsspp_needs_confirmation(self):
        make_save(self.psp, "SAVE", b"v1")
        self.compare()
        with mock.patch("savesync.gui.ppsspp_running", return_value=True):
            self.box.askokcancel.side_effect = [True, False]
            self.app.sync()
            self.assertFalse(self.app.busy)
            self.assertIsNone(self.content(self.pc))
            self.box.askokcancel.side_effect = [True, True]
            self.app.sync()
            self.wait()
        self.assertEqual(self.content(self.pc), b"v1")

    def test_backup_everything(self):
        make_save(self.psp, "SAVE")
        (make_save(self.psp, "GTA") / "PARAM.SFO").unlink()
        (make_save(self.psp, "BAD") / "/".join("abcdefghij")).mkdir(parents=True)
        self.box.askokcancel.return_value = True
        self.app.backup("PSP")
        self.wait()
        self.assertEqual(sorted(b.name for b in list_backups()[0]), ["GTA", "SAVE"])
        self.assertEqual(len(self.app.backup_tree.get_children()), 2)
        self.assertIn("BAD", self.box.showwarning.call_args[0][1])
        self.assertEqual(os.listdir(self.pc), [])

    def test_both_sides_are_described(self):
        make_save(self.psp, "SAVE", b"a", SAVEDATA_DETAIL="Level 7\nTime 01:00 " + "x " * 200)
        make_save(self.pc, "SAVE", b"b", SAVEDATA_DETAIL="Level 9")
        self.compare()
        heights = {v.get().count("\n") for v in self.app.panels.values()}
        self.app.tree.selection_set("SAVE")
        self.root.update()
        self.assertIn("Level 7", self.app.panels["psp"].get())
        self.assertIn("Level 9", self.app.panels["pc"].get())
        heights |= {v.get().count("\n") for v in self.app.panels.values()}
        self.assertEqual(heights, {gui.PANEL_LINES - 1})

    def test_search(self):
        make_save(self.psp, "ULUS00001", title="GÖREV İstanbul")
        make_save(self.psp, "ULUS00002", title="Other")
        self.compare()
        for text, expected in (("gorev", 1), ("ISTANBUL görev", 1), ("ulus", 2), ("zzz", 0)):
            self.app.search.set(text)
            self.assertEqual(len(self.app.tree.get_children()), expected, text)
        # The summary must mention what the search hides.
        self.sync(confirm=False)
        self.assertIn("görünmeyen", self.box.askokcancel.call_args[0][1])

    def test_pc_path_is_remembered(self):
        self.compare()
        self.assertIsNone(load_pc_path())
        other = self.tmp / "portable" / "PSP" / "SAVEDATA"
        other.mkdir(parents=True)
        save_language("en")
        self.app.pc_path.set(str(self.tmp / "portable"))
        self.compare()
        self.assertEqual(load_pc_path(), str(other))
        self.assertEqual(load_language(), "en")
        self.app.close()
        self.root = gui.tk.Tk()
        self.root.withdraw()
        self.app = gui.App(self.root, "tr")
        self.assertEqual(self.app.pc_path.get(), str(other))
        self.app.close()
        save_pc_path(str(self.tmp / "gone"))
        self.root = gui.tk.Tk()
        self.root.withdraw()
        self.app = gui.App(self.root, "tr")
        self.assertEqual(self.app.pc_path.get(), str(self.pc))

    def test_manage_backups(self):
        folder = make_save(self.psp, "SAVE")
        self.box.askokcancel.return_value = True
        for content in (b"1", b"2", b"3"):
            (folder / "DATA.BIN").write_bytes(content)
            self.app.backup("PSP")
            self.wait()
        self.app.keep.set("2")
        self.box.askokcancel.return_value = False
        self.app.clean_up()
        self.assertEqual(len(list_backups()[0]), 3)
        self.box.askokcancel.return_value = True
        self.app.clean_up()
        self.wait()
        first, second = list_backups()[0]
        (first.folder / "DATA.BIN").write_bytes(b"x")
        self.app.verify()
        self.wait()
        self.assertEqual(self.app.damaged, {first.id})
        self.app.backup_tree.selection_set(first.id)
        self.app.delete_selected()
        self.wait()
        self.assertEqual(list_backups()[0], [second])
        self.assertEqual(self.app.damaged, set())

    @unittest.skipIf(os.name == "nt", "Linux only")
    def test_native_folder_window(self):
        for script, expected in (
            (f"echo '{self.tmp}'", str(self.tmp)), ("exit 1", "before"), ("exit 5", "tk"),
        ):
            self.app.pc_path.set("before")
            with (
                mock.patch("savesync.gui.native_command", return_value=["sh", "-c", script]),
                mock.patch("savesync.gui.filedialog.askdirectory", return_value="tk"),
            ):
                self.app._browse(self.app.pc_path)
                self.wait()
            self.assertEqual(self.app.pc_path.get(), expected)

    def test_errors_are_shown(self):
        self.app.pc_path.set("")
        self.app.compare()
        self.app.pc_path.set(str(self.psp))
        self.app.compare()
        self.assertEqual(self.box.showerror.call_count, 2)
        self.app.pc_path.set(str(self.pc))
        with mock.patch("savesync.gui.inspect", side_effect=OSError(5, "I/O error")):
            self.compare()
        self.assertEqual(self.box.showerror.call_count, 3)
        self.assertFalse(self.app.busy)

    def test_changing_language_keeps_choices(self):
        make_save(self.psp, "SAVE", b"a")
        make_save(self.pc, "SAVE", b"b")
        self.compare()
        self.app.set_choice(["SAVE"], Choice.USE_PSP)
        self.app.set_language("en")
        self.assertEqual(load_language(), "en")
        self.assertEqual(self.app.tree.set("SAVE", "todo"), "Use the PSP save  ▾")
        self.sync()
        self.assertEqual(self.content(self.pc), b"a")

    def test_language_is_asked_once(self):
        self.assertIsNone(load_language())
        opened = []
        self.app.body.destroy()
        gui.start(self.root, opened.append)
        self.assertEqual(opened, [])
        page = next(w for w in self.root.winfo_children() if hasattr(w, "buttons"))
        page.buttons["tr"].invoke()
        self.assertEqual(opened[0].language, "tr")
        opened[0].body.destroy()
        opened[0]._closed.set()
        self.root.after_cancel(opened[0]._timer)
        gui.start(self.root, opened.append)
        self.assertEqual(opened[1].language, "tr")
        opened[1]._closed.set()
        self.root.after_cancel(opened[1]._timer)

    def test_damaged_settings_are_ignored(self):
        save_language("en")
        for text in ("{", "[]", "{}", '{"language": "xx"}', '{"language": []}'):
            (data_dir() / "gui.json").write_text(text)
            self.assertIsNone(load_language())

    def test_window_stays_open_while_writing(self):
        self.app.is_writing = True
        self.app._on_close()
        self.assertTrue(self.box.showwarning.called)
        self.assertTrue(self.root.winfo_exists())
        self.app.is_writing = False


if __name__ == "__main__":
    unittest.main()
