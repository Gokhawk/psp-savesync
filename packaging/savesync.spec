# Build on Windows: pyinstaller packaging/savesync.spec
# Creates dist/PSP-SaveSync.exe (window) and dist/savesync-cli.exe (command line).
from pathlib import Path

here = Path(SPECPATH)
root = here.parent


def program(script, name, console, excludes):
    a = Analysis(
        [str(here / script)],
        pathex=[str(root)],
        datas=[(str(root / "savesync" / "icon.png"), "savesync")],
        excludes=["unittest", "pydoc", "ssl", "_ssl", "sqlite3", *excludes],
    )
    EXE(
        PYZ(a.pure), a.scripts, a.binaries, a.datas,
        name=name, console=console, icon=str(here / "icon.ico"), upx=False,
    )


program("launch_gui.py", "PSP-SaveSync", False, [])
program("launch_cli.py", "savesync-cli", True, ["tkinter", "_tkinter"])
