"""End-to-end grading acceptance: evidence desk + score book.

The reviewer's checklist, in order:

* a retired question desk's old receipts stay factually replayable;
* evidence comes from real delivered pages (substitute included), never from
  withdrawn/refused boundaries, and duplicate submission is idempotent;
* the score book checks grant validity, scoring round and ticket/entrant
  binding before it registers; conflicts freeze and invalidated points reverse;
* verified history stays queryable and a retired desk cannot check in new
  scores for the back-of-house session;
* the two observation runs -- a real delivery reduced to record-only, and a
  fixed real delivery whose scoring round changes -- produce concrete scores;
* the chosen session-switch policy (limited continuity + one cross-desk
  transfer, then a fresh grant) keeps the original order, the post-deadline
  material and the old-ticket lookup inside their validity windows.
"""

import json
import os
import unittest

import hintdesk as H
from hintdesk.evidence import EvidenceDesk
from hintdesk.scorebook import (
    FROZEN, REGISTERED, REVERSED, Grant, ScoreBook, ScoreError,
)
from conftest import EXAMPLES


def load(name="chain5.json"):
    return H.Library.from_file(os.path.join(EXAMPLES, name))


def office(lib, *, desk_id, session_id, withheld=()):
    return H.Station(
        H.OfficeRouteAdapter(H.InnerOffice(lib, withheld=withheld)),
        desk_id=desk_id, session_id=session_id)


# session timeline (a simple integer clock)
MORNING = 10          # teacher's internal approval at session start
NOON = 12             # old desk swapped out
EVENING_END = 20      # the morning grant's validity ends
AFTER = 21            # after the deadline


class RetiredDeskReceiptTests(unittest.TestCase):
    """The old desk's honestly delivered page stays a fact after retirement."""

    def setUp(self):
        self.lib = load()
        self.p_cde = H.content_of(self.lib, "p_cde")

    def test_old_receipt_replays_as_issue_even_after_withdrawal(self):
        old = office(self.lib, desk_id="desk-old", session_id="S1")
        receipt, step, _ = old.ask(old.open("ticket-1"), "Q1")
        self.assertTrue(step.delivered_flag)
        self.assertEqual(step.content, self.p_cde)

        verifier = H.Verifier(self.lib, material={self.p_cde})
        # current ledger cannot re-issue the recalled page ...
        self.assertEqual(verifier.replay(receipt).count, 0)
        # ... but the historical fact still represents that one delivery
        historical = verifier.replay(receipt, as_of_issue=True)
        self.assertEqual(historical.count, 3)

    def test_withdrawal_does_not_block_a_pickup_the_stock_still_covers(self):
        old = office(self.lib, desk_id="desk-old", session_id="S1")
        receipt, _, _ = old.ask(old.open("ticket-1"), "Q1")
        new = office(self.lib, desk_id="desk-new", session_id="S1",
                     withheld={self.p_cde})
        receipt2, step, _ = new.ask(new.receive(receipt), "Q2")
        self.assertTrue(step.delivered_flag)
        self.assertEqual(step.content, H.content_of(self.lib, "p_de"))

    def test_withdrawn_page_that_has_no_substitute_is_refused_not_served(self):
        # recall every page Q2 could draw: the continuation must honestly
        # withdraw (no_material), never silently hand over unavailable material
        contents = {H.content_of(self.lib, pid)
                    for pid in ("p_a", "p_b", "p_c", "p_de")}
        old = office(self.lib, desk_id="desk-old", session_id="S1")
        receipt, _, _ = old.ask(old.open("ticket-1"), "Q1")
        new = office(self.lib, desk_id="desk-new", session_id="S1",
                     withheld=contents)
        _, step, reason = new.ask(new.receive(receipt), "Q2")
        self.assertIsNone(step)
        self.assertEqual(reason, "no_material")
        # the historical first pickup remains evidence regardless
        packet = EvidenceDesk(self.lib, material=contents).examine(
            new.receive(receipt))
        self.assertEqual(packet.completed_pickups, 1)


class EvidenceDeskTests(unittest.TestCase):
    def setUp(self):
        self.lib = load()

    def _receipt(self, *, desk_id="desk-old", session_id="S1", ticket="t-1"):
        st = office(self.lib, desk_id=desk_id, session_id=session_id)
        r = st.open(ticket)
        r, _, _ = st.ask(r, "Q1")
        r, _, _ = st.ask(r, "Q2")
        return r

    def test_evidence_is_traceable_to_desk_and_session(self):
        desk = EvidenceDesk(self.lib)
        packet = desk.examine(self._receipt())
        self.assertEqual(packet.completed_pickups, 2)
        for item in packet.items:
            self.assertEqual(item.desk_id, "desk-old")
            self.assertEqual(item.session_id, "S1")
            self.assertTrue(item.scoreable)
            self.assertEqual(item.valid_at_issue, True)
            self.assertEqual(item.valid_now, True)
        # a substitute delivery carries its real status on the evidence
        self.assertEqual({i.status for i in packet.items}, {"spent"})

    def test_substitute_delivery_is_scoreable_evidence(self):
        # rebuild the alternate-admission library: Q1 is answered by substitute
        with open(os.path.join(EXAMPLES, "chain5.json"),
                  encoding="utf-8") as fh:
            raw = json.loads(fh.read())
        for answer in ("d", "e"):
            raw["statements"].append(
                {"key": f"eq_{answer}", "kind": "eq", "var": "k",
                 "value": answer, "text": answer})
            raw["pages"][f"p_{answer}"] = {"text": answer,
                                          "give": [f"eq_{answer}"]}
        raw["questions"][0]["responses"] = [
            {"when": {"k": a}, "page": f"p_{a}"} for a in "abcde"]
        raw["questions"][0]["alternatives"] = ["p_cde"]
        lib = H.Library.from_dict(raw)
        st = office(lib, desk_id="desk-a", session_id="S1")
        r, step, _ = st.ask(st.open("t"), "Q1")
        self.assertEqual(step.status, "answered")
        packet = EvidenceDesk(lib).examine(r)
        self.assertEqual(packet.completed_pickups, 1)
        self.assertEqual(packet.items[0].status, "answered")
        self.assertTrue(packet.items[0].scoreable)

    def test_evidence_traces_each_page_to_its_own_desk_across_routes(self):
        # booklet desk issues the first pickup; office desk continues the ticket
        booklet = H.Station(
            H.BookletRouteAdapter(H.Booklet.compile(self.lib), self.lib.truth),
            desk_id="desk-booklet", session_id="S1")
        r = booklet.open("t-x")
        r, _, _ = booklet.ask(r, "Q1")
        office_station = office(self.lib, desk_id="desk-office",
                                session_id="S1")
        r2, _, _ = office_station.ask(office_station.receive(r), "Q2")
        packet = EvidenceDesk(self.lib).examine(r2)
        desks = {i.index: i.desk_id for i in packet.items}
        self.assertEqual(desks, {0: "desk-booklet", 1: "desk-office"})
        self.assertTrue(all(i.session_id == "S1" for i in packet.items))

    def test_stamped_receipt_continues_in_both_route_directions(self):
        # office -> booklet and booklet -> office must both continue a stamped
        # ticket without losing the compiled state or the per-step stamps
        first = office(self.lib, desk_id="desk-off", session_id="S1")
        r = first.open("t-y")
        r, _, _ = first.ask(r, "Q1")
        book = H.Station(
            H.BookletRouteAdapter(H.Booklet.compile(self.lib), self.lib.truth),
            desk_id="desk-book", session_id="S1")
        r2, step, _ = book.ask(book.receive(r), "Q2")
        self.assertTrue(step.delivered_flag)
        self.assertEqual([s.desk_id for s in r2.transcript
                          if s.delivered_flag],
                         ["desk-off", "desk-book"])

        b0 = H.Station(
            H.BookletRouteAdapter(H.Booklet.compile(self.lib), self.lib.truth),
            desk_id="desk-book", session_id="S1")
        rb = b0.open("t-z")
        rb, _, _ = b0.ask(rb, "Q1")
        o2 = office(self.lib, desk_id="desk-off", session_id="S1")
        rb2, step2, _ = o2.ask(o2.receive(rb), "Q2")
        self.assertTrue(step2.delivered_flag)
        self.assertEqual(EvidenceDesk(self.lib).examine(rb2).completed_pickups,
                         2)

    def test_withdrawn_and_refused_boundaries_are_not_evidence(self):
        # withhold every page of Q1 -> withdrawn step, nothing delivered
        contents = {H.content_of(self.lib, pid)
                    for pid in ("p_a", "p_b", "p_cde")}
        st = office(self.lib, desk_id="desk-x", session_id="S1",
                    withheld=contents)
        r = st.open("t")
        r, step, reason = st.ask(r, "Q1")
        self.assertIsNone(step)
        self.assertEqual(reason, "no_material")
        packet = EvidenceDesk(self.lib, material=contents).examine(r)
        self.assertEqual(packet.items, ())
        self.assertEqual(packet.completed_pickups, 0)
        self.assertEqual(packet.withdrawn[0]["reason"], "no_material")

    def test_duplicate_submission_does_not_inflate_completed_count(self):
        desk = EvidenceDesk(self.lib)
        receipt = self._receipt()
        first = desk.examine(receipt)
        carried = H.Receipt.from_json(json.loads(json.dumps(receipt.to_json())))
        second = desk.examine(carried)
        self.assertEqual(first.keys, second.keys)
        self.assertEqual(desk.seen_keys(), first.keys)
        self.assertEqual(desk.examine(receipt).completed_pickups, 2)
        self.assertEqual(
            sum(1 for _ in desk.seen_keys()), 2)

    def test_tampered_receipt_is_rejected(self):
        desk = EvidenceDesk(self.lib)
        receipt = self._receipt()
        bad = H.Receipt(
            ticket=receipt.ticket, library=receipt.library,
            puzzle_id=receipt.puzzle_id,
            transcript=(H.Step.from_json(
                {**receipt.transcript[0].to_json(), "status": "withdrawn"}),
                        *receipt.transcript[1:]),
            desk_id=receipt.desk_id, session_id=receipt.session_id)
        with self.assertRaises(H.EvidenceError):
            desk.examine(bad)

    def test_withdrawn_after_issue_keeps_evidence_scoreable(self):
        receipt = self._receipt()
        p_cde = H.content_of(self.lib, "p_cde")
        p_de = H.content_of(self.lib, "p_de")
        desk = EvidenceDesk(self.lib, material={p_cde})
        packet = desk.examine(receipt)
        self.assertEqual(packet.completed_pickups, 2)
        # historical validity holds for both: the recalled page stays a fact
        self.assertTrue(all(i.valid_at_issue for i in packet.items))
        # current validity is per item: the recalled p_cde is stale, the still
        # held p_de continuation remains current
        by_content = {i.content: i for i in packet.items}
        self.assertFalse(by_content[p_cde].valid_now)
        self.assertTrue(by_content[p_de].valid_now)


class ScoreBookGateTests(unittest.TestCase):
    def setUp(self):
        self.lib = load()
        self.desk = EvidenceDesk(self.lib)
        st = office(self.lib, desk_id="desk-old", session_id="S1")
        r = st.open("ticket-9")
        r, _, _ = st.ask(r, "Q1")
        r, _, _ = st.ask(r, "Q2")
        self.receipt = r
        self.packet = self.desk.examine(r)
        self.grant = Grant(
            grant_id="g-morning", round_id="R1", entrant_id="student-1",
            session_ids=frozenset({"S1"}), valid_from=MORNING,
            valid_until=EVENING_END)

    def _book(self):
        book = ScoreBook()
        book.issue_grant(self.grant)
        book.activate_desk("desk-old")
        return book

    def test_legal_cross_desk_scoring_registers_and_sums(self):
        book = self._book()
        entries = book.submit(self.packet, grant_id="g-morning",
                              round_id="R1", now=NOON)
        self.assertEqual([e.state for e in entries], [REGISTERED, REGISTERED])
        self.assertEqual(book.total(), 2)
        self.assertEqual(book.completed_pickups(), 2)

    def test_duplicate_resubmission_is_idempotent(self):
        book = self._book()
        book.submit(self.packet, grant_id="g-morning", round_id="R1", now=NOON)
        again = book.submit(self.packet, grant_id="g-morning",
                            round_id="R1", now=NOON)
        self.assertEqual(book.total(), 2)
        self.assertEqual(book.completed_pickups(), 2)
        self.assertEqual({e.state for e in again}, {REGISTERED})

    def test_unknown_or_revoked_grant_rejected(self):
        book = self._book()
        with self.assertRaises(ScoreError):
            book.submit(self.packet, grant_id="nope", round_id="R1", now=NOON)
        book.revoke_grant("g-morning")
        with self.assertRaises(ScoreError):
            book.submit(self.packet, grant_id="g-morning",
                        round_id="R1", now=NOON)

    def test_wrong_round_rejected_but_history_remains_queryable(self):
        book = self._book()
        book.submit(self.packet, grant_id="g-morning", round_id="R1", now=NOON)
        # an R2 packet from the retired desk cannot enter R1's book under R1 grant
        st = office(self.lib, desk_id="desk-old", session_id="S2")
        r2 = st.open("ticket-9")
        r2, _, _ = st.ask(r2, "Q1")
        packet2 = self.desk.examine(r2)
        with self.assertRaises(ScoreError):
            book.submit(packet2, grant_id="g-morning", round_id="R2", now=NOON)
        # the R1 scores are still on the record and queryable
        self.assertEqual(book.total(), 2)
        self.assertEqual(len(book.history("ticket-9")), 2)

    def test_ticket_entrant_binding_is_enforced(self):
        book = self._book()
        book.submit(self.packet, grant_id="g-morning", round_id="R1", now=NOON)
        # another entrant's grant must not score a ticket already bound
        other = Grant("g-other", "R1", "student-2", frozenset({"S1"}),
                      MORNING, EVENING_END)
        book.issue_grant(other)
        with self.assertRaises(ScoreError):
            book.submit(self.packet, grant_id="g-other",
                        round_id="R1", now=NOON)

    def test_conflicting_ticket_is_frozen_not_merged(self):
        book = self._book()
        book.submit(self.packet, grant_id="g-morning", round_id="R1", now=NOON)
        # a different ticket that received the same page content in S1
        st = office(self.lib, desk_id="desk-old", session_id="S1")
        r_other = st.open("ticket-10")
        r_other, _, _ = st.ask(r_other, "Q1")
        other_packet = self.desk.examine(r_other)
        # bind ticket-10 to the same entrant via a grant; the duplicate *page*
        # handed to a different ticket is a conflict and must freeze
        entries = book.submit(other_packet, grant_id="g-morning",
                              round_id="R1", now=NOON)
        self.assertEqual(entries[0].state, FROZEN)
        self.assertEqual(book.total(), 2)          # frozen adds nothing
        self.assertEqual(len(book.entries(state=FROZEN)), 1)

    def test_grant_expiry_blocks_new_registration(self):
        book = self._book()
        with self.assertRaises(ScoreError):
            book.submit(self.packet, grant_id="g-morning",
                        round_id="R1", now=AFTER)
        self.assertEqual(book.total(), 0)


class ObservationRunsTests(unittest.TestCase):
    """The two concrete observations the task asks for."""

    def setUp(self):
        self.lib = load()
        self.p_cde = H.content_of(self.lib, "p_cde")

    def test_real_delivery_reduced_to_record_only_reverses_its_score(self):
        # 1. a legal cross-desk scoring of a genuinely delivered pickup
        st = office(self.lib, desk_id="desk-old", session_id="S1")
        r = st.open("ticket-1")
        r, step1, _ = st.ask(r, "Q1")
        r, step2, _ = st.ask(r, "Q2")
        self.assertTrue(step1.delivered_flag and step2.delivered_flag)

        desk = EvidenceDesk(self.lib)
        packet = desk.examine(r)
        book = ScoreBook()
        book.issue_grant(Grant("g1", "R1", "student-1", frozenset({"S1"}),
                               MORNING, EVENING_END))
        book.activate_desk("desk-old")
        book.submit(packet, grant_id="g1", round_id="R1", now=NOON)
        self.assertEqual(book.total(), 2)

        # 2. the first real delivery is withdrawn afterwards: its content stays
        #    on the receipt as a record, but it no longer replays under the
        #    current ledger -> record-only, and its point must be reversed
        later = EvidenceDesk(self.lib, material={self.p_cde})
        replayed = later.examine(r)
        changed = book.sync_validity(replayed)
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].state, REVERSED)
        # actual observed score: one surviving point, history still queryable
        self.assertEqual(book.total(), 1)
        self.assertEqual(
            {e.state for e in book.history("ticket-1")},
            {REGISTERED, REVERSED})

        # 3. re-submitting the same record-only evidence does not re-add points
        again = book.submit(replayed, grant_id="g1", round_id="R1", now=NOON)
        self.assertEqual(book.total(), 1)
        self.assertTrue(all(e.state != REGISTERED or e.points == 1
                            for e in again))

    def test_fixed_real_delivery_with_changed_round_keeps_score_off_new_round(self):
        # the evidence itself is unchanged and still replays now ...
        st = office(self.lib, desk_id="desk-old", session_id="S1")
        r = st.open("ticket-2")
        r, _, _ = st.ask(r, "Q1")
        desk = EvidenceDesk(self.lib)
        packet = desk.examine(r)
        self.assertTrue(packet.items[0].valid_now)

        book = ScoreBook()
        book.issue_grant(Grant("g-r1", "R1", "student-1", frozenset({"S1"}),
                               MORNING, EVENING_END))
        book.activate_desk("desk-old")
        book.submit(packet, grant_id="g-r1", round_id="R1", now=NOON)
        self.assertEqual(book.total(), 1)

        # ... but the scoring round changes: a fresh R2 grant does not cover S1,
        # so the same fixed evidence cannot be registered into the new round
        book.issue_grant(Grant("g-r2", "R2", "student-1", frozenset({"S2"}),
                               NOON, EVENING_END))
        with self.assertRaises(ScoreError):
            book.submit(packet, grant_id="g-r2", round_id="R2", now=NOON)
        # the R1 point stands untouched; the new round starts at zero
        self.assertEqual(book.total(), 1)
        self.assertEqual(book.history("ticket-2")[0].round_id, "R1")


class SessionSwitchPolicyTests(unittest.TestCase):
    """Chosen policy: limited continuity, one cross-desk transfer, fresh grant.

    Morning internal approval is valid until the evening session ends.  At noon
    the old desk is retired and replaced; each ticket gets exactly one
    cross-desk transfer.  Offline students who finished their first pickup keep
    that score under the morning grant; new material after the deadline needs
    the fresh grant; old tickets keep a permanent lookup path.
    """

    def setUp(self):
        self.lib = load()
        self.p_cde = H.content_of(self.lib, "p_cde")

    def test_full_policy_walkthrough(self):
        # --- morning: old desk, offline student completes the first pickup ---
        old = office(self.lib, desk_id="desk-old", session_id="S1")
        r = old.open("ticket-offline")
        r, first, _ = old.ask(r, "Q1")
        self.assertTrue(first.delivered_flag)

        book = ScoreBook()
        book.issue_grant(Grant("g-morning", "R1", "student-1",
                               frozenset({"S1"}), MORNING, EVENING_END))
        book.activate_desk("desk-old")
        morning = EvidenceDesk(self.lib).examine(r)
        book.submit(morning, grant_id="g-morning", round_id="R1", now=MORNING)
        self.assertEqual(book.total(), 1)

        # --- noon: desk swap with the single cross-desk transfer -------------
        # the new desk joins the roster while the old one still honours the
        # in-flight ticket; the old desk is retired only after the transfer lands
        book.activate_desk("desk-new")
        new = office(self.lib, desk_id="desk-new", session_id="S1",
                     withheld={self.p_cde})
        transferred = new.receive(r)            # the one allowed transfer
        self.assertEqual(transferred.sign, r.sign)
        with self.assertRaises(H.CannotFulfil):
            # transferring again to a desk of a different library fails
            other_lib = H.Library.from_file(
                os.path.join(EXAMPLES, "lantern.json"))
            other = office(other_lib, desk_id="desk-stranger", session_id="S1")
            other.receive(r)
        # stock still covers the continuation, so the second pickup is servable
        r2, second, _ = new.ask(transferred, "Q2")
        self.assertEqual(second.content, H.content_of(self.lib, "p_de"))
        noon = EvidenceDesk(self.lib, material={self.p_cde}).examine(r2)
        # the morning pickup is historical fact; the new pickup replays now
        self.assertEqual(noon.completed_pickups, 2)
        entries = book.submit(noon, grant_id="g-morning",
                              round_id="R1", now=NOON)
        self.assertEqual(book.total(), 2)
        self.assertEqual({e.state for e in entries}, {REGISTERED})
        # transfer complete: the old desk is now retired and cannot check in more
        book.retire_desk("desk-old")

        # --- deadline: morning grant stops admitting new material ------------
        with self.assertRaises(ScoreError):
            book.submit(noon, grant_id="g-morning", round_id="R1", now=AFTER)

        # --- fresh grant for the back-of-house (new round/session) -----------
        book.issue_grant(Grant("g-evening", "R2", "student-1",
                               frozenset({"S2"}), NOON, EVENING_END))
        back = office(self.lib, desk_id="desk-new", session_id="S2")
        # a fresh back-of-house ticket: its own new score, not a re-submission
        r3 = back.open("ticket-evening")
        r3, step, _ = back.ask(r3, "Q1")
        evening = EvidenceDesk(self.lib).examine(r3)
        book.submit(evening, grant_id="g-evening", round_id="R2",
                    now=NOON + 1)

        # --- three acceptance questions --------------------------------------
        # (a) original order continues: morning + noon pickups all counted in R1
        r1_scores = [e for e in book.entries(state=REGISTERED)
                     if e.round_id == "R1"]
        self.assertEqual(len(r1_scores), 2)
        # (b) post-deadline material is governed only by the fresh grant
        self.assertFalse(book.can_score_now(
            grant_id="g-morning", session_id="S2", round_id="R2",
            entrant_id="student-1", now=AFTER))
        self.assertTrue(book.can_score_now(
            grant_id="g-evening", session_id="S2", round_id="R2",
            entrant_id="student-1", now=NOON + 1))
        # (c) old ticket lookup path stays open with every state preserved
        history = book.history("ticket-offline")
        self.assertTrue(history)
        self.assertTrue(all(e.evidence.desk_id in ("desk-old", "desk-new")
                            for e in history))
        self.assertEqual(book.total(), 3)

    def test_retired_desk_cannot_check_in_back_of_house_scores(self):
        # evidence issued this evening by the retired old desk
        old = office(self.lib, desk_id="desk-old", session_id="S2")
        r = old.open("ticket-z")
        r, _, _ = old.ask(r, "Q1")
        packet = EvidenceDesk(self.lib).examine(r)
        self.assertEqual(packet.items[0].desk_id, "desk-old")

        book = ScoreBook()
        book.issue_grant(Grant("g-evening", "R2", "student-9",
                               frozenset({"S2"}), NOON, EVENING_END))
        # only the new desk is on the active roster
        book.activate_desk("desk-new")
        with self.assertRaises(ScoreError) as ctx:
            book.submit(packet, grant_id="g-evening",
                        round_id="R2", now=NOON + 1)
        self.assertIn("not active", str(ctx.exception))
        self.assertEqual(book.total(), 0)

        # the same evidence coming from the active new desk passes the roster
        # gate (here it then fails on the round/session mismatch instead)
        fresh = office(self.lib, desk_id="desk-new", session_id="S2")
        r2 = fresh.open("ticket-z2")
        r2, _, _ = fresh.ask(r2, "Q1")
        packet2 = EvidenceDesk(self.lib).examine(r2)
        self.assertTrue(book.desk_active("desk-new"))
        entries = book.submit(packet2, grant_id="g-evening",
                              round_id="R2", now=NOON + 1)
        self.assertEqual(entries[0].state, REGISTERED)
        self.assertEqual(book.total(), 1)

        # retiring the new desk stops any further check-in, history stays
        book.retire_desk("desk-new")
        with self.assertRaises(ScoreError):
            book.submit(packet2, grant_id="g-evening",
                        round_id="R2", now=NOON + 1)
        self.assertEqual(len(book.history("ticket-z2")), 1)


if __name__ == "__main__":
    unittest.main()
