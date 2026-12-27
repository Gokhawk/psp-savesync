"""Command line interface. Commands that write do so only with --apply."""

import argparse
import sys
from collections import Counter
from pathlib import Path

from . import __doc__ as package_doc
from . import __version__
from .backup import (
    find_verified,
    list_backups,
    outdated,
    verify_backup,
)
from .compare import NEEDS_USER, Action, Decision
from .fsops import WriteError, check_space, space_needed
from .paths import PathError, check_distinct, resolve_savedata, suggest_pc, suggest_psp
from .process import ppsspp_running
from .replace import find_folder
from .scan import SaveError, ScanError, ScanResult, fold_name, scan_savedata
from .session import (
    apply_all,
    backup_all,
    backup_candidates,
    delete_backups,
    inspect,
    pending_warnings,
    restore_backup,
    verify_all,
    writing,
)
from .shortcut import ShortcutError
from .shortcut import install as install_shortcut
from .shortcut import remove as remove_shortcut
from .state import data_dir
from .sync import Choice, default_choice, newest_date
from .text import clean, describe_save

EXIT_OK = 0
EXIT_SKIPPED = 1  # finished, but some saves could not be processed
EXIT_ERROR = 2
EXIT_INTERRUPTED = 130  # the usual code for Ctrl+C


def _warn(message: str) -> None:
    print(f"warning: {clean(message)}", file=sys.stderr)


def _warn_pending(root: Path) -> None:
    for message in pending_warnings(root):
        _warn(message)


def _warn_ppsspp() -> None:
    if ppsspp_running():
        _warn("PPSSPP is running; a game that is open may overwrite its save")


def _recovered(message: str) -> None:
    print(f"recovered  {clean(message)}")


def _root(option: str, value: Path | None, suggestions) -> Path:
    if value is not None:
        return resolve_savedata(value)
    message = f"{option} is required"
    for path in suggestions():
        message += f"\n  found: {option} \"{clean(str(path))}\""
    raise PathError(message)


def _print_scan(label: str, result: ScanResult) -> None:
    print(f"{label}: {clean(str(result.root))}")
    for key in sorted({*result.saves, *result.problems}):
        if key in result.problems:
            problem = result.problems[key]
            print(f"  {clean(problem.name)}  SKIPPED: {clean(problem.reason)}")
            continue
        save = result.saves[key]
        kib = (save.size + 1023) // 1024
        print(f"  {clean(save.name)}  {kib} KiB  {save.digest[:12]}  {clean(save.title)}")
        for warning in save.warnings:
            print(f"    warning: {warning}")
    print(f"  {len(result.saves)} saves, {len(result.problems)} skipped")


def cmd_scan(args: argparse.Namespace) -> int:
    sides = [("PSP", args.psp), ("PC", args.pc)]
    if args.psp is None and args.pc is None:
        _root("--psp", None, suggest_psp)
    skipped = False
    for label, value in sides:
        if value is not None:
            result = scan_savedata(resolve_savedata(value))
            _print_scan(label, result)
            skipped |= bool(result.problems)
    return EXIT_SKIPPED if skipped else EXIT_OK


def _describe(d: Decision) -> str:
    save = d.psp or d.pc
    title = f"  [{clean(save.title)}]" if save and save.title else ""
    reason = f"  {clean(d.reason)}" if d.reason else ""
    return f"{clean(d.name)}{title}{reason}"


def _print_decisions(decisions: list[Decision], show_all: bool = False) -> Counter:
    for d in decisions:
        if show_all or d.action not in (Action.NONE, Action.IGNORE):
            print(f"{d.action.value:<16} {_describe(d)}")
    counts = Counter(d.action for d in decisions)
    summary = ", ".join(f"{a.value}: {counts[a]}" for a in Action if counts[a])
    print(summary or "no saves found")
    return counts


def cmd_status(args: argparse.Namespace) -> int:
    psp_root = _root("--psp", args.psp, suggest_psp)
    pc_root = _root("--pc", args.pc, suggest_pc)
    check_distinct(psp_root, pc_root)
    decisions = inspect(psp_root, pc_root, _warn).decisions
    counts = _print_decisions(decisions, args.all)
    if any(counts[a] for a in NEEDS_USER):
        print("Some saves need your decision.")
    return EXIT_SKIPPED if counts[Action.SKIP] else EXIT_OK


def cmd_backup(args: argparse.Namespace) -> int:
    if args.psp is None and args.pc is None:
        _root("--psp", None, suggest_psp)
    wanted = {fold_name(name) for name in args.saves}
    found: set[str] = set()
    failed = False
    todo = []
    for side, value in (("PSP", args.psp), ("PC", args.pc)):
        if value is None:
            continue
        root = resolve_savedata(value)
        _warn_pending(root)
        result = scan_savedata(root)
        for key, problem in result.problems.items():
            if not wanted or key in wanted:
                found.add(key)
                if problem.folder:
                    continue
                failed = True
                print(f"SKIPPED  {side}  {clean(problem.name)}  {clean(problem.reason)}")
        for save in backup_candidates(result):
            key = fold_name(save.name)
            if not wanted or key in wanted:
                found.add(key)
                todo.append((side, save))
    for key in sorted(wanted - found):
        failed = True
        print(f"SKIPPED  {clean(key)}  no such save")

    if not args.apply:
        new = []
        for side, save in todo:
            exists = find_verified(save.name, save.digest)
            if not exists:
                new.append(save)
            label = "already backed up" if exists else "would back up"
            print(f"{label}  {side}  {clean(save.name)}")
        if new:
            check_space(data_dir(), sum(space_needed(s.path) for s in new))
            print("Dry run: nothing was written. Add --apply to back up.")
        return EXIT_SKIPPED if failed else EXIT_OK

    for side, save, result in backup_all(todo):
        if isinstance(result, Exception):
            failed = True
            print(f"FAILED  {side}  {clean(save.name)}  {clean(str(result))}")
            continue
        backup, created = result
        label = "backed up" if created else "already backed up"
        print(f"{label}  {side}  {clean(save.name)}  {clean(backup.id)}")
    return EXIT_SKIPPED if failed else EXIT_OK


def cmd_backups(args: argparse.Namespace) -> int:
    backups, bad = list_backups()
    wanted = {fold_name(name) for name in args.saves}
    for b in backups:
        if not wanted or fold_name(b.name) in wanted:
            print(f"{clean(b.id)}  {(b.size + 1023) // 1024} KiB  {clean(b.title)}")
    for name in bad:
        _warn(f"unusable backup: {name}")
    return EXIT_SKIPPED if bad else EXIT_OK


def cmd_verify(args: argparse.Namespace) -> int:
    backups, bad = list_backups()
    damaged = len(bad)
    for name in bad:
        print(f"DAMAGED  {clean(name)}")
    for backup, intact in verify_all(backups):
        if not intact:
            damaged += 1
            print(f"DAMAGED  {clean(backup.id)}")
    print(f"{len(backups) + len(bad)} backups checked, {damaged} damaged")
    return EXIT_SKIPPED if damaged else EXIT_OK


def cmd_prune(args: argparse.Namespace) -> int:
    old = outdated(list_backups()[0], args.keep)
    size = sum(b.size for b in old)
    if not args.apply:
        for b in old:
            print(f"would delete  {clean(b.id)}")
        print(f"{len(old)} backups, {(size + 1023) // 1024} KiB")
        print("Dry run: nothing was deleted. Add --apply to delete.")
        return EXIT_OK
    failed = False
    for backup, error in delete_backups(old):
        failed |= error is not None
        if error:
            print(f"FAILED  {clean(backup.id)}  {clean(str(error))}")
        else:
            print(f"deleted  {clean(backup.id)}")
    return EXIT_SKIPPED if failed else EXIT_OK


def cmd_shortcut(args: argparse.Namespace) -> int:
    path = remove_shortcut() if args.remove else install_shortcut()
    print(f"{'removed' if args.remove else 'created'}  {clean(str(path))}")
    return EXIT_OK


def cmd_restore(args: argparse.Namespace) -> int:
    side = "PSP" if args.psp is not None else "PC"
    root = resolve_savedata(args.psp if side == "PSP" else args.pc)
    backup = next((b for b in list_backups()[0] if b.id == args.backup), None)
    if backup is None:
        raise WriteError("no such backup; see: savesync backups")
    verify_backup(backup)

    if not args.apply:
        _warn_pending(root)
        check_space(root, space_needed(backup.folder))
        current = find_folder(root, backup.name)
        verb = "back up and replace" if current else "create"
        print(f"would {verb}  {side}  {clean(backup.name)}  from {clean(backup.id)}")
        print("Dry run: nothing was written. Add --apply to restore.")
        return EXIT_OK

    if side == "PC":
        _warn_ppsspp()
    previous, finished = restore_backup(backup, root, side, _recovered)
    print(f"restored  {side}  {clean(backup.name)}  from {clean(backup.id)}")
    if previous:
        print(f"previous save is in backup {clean(previous.id)}")
    if not finished:
        _warn("temporary files could not be removed; the next restore removes them")
    return EXIT_OK


def _ask(d: Decision) -> Choice | None:
    """Ask about one save. None means: stop asking."""
    print(f"\n{d.action.value}: {_describe(d)}")
    for side, save in (("PSP", d.psp), ("PC", d.pc)):
        if save:
            print(
                f"  {side}: {(save.size + 1023) // 1024} KiB, "
                f"dated {newest_date(save)} (the clock may have been wrong)"
            )
            for line in describe_save(save):
                print(f"       {line}")
    options = {"s": Choice.SKIP}
    if d.action is Action.CONFLICT:
        print("  [1] keep the PSP save  [2] keep the PC save  [s] skip  [q] stop asking")
        options |= {"1": Choice.USE_PSP, "2": Choice.USE_PC}
    else:
        here = "PSP" if d.psp else "PC"
        print(f"  [1] copy it back from the {here}  [2] delete it from the {here} too"
              "  [s] skip  [q] stop asking")
        options |= {"1": Choice.USE_PSP if d.psp else Choice.USE_PC, "2": Choice.DELETE}
    while True:
        try:
            answer = input("  > ").strip().lower()
        except EOFError:
            return None
        if answer == "q":
            return None
        if answer in options:
            return options[answer]


def _select(decisions: list[Decision], names: list[str]) -> tuple[list[Decision], bool]:
    wanted = {fold_name(n) for n in names}
    if not wanted:
        return decisions, True
    missing = sorted(wanted - {d.key for d in decisions})
    for name in missing:
        print(f"{'SKIPPED':<16} {clean(name)}  no such save")
    return [d for d in decisions if d.key in wanted], not missing


def cmd_sync(args: argparse.Namespace) -> int:
    psp_root = _root("--psp", args.psp, suggest_psp)
    pc_root = _root("--pc", args.pc, suggest_pc)
    check_distinct(psp_root, pc_root)

    if not args.apply:
        decisions = inspect(psp_root, pc_root, _warn).decisions
        decisions, complete = _select(decisions, args.saves)
        counts = _print_decisions(decisions)
        if args.prefer and counts[Action.CONFLICT]:
            print(f"Conflicts would be resolved with the {args.prefer} save.")
        print("Dry run: nothing was written. Add --apply to sync.")
        return EXIT_OK if complete and not counts[Action.SKIP] else EXIT_SKIPPED

    _warn_ppsspp()
    with writing(psp_root, pc_root, _warn, _recovered) as session:
        decisions, complete = _select(session.decisions, args.saves)
        counts = _print_decisions(decisions)
        failed = not complete or bool(counts[Action.SKIP])

        # Ask everything first, so that the copying runs without pauses.
        asking = sys.stdin is not None and sys.stdin.isatty()
        work = []
        for d in decisions:
            choice = default_choice(d, args.prefer)
            if choice is None and asking:
                choice = _ask(d)
                asking = choice is not None
            if choice in (None, Choice.SKIP):
                failed |= d.action in NEEDS_USER
                continue
            work.append((d, choice))

        for d, result in apply_all(session, work):
            if isinstance(result, Exception):
                failed = True
                print(f"FAILED  {clean(d.name)}  {clean(str(result))}")
                continue
            if result.message:
                print(f"{result.message}  {clean(d.name)}")
            if result.backup:
                print(f"  previous save is in backup {clean(result.backup.id)}")
            if not result.finished:
                _warn("temporary files could not be removed; the next sync removes them")
    if failed:
        print("Some saves were not synced.")
    return EXIT_SKIPPED if failed else EXIT_OK


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import main as gui_main

    return gui_main()


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="savesync", description=package_doc)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    paths = argparse.ArgumentParser(add_help=False)
    paths.add_argument("--psp", type=Path, metavar="DIR", help="memory card or its SAVEDATA")
    paths.add_argument("--pc", type=Path, metavar="DIR", help="PPSSPP folder or its SAVEDATA")

    scan = commands.add_parser("scan", parents=[paths], help="list saves on one or both sides")
    scan.set_defaults(func=cmd_scan)
    status = commands.add_parser("status", parents=[paths], help="compare both sides")
    status.add_argument("--all", action="store_true", help="also list saves in sync")
    status.set_defaults(func=cmd_status)

    apply = argparse.ArgumentParser(add_help=False)
    apply.add_argument("--apply", action="store_true", help="write (default: dry run)")

    backup = commands.add_parser("backup", parents=[paths, apply], help="back up saves to the PC")
    backup.add_argument("saves", nargs="*", metavar="SAVE", help="folder names (default: all)")
    backup.set_defaults(func=cmd_backup)
    backups = commands.add_parser("backups", help="list backups")
    backups.add_argument("saves", nargs="*", metavar="SAVE")
    backups.set_defaults(func=cmd_backups)
    verify = commands.add_parser("verify", help="check that all backups are intact")
    verify.set_defaults(func=cmd_verify)
    prune = commands.add_parser("prune", parents=[apply], help="delete old backups")
    prune.add_argument("--keep", type=_positive, required=True, metavar="N",
                       help="keep the newest N backups of each save")
    prune.set_defaults(func=cmd_prune)
    shortcut = commands.add_parser("shortcut", help="add PSP SaveSync to the menu (Linux)")
    shortcut.add_argument("--remove", action="store_true", help="remove it again")
    shortcut.set_defaults(func=cmd_shortcut)
    restore = commands.add_parser("restore", parents=[apply], help="put a backup back")
    restore.add_argument("backup", metavar="BACKUP", help="id shown by: savesync backups")
    target = restore.add_mutually_exclusive_group(required=True)
    target.add_argument("--psp", type=Path, metavar="DIR", help="restore to this card")
    target.add_argument("--pc", type=Path, metavar="DIR", help="restore to this PPSSPP folder")
    restore.set_defaults(func=cmd_restore)

    sync = commands.add_parser("sync", parents=[paths, apply], help="sync both sides")
    sync.add_argument("saves", nargs="*", metavar="SAVE", help="folder names (default: all)")
    prefer = sync.add_mutually_exclusive_group()
    prefer.add_argument("--prefer-psp", dest="prefer", action="store_const", const="PSP",
                        help="resolve conflicts with the PSP save")
    prefer.add_argument("--prefer-pc", dest="prefer", action="store_const", const="PC",
                        help="resolve conflicts with the PC save")
    sync.set_defaults(func=cmd_sync)
    gui = commands.add_parser("gui", help="open the window")
    gui.set_defaults(func=cmd_gui)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            # Titles may not fit a legacy Windows code page.
            stream.reconfigure(errors="backslashreplace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (PathError, SaveError, ScanError, ShortcutError, WriteError) as e:
        print(f"error: {e}", file=sys.stderr)
    except OSError as e:
        print(f"error: {e.strerror or type(e).__name__}", file=sys.stderr)
    except KeyboardInterrupt:
        print("\ninterrupted; the next sync or restore with --apply repairs an "
              "unfinished write", file=sys.stderr)
        return EXIT_INTERRUPTED
    return EXIT_ERROR
