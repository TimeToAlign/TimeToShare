"""The content of a resolution, and the command ``timetoshare resolve``.

The strategy is the README's paragraph "The content of a resolution", in the
section "The registry: non-event rows, resolving, the registry command and
version steps". The expected values are written out from the fixture files
as an independent reader sees them (the Parquet cells as pyarrow prints them,
the manifests as their YAML text writes them).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("pyarrow")

from timetoshare import dumps  # noqa: E402
from timetoshare.cli import main  # noqa: E402
from timetoshare.tables import Resolution, resolve  # noqa: E402

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SHARED = REPOSITORY_ROOT / "fixtures" / "packages" / "0.2.0" / "shared"
BACH = "bach.tts.yaml"
TABLES = REPOSITORY_ROOT / "fixtures" / "tables" / "0.2.0"
TABLES_MANIFEST = "tables.tts.yaml"

REGISTRY_COLUMNS = [
    column["name"]
    for column in json.loads(
        (REPOSITORY_ROOT / "schema" / "0.2.0" / "tables.json").read_text("utf-8")
    )["tables"]["Registry"]["columns"]
]
"""The registry's columns as the format declares them."""


def registry_row(**cells: Any) -> dict[str, Any]:
    """A registry row: every declared column, null but those given."""
    unknown = set(cells) - set(REGISTRY_COLUMNS)
    assert not unknown, unknown
    return {column: cells.get(column) for column in REGISTRY_COLUMNS}


def non_event_row(id: str, kind: str, location: str) -> dict[str, Any]:
    return registry_row(id=id, kind=kind, location=location)


# The registry rows of the fixtures, as written (pyarrow's cells) ---------------

NOTE_1_ROW = registry_row(
    id="note_1",
    kind="Note",
    location="tables/Note/",
    timeline_id="clt_1",
    unit="quarters",
    number_type="fraction",
    start={"numerator": 0, "denominator": 1, "value": None},
    duration={"numerator": 1, "denominator": 1, "value": None},
    parse_id="parse_3",
)
PROJECTION_5_ROW = registry_row(
    id="projection_5",
    kind="Projection",
    timeline_id="clt_3",
    unit="quarters",
    number_type="fraction",
    start={"numerator": 9, "denominator": 2, "value": None},
    duration={"numerator": 1, "denominator": 2, "value": None},
    parse_id="parse_2",
    projection_of={"timeline_id": "dpt_2", "event_id": "onset_1"},
)
PARSE_1_ROW = non_event_row("parse_1", "Parse", "tables/parses.parquet")
DPT_1_ROW = non_event_row("dpt_1", "Timeline", BACH)
CLAIM_13_ROW = non_event_row("claim_13", "MatchClaim", "match_claims.parquet")
CLT_1_ROW = non_event_row("clt_1", "Timeline", TABLES_MANIFEST)

# The content expected of each -----------------------------------------------------

NOTE_1 = {
    "registry": registry_row(
        id="note_1",
        kind="Note",
        location="tables/Note/",
        timeline_id="clt_1",
        unit="quarters",
        number_type="fraction",
        start=[0, 1],
        duration=[1, 1],
        parse_id="parse_3",
    ),
    "table": {"id": "note_1", "midi_pitch": 60},
}
PROJECTION_5 = {
    "registry": registry_row(
        id="projection_5",
        kind="Projection",
        timeline_id="clt_3",
        unit="quarters",
        number_type="fraction",
        start=[9, 2],
        duration=[1, 2],
        parse_id="parse_2",
        projection_of={"timeline_id": "dpt_2", "event_id": "onset_1"},
    ),
    "table": None,
}
PARSE_1 = {
    "registry": PARSE_1_ROW,
    "table": {
        "id": "parse_1",
        "source": "bach/alignment.csv",
        "source_integrity": {
            "algorithm": "SHA-256",
            "digest": (
                "f86b71f7db4c751bc1f1a3d6913bbe195f42a4c498ad4d605281fa32f9a19dad"
            ),
        },
        "parser": "https://example.org/alignment-reader",
        "parser_version": "1.2.0",
        "parameters": '{"delimiter":","}',
        "minter": "1",
        "id_length": 8,
        "seed": None,
        "date": "2026-11-27T21:30:00Z",
    },
}
DPT_1 = {
    "registry": DPT_1_ROW,
    "element": {"id": "#dpt_1", "length": 352800, "unit": "samples"},
}
CLAIM_13 = {
    "registry": CLAIM_13_ROW,
    "table": {
        "timeline_a_id": "clt_1",
        "timeline_b_id": "dpt_1",
        "start_anchor": {
            "coordinate_a": {
                "unit": "quarters",
                "number_type": "fraction",
                "value": [10, 1],
            },
            "coordinate_b": {"unit": "samples", "number_type": "int", "value": 441000},
        },
        "end_anchor": None,
        "is_synchronous": True,
        "provenance": {
            "stated_by": None,
            "date": "2026-11-20",
            "method": "imported",
            "service": "https://example.org/aligner",
            "basis": None,
            "match": None,
            "note": None,
            "beliefs": [
                {
                    "actor": "https://orcid.org/0000-0002-1825-0097",
                    "belief": "false",
                    "date": "2026-11-21",
                    "note": "a grace note, played late",
                },
                {
                    "actor": "https://orcid.org/0000-0001-5109-3700",
                    "belief": "true",
                    "date": "2026-11-21",
                    "note": None,
                },
            ],
        },
        "certainty": 1.0,
        "event_a_id": "note_11",
        "event_a_name": "F5",
        "event_b_id": "projection_8",
        "event_b_name": None,
        "id": "claim_13",
    },
}
CLAIM_6_ANCHOR = {
    "coordinate_a": {"unit": "samples", "number_type": "int", "value": 176400},
    "coordinate_b": {"unit": "seconds", "number_type": "float", "value": 4.0},
}
CLT_1 = {
    "registry": CLT_1_ROW,
    "element": {
        "children": [
            {"id": "#clt_2", "length": [4, 1], "offset": [8, 1], "unit": "quarters"}
        ],
        "id": "#clt_1",
        "length": [16, 1],
        "unit": "quarters",
    },
}


def contents(found: list[Resolution]) -> list[dict[str, Any] | None]:
    return [resolution.content for resolution in found]


def test_an_event_with_a_pre_parsed_row() -> None:
    found = resolve(SHARED, "note_1")
    assert found == [Resolution("Note", "tables/Note/", None, NOTE_1_ROW)]
    assert contents(found) == [NOTE_1]
    through = resolve(SHARED / BACH, "note_1")
    assert through == [Resolution("Note", "tables/Note/", BACH, NOTE_1_ROW)]
    assert contents(through) == [NOTE_1]


def test_an_event_without_a_pre_parsed_row() -> None:
    found = resolve(SHARED, "projection_5")
    assert found == [Resolution("Projection", None, None, PROJECTION_5_ROW)]
    assert contents(found) == [PROJECTION_5]


def test_a_match_claim_with_its_own_provenance() -> None:
    found = resolve(TABLES / TABLES_MANIFEST, "claim_13")
    assert found == [
        Resolution("MatchClaim", "match_claims.parquet", TABLES_MANIFEST, CLAIM_13_ROW)
    ]
    assert contents(found) == [CLAIM_13]
    (float_side,) = contents(resolve(TABLES / TABLES_MANIFEST, "claim_6"))
    assert float_side is not None
    assert float_side["table"]["start_anchor"] == CLAIM_6_ANCHOR
    assert float_side["table"]["start_anchor"]["coordinate_b"]["value"].is_integer()


def test_a_parse() -> None:
    found = resolve(SHARED, "parse_1")
    assert found == [Resolution("Parse", "tables/parses.parquet", None, PARSE_1_ROW)]
    assert contents(found) == [PARSE_1]
    assert contents(resolve(SHARED / BACH, "parse_1")) == [PARSE_1]


def test_a_timeline_as_its_manifest_writes_it() -> None:
    found = resolve(SHARED, "dpt_1")
    assert found == [Resolution("Timeline", BACH, BACH, DPT_1_ROW)]
    assert contents(found) == [DPT_1]
    assert contents(resolve(SHARED / BACH, "dpt_1")) == [DPT_1]
    nested = resolve(TABLES / TABLES_MANIFEST, "clt_1")
    assert nested == [
        Resolution("Timeline", TABLES_MANIFEST, TABLES_MANIFEST, CLT_1_ROW)
    ]
    assert contents(nested) == [CLT_1]


def test_a_table_row_is_read_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    from timetoshare.tables import registry

    calls: list[tuple[Path, dict[str, Any]]] = []
    original = registry.read_table

    def recorded(path: Path, **keywords: Any) -> Any:
        calls.append((Path(path), keywords))
        return original(path, **keywords)

    monkeypatch.setattr(registry, "read_table", recorded)
    assert contents(resolve(SHARED, "note_1")) == [NOTE_1]
    assert contents(resolve(SHARED, "parse_1")) == [PARSE_1]
    assert calls == [
        (SHARED / "registry.parquet", {"type": "Registry", "ids": ["note_1"]}),
        (SHARED / "tables" / "Note", {"type": "Note", "ids": ["note_1"]}),
        (SHARED / "registry.parquet", {"type": "Registry", "ids": ["parse_1"]}),
        (SHARED / "tables" / "parses.parquet", {"type": "Parse", "ids": ["parse_1"]}),
    ]


# The command ----------------------------------------------------------------------


def run(capsys: pytest.CaptureFixture, *arguments: str) -> tuple[int, str, str]:
    status = main(["resolve", *arguments])
    out, err = capsys.readouterr()
    return status, out, err


def resolution_json(
    kind: str,
    location: str | None,
    manifest: str | None,
    row: dict[str, Any],
    content: dict[str, Any],
) -> dict[str, Any]:
    return {
        "kind": kind,
        "location": location,
        "manifest": manifest,
        "row": row,
        "content": content,
    }


@pytest.mark.parametrize(
    ("path", "id", "expected"),
    [
        (
            SHARED,
            "note_1",
            [resolution_json("Note", "tables/Note/", None, NOTE_1_ROW, NOTE_1)],
        ),
        (
            SHARED,
            "#projection_5",
            [resolution_json("Projection", None, None, PROJECTION_5_ROW, PROJECTION_5)],
        ),
        (
            TABLES / TABLES_MANIFEST,
            "claim_13",
            [
                resolution_json(
                    "MatchClaim",
                    "match_claims.parquet",
                    TABLES_MANIFEST,
                    CLAIM_13_ROW,
                    CLAIM_13,
                )
            ],
        ),
        (
            SHARED,
            "parse_1",
            [
                resolution_json(
                    "Parse", "tables/parses.parquet", None, PARSE_1_ROW, PARSE_1
                )
            ],
        ),
        (SHARED, "dpt_1", [resolution_json("Timeline", BACH, BACH, DPT_1_ROW, DPT_1)]),
    ],
)
def test_the_command_prints_every_resolution(
    capsys: pytest.CaptureFixture, path: Path, id: str, expected: list[Any]
) -> None:
    status, out, err = run(capsys, str(path), id)
    assert (status, err) == (0, "")
    assert out == dumps(expected, "json")
    assert [resolution.to_json() for resolution in resolve(path, id)] == [
        dumps(value, "json") for value in expected
    ]


def test_the_command_on_an_unknown_id(capsys: pytest.CaptureFixture) -> None:
    status, out, err = run(capsys, str(SHARED), "nothing")
    assert (status, out) == (1, "[]\n")
    assert err == f"timetoshare: nothing holds the ID 'nothing' through '{SHARED}'\n"


def test_the_command_on_a_path_that_is_neither(
    capsys: pytest.CaptureFixture, tmp_path: Path
) -> None:
    missing = tmp_path / "missing"
    status, out, err = run(capsys, str(missing), "note_1")
    assert (status, out) == (2, "")
    assert err == f"timetoshare: no package or manifest lies at '{missing}'\n"
