"""Responsibility 2 -- the score book: authorize, then register.

The score book is deliberately separate from the question desk.  It never
decides whether a page was useful or safe; it only accepts
:class:`~hintdesk.evidence.PickupEvidence` produced by the evidence side and
governs whether it may become a score.

Three gates are checked, in order, before any registration:

1. **scoring authorization** -- a grant issued for this round, still within its
   validity window, and not revoked.  The morning grant is valid until the
   evening session ends; a fresh grant re-issued at desk-switch time starts a new
   scoring round and deliberately does not revive points later reversed.
2. **current scoring round** -- the evidence's session must belong to the round
   the grant currently covers.  Evidence from a retired round stays *queryable*
   but can no longer enter new scores, so a retired desk cannot check in points
   for the back-of-house session.
3. **entrant binding** -- the ticket on the evidence must be bound to the entrant
   named on the grant.  A ticket handed in under another entrant is refused.

Only then does the book register the score.  Every item keeps a state:

* ``registered`` -- an active, counted score;
* ``frozen``     -- a conflicting ticket held out of the total pending review
  (the first registered item wins; the conflict is never silently merged);
* ``reversed``   -- a score no longer valid (its evidence stopped replaying
  under the current ledger).  Reversals subtract from the total; registering the
  same evidence again afterwards is a no-op, it is not double-counted.

Registered history is never deleted, so verified scores stay queryable forever.
"""

from __future__ import annotations

from dataclasses import dataclass

from .evidence import EvidenceError, EvidencePacket, PickupEvidence


class ScoreError(ValueError):
    """A scoring gate rejected the submission."""


REGISTERED = "registered"
FROZEN = "frozen"
REVERSED = "reversed"


@dataclass(frozen=True)
class Grant:
    """A scoring authorization: who may score, in which round, until when."""

    grant_id: str
    round_id: str
    entrant_id: str
    session_ids: frozenset
    valid_from: int
    valid_until: int          # inclusive; the evening session's end
    revoked: bool = False

    def covers(self, *, round_id: str, session_id: str,
               entrant_id: str, now: int) -> bool:
        return (
            not self.revoked
            and self.round_id == round_id
            and session_id in self.session_ids
            and self.entrant_id == entrant_id
            and self.valid_from <= now <= self.valid_until
        )


@dataclass
class ScoreEntry:
    evidence: PickupEvidence
    state: str
    points: int
    note: str = ""
    round_id: str = ""
    grant_id: str = ""

    @property
    def key(self) -> tuple:
        return self.evidence.key

    def to_json(self) -> dict:
        out = self.evidence.to_json()
        out.update({"state": self.state, "points": self.points,
                    "note": self.note, "round_id": self.round_id,
                    "grant_id": self.grant_id})
        return out


class ScoreBook:
    """Registers, freezes, reverses and queries scoreable evidence."""

    def __init__(self):
        self._grants: dict[str, Grant] = {}
        self._entries: dict[tuple, ScoreEntry] = {}
        # ticket -> entrant, the immutable binding established at first check-in
        self._bindings: dict[str, str] = {}
        # desks currently allowed to check in new scores; a retired desk keeps
        # its queryable history but is removed from this roster.  The roster is
        # opt-in: once any desk is activated the gate is enforced permanently, so
        # retiring the last active desk cannot accidentally re-open the gate.
        self._active_desks: set[str] = set()
        self._roster_enabled = False
        self.audit: list[str] = []

    # -- desk roster ---------------------------------------------------------
    def activate_desk(self, desk_id: str) -> None:
        self._active_desks.add(desk_id)
        self._roster_enabled = True
        self.audit.append(f"desk {desk_id} activated")

    def retire_desk(self, desk_id: str) -> None:
        self._active_desks.discard(desk_id)
        self.audit.append(f"desk {desk_id} retired")

    def desk_active(self, desk_id: str) -> bool:
        return desk_id in self._active_desks

    # -- grants --------------------------------------------------------------
    def issue_grant(self, grant: Grant) -> None:
        if grant.grant_id in self._grants:
            raise ScoreError(f"grant {grant.grant_id!r} already issued")
        self._grants[grant.grant_id] = grant
        self.audit.append(
            f"grant {grant.grant_id} round={grant.round_id} "
            f"entrant={grant.entrant_id} until={grant.valid_until}")

    def revoke_grant(self, grant_id: str) -> None:
        grant = self._require_grant(grant_id)
        self._grants[grant_id] = Grant(
            grant_id=grant.grant_id, round_id=grant.round_id,
            entrant_id=grant.entrant_id, session_ids=grant.session_ids,
            valid_from=grant.valid_from, valid_until=grant.valid_until,
            revoked=True)
        self.audit.append(f"grant {grant_id} revoked")

    def bind_ticket(self, ticket: str, entrant_id: str) -> None:
        """Bind a ticket to an entrant. The first binding is permanent."""
        owner = self._bindings.get(ticket)
        if owner is not None and owner != entrant_id:
            raise ScoreError(
                f"ticket {ticket!r} already bound to entrant {owner!r}")
        self._bindings[ticket] = entrant_id

    # -- the three gates -----------------------------------------------------
    def _require_grant(self, grant_id: str) -> Grant:
        try:
            return self._grants[grant_id]
        except KeyError:
            raise ScoreError(f"unknown scoring grant {grant_id!r}") from None

    def _authorize(self, grant_id: str, ev: PickupEvidence,
                   round_id: str, now: int) -> Grant:
        # retired equipment cannot check in new scores; its old entries stay
        # queryable through history() but no new registration is possible
        if self._roster_enabled and ev.desk_id not in self._active_desks:
            raise ScoreError(
                f"desk {ev.desk_id!r} is not active for new check-ins")
        grant = self._require_grant(grant_id)
        if not grant.covers(round_id=round_id, session_id=ev.session_id,
                            entrant_id=grant.entrant_id, now=now):
            why = []
            if grant.revoked:
                why.append("grant revoked")
            if grant.round_id != round_id:
                why.append(f"round {round_id!r} != grant {grant.round_id!r}")
            if ev.session_id not in grant.session_ids:
                why.append(f"session {ev.session_id!r} outside grant")
            if not (grant.valid_from <= now <= grant.valid_until):
                why.append(f"now={now} outside [{grant.valid_from},"
                           f"{grant.valid_until}]")
            raise ScoreError("scoring not authorized: " + "; ".join(why))
        owner = self._bindings.get(ev.ticket)
        if owner is None:
            self.bind_ticket(ev.ticket, grant.entrant_id)
        elif owner != grant.entrant_id:
            raise ScoreError(
                f"ticket {ev.ticket!r} bound to {owner!r}, grant names "
                f"{grant.entrant_id!r}")
        return grant

    # -- registration --------------------------------------------------------
    def submit(self, packet: EvidencePacket, *, grant_id: str,
               round_id: str, now: int,
               points_per_pickup: int = 1) -> list[ScoreEntry]:
        """Register every scoreable item in a packet, once each.

        Idempotent on the evidence key: re-submitting a receipt never adds a
        second entry or a second completion.  A key already registered under a
        different ticket is frozen as a conflict rather than merged.
        """
        if not packet.items:
            raise ScoreError("receipt contains no scoreable delivered page")
        results: list[ScoreEntry] = []
        for ev in packet.items:
            if not ev.scoreable:
                raise EvidenceError(
                    f"step {ev.index} did not replay at issue time; "
                    "it cannot be scored")
            # gates run before the idempotent short-circuit: even a known item
            # must not be re-checkable through a retired desk or expired grant
            grant = self._authorize(grant_id, ev, round_id, now)
            existing = self._entries.get(ev.key)
            if existing is not None:
                # duplicate submission: same evidence, same ticket -> no-op
                results.append(existing)
                self.audit.append(
                    f"duplicate {ev.key} ticket={ev.ticket} -> {existing.state}")
                continue
            conflict = self._conflicting_ticket(ev)
            if conflict is not None:
                entry = ScoreEntry(ev, FROZEN, 0,
                                   note=f"conflicts with ticket {conflict!r}",
                                   round_id=round_id, grant_id=grant_id)
                self._entries[ev.key] = entry
                self.audit.append(f"frozen conflict {ev.key} ticket={ev.ticket}")
            else:
                entry = ScoreEntry(ev, REGISTERED, points_per_pickup,
                                   round_id=round_id, grant_id=grant_id)
                self._entries[ev.key] = entry
                self.audit.append(
                    f"registered {ev.key} ticket={ev.ticket} "
                    f"+{points_per_pickup}")
            results.append(entry)
        return results

    def _conflicting_ticket(self, ev: PickupEvidence) -> str | None:
        # evidence keys already guarantee one entry per (ticket, content); what
        # remains is a *different* ticket that was handed the same page content
        # in the same session -- a double-claim on one physical page, which is
        # frozen for review rather than counted twice.
        for entry in self._entries.values():
            same_page = (entry.evidence.content == ev.content
                         and entry.evidence.session_id == ev.session_id
                         and entry.evidence.ticket != ev.ticket)
            if same_page and entry.state == REGISTERED:
                return entry.evidence.ticket
        return None

    # -- invalidation --------------------------------------------------------
    def sync_validity(self, packet: EvidencePacket) -> list[ScoreEntry]:
        """Reverse registered scores whose evidence no longer replays now.

        The evidence side reports both the issue-time and the current-ledger
        replay.  A page that was truly handed over keeps its history (the entry
        is not deleted and stays queryable), but if the current replay can no
        longer reproduce the record, its active score is reversed and removed
        from the total.
        """
        changed: list[ScoreEntry] = []
        for ev in packet.items:
            entry = self._entries.get(ev.key)
            if entry is None or entry.state != REGISTERED:
                continue
            if not ev.valid_now:
                entry.state = REVERSED
                entry.points = 0
                entry.note = "evidence no longer valid under current ledger"
                self.audit.append(f"reversed {ev.key} ticket={ev.ticket}")
                changed.append(entry)
        return changed

    # -- queries -------------------------------------------------------------
    def total(self, entrant_id: str | None = None) -> int:
        return sum(e.points for e in self._entries.values()
                   if e.state == REGISTERED
                   and (entrant_id is None
                        or self._bindings.get(e.evidence.ticket) == entrant_id))

    def completed_pickups(self, entrant_id: str | None = None) -> int:
        return sum(1 for e in self._entries.values()
                   if e.state == REGISTERED
                   and (entrant_id is None
                        or self._bindings.get(e.evidence.ticket) == entrant_id))

    def entries(self, *, state: str | None = None) -> list[ScoreEntry]:
        out = self._entries.values()
        if state is not None:
            out = [e for e in out if e.state == state]
        return sorted(out, key=lambda e: e.key)

    def history(self, ticket: str) -> list[ScoreEntry]:
        """Every entry ever recorded for a ticket, in any state -- never deleted."""
        return sorted((e for e in self._entries.values()
                       if e.evidence.ticket == ticket),
                      key=lambda e: e.key)

    def can_score_now(self, *, grant_id: str, session_id: str,
                      round_id: str, entrant_id: str, now: int) -> bool:
        """Gate check without registration (used to police retired desks)."""
        grant = self._require_grant(grant_id)
        return grant.covers(round_id=round_id, session_id=session_id,
                            entrant_id=entrant_id, now=now)
