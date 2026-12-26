"""Decide what to do with each save. Pure logic, no I/O.

Timestamps are never used because the PSP clock may be wrong. The only history
is the digest both sides had after the last successful sync.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from .scan import Problem, Save, ScanResult


class Action(Enum):
    NONE = "in sync"
    PSP_TO_PC = "PSP -> PC"
    PC_TO_PSP = "PC -> PSP"
    RECORD = "record only"
    CONFLICT = "CONFLICT"
    DELETED_ON_PSP = "deleted on PSP?"
    DELETED_ON_PC = "deleted on PC?"
    SKIP = "SKIPPED"
    IGNORE = "not synced"


# Folders that live in SAVEDATA but are not saves. ARK_01234 holds the ARK custom
# firmware: writing an old copy to the card could break it.
NEVER_SYNC = {"ARK_01234"}

# These are never resolved without the user.
NEEDS_USER = {Action.CONFLICT, Action.DELETED_ON_PSP, Action.DELETED_ON_PC}


@dataclass(frozen=True)
class Decision:
    key: str
    action: Action
    reason: str
    psp: Save | None = None
    pc: Save | None = None

    @property
    def name(self) -> str:
        save = self.psp or self.pc
        return save.name if save else self.key


def decide(psp: str | None, pc: str | None, last: str | None) -> tuple[Action, str]:
    """Decide from the PSP, PC and last-synced digests (None: absent)."""
    if psp is None and pc is None:
        return Action.RECORD, "gone from both sides"
    if psp is None or pc is None:
        if last is None:
            if pc is None:
                return Action.PSP_TO_PC, "new on PSP"
            return Action.PC_TO_PSP, "new on PC"
        gone = Action.DELETED_ON_PSP if psp is None else Action.DELETED_ON_PC
        changed = (psp or pc) != last
        return gone, "the other copy has changed" if changed else "the other copy is unchanged"
    if psp == pc:
        if psp == last:
            return Action.NONE, ""
        return Action.RECORD, "same content on both sides"
    if last is None:
        return Action.CONFLICT, "different content, no sync history"
    if pc == last:
        return Action.PSP_TO_PC, "changed on PSP"
    if psp == last:
        return Action.PC_TO_PSP, "changed on PC"
    return Action.CONFLICT, "changed on both sides"


def compare(
    psp: ScanResult, pc: ScanResult, history: Mapping[str, str]
) -> list[Decision]:
    keys = {*psp.saves, *psp.problems, *pc.saves, *pc.problems, *history}
    decisions = []
    for key in sorted(keys):
        a, b = psp.saves.get(key), pc.saves.get(key)
        if key in NEVER_SYNC:
            decisions.append(Decision(key, Action.IGNORE, "custom firmware files", a, b))
            continue
        problems: list[tuple[str, Problem]] = [
            (side, scan.problems[key])
            for side, scan in (("PSP", psp), ("PC", pc))
            if key in scan.problems
        ]
        if problems:
            # An unreadable save is not a missing one: never overwrite it.
            reason = "; ".join(f"{side}: {p.reason}" for side, p in problems)
            decisions.append(Decision(key, Action.SKIP, reason, a, b))
            continue
        action, reason = decide(a and a.digest, b and b.digest, history.get(key))
        decisions.append(Decision(key, action, reason, a, b))
    return decisions
