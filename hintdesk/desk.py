"""Route B -- the inner office.

The office holds the library and *usable material*: the pages it can still
honour right now.  It does not precompile branches.  When a reader turns up at
any station with a receipt, the office:

1. replays the receipt to learn which worlds remain consistent;
2. consults the round's truth (which it knows);
3. asks the shared ``Engine`` what the rules would deliver, given the material
   ledger;
4. withholds any page whose material it can no longer honour, substituting a
   truthful alternative if the rules allow, else answering ``withdrawn`` with
   reason ``no_material``.

Because the office answers from the receipt's current state, a ticket continues
across stations as long as the office still holds the material the receipt
needs.  That is the trade-off versus route A: no offline booklet, but material
must be redeemable at answer time.

The office can *revoke* material (a prop destroyed, a page recalled).  The
revocation lives in the engine's ledger, so it is part of the public round
configuration: future receipts replay exactly because the emitted step already
reflects the ledger, never a silent lie.
"""

from __future__ import annotations

from typing import Iterable

from .engine import Engine, Step, content_of
from .receipts import Receipt


class MaterialUnavailable(Exception):
    """The office cannot serve without material it no longer holds."""


class InnerOffice:
    def __init__(self, lib, *, withheld: Iterable[str] = ()):
        self.lib = lib
        self.engine = Engine(lib, material=withheld)
        self.notes: list[str] = []

    # -- material control ---------------------------------------------------
    def withhold(self, content: str, note: str = "") -> None:
        self.engine.withhold(content)
        self.notes.append(f"withheld {content[:8]}: {note or 'material recalled'}")

    def restore(self, content: str) -> None:
        self.engine.restore(content)

    def material(self) -> frozenset:
        return self.engine.material()

    # -- serving ------------------------------------------------------------
    def menu(self, receipt: Receipt) -> list[dict]:
        if receipt.library != self.lib.digest:
            raise MaterialUnavailable("receipt belongs to another library")
        # the receipt's past was redeemed under the ledger of its own time; only
        # the menu's *new* choices are judged under the current material ledger
        worlds = self.engine.historical_worlds(receipt.transcript)
        return self._menu_at(receipt, worlds)

    def _menu_at(self, receipt: Receipt, worlds) -> list[dict]:
        blocking, stage = self.engine._used_stage(receipt.transcript)
        rows = []
        for q in self.engine.still_askable(blocking, stage):
            dm = self.engine.delivery_map(q, list(worlds), blocking, stage)
            draws = sorted({content_of(self.lib, d.page_id)
                            for d in dm.values() if d.page_id is not None})
            withdrawn = [d for d in dm.values() if d.status == "withdrawn"]
            status = "live" if draws else "withdrawn"
            reason = "" if draws else (withdrawn[0].reason if withdrawn else "useless")
            rows.append({"text": q.text, "kind": self.engine.kind_of(q.text),
                         "status": status, "offered": draws, "reason": reason})
        return rows

    def serve(self, receipt: Receipt, wording: str) -> Step:
        """Answer from the receipt's current state, honouring held material.

        The receipt's prefix is replayed *as of issue time*: a page the reader
        was really handed remains a fact even if its material has since been
        recalled.  The new request is then resolved under the current ledger, so
        any ``no_material`` reason in the emitted step is recorded for review and
        a still-held continuation page can still be handed over.
        """
        if receipt.library != self.lib.digest:
            raise MaterialUnavailable("receipt belongs to another library")
        worlds = self.engine.historical_worlds(receipt.transcript)
        world = self._truth_world(worlds)
        step = self.engine.decide_at(world, receipt.transcript, wording, worlds)
        if step.reason in ("substituted", "no_material"):
            self.notes.append(
                f"{wording!r} -> {step.status} ({step.reason})")
        return step

    def _truth_world(self, worlds=None):
        from .engine import _wkey
        target = _wkey(self.lib.truth)
        candidates = self.engine.worlds() if worlds is None else list(worlds)
        for w in candidates:
            if _wkey(w) == target:
                return w
        raise MaterialUnavailable(
            "the recorded transcript cannot admit this round's truth")

    # -- introspection ------------------------------------------------------
    def usable_contents(self) -> set[str]:
        from .engine import content_of
        return {content_of(self.lib, pid) for pid in self.lib.pages} - set(
            self.engine.material())
