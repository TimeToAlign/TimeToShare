"""The derivation of AlignmentAnchors and potential MatchStamps, checked
against the fixture's expected values, written by hand (see "From
MatchClaims to anchors" in README.md), and over inline tables of claims
of two and more nodes."""

from __future__ import annotations

from fractions import Fraction
from typing import Any

import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

from timetoshare import BELIEF_STATES, DEFAULT_BELIEFS, loads  # noqa: E402
from timetoshare.tables import (  # noqa: E402
    CHUNK_SENTINEL,
    MATCH_CLAIM_SCHEMA,
    NOMATCH_SENTINEL,
    AlignmentAnchor,
    TimelineCoordinate,
    alignment_anchors,
    believed_rows,
    fixture_path,
    potential_matchstamps,
)

ACTOR = "https://orcid.org/0000-0002-1825-0097"
COMPACT_ACTOR = "orcid:0000-0002-1825-0097"
OTHER_ACTOR = "https://orcid.org/0000-0001-5109-3700"


def _table() -> Any:
    return pq.read_table(fixture_path("match_claims.parquet"))


def _cases() -> list[dict[str, Any]]:
    return loads(fixture_path("expected.yaml").read_text(encoding="utf-8"))["cases"]


def _context() -> dict[str, Any]:
    """The fixture manifest's ``@context``, under which every case reads actors."""
    manifest = loads(fixture_path("tables.tts.yaml").read_text(encoding="utf-8"))
    return manifest["@context"]


def _coordinate(entry: dict[str, Any]) -> TimelineCoordinate:
    value = entry["value"]
    exact = Fraction(*value) if isinstance(value, list) else Fraction(value)
    return TimelineCoordinate(entry["timeline_id"], exact)


EVERY_STATE_BUT_FALSE = ["true", "undecided", "unlikely"]


def _case_id(case: dict[str, Any]) -> str:
    believer = {
        None: "nobody",
        ACTOR: "actor",
        COMPACT_ACTOR: "actor-compact",
        OTHER_ACTOR: "other",
    }[case["believer"]]
    return f"{believer}-{'+'.join(case['beliefs'])}"


def test_the_expected_file_has_the_seven_filter_cases() -> None:
    assert _context()["orcid"] == "https://orcid.org/"
    assert [(case["believer"], case["beliefs"]) for case in _cases()] == [
        (None, EVERY_STATE_BUT_FALSE),
        (ACTOR, EVERY_STATE_BUT_FALSE),
        (ACTOR, ["true"]),
        (OTHER_ACTOR, ["true"]),
        (ACTOR, ["undecided"]),
        (ACTOR, ["unlikely", "false"]),
        (COMPACT_ACTOR, ["true"]),
    ]


@pytest.mark.parametrize("case", _cases(), ids=_case_id)
def test_the_anchors(case: dict[str, Any]) -> None:
    derived = alignment_anchors(
        _table(), case["believer"], case["beliefs"], context=_context()
    )
    expected = [
        (
            AlignmentAnchor(
                tuple(_coordinate(entry) for entry in anchor["coordinates"])
            ),
            tuple(anchor["match_claims"]),
        )
        for anchor in case["alignment_anchors"]
    ]
    assert list(derived.items()) == expected


@pytest.mark.parametrize("case", _cases(), ids=_case_id)
def test_the_potential_matchstamps(case: dict[str, Any]) -> None:
    table = _table()
    derived = potential_matchstamps(
        table, case["believer"], case["beliefs"], context=_context()
    )
    expected = [
        (
            tuple(_coordinate(entry) for entry in stamp["coordinates"]),
            tuple(stamp["match_claims"]),
        )
        for stamp in case["potential_matchstamps"]
    ]
    assert [(stamp.coordinates, stamp.match_claims) for stamp in derived] == expected
    anchors = alignment_anchors(
        table, case["believer"], case["beliefs"], context=_context()
    )
    for stamp in derived:
        assert stamp.alignment_anchors == tuple(
            anchor for anchor in anchors if anchor.coordinates[0] in stamp.coordinates
        )


def test_the_counts_of_the_fixture() -> None:
    table = _table()
    assert len(alignment_anchors(table)) == 19
    assert len(potential_matchstamps(table)) == 13
    coordinates = {
        coordinate
        for stamp in potential_matchstamps(table)
        for coordinate in stamp.coordinates
    }
    assert len(coordinates) == 31


def test_a_chunk_row_gives_its_anchor_like_any_other() -> None:
    table = _table()
    anchors = alignment_anchors(table)
    assert [
        (anchor.coordinates, claims)
        for anchor, claims in anchors.items()
        if {"claim_11", "claim_16"} & set(claims)
    ] == [
        (
            (
                TimelineCoordinate("clt_1", Fraction(1)),
                TimelineCoordinate("cpt_1", Fraction(1)),
            ),
            ("claim_16",),
        ),
        (
            (
                TimelineCoordinate("cpt_1", Fraction(10)),
                TimelineCoordinate("dpt_1", Fraction(441000)),
            ),
            ("claim_11",),
        ),
    ]
    joined = [
        (stamp.coordinates, stamp.match_claims)
        for stamp in potential_matchstamps(table)
        if {"claim_11", "claim_16"} & set(stamp.match_claims)
    ]
    assert joined == [
        (
            (
                TimelineCoordinate("clt_1", Fraction(1)),
                TimelineCoordinate("cpt_1", Fraction(1)),
                TimelineCoordinate("dpt_1", Fraction(44100)),
            ),
            ("claim_16", "claim_2"),
        ),
        (
            (
                TimelineCoordinate("clt_1", Fraction(10)),
                TimelineCoordinate("cpt_1", Fraction(10)),
                TimelineCoordinate("dpt_1", Fraction(441000)),
            ),
            ("claim_11", "claim_13"),
        ),
    ]


NOBODY = "https://orcid.org/0000-0000-0000-0000"
UNDECIDED_FOR_ACTOR = [1, 2, 3, 4, 6, 7, 8, 9, 11, 13, 14, 15, 16, 17, 18, 19]


@pytest.mark.parametrize(
    ("believer", "beliefs", "rows"),
    [
        (None, EVERY_STATE_BUT_FALSE, list(range(20))),
        (None, ["true"], list(range(20))),
        (None, [], list(range(20))),
        (ACTOR, EVERY_STATE_BUT_FALSE, [index for index in range(20) if index != 12]),
        (ACTOR, ["true"], [0, 10]),
        (ACTOR, ["undecided"], UNDECIDED_FOR_ACTOR),
        (ACTOR, ["unlikely"], [5]),
        (ACTOR, ["false"], [12]),
        (ACTOR, ["unlikely", "false"], [5, 12]),
        (ACTOR, [], []),
        (ACTOR, list(BELIEF_STATES), list(range(20))),
        (OTHER_ACTOR, EVERY_STATE_BUT_FALSE, list(range(20))),
        (OTHER_ACTOR, ["true"], [12, 13]),
        (OTHER_ACTOR, ["false"], []),
        (NOBODY, EVERY_STATE_BUT_FALSE, list(range(20))),
        (NOBODY, ["true"], []),
        (NOBODY, ["undecided"], list(range(20))),
    ],
)
def test_the_belief_filter(
    believer: str | None, beliefs: list[str], rows: list[int]
) -> None:
    assert believed_rows(_table(), believer, beliefs) == rows


def test_the_belief_filter_keeps_every_state_but_false_by_default() -> None:
    assert BELIEF_STATES == ("true", "undecided", "unlikely", "false")
    assert DEFAULT_BELIEFS == ("true", "undecided", "unlikely")
    table = _table()
    assert believed_rows(table, ACTOR) == believed_rows(
        table, ACTOR, EVERY_STATE_BUT_FALSE
    )
    assert believed_rows(table, ACTOR, {"undecided", "true", "unlikely"}) == [
        index for index in range(20) if index != 12
    ]


@pytest.mark.parametrize(
    ("beliefs", "message"),
    [
        (
            "true",
            "the belief filter takes a collection of states, not the string "
            "'true': write ['true']",
        ),
        (
            ["true", "not_false"],
            "'not_false' is no belief state: write 'true', 'undecided', "
            "'unlikely' or 'false'",
        ),
    ],
)
def test_the_belief_filter_refuses_what_is_no_collection_of_states(
    beliefs: Any, message: str
) -> None:
    for believer in (ACTOR, None):
        with pytest.raises(ValueError) as raised:
            believed_rows(_table(), believer, beliefs)
        assert str(raised.value) == message


def test_the_belief_filter_compares_actors_as_iris() -> None:
    table = _table()
    compact = "orcid:0000-0002-1825-0097"
    context = {"orcid": "https://orcid.org/"}
    assert believed_rows(table, compact, ["true"], context=context) == [0, 10]
    assert believed_rows(table, compact, ["false"], context=context) == [12]
    assert believed_rows(table, compact, ["true"]) == []
    assert believed_rows(table, compact, ["undecided"]) == list(range(20))
    assert [
        anchor.coordinates
        for anchor in alignment_anchors(table, compact, ["true"], context=context)
    ] == [anchor.coordinates for anchor in alignment_anchors(table, ACTOR, ["true"])]
    assert potential_matchstamps(
        table, compact, ["unlikely"], context=context
    ) == potential_matchstamps(table, ACTOR, ["unlikely"])


def test_a_row_stating_no_provenance_holds_no_belief() -> None:
    rows = _table().to_pylist()[:2]
    for row in rows:
        row["provenance"] = None
    table = pa.Table.from_pylist(rows, schema=MATCH_CLAIM_SCHEMA)
    assert believed_rows(table, ACTOR) == [0, 1]
    assert believed_rows(table, ACTOR, ["false"]) == []
    assert believed_rows(table) == [0, 1]


ORCID = {"orcid": "https://orcid.org/"}


@pytest.mark.parametrize(
    ("beliefs", "state"),
    [
        ([(COMPACT_ACTOR, "true"), (ACTOR, "false")], "false"),
        ([(ACTOR, "false"), (COMPACT_ACTOR, "true")], "false"),
        ([(COMPACT_ACTOR, "true"), (ACTOR, "unlikely")], "unlikely"),
        ([(ACTOR, "unlikely"), (COMPACT_ACTOR, "false")], "false"),
        ([(COMPACT_ACTOR, "true"), (ACTOR, "true")], "true"),
    ],
)
def test_a_believer_under_two_spellings_takes_the_most_critical_belief(
    beliefs: list[tuple[str, str]], state: str
) -> None:
    row = _table().to_pylist()[1]
    row["provenance"]["beliefs"] = [
        {"actor": actor, "belief": word, "date": "2026-11-21", "note": None}
        for actor, word in beliefs
    ]
    table = pa.Table.from_pylist([row], schema=MATCH_CLAIM_SCHEMA)
    for believer in (ACTOR, COMPACT_ACTOR):
        for kept in BELIEF_STATES:
            rows = believed_rows(table, believer, [kept], context=ORCID)
            assert rows == ([0] if kept == state else [])
    absolute = dict(beliefs)[ACTOR]
    assert believed_rows(table, ACTOR, [absolute]) == [0]
    assert [kept for kept in BELIEF_STATES if believed_rows(table, ACTOR, [kept])] == [
        absolute
    ]


def _node(
    timeline_id: str,
    event_id: str,
    start: int | None = None,
    end: int | None = None,
) -> dict[str, Any]:
    """A node whose coordinates are ints in beats."""

    def cell(value: int | None) -> dict[str, Any] | None:
        if value is None:
            return None
        return {
            "numerator": value,
            "denominator": None,
            "value": None,
            "unit": "beats",
            "number_type": "int",
        }

    return {
        "timeline_id": timeline_id,
        "event_id": event_id,
        "event_name": None,
        "start": cell(start),
        "end": cell(end),
        "parse_id": None,
    }


def _claims(*rows: tuple[str, bool, list[dict[str, Any]]]) -> Any:
    return pa.Table.from_pylist(
        [
            {
                "id": claim_id,
                "is_synchronous": synchronous,
                "nodes": nodes,
                "certainty": None,
                "provenance": None,
            }
            for claim_id, synchronous, nodes in rows
        ],
        schema=MATCH_CLAIM_SCHEMA,
    )


def _at(timeline_id: str, value: int) -> TimelineCoordinate:
    return TimelineCoordinate(timeline_id, Fraction(value))


def test_a_synchronous_claim_gives_an_anchor_per_pair_of_nodes() -> None:
    # Three nodes on three timelines: three pairs, one anchor each; the
    # same claim written as three two-node claims gives the same anchors.
    many = _claims(
        (
            "claim_1",
            True,
            [_node("a", "e1", 1), _node("b", CHUNK_SENTINEL, 2), _node("c", "e3", 3)],
        )
    )
    pairs = _claims(
        ("claim_1", True, [_node("a", "e1", 1), _node("b", CHUNK_SENTINEL, 2)]),
        ("claim_2", True, [_node("b", CHUNK_SENTINEL, 2), _node("c", "e3", 3)]),
        ("claim_3", True, [_node("a", "e1", 1), _node("c", "e3", 3)]),
    )
    expected = [
        AlignmentAnchor((_at("a", 1), _at("b", 2))),
        AlignmentAnchor((_at("a", 1), _at("c", 3))),
        AlignmentAnchor((_at("b", 2), _at("c", 3))),
    ]
    assert list(alignment_anchors(many).items()) == [
        (anchor, ("claim_1",)) for anchor in expected
    ]
    assert list(alignment_anchors(pairs)) == expected
    [stamp] = potential_matchstamps(many)
    assert stamp.coordinates == (_at("a", 1), _at("b", 2), _at("c", 3))
    assert stamp.alignment_anchors == tuple(expected)
    assert stamp.match_claims == ("claim_1",)
    assert [
        (s.coordinates, s.alignment_anchors) for s in potential_matchstamps(pairs)
    ] == [(stamp.coordinates, stamp.alignment_anchors)]


def test_an_interval_claim_gives_the_anchors_of_its_starts_and_its_ends() -> None:
    table = _claims(("claim_1", True, [_node("a", "e1", 1, 2), _node("b", "e2", 5, 7)]))
    assert list(alignment_anchors(table)) == [
        AlignmentAnchor((_at("a", 1), _at("b", 5))),
        AlignmentAnchor((_at("a", 2), _at("b", 7))),
    ]


def test_two_nodes_on_one_timeline_give_an_anchor_between_them() -> None:
    # A repeat: the timeline a holds two nodes; every pair of the three
    # nodes is an anchor, the two on a included, and all three coordinates
    # join one potential MatchStamp.
    table = _claims(
        (
            "claim_1",
            True,
            [_node("a", "e1", 1), _node("a", "e5", 9), _node("b", "e2", 4)],
        )
    )
    assert list(alignment_anchors(table).items()) == [
        (AlignmentAnchor((_at("a", 1), _at("a", 9))), ("claim_1",)),
        (AlignmentAnchor((_at("a", 1), _at("b", 4))), ("claim_1",)),
        (AlignmentAnchor((_at("a", 9), _at("b", 4))), ("claim_1",)),
    ]
    [stamp] = potential_matchstamps(table)
    assert stamp.coordinates == (_at("a", 1), _at("a", 9), _at("b", 4))
    assert len(stamp.alignment_anchors) == 3


def test_an_anchor_stated_twice_is_kept_twice() -> None:
    # Two events at one coordinate of a, and b: the pairs (a e1, b) and
    # (a e5, b) give one anchor twice, and the pair on a gives the anchor
    # of the coordinate with itself; claim_2 states the first again.
    table = _claims(
        (
            "claim_1",
            True,
            [_node("a", "e1", 1), _node("a", "e5", 1), _node("b", "e2", 4)],
        ),
        ("claim_2", True, [_node("b", "e2", 4), _node("a", "e1", 1)]),
    )
    assert list(alignment_anchors(table).items()) == [
        (AlignmentAnchor((_at("a", 1), _at("a", 1))), ("claim_1",)),
        (
            AlignmentAnchor((_at("a", 1), _at("b", 4))),
            ("claim_1", "claim_1", "claim_2"),
        ),
    ]
    [stamp] = potential_matchstamps(table)
    assert stamp.coordinates == (_at("a", 1), _at("b", 4))
    assert stamp.match_claims == ("claim_1", "claim_2")


def test_a_claim_that_is_not_synchronous_gives_no_anchor() -> None:
    table = _claims(
        ("claim_1", False, [_node("a", "e1", 1), _node("b", "e2", 4)]),
        (
            "claim_2",
            False,
            [
                _node("a", "e3"),
                _node("b", NOMATCH_SENTINEL),
                _node("c", NOMATCH_SENTINEL),
            ],
        ),
        ("claim_3", False, [_node("a", "e4"), _node("b", "e5")]),
    )
    assert alignment_anchors(table) == {}
    assert potential_matchstamps(table) == []
