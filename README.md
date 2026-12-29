# PSP SaveSync

[Türkçe](README.tr.md)

A PC tool, with a window and a command line, that syncs `SAVEDATA` folders between a real PSP memory card and PPSSPP. It never overwrites or deletes a save without making a verified backup first.

> **Status: early version.** Tested on Linux with fake saves, including on a FAT32 image, and with one real memory card (PSP-3000, ARK CFW). The Windows window program has also been used on a real Windows 10 PC, syncing in both directions between a PSP card and PPSSPP. Keep your own copy of important saves.

## How it decides

The PSP clock is often wrong, so PSP SaveSync does not compare dates. It remembers the content (SHA-256) of each save after the last sync and checks which side has changed since.

| PSP | PC | Result |
|---|---|---|
| same | same | nothing to do |
| changed | same | PSP → PC |
| same | changed | PC → PSP |
| changed | changed, same content | only recorded |
| changed | changed, different content | conflict: you choose |
| no history | different content | conflict: you choose |
| new save | absent | copied to the other side |
| deleted on one side | | you choose: copy back or delete |

A save folder is always treated as one unit. Files from two versions are never mixed.

## Requirements

- Python 3.10 or newer (tested with 3.14). No other packages. The window also needs Tk (Arch: `tk`, Debian/Ubuntu: `python3-tk`).
- The PSP in USB mode, or its memory card in a card reader.

## Usage

Run it from this folder without installing:

```sh
python -m savesync --help
```

Or install the `savesync` and `savesync-gui` commands with `pipx install .`

### Windows programs

`PSP-SaveSync.exe` (window) and `savesync-cli.exe` (command line) need no Python. To build them, run this on Windows; they appear in `dist`:

```sh
python -m pip install pyinstaller
pyinstaller packaging/savesync.spec
```

The programs are not signed, so Windows may warn about an unknown publisher the first time.

### Window

```sh
python -m savesync gui
```

Both folders are found by themselves in most cases; otherwise choose them under **Settings**. Press **Compare**, which writes nothing. Ticked saves will be synced; untick what you want to leave alone. Click a save to see both sides next to each other with what the game wrote about them, such as chapter or play time, and click the side to use, for example for a conflict. The buttons below the list settle all undecided saves at once. Then press **Sync…** and confirm the summary. Saves without a tick are left as they are. **Back up ticked…** only backs up the ticked saves; for this you can also tick saves that are already in sync. The **Backups** page backs up a whole side and restores older versions. A card that you plug in later is found by itself, but nothing is compared or written until you press a button. The window asks for English or Turkish the first time. Under **Settings** you can change the language, show the saves as a simple list or as picture cards, and choose one of five colour themes.

On Linux, `python -m savesync shortcut` adds PSP SaveSync to the application menu and `shortcut --remove` removes it. Run it again if you move this folder.

### Command line

The examples use `CARD` for the root of the memory card and `PPSSPP` for the PPSSPP folder that contains `PSP/SAVEDATA`. On Linux the latter is usually `~/.config/ppsspp`. On Windows it is `Documents\PPSSPP`, or the program folder of a portable PPSSPP. If you leave a path out, PSP SaveSync suggests the ones it finds but does not use them by itself.

**Close PPSSPP and exit any running PSP game before you sync.** PSP SaveSync warns you if PPSSPP is running.

```sh
# Show what is different (read-only)
savesync status --psp CARD --pc PPSSPP

# Show what a sync would do, then do it
savesync sync --psp CARD --pc PPSSPP
savesync sync --psp CARD --pc PPSSPP --apply

# Sync only some saves
savesync sync --psp CARD --pc PPSSPP ULUS00001DATA00 --apply
```

**Nothing is written without `--apply`.**

With `--apply` in a terminal, PSP SaveSync asks about each conflict and each deleted save. `--prefer-psp` or `--prefer-pc` settles all conflicts without asking. They never confirm a deletion.

When it is done, use your system's "safely remove" option before you unplug the PSP or the card.

### Backups

```sh
savesync backup --psp CARD --apply          # back up every save on the card
savesync backups                            # list backups
savesync restore BACKUP_ID --psp CARD --apply
```

Use `--pc PPSSPP` instead of `--psp CARD` for the PC side. `restore` backs up the current save first. The next sync sees a restored save as a change on that side.

Backups and the sync history stay on the PC, in `~/.local/share/savesync` (Linux) or `%LOCALAPPDATA%\savesync` (Windows). You can choose another folder for backups under **Settings** in the window, for example on another drive; the command line uses it too. Backups made before are not moved. Old backups are never deleted by themselves:

```sh
savesync verify                             # check that all backups are intact
savesync prune --keep 5 --apply             # keep the newest 5 of each save
```

The **Backups** tab of the window can do the same.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | finished |
| 1 | finished, but some saves were skipped, failed or still need a decision |
| 2 | could not run |

## Safety

- A new copy is written under a temporary name, read back and checked before it replaces the old save.
- If the write is interrupted, for example because the card was removed, the old save is still on the card or in a backup. The next `sync` or `restore` with `--apply` repairs the folder.
- On the card, only `PSP/SAVEDATA` is touched.
- The sync history belongs to one card. With another card, different saves are conflicts.
- Saves with a missing or damaged `PARAM.SFO`, links or names that FAT does not allow are reported and never synced. A folder where only `PARAM.SFO` is bad can still be backed up and restored.
- `ARK_01234` is never synced. It holds the ARK custom firmware, not a save.

## Compatibility

PSP SaveSync copies files. It does not decrypt or convert them, so whether a game accepts a save from the other side depends on the game and on PPSSPP. Game region and version may matter too.

| Game | PSP → PPSSPP | PPSSPP → PSP |
|---|---|---|
| GTA: Liberty City Stories (ULUS10041) | works | works |
| GTA: Vice City Stories (ULUS10160) | works | works |
| Crisis Core: Final Fantasy VII (ULUS10336) | works | works |

These are only the games tried so far. Reports about other games are welcome, whether they work or not: please [open an issue](https://github.com/Gokhawk/psp-savesync/issues) with the game's name and ID (such as ULUS10041), the direction you tried and the result, plus your PSP model, firmware and PPSSPP version. Please do not attach your save files.

PS1 saves (such as `SLUS…` and `SCUS…` folders) are copied too, but PPSSPP does not run PS1 games.

## Tests

```sh
python -m unittest
```

The tests use only generated saves in a temporary folder. Set `SAVESYNC_TEST_DIR` to run them on another file system, such as a mounted FAT32 image.

## About

Developed with AI assistance (Claude). Not affiliated with Sony or the PPSSPP project.

Copyright (C) 2026 Gokhawk. Licensed under the [GNU GPL, version 3 or later](LICENSE). Versions up to v0.1.0 were released under the MIT licence.
