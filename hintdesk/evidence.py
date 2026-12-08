"""Responsibility 1 -- scoreable evidence from the question desk.

This module sits on the *question* side of the scoring boundary.  It never
registers a score and holds no score book: it only turns a public, tamper-evident
:class:`~hintdesk.receipts.Receipt` into evidence the score side can later
redeem.

What counts as evidence
-----------------------
A receipt step is scoreable only when the reader *physically took a page* --
the step's ``delivered_flag`` is true (``spent`` or a truthful substitute with
status ``answered``).  A ``withdrawn`` step hands nothing over and a ``refused``
step changes nothing, so neither yields evidence; their reviewable reasons are
still carried on the record.

Two independent checks back every evidence item:

* the receipt's own integrity signature (a forged or edited transcript is
  rejected before anything else);
* an independent :class:`~hintdesk.verify.Verifier` replay *as of issue time*.
  A page really handed over stays a fact even if that material has since been
  recalled, so withdrawal never erases an earned item; the item also records the
  current-ledger replay separately, which is how later invalidation is noticed.

The evidence is traceable to the concrete desk (``desk_id``) and teaching
session (``session_id``) stamped on each transcript step.  Re-submitting the
same receipt is idempotent: evidence is keyed by ``(ticket, delivered content)``,
so handing in the same physical page twice -- via the same receipt, a carried
copy, or a later continuation of the ticket -- never inflates the number of
completed pickups.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .engine import DELIVERING, Engine
from .receipts import Receipt, ReceiptError
from .verify import Verifier


class EvidenceError(ValueError):
    """The transcript cannot back scoreable evidence."""


@dataclass(frozen=True)
class PickupEvidence:
    """One scoreable pickup, traceable to the desk and session that issued it."""

    receipt_sign: str
    ticket: str
    desk_id: str
    session_id: str
    library: str
    puzzle_id: str
    index: int                 # position of the step inside the transcript
    wording: str
    status: str                # "spent" (direct) or "answered" (substitute)
    content: str               # content digest of the page actually handed over
    text: str                  # verbatim page text the reader took
    eliminated: int            # distinct answers this pickup ruled out
    survivors: tuple[tuple[str, ...], ...]
    valid_at_issue: bool       # independent replay as of issue time reproduces it
    valid_now: bool            # same replay under the *current* material ledger

    @property
    def key(self) -> tuple:
        """One evidence item per distinct page content on one ticket.

        A receipt grows (and its signature changes) as it is continued, but the
        physical fact is "this ticket was handed this page content once", so the
        key is the ticket plus the delivered content digest.  Re-submitting the
        same receipt, or a later continuation that still contains the page,
        therefore maps to the same key and is never counted twice.
        """
        return (self.ticket, self.content)

    @property
    def scoreable(self) -> bool:
        # A page really delivered and independently replayed at issue time
        # counts, regardless of what later happened to the material.
        return self.valid_at_issue

    def to_json(self) -> dict:
        return {
            "receipt_sign": self.receipt_sign,
            "ticket": self.ticket,
            "desk_id": self.desk_id,
            "session_id": self.session_id,
            "library": self.library,
            "puzzle_id": self.puzzle_id,
            "index": self.index,
            "wording": self.wording,
            "status": self.status,
            "content": self.content,
            "text": self.text,
            "eliminated": self.eliminated,
            "survivors": [list(a) for a in self.survivors],
            "valid_at_issue": self.valid_at_issue,
            "valid_now": self.valid_now,
        }


@dataclass
class EvidencePacket:
    """The scoreable content of one receipt, plus the boundaries it records."""

    receipt: Receipt
    items: tuple[PickupEvidence, ...]
    withdrawn: tuple[dict, ...] = ()
    refused: tuple[dict, ...] = ()

    @property
    def completed_pickups(self) -> int:
        """Number of distinct completed pickups -- duplicate submission-safe."""
        return len({item.key for item in self.items if item.scoreable})

    @property
    def keys(self) -> frozenset:
        return frozenset(item.key for item in self.items)


class EvidenceDesk:
    """Builds scoreable evidence from receipts handed in at a question desk."""

    def __init__(self, lib, *, material: Iterable[str] | None = None):
        self.lib = lib
        self.material = set(material or ())
        self._seen: dict[tuple, PickupEvidence] = {}

    # -- the one entry point ------------------------------------------------
    def examine(self, receipt: Receipt) -> EvidencePacket:
        """Validate a receipt and extract its scoreable evidence.

        Calling :meth:`examine` twice with the same receipt (or with a byte-equal
        copy carried from another station) returns evidence with the same keys
        and does not increase the completed count: the ticket plus each
        delivered page content identifies a pickup exactly once.
        """
        self._check_integrity(receipt)
        historical = Verifier(self.lib, material=self.material)

        report_then = historical.replay(receipt, as_of_issue=True)
        if report_then.count == 0:
            raise EvidenceError(
                "no hypothesised truth reproduces the transcript as of issue "
                "time; the receipt cannot back scoreable evidence")
        # per-step historical/current validity, so one recalled page invalidates
        # only the evidence that actually depended on it
        issue_validity = self._per_step_issue_validity(receipt)
        now_validity = self._per_step_current_validity(receipt)
        survivors_before = self._survivor_counts(receipt)

        items: list[PickupEvidence] = []
        withdrawn: list[dict] = []
        refused: list[dict] = []
        for index, step in enumerate(receipt.transcript):
            if step.status in DELIVERING:
                before, after = survivors_before[index]
                item = PickupEvidence(
                    receipt_sign=receipt.sign,
                    ticket=receipt.ticket,
                    desk_id=step.desk_id or receipt.desk_id,
                    session_id=step.session_id or receipt.session_id,
                    library=receipt.library,
                    puzzle_id=receipt.puzzle_id,
                    index=index,
                    wording=step.wording,
                    status=step.status,
                    content=step.delivered[0].content,
                    text=step.delivered[0].text,
                    eliminated=max(0, before - after),
                    survivors=tuple(sorted(report_then.survivors)),
                    valid_at_issue=issue_validity[index],
                    valid_now=now_validity[index],
                )
                # idempotent: keep the first attested item for this key
                self._seen.setdefault(item.key, item)
                items.append(self._seen[item.key])
            elif step.status == "withdrawn":
                withdrawn.append({"index": index, "wording": step.wording,
                                  "reason": step.reason})
            elif step.status == "refused":
                refused.append({"index": index, "wording": step.wording,
                                "reason": step.reason})

        return EvidencePacket(receipt=receipt, items=tuple(items),
                              withdrawn=tuple(withdrawn),
                              refused=tuple(refused))

    # -- helpers -------------------------------------------------------------
    def _check_integrity(self, receipt: Receipt) -> None:
        if receipt.library != self.lib.digest:
            raise EvidenceError("receipt belongs to another library")
        try:
            Receipt.from_json(receipt.to_json())
        except ReceiptError as exc:
            raise EvidenceError(f"receipt integrity check failed: {exc}") from exc

    def _per_step_issue_validity(self, receipt: Receipt) -> dict[int, bool]:
        """Whether each delivered step reproduces under the issue-time ledger.

        The transcript's attested contents (delivered pages and offered sets)
        are treated as held at issue time, so a later withdrawal never erases a
        page the reader really took.  A genuinely forged step still fails because
        no hypothesis reproduces its status/offered/reason under that view.
        """
        hist = Engine(self.lib,
                      material=set(self.material)
                      - self._attested_contents(receipt))
        out: dict[int, bool] = {}
        prefix = ()
        for index, step in enumerate(receipt.transcript):
            if step.status in DELIVERING:
                out[index] = len(hist.residual(prefix + (step,))) > 0
            prefix = prefix + (step,)
        return out

    @staticmethod
    def _attested_contents(receipt: Receipt) -> set[str]:
        seen: set[str] = set()
        for step in receipt.transcript:
            seen.update(step.offered)
            seen.update(d.content for d in step.delivered)
        return seen

    def _per_step_current_validity(self, receipt: Receipt) -> dict[int, bool]:
        """Whether each delivered page's material is still honoured right now.

        A prefix-level replay under the current ledger would be poisoned by an
        earlier recalled step (once one step fails, every later prefix is empty),
        so the per-item signal is the material ledger itself: the evidence stays
        current exactly while the desk still holds that page's content.
        """
        return {
            index: step.delivered[0].content not in self.material
            for index, step in enumerate(receipt.transcript)
            if step.status in DELIVERING
        }

    def _survivor_counts(self, receipt: Receipt) -> list[tuple[int, int]]:
        """Distinct-answer counts before/after each transcript step.

        Replayed with no current ledger (the issue-time view), so a later
        withdrawal never rewrites the usefulness a pickup genuinely had when
        its page was delivered.
        """
        from .engine import Engine
        engine = Engine(self.lib)
        out: list[tuple[int, int]] = []
        prefix = ()
        for step in receipt.transcript:
            before = len(engine.answers_in(engine.residual(prefix)))
            prefix = prefix + (step,)
            after = len(engine.answers_in(engine.residual(prefix)))
            out.append((before, after))
        return out

    # -- introspection -------------------------------------------------------
    def seen_keys(self) -> frozenset:
        return frozenset(self._seen)
