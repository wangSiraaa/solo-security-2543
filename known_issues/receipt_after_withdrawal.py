"""A sheet already handed out remains true after stock changes."""
from pathlib import Path

from hintdesk import InnerOffice, Library, Station, Verifier, content_of
from hintdesk.station import OfficeRouteAdapter


def open_desk(library, withheld=()):
    office = InnerOffice(library, withheld=withheld)
    return Station(OfficeRouteAdapter(office))


def check_receipt():
    library = Library.from_file(str(Path("examples/chain5.json")))
    first = open_desk(library)
    receipt, step, _ = first.ask(first.open("desk-ticket"), "Q1")
    assert step.delivered_flag and step.content == content_of(library, "p_cde")
    second = open_desk(library)
    _, same_stock, _ = second.ask(receipt, "Q2")
    assert same_stock.delivered_flag and same_stock.content == content_of(library, "p_de")
    print("Control: the original receipt earns a real continuation in normal stock.")

    withdrawn = {content_of(library, "p_cde")}
    # Historical replay: a page really handed over stays true even though its
    # material has since been withdrawn (the default replay still models the
    # current ledger and would correctly refuse a *fresh* issue of that page).
    evidence = Verifier(library, material=withdrawn).replay(
        receipt, as_of_issue=True)
    assert len(evidence.survivors) == 3, (
        "PAST_DELIVERY_ERASED: withdrawal must not erase a page already delivered"
    )
    # And the current-ledger replay keeps its own meaning: it cannot reproduce a
    # fresh draw of the recalled content, but it does not invent survivors either.
    fresh = Verifier(library, material=withdrawn).replay(receipt)
    assert len(fresh.survivors) == 0
    third = open_desk(library, withheld=withdrawn)
    _, remaining, _ = third.ask(receipt, "Q2")
    assert remaining.delivered_flag and remaining.content == content_of(library, "p_de")


if __name__ == "__main__":
    check_receipt()
