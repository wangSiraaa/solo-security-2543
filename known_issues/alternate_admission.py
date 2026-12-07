"""Admission must count a truthful substitute that really supports two pickups."""
import json
from pathlib import Path

from hintdesk import Curator, Library


def play(curator, expected):
    for route in ("booklet", "office"):
        round_result = curator.run_round(route)
        assert round_result.ok, round_result.summary()
        assert [item.status for item in round_result.pickups] == expected
        assert [len(item.survivors) for item in round_result.pickups] == [3, 2]


def check_admission():
    raw = json.loads(Path("examples/chain5.json").read_text())
    ordinary = Curator(Library.from_dict(raw))
    play(ordinary, ["spent", "spent"])
    assert ordinary.admit().two_useful
    print("Control: direct pickups complete and the normal round is admitted.")

    for answer in ("d", "e"):
        key = f"eq_{answer}"
        raw["statements"].append(
            {"key": key, "kind": "eq", "var": "k", "value": answer, "text": answer}
        )
        raw["pages"][f"p_{answer}"] = {"text": answer, "give": [key]}
    raw["questions"][0]["responses"] = [
        {"when": {"k": answer}, "page": f"p_{answer}"} for answer in "abcde"
    ]
    raw["questions"][0]["alternatives"] = ["p_cde"]
    adapted = Curator(Library.from_dict(raw))
    play(adapted, ["answered", "spent"])
    assert adapted.admit().two_useful, (
        "VALID_ALTERNATE_REFUSED: two verified pickups exist when the first is substituted"
    )


if __name__ == "__main__":
    check_admission()
