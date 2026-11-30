"""The table types: their columns, their checks, the succession rule and the
fixture files (see "The table types" in README.md)."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

from timetoshare import (  # noqa: E402
    BELIEFS,
    FORMAT_CONTEXT,
    dumps,
    load_schema,
    loads,
    provenance_schema_path,
    with_bare_ids,
    with_file_ids,
)
from timetoshare.tables import (  # noqa: E402
    BELIEF_KEYS,
    BELIEF_TYPE,
    CHUNK_SENTINEL,
    COORDINATE_KEYS,
    COORDINATE_TYPE,
    INTEGRITY_TYPE,
    LOCATOR_TYPE,
    MATCH_CLAIM_COLUMNS,
    MATCH_CLAIM_REQUIRED,
    MATCH_CLAIM_SCHEMA,
    NODE_KEYS,
    NODE_TYPE,
    NOMATCH_SENTINEL,
    NON_EVENT_KINDS,
    NUMBER_KEYS,
    NUMBER_MEMBERS,
    NUMBER_TYPE,
    PARSE_COLUMNS,
    PARSE_OPTIONAL,
    PARSE_REQUIRED,
    PARSE_SCHEMA,
    PROVENANCE_KEYS,
    PROVENANCE_TYPE,
    REGISTRY_COLUMNS,
    REGISTRY_EVENT_REQUIRED,
    REGISTRY_REQUIRED,
    REGISTRY_SCHEMA,
    TABLES_DOCUMENT,
    AlignmentAnchor,
    TableError,
    TableProblem,
    TimelineCoordinate,
    alignment_anchors,
    check_match_claims,
    check_parses,
    check_registry,
    check_succession,
    coordinate_value,
    fixture_path,
    locator_keys,
    locator_text,
    match_claim_problems,
    number_cell,
    parse_problems,
    registry_problems,
    row_provenance,
    succession_problems,
    tables_path,
)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "emit_tables.py"
ACTOR = "https://orcid.org/0000-0002-1825-0097"


def q(numerator: int, denominator: int = 1) -> dict[str, Any]:
    """A fraction coordinate in quarters, written as given."""
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": None,
        "unit": "quarters",
        "number_type": "fraction",
    }


def smp(value: int) -> dict[str, Any]:
    """An int coordinate in samples."""
    return {
        "numerator": value,
        "denominator": None,
        "value": None,
        "unit": "samples",
        "number_type": "int",
    }


def sec(value: float) -> dict[str, Any]:
    """A float coordinate in seconds."""
    return {
        "numerator": None,
        "denominator": None,
        "value": value,
        "unit": "seconds",
        "number_type": "float",
    }


def steps(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    """A locator: its steps, each a name and a value, outermost first."""
    return [{"name": name, "value": value} for name, value in pairs]


def midi(track: int, message: int) -> list[dict[str, str]]:
    """The locator of a message of a MIDI file."""
    return steps(("track", str(track)), ("message", str(message)))


def number(cell: dict[str, Any] | None) -> dict[str, Any] | None:
    """A coordinate cell's number: the cell without its unit and number type."""
    if cell is None:
        return None
    return {key: cell[key] for key in ("numerator", "denominator", "value")}


def node(
    timeline: str,
    event_id: str,
    start: dict | None = None,
    end: dict | None = None,
    **members: Any,
) -> dict[str, Any]:
    """A MatchClaim's node: its timeline, event and coordinate cells."""
    held = {
        "timeline_id": timeline,
        "event_id": event_id,
        "event_name": None,
        "start": start,
        "end": end,
        "parse_id": None,
    }
    held.update(members)
    return held


PROVENANCE = {
    "stated_by": [ACTOR],
    "date": "2026-11-20",
    "method": "https://example.org/methods/listening",
    "service": None,
    "basis": ["https://example.org/score.mei"],
    "match": "exact",
    "note": None,
    "beliefs": [{"actor": ACTOR, "belief": "true", "date": "2026-11-20", "note": None}],
}


CHUNK = CHUNK_SENTINEL
NOMATCH = NOMATCH_SENTINEL


def claim(
    identifier: str,
    event_a: str,
    event_b: str,
    start: tuple[dict, dict] | None = None,
    end: tuple[dict, dict] | None = None,
    **members: Any,
) -> dict[str, Any]:
    """A MatchClaim of two nodes, ``event_a`` on ``clt_1`` and ``event_b`` on
    ``dpt_1``, each with its coordinate of ``start`` and ``end``."""
    row = {
        "id": identifier,
        "is_synchronous": start is not None,
        "nodes": [
            node(
                timeline,
                event_id,
                None if start is None else start[side],
                None if end is None else end[side],
            )
            for side, (timeline, event_id) in enumerate(
                (("clt_1", event_a), ("dpt_1", event_b))
            )
        ],
        "certainty": 1.0,
        "provenance": None,
    }
    row.update(members)
    return row


CLAIMS = [
    claim("claim_1", "note_1", "projection_1", (q(0), smp(0)), provenance=PROVENANCE),
    claim("claim_2", "note_2", "projection_2", (q(1), smp(44100)), (q(2), smp(88200))),
    claim("claim_3", "note_3", NOMATCH),
    claim("claim_4", "note_4", "projection_3"),
]
"""An instant claim, an interval claim, a NOMATCH and a conceptual claim."""


def event(
    identifier: str,
    start: dict,
    duration: dict | None = None,
    **members: Any,
) -> dict[str, Any]:
    """A registry's event row of a Projection on ``dpt_1`` from coordinate
    cells: the row states their unit and number type once; a Projection has
    no pre-parsed table, its ``location`` null."""
    row = {
        "id": identifier,
        "kind": "Projection",
        "location": None,
        "timeline_id": "dpt_1",
        "unit": start["unit"],
        "number_type": start["number_type"],
        "start": number(start),
        "duration": number(duration),
        "parse_id": "parse_1",
        "locator": None,
        "projection_of": None,
    }
    row.update(members)
    return row


def of(timeline: str | None, event_id: str | None) -> dict[str, Any]:
    """The event a Projection stands for."""
    return {"timeline_id": timeline, "event_id": event_id}


def non_event(identifier: str, kind: str, location: str, **members: Any) -> dict:
    """A registry's non-event row."""
    row = {key: None for key in REGISTRY_SCHEMA.names}
    row.update(id=identifier, kind=kind, location=location, **members)
    return row


EVENTS = [
    event(
        "projection_1",
        smp(0),
        locator=midi(0, 4),
        projection_of=of("clt_1", "note_1"),
    ),
    event(
        "projection_2",
        smp(44100),
        smp(44100),
        locator=midi(0, 9),
        projection_of=of("clt_1", "note_2"),
    ),
    event("projection_3", smp(132300)),
]
"""An int instant and an int interval, each of a note, and an instant
without a locator, of no event of its own (``projection_of`` null)."""

REGISTRY = [
    *EVENTS,
    non_event("clt_1", "Timeline", "manifest.yaml"),
    non_event("dpt_1", "Timeline", "manifest.yaml"),
    non_event("region_1", "Region", "manifest.yaml", timeline_id="clt_1"),
    non_event("claim_1", "MatchClaim", "match_claims.parquet"),
    non_event("parse_1", "Parse", "parses.parquet"),
]
"""The registry: the three event rows, then non-event rows of two timelines, a
region, a MatchClaim and the parse."""


PARSES = [
    {
        "id": "parse_1",
        "source": "performance.mid",
        "source_integrity": {"algorithm": "SHA-256", "digest": "00ff"},
        "parser": "https://example.org/midi-parser",
        "parser_version": "2.1.0",
        "parameters": '{"merge_tracks":false,"resolution":480}',
        "minter": "1",
        "id_length": 8,
        "seed": None,
        "date": "2026-11-27T21:30:00Z",
    },
    {
        "id": "parse_2",
        "source": None,
        "source_integrity": None,
        "parser": "https://example.org/editor",
        "parser_version": "0.9",
        "parameters": None,
        "minter": "1",
        "id_length": 8,
        "seed": "take 2",
        "date": "2026-11-27T21:31:05.250Z",
    },
]
"""A parser's run over a MIDI file, and a tool's without a source file."""

MANIFEST = with_file_ids(
    {
        "timetoshare": "0.2.0",
        "timelines": [
            {"id": "clt_1", "unit": "quarters", "length": [16, 1]},
            {"id": "dpt_1", "unit": "samples", "length": 705600},
        ],
    }
)
"""The manifest of the inline tables, as read from its file."""


def claims_table(rows: list[dict], **metadata: str) -> Any:
    table = pa.Table.from_pylist(rows, schema=MATCH_CLAIM_SCHEMA)
    return table.replace_schema_metadata(metadata or None)


def registry_table(rows: list[dict]) -> Any:
    return pa.Table.from_pylist(rows, schema=REGISTRY_SCHEMA)


def parses_table(rows: list[dict]) -> Any:
    return pa.Table.from_pylist(rows, schema=PARSE_SCHEMA)


def found(problems: list) -> list[tuple]:
    return [(problem.code, problem.row, problem.column) for problem in problems]


def changed(rows: list[dict], change: Callable[[list[dict]], None]) -> list[dict]:
    rows = copy.deepcopy(rows)
    change(rows)
    return rows


def put(*path: Any, value: Any) -> Callable[[list[dict]], None]:
    """A change setting the member at ``path`` (row index first) to ``value``."""

    def change(rows: list[dict]) -> None:
        holder: Any = rows
        for key in path[:-1]:
            holder = holder[key]
        holder[path[-1]] = value

    return change


# The columns


def test_the_match_claim_columns() -> None:
    assert MATCH_CLAIM_COLUMNS == (
        "id",
        "is_synchronous",
        "nodes",
        "certainty",
        "provenance",
    )
    assert NODE_KEYS == (
        "timeline_id",
        "event_id",
        "event_name",
        "start",
        "end",
        "parse_id",
    )
    assert MATCH_CLAIM_SCHEMA.field("nodes").type == pa.list_(NODE_TYPE)
    assert [field.name for field in NODE_TYPE] == list(NODE_KEYS)


def test_the_registry_and_parse_columns() -> None:
    assert REGISTRY_COLUMNS == (
        "id",
        "kind",
        "location",
        "timeline_id",
        "unit",
        "number_type",
        "start",
        "duration",
        "parse_id",
        "locator",
        "projection_of",
    )
    projection_of = REGISTRY_SCHEMA.field("projection_of").type
    assert [field.name for field in projection_of] == ["timeline_id", "event_id"]
    assert PARSE_COLUMNS == (
        "id",
        "source",
        "source_integrity",
        "parser",
        "parser_version",
        "parameters",
        "minter",
        "id_length",
        "seed",
        "date",
        "log",
        "log_url",
    )
    assert PARSE_OPTIONAL == ("log", "log_url")
    assert NON_EVENT_KINDS == (
        "Manifest",
        "Timeline",
        "VirtualTimeline",
        "Group",
        "MeasureMap",
        "ConversionMap",
        "Region",
        "FlowControlElement",
        "Resource",
        "FlowMap",
        "Timestamp",
        "MatchStamp",
        "AlignmentAnchor",
        "Elision",
        "MetricMap",
        "MetricReading",
        "MetricOscillator",
        "TempoMap",
        "MatchClaim",
        "Parse",
    )
    # Every kind of a manifest element is the manifest schema's name of it.
    definitions = load_schema()["$defs"]
    elements = NON_EVENT_KINDS[:-2]
    assert [kind for kind in elements if kind not in definitions] == []


_NUMBER = pa.struct(
    [("numerator", pa.int64()), ("denominator", pa.int64()), ("value", pa.float64())]
)
_COORDINATE = pa.struct([*_NUMBER, ("unit", pa.string()), ("number_type", pa.string())])
_NODE = pa.struct(
    [
        ("timeline_id", pa.string()),
        ("event_id", pa.string()),
        ("event_name", pa.string()),
        ("start", _COORDINATE),
        ("end", _COORDINATE),
        ("parse_id", pa.string()),
    ]
)
_BELIEF = pa.struct([(key, pa.string()) for key in ("actor", "belief", "date", "note")])
_PROVENANCE = pa.struct(
    [
        ("stated_by", pa.list_(pa.string())),
        ("date", pa.string()),
        ("method", pa.string()),
        ("service", pa.string()),
        ("basis", pa.list_(pa.string())),
        ("match", pa.string()),
        ("note", pa.string()),
        ("beliefs", pa.list_(_BELIEF)),
    ]
)


def test_the_match_claim_schema_field_by_field() -> None:
    assert [
        (field.name, field.type, field.nullable) for field in MATCH_CLAIM_SCHEMA
    ] == [
        ("id", pa.string(), True),
        ("is_synchronous", pa.bool_(), True),
        ("nodes", pa.list_(_NODE), True),
        ("certainty", pa.float64(), True),
        ("provenance", _PROVENANCE, True),
    ]
    assert NODE_TYPE == _NODE


def test_the_registry_and_parse_schemas_field_by_field() -> None:
    assert [(field.name, field.type, field.nullable) for field in REGISTRY_SCHEMA] == [
        ("id", pa.string(), True),
        ("kind", pa.string(), True),
        ("location", pa.string(), True),
        ("timeline_id", pa.string(), True),
        ("unit", pa.string(), True),
        ("number_type", pa.string(), True),
        ("start", _NUMBER, True),
        ("duration", _NUMBER, True),
        ("parse_id", pa.string(), True),
        (
            "locator",
            pa.list_(pa.struct([("name", pa.string()), ("value", pa.string())])),
            True,
        ),
        (
            "projection_of",
            pa.struct([("timeline_id", pa.string()), ("event_id", pa.string())]),
            True,
        ),
    ]
    integrity = pa.struct([("algorithm", pa.string()), ("digest", pa.string())])
    assert INTEGRITY_TYPE == integrity
    assert [(field.name, field.type, field.nullable) for field in PARSE_SCHEMA] == [
        ("id", pa.string(), True),
        ("source", pa.string(), True),
        ("source_integrity", integrity, True),
        ("parser", pa.string(), True),
        ("parser_version", pa.string(), True),
        ("parameters", pa.string(), True),
        ("minter", pa.string(), True),
        ("id_length", pa.int64(), True),
        ("seed", pa.string(), True),
        ("date", pa.string(), True),
        ("log", pa.string(), True),
        ("log_url", pa.string(), True),
    ]


def test_the_column_types_are_published_as_data() -> None:
    assert tables_path() == SCRIPT.parents[1] / "schema" / "0.2.0" / TABLES_DOCUMENT
    assert TABLES_DOCUMENT == "tables.json"
    document = json.loads(tables_path().read_text(encoding="utf-8"))
    assert (
        document["$id"] == "https://timetoalign.github.io/timetoshare/0.2.0/tables.json"
    )
    assert sorted(document) == ["$id", "description", "tables", "types"]
    types = document["types"]
    assert sorted(types) == [
        "coordinate",
        "integrity",
        "locator",
        "locator_step",
        "node",
        "nodes",
        "number",
        "projection_of",
        "provenance",
    ]
    assert {
        name: sorted(set(declared) - {"description"})
        for name, declared in types.items()
    } == {
        "coordinate": ["struct"],
        "integrity": ["struct"],
        "locator": ["list"],
        "locator_step": ["struct"],
        "node": ["struct"],
        "nodes": ["list"],
        "number": ["struct"],
        "projection_of": ["struct"],
        "provenance": ["schema"],
    }
    members = {
        name: [(member["name"], member["type"]) for member in declared["struct"]]
        for name, declared in types.items()
        if "struct" in declared
    }
    assert members["number"] == [
        ("numerator", "int64"),
        ("denominator", "int64"),
        ("value", "float64"),
    ]
    assert members["coordinate"] == [
        *members["number"],
        ("unit", "string"),
        ("number_type", "string"),
    ]
    assert members["node"] == [
        ("timeline_id", "string"),
        ("event_id", "string"),
        ("event_name", "string"),
        ("start", "coordinate"),
        ("end", "coordinate"),
        ("parse_id", "string"),
    ]
    assert types["nodes"]["list"] == "node"
    assert members["projection_of"] == [
        ("timeline_id", "string"),
        ("event_id", "string"),
    ]
    assert members["integrity"] == [("algorithm", "string"), ("digest", "string")]
    assert members["locator_step"] == [("name", "string"), ("value", "string")]
    assert types["locator"]["list"] == "locator_step"
    assert LOCATOR_TYPE == pa.list_(
        pa.struct([("name", pa.string()), ("value", pa.string())])
    )
    assert types["provenance"]["schema"] == "provenance.schema.json"
    assert (tables_path().parent / "provenance.schema.json").is_file()
    tables = document["tables"]
    assert {name: table["status"] for name, table in tables.items()} == {
        "Registry": "experimental",
        "Parse": "experimental",
        "MatchClaim": "stable",
    }
    assert {name: sorted(table) for name, table in tables.items()} == {
        "Registry": ["columns", "description", "non_event_kinds", "status"],
        "Parse": ["columns", "description", "status"],
        "MatchClaim": ["columns", "description", "status"],
    }
    assert tuple(tables["Registry"]["non_event_kinds"]) == NON_EVENT_KINDS
    columns = {
        name: [(column["name"], column["type"]) for column in table["columns"]]
        for name, table in tables.items()
    }
    assert columns["MatchClaim"] == [
        ("id", "string"),
        ("is_synchronous", "bool"),
        ("nodes", "nodes"),
        ("certainty", "float64"),
        ("provenance", "provenance"),
    ]
    assert columns["Registry"] == [
        ("id", "string"),
        ("kind", "string"),
        ("location", "string"),
        ("timeline_id", "string"),
        ("unit", "string"),
        ("number_type", "string"),
        ("start", "number"),
        ("duration", "number"),
        ("parse_id", "string"),
        ("locator", "locator"),
        ("projection_of", "projection_of"),
    ]
    assert columns["Parse"] == [
        ("id", "string"),
        ("source", "string"),
        ("source_integrity", "integrity"),
        ("parser", "string"),
        ("parser_version", "string"),
        ("parameters", "string"),
        ("minter", "string"),
        ("id_length", "int64"),
        ("seed", "string"),
        ("date", "string"),
        ("log", "string"),
        ("log_url", "string"),
    ]
    optional = {
        name: [column["name"] for column in table["columns"] if "optional" in column]
        for name, table in tables.items()
    }
    assert optional == {"MatchClaim": [], "Registry": [], "Parse": ["log", "log_url"]}
    assert all(
        column["optional"] is True and column["nullable"] is True
        for column in tables["Parse"]["columns"]
        if "optional" in column
    )
    assert {
        key
        for table in tables.values()
        for column in table["columns"]
        for key in column
    } == {"name", "type", "nullable", "optional"}
    required = {
        name: [column["name"] for column in table["columns"] if not column["nullable"]]
        for name, table in tables.items()
    }
    assert required == {
        "MatchClaim": ["id", "is_synchronous", "nodes"],
        "Registry": ["id", "kind"],
        "Parse": ["id", "parser", "parser_version", "minter", "id_length", "date"],
    }
    assert MATCH_CLAIM_REQUIRED == ("id", "is_synchronous", "nodes")
    assert REGISTRY_REQUIRED == ("id", "kind")
    assert REGISTRY_EVENT_REQUIRED == (
        "timeline_id",
        "unit",
        "number_type",
        "start",
        "parse_id",
    )
    assert PARSE_REQUIRED == (
        "id",
        "parser",
        "parser_version",
        "minter",
        "id_length",
        "date",
    )
    named = {
        *(member["type"] for t in types.values() for member in t.get("struct", ())),
        *(column["type"] for table in tables.values() for column in table["columns"]),
    }
    assert sorted(named - set(types)) == ["bool", "float64", "int64", "string"]
    assert [
        pa.type_for_alias(name) for name in ("string", "bool", "int64", "float64")
    ] == [
        pa.string(),
        pa.bool_(),
        pa.int64(),
        pa.float64(),
    ]


def test_a_number_and_a_coordinate_cell() -> None:
    assert NUMBER_KEYS == ("numerator", "denominator", "value")
    assert dict(NUMBER_MEMBERS) == {
        "int": ("numerator",),
        "fraction": ("numerator", "denominator"),
        "float": ("value",),
    }
    assert [(field.name, str(field.type)) for field in NUMBER_TYPE] == [
        ("numerator", "int64"),
        ("denominator", "int64"),
        ("value", "double"),
    ]
    assert REGISTRY_SCHEMA.field("start").type == NUMBER_TYPE
    assert REGISTRY_SCHEMA.field("duration").type == NUMBER_TYPE
    assert str(REGISTRY_SCHEMA.field("unit").type) == "string"
    assert str(REGISTRY_SCHEMA.field("number_type").type) == "string"
    assert COORDINATE_KEYS == (
        "numerator",
        "denominator",
        "value",
        "unit",
        "number_type",
    )
    assert [(field.name, str(field.type)) for field in COORDINATE_TYPE] == [
        ("numerator", "int64"),
        ("denominator", "int64"),
        ("value", "double"),
        ("unit", "string"),
        ("number_type", "string"),
    ]
    assert NODE_TYPE.field("start").type == COORDINATE_TYPE
    assert NODE_TYPE.field("end").type == COORDINATE_TYPE


@pytest.mark.parametrize(
    ("value", "number_type", "members"),
    [
        (3, "int", (3, None, None)),
        (Fraction(4, 2), "int", (2, None, None)),
        (Fraction(3, 6), "fraction", (1, 2, None)),
        (2, "fraction", (2, 1, None)),
        (0.25, "float", (None, None, 0.25)),
        (2, "float", (None, None, 2.0)),
    ],
)
def test_a_number_holds_its_number_types_members_alone(
    value: Any, number_type: str, members: tuple
) -> None:
    cell = number_cell(value, number_type)
    assert cell == dict(zip(NUMBER_KEYS, members, strict=True))
    assert type(cell["value"]) is (float if number_type == "float" else type(None))
    assert coordinate_value(cell, number_type) == Fraction(value)


@pytest.mark.parametrize(
    ("value", "number_type", "message"),
    [
        (0.5, "int", "an int number is exact, not 0.5"),
        (0.5, "fraction", "a fraction number is exact, not 0.5"),
        (Fraction(1, 2), "int", "an int number is an integer, not Fraction(1, 2)"),
        (True, "int", "an int number is exact, not True"),
        (
            Fraction(1, 2),
            "float",
            "a float number is a finite float, not Fraction(1, 2)",
        ),
        (float("nan"), "float", "a float number is a finite float, not nan"),
        (
            2**53 + 1,
            "float",
            "a float number is a finite float, not 9007199254740993",
        ),
        (2**1024, "float", f"a float number is a finite float, not {2**1024}"),
        (
            2**70,
            "int",
            "an int number is written in 64-bit integers, not 1180591620717411303424",
        ),
        (
            Fraction(1, 2**64),
            "fraction",
            "a fraction number is written in 64-bit integers, "
            "not Fraction(1, 18446744073709551616)",
        ),
        (1, "decimal", "'decimal' is no number type"),
    ],
)
def test_a_number_of_another_type_is_refused(
    value: Any, number_type: str, message: str
) -> None:
    with pytest.raises(ValueError) as raised:
        number_cell(value, number_type)
    assert str(raised.value) == message


def test_the_provenance_and_belief_keys() -> None:
    assert PROVENANCE_KEYS == (
        "stated_by",
        "date",
        "method",
        "service",
        "basis",
        "match",
        "note",
        "beliefs",
    )
    assert BELIEF_KEYS == ("actor", "belief", "date", "note")
    assert BELIEFS == ("true", "false", "unlikely")
    schema = json.loads(provenance_schema_path().read_text(encoding="utf-8"))
    assert tuple(schema["properties"]) == PROVENANCE_KEYS
    assert tuple(schema["$defs"]["Belief"]["properties"]) == BELIEF_KEYS
    assert schema["$defs"]["Belief"]["properties"]["belief"]["enum"] == list(BELIEFS)
    assert MATCH_CLAIM_SCHEMA.field("provenance").type == PROVENANCE_TYPE
    assert [(field.name, str(field.type)) for field in BELIEF_TYPE] == [
        ("actor", "string"),
        ("belief", "string"),
        ("date", "string"),
        ("note", "string"),
    ]
    assert [(field.name, str(field.type)) for field in PROVENANCE_TYPE] == [
        ("stated_by", "list<item: string>"),
        ("date", "string"),
        ("method", "string"),
        ("service", "string"),
        ("basis", "list<item: string>"),
        ("match", "string"),
        ("note", "string"),
        ("beliefs", f"list<item: {BELIEF_TYPE}>"),
    ]


@pytest.mark.parametrize(
    ("cell", "value"),
    [
        (q(15, 2), Fraction(15, 2)),
        (q(2, 6), Fraction(1, 3)),
        (smp(441000), Fraction(441000)),
        (sec(0.1), Fraction(3602879701896397, 36028797018963968)),
    ],
)
def test_a_coordinate_value_is_read_from_its_number_type(
    cell: dict, value: Fraction
) -> None:
    assert coordinate_value(cell) == value
    assert coordinate_value(number(cell), cell["number_type"]) == value


# The MatchClaim table


def test_the_valid_table_has_no_problem_with_or_without_its_manifest() -> None:
    table = claims_table(CLAIMS)
    assert match_claim_problems(table) == []
    assert match_claim_problems(table, MANIFEST) == []
    check_match_claims(table, MANIFEST)


def test_a_parquet_round_trip_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "match_claims.parquet"
    pq.write_table(claims_table(CLAIMS), path)
    read = pq.read_table(path)
    assert match_claim_problems(read, MANIFEST) == []
    assert read.to_pylist() == CLAIMS


def test_a_column_the_type_does_not_declare_is_kept() -> None:
    table = claims_table(CLAIMS).append_column(
        "comment", pa.array(["x", None, None, None])
    )
    assert match_claim_problems(table, MANIFEST) == []


def test_a_missing_column() -> None:
    table = claims_table(CLAIMS).drop_columns(["certainty"])
    assert found(match_claim_problems(table)) == [
        ("schema_violation", None, ("certainty",))
    ]
    with pytest.raises(TableError, match="^the table has no column 'certainty'$"):
        check_match_claims(table)


def test_a_column_of_another_type() -> None:
    table = claims_table(CLAIMS)
    index = table.column_names.index("is_synchronous")
    table = table.set_column(index, "is_synchronous", pa.array(["yes"] * 4))
    with pytest.raises(TableError) as error:
        check_match_claims(table)
    assert error.value.problem.code == "schema_violation"
    assert error.value.problem.column == ("is_synchronous",)
    assert str(error.value) == "the column 'is_synchronous' is string, not bool"


def test_a_locator_of_text_is_another_type() -> None:
    table = registry_table(REGISTRY)
    index = table.column_names.index("locator")
    text = ["track 0 message 4" if i == 0 else None for i in range(len(table))]
    table = table.set_column(index, "locator", pa.array(text, pa.string()))
    assert found(registry_problems(table)) == [("schema_violation", None, ("locator",))]
    with pytest.raises(TableError) as error:
        check_registry(table)
    assert str(error.value) == (
        "the column 'locator' is string, not "
        "list<item: struct<name: string, value: string>>"
    )


def _steps(*pairs: tuple[str | None, str | None] | None) -> list[Any]:
    """A locator of *pairs*, each a ``(name, value)`` step or None."""
    return [
        None if pair is None else {"name": pair[0], "value": pair[1]} for pair in pairs
    ]


def test_a_locator_s_key_is_written_out_from_the_rule() -> None:
    locators = pa.array(
        [
            _steps(("row", "3")),
            _steps(("ab", "c")),
            _steps(("a", "bc")),
            [],
            None,
            _steps(None),
            _steps(("row", None)),
        ],
        LOCATOR_TYPE,
    )
    assert locator_keys(locators).to_pylist() == [
        "3:row1:3",
        "2:ab1:c",
        "1:a2:bc",
        "",
        None,
        "~",
        "3:row-",
    ]
    chunked = pa.chunked_array([locators.slice(0, 2), locators.slice(2)])
    assert locator_keys(chunked).to_pylist() == locator_keys(locators).to_pylist()
    assert locator_keys(pa.nulls(2)).to_pylist() == [None, None]
    with pytest.raises(TypeError, match="a locator is a list of steps"):
        locator_keys(pa.array(["row=3"]))


def test_a_locator_s_text() -> None:
    assert locator_text(_steps(("row", "3"), ("key", "n12"))) == "row=3, key=n12"
    assert locator_text(None) == "-"
    assert locator_text(_steps(("row", "3"), None)) == "row=3, -"


def test_a_node_without_its_parse_is_another_type() -> None:
    held = pa.list_(
        pa.struct(
            [
                pa.field("timeline_id", pa.string()),
                pa.field("event_id", pa.string()),
                pa.field("event_name", pa.string()),
                pa.field("start", COORDINATE_TYPE),
                pa.field("end", COORDINATE_TYPE),
            ]
        )
    )
    rows = [
        [
            {k: v for k, v in held_node.items() if k != "parse_id"}
            for held_node in row["nodes"]
        ]
        for row in CLAIMS
    ]
    table = claims_table(CLAIMS)
    index = table.column_names.index("nodes")
    table = table.set_column(index, "nodes", pa.array(rows, type=held))
    assert found(match_claim_problems(table)) == [
        ("schema_violation", None, ("nodes",))
    ]
    with pytest.raises(TableError) as error:
        check_match_claims(table)
    assert str(error.value) == (
        f"the column 'nodes' is {held}, not {MATCH_CLAIM_SCHEMA.field('nodes').type}"
    )


def _event_nulls(rows: list[dict]) -> None:
    for held in rows[3]["nodes"]:
        held["event_id"] = None


def _one_node(rows: list[dict]) -> None:
    del rows[3]["nodes"][1]


def _second_nomatch(rows: list[dict]) -> None:
    rows[2]["nodes"].append(node("dpt_1", NOMATCH))


def _nomatch_first(name: str | None = None, **members: Any) -> Callable:
    def change(rows: list[dict]) -> None:
        rows[2]["nodes"][0].update(event_id=NOMATCH, event_name=name, **members)
        rows[2]["nodes"][1]["event_id"] = "projection_3"

    return change


def _repeated(rows: list[dict]) -> None:
    rows[1]["nodes"].append(copy.deepcopy(rows[1]["nodes"][0]))


def _nodes_of(row: int, **members: Any) -> Callable[[list[dict]], None]:
    """A change setting ``members`` on every node of a row."""

    def change(rows: list[dict]) -> None:
        for held in rows[row]["nodes"]:
            held.update(members)

    return change


CLAIM_CASES = [
    (
        "id_null",
        put(1, "id", value=None),
        [("schema_violation", 1, ("id",))],
        "'id' is null",
    ),
    (
        "flag_null",
        put(0, "is_synchronous", value=None),
        [("schema_violation", 0, ("is_synchronous",))],
        "'is_synchronous' is null",
    ),
    (
        "nodes_null",
        put(0, "nodes", value=None),
        [("schema_violation", 0, ("nodes",))],
        "'nodes' is null",
    ),
    (
        "node_null",
        put(3, "nodes", 1, value=None),
        [("schema_violation", 3, ("nodes", 1))],
        "'nodes[1]' is null",
    ),
    (
        "id_empty",
        put(0, "id", value=""),
        [("invalid_id", 0, ("id",))],
        "the ID is empty",
    ),
    (
        "id_control",
        put(0, "id", value="claim\x01"),
        [("invalid_id", 0, ("id",))],
        "the ID 'claim\\x01' holds a control character",
    ),
    (
        "id_twice",
        put(1, "id", value="claim_1"),
        [("duplicate_id", 1, ("id",))],
        "the ID 'claim_1' is given twice",
    ),
    (
        "id_nomatch_sentinel",
        put(1, "id", value=NOMATCH),
        [("invalid_id", 1, ("id",))],
        "'NOMATCH_SENTINEL' is reserved for a sentinel",
    ),
    (
        "id_chunk_sentinel",
        put(0, "id", value=CHUNK),
        [("invalid_id", 0, ("id",))],
        "'CHUNK_SENTINEL' is reserved for a sentinel",
    ),
    (
        "event_id_null",
        put(2, "nodes", 1, "event_id", value=None),
        [("schema_violation", 2, ("nodes", 1, "event_id"))],
        "'nodes[1].event_id' is null",
    ),
    (
        "event_ids_null",
        _event_nulls,
        [
            ("schema_violation", 3, ("nodes", 0, "event_id")),
            ("schema_violation", 3, ("nodes", 1, "event_id")),
        ],
        "'nodes[0].event_id' is null",
    ),
    (
        "timeline_id_null",
        put(3, "nodes", 0, "timeline_id", value=None),
        [("schema_violation", 3, ("nodes", 0, "timeline_id"))],
        "'nodes[0].timeline_id' is null",
    ),
    (
        "event_id_empty",
        put(3, "nodes", 1, "event_id", value=""),
        [("invalid_id", 3, ("nodes", 1, "event_id"))],
        "the event ID is empty",
    ),
    (
        "one_node",
        _one_node,
        [("claim_nodes", 3, ("nodes",))],
        "a MatchClaim has at least two nodes, this one 1",
    ),
    (
        "no_nodes",
        put(3, "nodes", value=[]),
        [("claim_nodes", 3, ("nodes",))],
        "a MatchClaim has at least two nodes, this one 0",
    ),
    (
        "unit_unknown",
        put(0, "nodes", 0, "start", "unit", value="parsecs"),
        [("invalid_coordinate", 0, ("nodes", 0, "start"))],
        "'parsecs' is no unit",
    ),
    (
        "number_type_unknown",
        put(0, "nodes", 1, "start", "number_type", value="decimal"),
        [("invalid_coordinate", 0, ("nodes", 1, "start"))],
        "'decimal' is no number type",
    ),
    (
        "discrete_unit_float",
        put(0, "nodes", 1, "start", value={**sec(0.0), "unit": "samples"}),
        [("invalid_coordinate", 0, ("nodes", 1, "start"))],
        "'samples' admits no number type 'float'",
    ),
    (
        "continuous_unit_int",
        put(1, "nodes", 0, "end", value={**smp(2), "unit": "quarters"}),
        [("invalid_coordinate", 1, ("nodes", 0, "end"))],
        "'quarters' admits no number type 'int'",
    ),
    (
        "numerator_missing",
        put(1, "nodes", 0, "end", "numerator", value=None),
        [("invalid_coordinate", 1, ("nodes", 0, "end"))],
        "a fraction coordinate has no numerator",
    ),
    (
        "denominator_missing",
        put(1, "nodes", 0, "start", "denominator", value=None),
        [("invalid_coordinate", 1, ("nodes", 0, "start"))],
        "a fraction coordinate has no denominator",
    ),
    (
        "value_missing",
        put(0, "nodes", 1, "start", value={**sec(0.0), "value": None}),
        [("invalid_coordinate", 0, ("nodes", 1, "start"))],
        "a float coordinate has no value",
    ),
    (
        "denominator_zero",
        put(1, "nodes", 0, "start", "denominator", value=0),
        [("invalid_coordinate", 1, ("nodes", 0, "start"))],
        "the coordinate's denominator 0 is below 1",
    ),
    (
        "cell_unit_null",
        put(0, "nodes", 0, "start", "unit", value=None),
        [("invalid_coordinate", 0, ("nodes", 0, "start"))],
        "the coordinate has no unit",
    ),
    (
        "cell_number_type_null",
        put(0, "nodes", 1, "start", "number_type", value=None),
        [("invalid_coordinate", 0, ("nodes", 1, "start"))],
        "the coordinate has no number_type",
    ),
    (
        "int_denominator",
        put(1, "nodes", 1, "start", "denominator", value=1),
        [("invalid_coordinate", 1, ("nodes", 1, "start"))],
        "an int coordinate holds its numerator alone, not a denominator",
    ),
    (
        "int_mirror",
        put(1, "nodes", 1, "start", "value", value=44100.0),
        [("invalid_coordinate", 1, ("nodes", 1, "start"))],
        "an int coordinate holds its numerator alone, not a value",
    ),
    (
        "fraction_mirror",
        put(0, "nodes", 0, "start", "value", value=0.0),
        [("invalid_coordinate", 0, ("nodes", 0, "start"))],
        "a fraction coordinate holds its numerator and denominator alone, not a value",
    ),
    (
        "float_mirror",
        put(0, "nodes", 1, "start", value={**sec(0.5), "numerator": 1}),
        [("invalid_coordinate", 0, ("nodes", 1, "start"))],
        "a float coordinate holds its value alone, not a numerator",
    ),
    (
        "not_finite",
        put(0, "nodes", 1, "start", value=sec(float("inf"))),
        [("invalid_coordinate", 0, ("nodes", 1, "start"))],
        "the coordinate's value inf is not finite",
    ),
    (
        "nomatch_synchronous",
        put(2, "is_synchronous", value=True),
        [
            ("claim_anchors", 2, ("nodes", 0, "start")),
            ("claim_events", 2, ("nodes", 1, "event_id")),
            ("claim_anchors", 2, ("nodes", 1, "start")),
        ],
        "a node of a synchronous MatchClaim has a start",
    ),
    (
        "nomatch_synchronous_anchored",
        put(0, "nodes", 0, "event_id", value=NOMATCH),
        [("claim_events", 0, ("nodes", 0, "event_id"))],
        "NOMATCH_SENTINEL stands only on a MatchClaim that is not synchronous",
    ),
    (
        "nomatch_both",
        put(2, "nodes", 0, "event_id", value=NOMATCH),
        [("claim_events", 2, ("nodes",))],
        "a NOMATCH MatchClaim names an event on one of its nodes",
    ),
    (
        "nomatch_both_synchronous",
        _nodes_of(0, event_id=NOMATCH),
        [
            ("claim_events", 0, ("nodes", 0, "event_id")),
            ("claim_events", 0, ("nodes", 1, "event_id")),
        ],
        "NOMATCH_SENTINEL stands only on a MatchClaim that is not synchronous",
    ),
    (
        "nomatch_twice_on_a_timeline",
        _second_nomatch,
        [
            ("claim_events", 2, ("nodes", 2, "event_id")),
            ("claim_nodes", 2, ("nodes", 2)),
        ],
        "a second NOMATCH node on the timeline 'dpt_1'",
    ),
    (
        "nomatch_node_named",
        put(2, "nodes", 1, "event_name", value="E4"),
        [("claim_events", 2, ("nodes", 1, "event_name"))],
        "a NOMATCH node has no name",
    ),
    (
        "nomatch_first_named",
        _nomatch_first(""),
        [("claim_events", 2, ("nodes", 0, "event_name"))],
        "a NOMATCH node has no name",
    ),
    (
        "nomatch_start",
        put(2, "nodes", 1, "start", value=smp(132300)),
        [("claim_anchors", 2, ("nodes", 1, "start"))],
        "a NOMATCH node has no coordinates",
    ),
    (
        "nomatch_end",
        _nomatch_first(end=q(2)),
        [
            ("claim_anchors", 2, ("nodes", 0, "end")),
            ("claim_anchors", 2, ("nodes", 0, "end")),
        ],
        "a NOMATCH node has no coordinates",
    ),
    (
        "not_synchronous_end_without_start",
        put(3, "nodes", 1, "end", value=smp(132300)),
        [("claim_anchors", 3, ("nodes", 1, "end"))],
        "an end needs a start",
    ),
    (
        "synchronous_without_start",
        put(0, "nodes", 1, "start", value=None),
        [("claim_anchors", 0, ("nodes", 1, "start"))],
        "a node of a synchronous MatchClaim has a start",
    ),
    (
        "chunk_without_start",
        _nodes_of(0, event_id=CHUNK, start=None),
        [
            ("claim_anchors", 0, ("nodes", 0, "start")),
            ("claim_anchors", 0, ("nodes", 1, "start")),
        ],
        "the CHUNK node nodes[0] has no start",
    ),
    (
        "chunk_without_start_beside_an_event",
        lambda rows: rows[0]["nodes"][1].update(event_id=CHUNK, start=None),
        [("claim_anchors", 0, ("nodes", 1, "start"))],
        "the CHUNK node nodes[1] has no start",
    ),
    (
        "end_without_start",
        put(1, "nodes", 0, "start", value=None),
        [
            ("claim_anchors", 1, ("nodes", 0, "start")),
            ("claim_anchors", 1, ("nodes", 0, "end")),
        ],
        "a node of a synchronous MatchClaim has a start",
    ),
    (
        "end_on_some_nodes",
        put(1, "nodes", 0, "end", value=None),
        [("claim_anchors", 1, ("nodes", 0, "end"))],
        "the nodes of a synchronous MatchClaim have an end all or none",
    ),
    (
        "identical_nodes",
        _repeated,
        [("claim_nodes", 1, ("nodes", 2))],
        "the node repeats nodes[0]",
    ),
    (
        "identical_nodes_respelled",
        lambda rows: rows[1]["nodes"].append(node("clt_1", "note_2", q(2, 2), q(4, 2))),
        [("claim_nodes", 1, ("nodes", 2))],
        "the node repeats nodes[0]",
    ),
    (
        "certainty",
        put(1, "certainty", value=1.5),
        [("invalid_certainty", 1, ("certainty",))],
        "the certainty 1.5 lies outside [0, 1]",
    ),
    (
        "two_axes",
        put(1, "nodes", 1, "end", value=sec(2.0)),
        [("axis_mismatch", 1, ("nodes", 1, "end"))],
        "the timeline 'dpt_1' has coordinates in samples (int) and in seconds (float)",
    ),
]


def _provenance_case(name: str, path: tuple, value: Any, message: str) -> tuple:
    return (
        f"provenance_{name}",
        put(0, "provenance", *path, value=value),
        [("invalid_provenance", 0, ("provenance",))],
        message,
    )


PROVENANCE_CASES = [
    _provenance_case(
        "stated_by_empty",
        ("stated_by",),
        [],
        "the provenance #/stated_by: [] should be non-empty",
    ),
    _provenance_case(
        "basis_twice",
        ("basis",),
        ["https://example.org/a", "https://example.org/a"],
        "the provenance #/basis: ['https://example.org/a', 'https://example.org/a'] "
        "has non-unique elements",
    ),
    _provenance_case(
        "date",
        ("date",),
        "20.11.2026",
        "the provenance #/date: '20.11.2026' does not match "
        "'^[0-9]{4}-[0-9]{2}-[0-9]{2}$'",
    ),
    _provenance_case(
        "date_impossible",
        ("date",),
        "2026-02-30",
        "the provenance #/date: '2026-02-30' is no Gregorian calendar date "
        "written YYYY-MM-DD",
    ),
    _provenance_case(
        "method",
        ("method",),
        "by ear",
        "the provenance #/method: 'by ear' is not one of "
        "['manual', 'reconciled', 'imported', 'inferred']",
    ),
    _provenance_case(
        "match",
        ("match",),
        "same",
        "the provenance #/match: 'same' is not one of "
        "['exact', 'close', 'broad', 'narrow', 'related']",
    ),
    _provenance_case(
        "belief_word",
        ("beliefs", 0, "belief"),
        "maybe",
        "the provenance #/beliefs/0/belief: 'maybe' is not one of "
        "['true', 'false', 'unlikely']",
    ),
    _provenance_case(
        "belief_date",
        ("beliefs", 0, "date"),
        None,
        "the provenance #/beliefs/0: 'date' is a required property",
    ),
    _provenance_case(
        "belief_date_impossible",
        ("beliefs", 0, "date"),
        "2026-02-30",
        "the provenance #/beliefs/0/date: '2026-02-30' is no Gregorian calendar "
        "date written YYYY-MM-DD",
    ),
    _provenance_case(
        "belief_actor",
        ("beliefs", 0, "actor"),
        None,
        "the provenance #/beliefs/0: 'actor' is a required property",
    ),
    _provenance_case(
        "two_beliefs",
        ("beliefs",),
        [
            {"actor": ACTOR, "belief": "true", "date": "2026-11-20", "note": None},
            {"actor": ACTOR, "belief": "false", "date": "2026-11-21", "note": None},
        ],
        f"the provenance #/beliefs/1/actor: '{ACTOR}' already holds belief 0 of "
        "this entry; an actor holds one belief",
    ),
]


def _third_node(rows: list[dict]) -> None:
    rows[0]["nodes"].append(node("dpt_1", CHUNK, smp(0)))


def _conceptual_coordinates(rows: list[dict]) -> None:
    rows[3]["nodes"][0]["start"] = q(3)
    rows[3]["nodes"][1]["start"] = smp(132300)


def _chunk_not_synchronous(rows: list[dict]) -> None:
    rows[3]["nodes"][1].update(event_id=CHUNK, start=smp(132300))


def _repeat_on_a_timeline(rows: list[dict]) -> None:
    rows[1]["nodes"].append(node("clt_1", "note_5", q(1), q(3, 2)))


ADMITTED_CASES = [
    ("chunk_a_instant", put(0, "nodes", 0, "event_id", value=CHUNK)),
    ("chunk_b_instant", put(0, "nodes", 1, "event_id", value=CHUNK)),
    ("chunk_both_instant", _nodes_of(0, event_id=CHUNK)),
    ("chunk_a_interval", put(1, "nodes", 0, "event_id", value=CHUNK)),
    ("chunk_b_interval", put(1, "nodes", 1, "event_id", value=CHUNK)),
    ("chunk_both_interval", _nodes_of(1, event_id=CHUNK)),
    (
        "chunk_a_named",
        _nodes_of(0, event_id=CHUNK, event_name="downbeat 3"),
    ),
    ("chunk_both_named_interval", _nodes_of(1, event_id=CHUNK, event_name="")),
    ("chunk_not_synchronous", _chunk_not_synchronous),
    ("nomatch_a", _nomatch_first()),
    ("three_nodes", _third_node),
    ("repeat_synchronous", _repeat_on_a_timeline),
    ("repeat_conceptual", put(3, "nodes", 1, "timeline_id", value="clt_1")),
    ("not_synchronous_coordinates", _conceptual_coordinates),
    ("not_synchronous_one_coordinate", put(3, "nodes", 0, "start", value=q(3))),
    ("node_parse", put(3, "nodes", 1, "parse_id", value="parse_1")),
]
"""Rows the format admits, each one change of the inline table: CHUNK on
either node and on both of a synchronous instant and interval, a CHUNK node
with a name (the empty name too), a CHUNK node with its start on a claim
that is not synchronous, a NOMATCH on the first node (the inline
table's NOMATCH stands on the second), a third node, two nodes on one
timeline (a repeat) of a synchronous and of a conceptual claim, coordinates
on the event nodes of a claim that is not synchronous, and a node's parse."""


def test_the_sentinels() -> None:
    assert NOMATCH_SENTINEL == "NOMATCH_SENTINEL"
    assert CHUNK_SENTINEL == "CHUNK_SENTINEL"


@pytest.mark.parametrize(
    "change", [case[1] for case in ADMITTED_CASES], ids=[c[0] for c in ADMITTED_CASES]
)
@pytest.mark.parametrize("manifest", [None, MANIFEST], ids=["alone", "manifest"])
def test_each_admitted_row(change: Callable[[list[dict]], None], manifest: Any) -> None:
    table = claims_table(changed(CLAIMS, change))
    assert match_claim_problems(table, manifest) == []
    check_match_claims(table, manifest)


@pytest.mark.parametrize(
    ("change", "expected", "message"),
    [case[1:] for case in CLAIM_CASES + PROVENANCE_CASES],
    ids=[case[0] for case in CLAIM_CASES + PROVENANCE_CASES],
)
def test_each_claim_rule(
    change: Callable[[list[dict]], None], expected: list[tuple], message: str
) -> None:
    table = claims_table(changed(CLAIMS, change))
    assert found(match_claim_problems(table)) == expected
    with pytest.raises(TableError) as error:
        check_match_claims(table)
    assert str(error.value) == message


def test_a_chunk_node_without_a_start_on_a_claim_that_is_not_synchronous() -> None:
    """A CHUNK node states a position: it stands on a claim that is not
    synchronous (``chunk_not_synchronous`` above), but without a start it
    is refused there too, its one problem."""
    table = claims_table(changed(CLAIMS, put(3, "nodes", 1, "event_id", value=CHUNK)))
    assert found(match_claim_problems(table, MANIFEST)) == [
        ("claim_anchors", 3, ("nodes", 1, "start"))
    ]
    assert [problem.message for problem in match_claim_problems(table)] == [
        "the CHUNK node nodes[1] has no start"
    ]


def _every_cell_of(
    rows: list[dict], timeline: str, cell: Callable[[dict], dict]
) -> None:
    for row in rows:
        for held in row["nodes"]:
            for key in ("start", "end"):
                if held["timeline_id"] == timeline and held[key] is not None:
                    held[key] = cell(held[key])


@pytest.mark.parametrize(
    ("cell", "value"),
    [(q(2, 2), Fraction(1)), (q(0, 4), Fraction(0))],
    ids=["unreduced", "unreduced_zero"],
)
def test_an_unreduced_fraction_is_read_as_its_value(
    cell: dict, value: Fraction
) -> None:
    table = claims_table(changed(CLAIMS, put(1, "nodes", 0, "start", value=cell)))
    assert match_claim_problems(table) == []
    assert match_claim_problems(table, MANIFEST) == []
    check_match_claims(table, MANIFEST)
    read = table.column("nodes")[1].as_py()[0]["start"]
    assert coordinate_value(read) == value


def test_an_unreduced_anchor_is_the_reduced_one() -> None:
    reduced = claims_table(CLAIMS)
    unreduced = claims_table(
        changed(CLAIMS, put(1, "nodes", 0, "start", value=q(2, 2)))
    )
    anchors = alignment_anchors(unreduced)
    assert anchors == alignment_anchors(reduced)
    assert anchors[
        AlignmentAnchor(
            (
                TimelineCoordinate("clt_1", Fraction(1)),
                TimelineCoordinate("dpt_1", Fraction(44100)),
            )
        )
    ] == ("claim_2",)


def test_seconds_on_a_samples_timeline_are_refused_only_against_the_manifest() -> None:
    table = claims_table(
        changed(
            CLAIMS,
            lambda rows: _every_cell_of(
                rows, "dpt_1", lambda c: sec(c["numerator"] / 44100)
            ),
        )
    )
    assert match_claim_problems(table) == []
    assert found(match_claim_problems(table, MANIFEST)) == [
        ("axis_mismatch", 0, ("nodes", 1, "start")),
        ("axis_mismatch", 1, ("nodes", 1, "start")),
        ("axis_mismatch", 1, ("nodes", 1, "end")),
    ]
    with pytest.raises(TableError) as error:
        check_match_claims(table, MANIFEST)
    assert str(error.value) == (
        "a coordinate in seconds (float) on the timeline 'dpt_1' in samples (int)"
    )


def test_a_float_on_a_fraction_axis_is_refused_only_against_the_manifest() -> None:
    table = claims_table(
        changed(
            CLAIMS,
            lambda rows: _every_cell_of(
                rows,
                "clt_1",
                lambda c: {
                    **sec(c["numerator"] / c["denominator"]),
                    "unit": "quarters",
                },
            ),
        )
    )
    assert match_claim_problems(table) == []
    assert found(match_claim_problems(table, MANIFEST)) == [
        ("axis_mismatch", 0, ("nodes", 0, "start")),
        ("axis_mismatch", 1, ("nodes", 0, "start")),
        ("axis_mismatch", 1, ("nodes", 0, "end")),
    ]


COMPACT_ACTOR = "orcid:0000-0002-1825-0097"
"""``ACTOR`` as a compact IRI under ``CONTEXT_MANIFEST``'s ``@context``."""

CONTEXT_MANIFEST = {
    **MANIFEST,
    "@context": {**FORMAT_CONTEXT, "orcid": "https://orcid.org/"},
}
"""``MANIFEST`` with a context declaring the prefix ``orcid``."""

TWO_SPELLINGS = [
    {"actor": COMPACT_ACTOR, "belief": "true", "date": "2026-11-20", "note": None},
    {"actor": ACTOR, "belief": "false", "date": "2026-11-21", "note": None},
]
"""Two beliefs of one actor, written compactly and absolutely."""


def test_one_actor_under_two_spellings_is_refused_against_the_manifest() -> None:
    table = claims_table(
        changed(CLAIMS, put(0, "provenance", "beliefs", value=TWO_SPELLINGS))
    )
    assert match_claim_problems(table) == []
    assert match_claim_problems(table, MANIFEST) == []
    assert found(match_claim_problems(table, CONTEXT_MANIFEST)) == [
        ("invalid_provenance", 0, ("provenance",))
    ]
    with pytest.raises(TableError) as error:
        check_match_claims(table, CONTEXT_MANIFEST)
    assert str(error.value) == (
        f"the provenance #/beliefs/1/actor: '{ACTOR}' already holds belief 0 of "
        "this entry; an actor holds one belief"
    )


def test_a_number_type_the_unit_does_not_admit_needs_no_manifest() -> None:
    claims = claims_table(
        changed(
            CLAIMS,
            put(0, "nodes", 1, "start", value={**sec(0.0), "unit": "samples"}),
        )
    )
    expected = [
        TableProblem(
            "invalid_coordinate",
            0,
            ("nodes", 1, "start"),
            "'samples' admits no number type 'float'",
        )
    ]
    assert match_claim_problems(claims) == expected
    assert match_claim_problems(claims, MANIFEST) == expected
    registry = registry_table(
        changed(
            REGISTRY,
            lambda rows: rows[0].update(number_type="float", start=number(sec(0.0))),
        )
    )
    expected = [
        TableProblem(
            "invalid_coordinate",
            0,
            ("number_type",),
            "'samples' admits no number type 'float'",
        )
    ]
    assert registry_problems(registry) == expected
    assert registry_problems(registry, MANIFEST) == expected


def test_a_node_on_a_timeline_the_manifest_lacks_is_passed_over() -> None:
    table = claims_table(
        changed(CLAIMS, put(3, "nodes", 1, "timeline_id", value="dpt_9"))
    )
    assert match_claim_problems(table) == []
    assert match_claim_problems(table, MANIFEST) == []
    check_match_claims(table, MANIFEST)


def test_a_virtual_timeline_of_the_manifest_is_known() -> None:
    virtual = {
        "id": "virtual_1",
        "map": "flow_map_1",
        "timeline": "dpt_1",
        "unit": "seconds",
        "number_type": "float",
        "length": 16.0,
    }
    manifest = with_file_ids(with_bare_ids(MANIFEST) | {"virtual_timelines": [virtual]})
    table = claims_table(
        changed(CLAIMS, put(0, "nodes", 1, "timeline_id", value="virtual_1"))
    )
    problems = match_claim_problems(table, manifest)
    assert found(problems) == [("axis_mismatch", 0, ("nodes", 1, "start"))]
    assert problems[0].message == (
        "a coordinate in samples (int) on the timeline 'virtual_1' in seconds (float)"
    )
    assert match_claim_problems(table, MANIFEST) == []


def test_a_row_stating_no_provenance_is_admitted() -> None:
    rows = changed(CLAIMS, put(0, "provenance", value=None))
    table = claims_table(rows)
    assert match_claim_problems(table) == []
    assert match_claim_problems(table, MANIFEST) == []
    stated = row_provenance(claims_table(CLAIMS))
    assert stated[0] is not None
    assert row_provenance(table) == [None, *stated[1:]]


def test_a_provenance_in_the_files_metadata_is_not_read() -> None:
    rows = changed(CLAIMS, put(0, "provenance", value=None))
    metadata = {"timetoshare:provenance": '{"method": "imported"}'}
    table = claims_table(rows, **metadata)
    assert match_claim_problems(table) == []
    assert row_provenance(table) == row_provenance(claims_table(rows))
    table = claims_table(CLAIMS, **{"timetoshare:provenance": "{"})
    assert match_claim_problems(table) == []


# Further columns


def with_scope(rows: list[dict], values: list[Any], data_type: Any = None) -> Any:
    """A MatchClaim table with a further column ``scope``, which the type
    does not declare."""
    return claims_table(rows).append_column("scope", pa.array(values, data_type))


def test_an_id_twice_is_a_duplicate() -> None:
    table = claims_table(changed(CLAIMS, put(1, "id", value="claim_1")))
    assert found(match_claim_problems(table)) == [("duplicate_id", 1, ("id",))]
    with pytest.raises(TableError) as error:
        check_match_claims(table)
    assert str(error.value) == "the ID 'claim_1' is given twice"


def test_a_scope_column_is_kept_and_never_checked() -> None:
    table = with_scope(CLAIMS, [0, 0, 1, 1])
    assert match_claim_problems(table) == []
    assert match_claim_problems(table, MANIFEST) == []
    assert table.column_names[-1] == "scope"


def test_a_scope_column_never_tells_one_id_apart() -> None:
    rows = changed(CLAIMS, put(2, "id", value="claim_1"))
    table = with_scope(rows, [None, None, "take_2", "take_2"], pa.string())
    assert found(match_claim_problems(table, MANIFEST)) == [
        ("duplicate_id", 2, ("id",))
    ]
    with pytest.raises(TableError) as error:
        check_match_claims(table, MANIFEST)
    assert str(error.value) == "the ID 'claim_1' is given twice"


# A Projection's projection_of in the registry


PROJECTION_CASES = [
    (
        "source_without_event",
        put(0, "projection_of", "event_id", value=None),
        [("invalid_projection_of", 0, ("projection_of", "event_id"))],
        "the projected event has no event_id",
    ),
    (
        "source_event_sentinel",
        put(0, "projection_of", "event_id", value=NOMATCH),
        [("invalid_projection_of", 0, ("projection_of", "event_id"))],
        "'NOMATCH_SENTINEL' is reserved for a sentinel",
    ),
    (
        "source_without_timeline_of_a_sentinel",
        put(0, "projection_of", value=of("", CHUNK)),
        [
            ("invalid_projection_of", 0, ("projection_of", "timeline_id")),
            ("invalid_projection_of", 0, ("projection_of", "event_id")),
        ],
        "the projected event has no timeline_id",
    ),
    (
        "source_on_its_own_timeline",
        put(1, "projection_of", "timeline_id", value="dpt_1"),
        [("invalid_projection_of", 1, ("projection_of", "timeline_id"))],
        "a Projection stands for an event of another timeline than 'dpt_1'",
    ),
    (
        "source_event_sentinel_on_its_own_timeline",
        put(0, "projection_of", value=of("dpt_1", CHUNK)),
        [
            ("invalid_projection_of", 0, ("projection_of", "event_id")),
            ("invalid_projection_of", 0, ("projection_of", "timeline_id")),
        ],
        "'CHUNK_SENTINEL' is reserved for a sentinel",
    ),
    (
        "source_on_another_event_kind",
        lambda rows: rows[2].update(kind="MidiNote", projection_of=of("clt_1", "n")),
        [("invalid_projection_of", 2, ("projection_of",))],
        "'projection_of' is set on a row of the kind 'MidiNote'",
    ),
    (
        "source_on_a_non_event_row",
        put(3, "projection_of", value=of("dpt_1", "projection_1")),
        [("invalid_projection_of", 3, ("projection_of",))],
        "'projection_of' is set on a row of the kind 'Timeline'",
    ),
]
"""Each rule of a Projection's ``projection_of``, on the registry's rows: a
member missing, a sentinel, the Projection's own timeline (its row holds
both), and a ``projection_of`` on a row of another kind than ``Projection``,
an event row's or a non-event row's."""


@pytest.mark.parametrize(
    ("change", "expected", "message"),
    [case[1:] for case in PROJECTION_CASES],
    ids=[case[0] for case in PROJECTION_CASES],
)
def test_each_projection_rule(
    change: Callable[[list[dict]], None], expected: list[tuple], message: str
) -> None:
    table = registry_table(changed(REGISTRY, change))
    assert found(registry_problems(table)) == expected
    assert found(registry_problems(table, MANIFEST)) == expected
    with pytest.raises(TableError) as error:
        check_registry(table)
    assert str(error.value) == message


def test_a_projection_of_no_event_of_its_own_is_admitted() -> None:
    # projection_3 states its position without an event of its own; a
    # Projection standing for an event of another timeline is the rule.
    assert REGISTRY[2]["projection_of"] is None
    table = registry_table(REGISTRY)
    assert registry_problems(table, MANIFEST) == []


def test_a_joined_string_is_no_projected_event() -> None:
    table = registry_table(REGISTRY)
    index = table.column_names.index("projection_of")
    joined = pa.array(["clt_1/note_1", "clt_1/note_2", *[None] * (len(table) - 2)])
    table = table.set_column(index, "projection_of", joined)
    assert found(registry_problems(table)) == [
        ("schema_violation", None, ("projection_of",))
    ]
    with pytest.raises(TableError) as error:
        check_registry(table)
    assert str(error.value) == (
        "the column 'projection_of' is string, "
        "not struct<timeline_id: string, event_id: string>"
    )


def test_a_projected_event_of_another_manifest_is_the_packages_alone() -> None:
    # A manifest checked alone passes over a projected event of a timeline
    # it lacks, which may be another manifest's; a package's reader, giving
    # every manifest's timelines, admits one of another manifest's and
    # refuses one that no manifest holds.
    rows = changed(REGISTRY, put(0, "projection_of", "timeline_id", value="clt_9"))
    table = registry_table(rows)
    assert REGISTRY[0]["kind"] == "Projection"
    assert registry_problems(table) == []
    refused = [("unknown_timeline", 0, ("projection_of", "timeline_id"))]
    assert registry_problems(table, MANIFEST) == []
    check_registry(table, MANIFEST)
    package = ("clt_1", "dpt_1", "clt_9")
    assert registry_problems(table, MANIFEST, projected_timelines=package) == []
    check_registry(table, MANIFEST, projected_timelines=package)
    assert registry_problems(table, projected_timelines=package) == []
    others = ("clt_1", "dpt_1", "clt_8")
    for manifest in (None, MANIFEST):
        problems = registry_problems(table, manifest, projected_timelines=others)
        assert found(problems) == refused
        assert [problem.message for problem in problems] == [
            "no manifest of the package has the timeline 'clt_9'"
        ]


# The registry


def test_the_valid_registry_has_no_problem_with_or_without_the_manifest() -> None:
    table = registry_table(REGISTRY)
    assert registry_problems(table) == []
    assert registry_problems(table, MANIFEST) == []
    check_registry(table, MANIFEST)


REGISTRY_CASES = [
    (
        "id_null",
        put(3, "id", value=None),
        [("schema_violation", 3, ("id",))],
        "'id' is null",
    ),
    (
        "kind_null",
        put(0, "kind", value=None),
        [("schema_violation", 0, ("kind",))],
        "'kind' is null",
    ),
    *(
        (
            f"event_{key}_null",
            put(1, key, value=None),
            [("schema_violation", 1, (key,))],
            f"'{key}' is null",
        )
        for key in ("timeline_id", "unit", "number_type", "start", "parse_id")
    ),
    (
        "non_event_location_null",
        put(4, "location", value=None),
        [("schema_violation", 4, ("location",))],
        "'location' is null",
    ),
    *(
        (
            f"non_event_{key}_stated",
            put(5, key, value=value),
            [("schema_violation", 5, (key,))],
            f"a non-event row has no '{key}'",
        )
        for key, value in (
            ("unit", "quarters"),
            ("number_type", "fraction"),
            ("start", number(q(0))),
            ("duration", number(q(1))),
            ("parse_id", "parse_1"),
            ("locator", steps(("measure", "1"))),
        )
    ),
    (
        "nulls_by_row_then_column",
        lambda rows: [
            rows[2].update(start=None, parse_id=None),
            rows[0].update(unit=None),
            rows[6].update(start=number(q(0))),
        ],
        [
            ("schema_violation", 0, ("unit",)),
            ("schema_violation", 2, ("start",)),
            ("schema_violation", 2, ("parse_id",)),
            ("schema_violation", 6, ("start",)),
        ],
        "'unit' is null",
    ),
    (
        "id_twice",
        put(2, "id", value="projection_1"),
        [("duplicate_id", 2, ("id",))],
        "the ID 'projection_1' is given twice",
    ),
    (
        "event_id_is_a_match_claim_id",
        put(6, "id", value="projection_2"),
        [("duplicate_id", 6, ("id",))],
        "the ID 'projection_2' is given twice",
    ),
    (
        "parse_id_is_a_match_claim_id",
        put(7, "id", value="claim_1"),
        [("duplicate_id", 7, ("id",))],
        "the ID 'claim_1' is given twice",
    ),
    (
        "element_id_twice_at_one_location",
        put(4, "id", value="clt_1"),
        [("duplicate_id", 4, ("id",))],
        "the ID 'clt_1' is given twice at 'manifest.yaml'",
    ),
    (
        "id_chunk_sentinel",
        put(2, "id", value=CHUNK),
        [("invalid_id", 2, ("id",))],
        "'CHUNK_SENTINEL' is reserved for a sentinel",
    ),
    (
        "id_empty",
        put(4, "id", value=""),
        [("invalid_id", 4, ("id",))],
        "the ID is empty",
    ),
    (
        "negative_duration",
        put(1, "duration", value=number(smp(-1))),
        [("invalid_duration", 1, ("duration",))],
        "the duration is negative",
    ),
    (
        "unit_unknown",
        put(2, "unit", value="parsecs"),
        [("invalid_coordinate", 2, ("unit",))],
        "'parsecs' is no unit",
    ),
    (
        "number_type_unknown",
        put(2, "number_type", value="decimal"),
        [("invalid_coordinate", 2, ("number_type",))],
        "'decimal' is no number type",
    ),
    (
        "number_type_not_admitted",
        put(2, "number_type", value="fraction"),
        [("invalid_coordinate", 2, ("number_type",))],
        "'samples' admits no number type 'fraction'",
    ),
    (
        "start_mirror",
        put(2, "start", "value", value=132300.0),
        [("invalid_coordinate", 2, ("start",))],
        "an int coordinate holds its numerator alone, not a value",
    ),
    (
        "duration_of_another_number_type",
        put(1, "duration", value=number(sec(1.0))),
        [("invalid_coordinate", 1, ("duration",))],
        "an int duration has no numerator",
    ),
    (
        "duration_mirror",
        put(1, "duration", "denominator", value=1),
        [("invalid_coordinate", 1, ("duration",))],
        "an int duration holds its numerator alone, not a denominator",
    ),
    (
        "two_units",
        lambda rows: rows[2].update(
            unit="seconds", number_type="float", start=number(sec(3.0))
        ),
        [("axis_mismatch", 2, ("unit",))],
        "the timeline 'dpt_1' has coordinates in samples (int) and in seconds (float)",
    ),
    (
        "two_number_types",
        lambda rows: [
            rows[0].update(unit="seconds", number_type="float", start=number(sec(0.0))),
            rows[1].update(
                unit="seconds",
                number_type="float",
                start=number(sec(1.0)),
                duration=number(sec(1.0)),
            ),
            rows[2].update(unit="seconds", number_type="fraction", start=number(q(3))),
        ],
        [("axis_mismatch", 2, ("number_type",))],
        "the timeline 'dpt_1' has coordinates in seconds (float) and in seconds "
        "(fraction)",
    ),
    (
        "locator_twice_in_one_parse",
        put(2, "locator", value=midi(0, 4)),
        [("duplicate_locator", 2, ("locator",))],
        "the locator 'track=0, message=4' is given twice in the parse 'parse_1'",
    ),
    (
        "empty_locator_twice_in_one_parse",
        lambda rows: [rows[1].update(locator=[]), rows[2].update(locator=[])],
        [("duplicate_locator", 2, ("locator",))],
        "the locator '' is given twice in the parse 'parse_1'",
    ),
]


@pytest.mark.parametrize(
    ("change", "expected", "message"),
    [case[1:] for case in REGISTRY_CASES],
    ids=[case[0] for case in REGISTRY_CASES],
)
def test_each_registry_rule(
    change: Callable[[list[dict]], None], expected: list[tuple], message: str
) -> None:
    table = registry_table(changed(REGISTRY, change))
    assert found(registry_problems(table)) == expected
    with pytest.raises(TableError) as error:
        check_registry(table)
    assert str(error.value) == message


@pytest.mark.parametrize(
    "change",
    [
        None,
        lambda rows: rows.insert(
            4, non_event("clt_1", "Timeline", "other/manifest.yaml")
        ),
        lambda rows: rows[2].update(parse_id="parse_2", locator=rows[0]["locator"]),
        lambda rows: rows[2].update(locator=midi(0, 40)),
        lambda rows: rows[2].update(locator=steps(("message", "4"), ("track", "0"))),
        lambda rows: [
            rows[0].update(locator=steps(("ab", "c"))),
            rows[2].update(locator=steps(("a", "bc"))),
        ],
        lambda rows: rows[2].update(locator=[]),
        lambda rows: rows[1].update(locator=None),
        lambda rows: rows[0].update(kind="MidiNote", location=None, projection_of=None),
    ],
    ids=[
        "the_valid_registry",
        "element_id_at_two_locations",
        "locator_in_two_parses",
        "locators_differing_in_one_value",
        "locators_differing_in_the_order_of_their_steps",
        "locators_differing_where_a_name_ends",
        "an_empty_locator",
        "a_null_locator_in_two_rows",
        "event_re_parsable_only",
    ],
)
def test_each_admitted_registry(change: Callable[[list[dict]], None] | None) -> None:
    rows = REGISTRY if change is None else changed(REGISTRY, change)
    table = registry_table(rows)
    assert registry_problems(table) == []
    assert registry_problems(table, MANIFEST) == []


@pytest.mark.parametrize(
    ("start", "duration", "values"),
    [
        (q(4, 2), None, (Fraction(2), None)),
        (q(7, 2), q(2, 4), (Fraction(7, 2), Fraction(1, 2))),
    ],
    ids=["start_unreduced", "duration_unreduced"],
)
def test_an_unreduced_event_number_is_read_as_its_value(
    start: dict, duration: dict | None, values: tuple[Fraction, Fraction | None]
) -> None:
    table = registry_table(
        changed(
            REGISTRY,
            lambda rows: rows[2].update(
                timeline_id="clt_1",
                unit="quarters",
                number_type="fraction",
                start=number(start),
                duration=number(duration),
            ),
        )
    )
    assert registry_problems(table) == []
    assert registry_problems(table, MANIFEST) == []
    check_registry(table, MANIFEST)
    row = table.to_pylist()[2]
    read = tuple(
        None if row[key] is None else coordinate_value(row[key], "fraction")
        for key in ("start", "duration")
    )
    assert read == values


def test_one_id_on_two_timelines_is_a_duplicate() -> None:
    rows = [
        *REGISTRY,
        event("projection_1", q(1), timeline_id="clt_1"),
    ]
    table = registry_table(rows)
    assert found(registry_problems(table)) == [("duplicate_id", 8, ("id",))]
    assert found(registry_problems(table, MANIFEST)) == [("duplicate_id", 8, ("id",))]
    with pytest.raises(TableError) as error:
        check_registry(table, MANIFEST)
    assert str(error.value) == "the ID 'projection_1' is given twice"


def test_event_rows_against_the_manifest() -> None:
    rows = copy.deepcopy(REGISTRY)
    for row in rows[:3]:
        row.update(
            unit="seconds",
            number_type="float",
            start=number(sec(row["start"]["numerator"] / 44100)),
        )
    rows[1]["duration"] = number(sec(1.0))
    rows[2]["unit"] = "samples"
    table = registry_table(rows)
    assert found(registry_problems(table)) == [
        ("invalid_coordinate", 2, ("number_type",))
    ]
    assert found(registry_problems(table, MANIFEST)) == [
        ("axis_mismatch", 0, ("unit",)),
        ("axis_mismatch", 1, ("unit",)),
        ("invalid_coordinate", 2, ("number_type",)),
    ]
    with pytest.raises(TableError) as error:
        check_registry(table, MANIFEST)
    assert str(error.value) == (
        "a coordinate in seconds (float) on the timeline 'dpt_1' in samples (int)"
    )


def test_non_event_rows_are_not_checked_against_the_manifest() -> None:
    # An element of another manifest, a Region on a timeline the manifest
    # lacks: the package check compares non-event rows with the manifests.
    rows = [*REGISTRY, non_event("region_9", "Region", "x.yaml", timeline_id="ghost")]
    assert registry_problems(registry_table(rows), MANIFEST) == []


def test_an_event_row_on_a_timeline_the_manifest_lacks_is_passed_over() -> None:
    table = registry_table(changed(REGISTRY, put(2, "timeline_id", value="ghost")))
    assert registry_problems(table) == []
    assert registry_problems(table, MANIFEST) == []
    check_registry(table, MANIFEST)


# The Parse table


def test_the_valid_parses_have_no_problem() -> None:
    table = parses_table(PARSES)
    assert parse_problems(table) == []
    check_parses(table)


PARSE_CASES = [
    *(
        (
            f"{key}_null",
            put(0, key, value=None),
            [("schema_violation", 0, (key,))],
            f"'{key}' is null",
        )
        for key in ("id", "parser", "parser_version", "minter", "id_length", "date")
    ),
    (
        "id_twice",
        put(1, "id", value="parse_1"),
        [("duplicate_id", 1, ("id",))],
        "the ID 'parse_1' is given twice",
    ),
    (
        "id_nomatch_sentinel",
        put(1, "id", value=NOMATCH),
        [("invalid_id", 1, ("id",))],
        "'NOMATCH_SENTINEL' is reserved for a sentinel",
    ),
    (
        "source_without_integrity",
        put(0, "source_integrity", value=None),
        [("schema_violation", 0, ("source_integrity",))],
        "'source_integrity' is null where 'source' is given",
    ),
    (
        "integrity_without_digest",
        put(0, "source_integrity", "digest", value=None),
        [("schema_violation", 0, ("source_integrity", "digest"))],
        "'source_integrity' has no digest",
    ),
]


ADMITTED_PARSES = [
    (
        "integrity_of_an_unknown_algorithm",
        put(0, "source_integrity", "algorithm", value="SHA-3"),
    ),
    ("digest_in_capitals", put(0, "source_integrity", "digest", value="00FF")),
    ("parameters_no_json", put(0, "parameters", value="{merge_tracks: false}")),
    ("parameters_no_object", put(0, "parameters", value="[480]")),
    (
        "parameters_not_canonical",
        put(0, "parameters", value='{"resolution": 480, "merge_tracks": false}'),
    ),
    ("id_length_zero", put(1, "id_length", value=0)),
    ("date_with_a_zero_offset", put(0, "date", value="2026-11-27T21:30:00+00:00")),
    ("date_without_zone", put(0, "date", value="2026-11-27T21:30:00")),
    ("date_impossible", put(1, "date", value="2026-02-30T00:00:00Z")),
    ("date_without_time", lambda rows: [row.update(date="2026-11-27") for row in rows]),
]
"""Values a writer spells otherwise than the README writes them, each
admitted: a reader refuses only the shape and a source without its
integrity."""


@pytest.mark.parametrize(
    "change",
    [case[1] for case in ADMITTED_PARSES],
    ids=[case[0] for case in ADMITTED_PARSES],
)
def test_an_parse_is_read_as_written(change: Callable[[list[dict]], None]) -> None:
    table = parses_table(changed(PARSES, change))
    assert parse_problems(table) == []
    check_parses(table)


@pytest.mark.parametrize(
    ("change", "expected", "message"),
    [case[1:] for case in PARSE_CASES],
    ids=[case[0] for case in PARSE_CASES],
)
def test_each_parse_rule(
    change: Callable[[list[dict]], None], expected: list[tuple], message: str
) -> None:
    table = parses_table(changed(PARSES, change))
    assert found(parse_problems(table)) == expected
    with pytest.raises(TableError) as error:
        check_parses(table)
    assert str(error.value) == message


LOGGED_PARSES = [
    {
        **PARSES[0],
        "log": "row 3: two notes paired by pitch\nrow 9: left out",
        "log_url": "logs/parse_1.log",
    },
    {**PARSES[1], "log": "no source read"},
    {**PARSES[0], "id": "parse_3", "log_url": "logs/parse_3.log"},
    {**PARSES[1], "id": "parse_4"},
]
"""Four runs: one keeping its log as text and as a file, one as text only,
one as a file only, one keeping none."""


def test_a_parse_keeps_its_log_as_text_a_file_both_or_neither() -> None:
    table = parses_table(LOGGED_PARSES)
    assert table.column("log").to_pylist() == [
        "row 3: two notes paired by pitch\nrow 9: left out",
        "no source read",
        None,
        None,
    ]
    assert table.column("log_url").to_pylist() == [
        "logs/parse_1.log",
        None,
        "logs/parse_3.log",
        None,
    ]
    assert parse_problems(table) == []
    check_parses(table)


@pytest.mark.parametrize(
    "lacking",
    [("log", "log_url"), ("log",), ("log_url",)],
    ids=["neither", "log_url_alone", "log_alone"],
)
def test_a_parse_table_may_lack_each_log_column(lacking: tuple[str, ...]) -> None:
    # A table written before the columns existed lacks both; each is
    # optional by itself.
    table = parses_table(LOGGED_PARSES).drop_columns(list(lacking))
    assert [name for name in PARSE_COLUMNS if name not in table.column_names] == list(
        lacking
    )
    assert parse_problems(table) == []
    check_parses(table)


@pytest.mark.parametrize("column", PARSE_OPTIONAL)
def test_a_log_column_of_another_type_is_refused(column: str) -> None:
    table = parses_table(LOGGED_PARSES)
    index = table.schema.get_field_index(column)
    table = table.set_column(index, column, pa.array([1, 2, 3, 4], pa.int64()))
    assert parse_problems(table) == [
        TableProblem(
            "schema_violation",
            None,
            (column,),
            f"the column '{column}' is int64, not string",
        )
    ]
    with pytest.raises(TableError) as error:
        check_parses(table)
    assert str(error.value) == f"the column '{column}' is int64, not string"


def test_a_required_column_stays_required_beside_the_optional_ones() -> None:
    table = parses_table(LOGGED_PARSES).drop_columns(["seed", "log"])
    assert parse_problems(table) == [
        TableProblem(
            "schema_violation", None, ("seed",), "the table has no column 'seed'"
        )
    ]


# The succession rule


def _with_belief(rows: list[dict]) -> None:
    for row in rows:
        row["provenance"] = {
            **dict.fromkeys(PROVENANCE_KEYS),
            "beliefs": [
                {"actor": ACTOR, "belief": "false", "date": "2026-11-21", "note": None}
            ],
        }


def _with_chunk_repeat(rows: list[dict]) -> list[dict]:
    """The inline table whose interval claim holds a third node, CHUNK on
    ``clt_1`` again: two nodes on one timeline told apart by their start."""
    rows = copy.deepcopy(rows)
    rows[1]["nodes"].append(node("clt_1", CHUNK, q(1, 2), q(3, 2)))
    return rows


def test_reordered_nodes_on_one_timeline_keep_the_claim() -> None:
    """Two nodes on one timeline with the same event, told apart by their
    start alone, swapped and one respelled: the same nodes."""
    old_rows = _with_chunk_repeat(CLAIMS)
    old_rows[1]["nodes"][0]["event_id"] = CHUNK
    new_rows = copy.deepcopy(old_rows)
    first, second, third = new_rows[1]["nodes"]
    first["start"] = q(2, 2)
    new_rows[1]["nodes"] = [third, second, first]
    assert succession_problems(claims_table(old_rows), claims_table(new_rows)) == []


def test_reordered_and_changed_nodes_break_the_succession() -> None:
    """The nodes written in another order and one of them moved: a change."""
    old_rows = _with_chunk_repeat(CLAIMS)
    new_rows = copy.deepcopy(old_rows)
    new_rows[1]["nodes"].reverse()
    new_rows[1]["nodes"][0]["start"] = q(1, 4)
    assert found(
        succession_problems(claims_table(old_rows), claims_table(new_rows))
    ) == [("succession_changed", 1, ("nodes",))]


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: None,
        lambda rows: rows.append(
            claim("claim_5", "note_5", "projection_4", (q(4), smp(176400)))
        ),
        _with_belief,
        lambda rows: rows.reverse(),
        put(1, "nodes", 0, "start", value=q(2, 2)),
        lambda rows: rows[1]["nodes"].reverse(),
    ],
    ids=[
        "same",
        "appended",
        "provenance",
        "reordered",
        "unreduced",
        "nodes_reordered",
    ],
)
def test_a_successor_keeps_every_claim(change: Callable[[list[dict]], None]) -> None:
    old = claims_table(CLAIMS)
    new = claims_table(changed(CLAIMS, change))
    assert succession_problems(old, new) == []
    check_succession(old, new)


def test_a_missing_claim_breaks_the_succession() -> None:
    old, new = claims_table(CLAIMS), claims_table(CLAIMS[1:])
    assert found(succession_problems(old, new)) == [
        ("succession_missing", None, ("id",))
    ]
    with pytest.raises(TableError, match="^the MatchClaim 'claim_1' is missing$"):
        check_succession(old, new)


@pytest.mark.parametrize(
    ("change", "expected", "message"),
    [
        (
            put(0, "nodes", 1, "start", value=smp(1)),
            [("succession_changed", 0, ("nodes",))],
            "the MatchClaim 'claim_1' changed its 'nodes'",
        ),
        (
            put(1, "nodes", 1, "event_id", value="projection_9"),
            [("succession_changed", 1, ("nodes",))],
            "the MatchClaim 'claim_2' changed its 'nodes'",
        ),
        (
            put(3, "nodes", 1, "timeline_id", value="cpt_1"),
            [("succession_changed", 3, ("nodes",))],
            "the MatchClaim 'claim_4' changed its 'nodes'",
        ),
        (
            lambda rows: rows[1]["nodes"].append(node("clt_1", CHUNK, q(1, 2))),
            [("succession_changed", 1, ("nodes",))],
            "the MatchClaim 'claim_2' changed its 'nodes'",
        ),
        (
            lambda rows: (rows.reverse(), rows[0].update(certainty=0.5)),
            [("succession_changed", 0, ("certainty",))],
            "the MatchClaim 'claim_4' changed its 'certainty'",
        ),
    ],
    ids=["anchor", "event", "timeline", "node_added", "reordered"],
)
def test_a_changed_claim_breaks_the_succession(
    change: Callable[[list[dict]], None], expected: list[tuple], message: str
) -> None:
    old, new = claims_table(CLAIMS), claims_table(changed(CLAIMS, change))
    assert found(succession_problems(old, new)) == expected
    with pytest.raises(TableError) as error:
        check_succession(old, new)
    assert str(error.value) == message


def test_a_further_column_takes_no_part_in_the_succession() -> None:
    old = with_scope(CLAIMS, [None, None, "take_2", "take_2"], pa.string())
    assert succession_problems(claims_table(CLAIMS), old) == []
    new = with_scope(CLAIMS, ["take_3"] * 4, pa.string())
    assert succession_problems(old, new) == []
    check_succession(old, new)


# The fixture


def _script(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The script, loaded with its directory on the path, as running it puts
    it there for the helpers it shares with the other scripts."""
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("emit_tables", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_fixture_files_are_the_scripts(monkeypatch: pytest.MonkeyPatch) -> None:
    script = _script(monkeypatch)
    directory = fixture_path("tables.tts.yaml").parent
    assert sorted(path.name for path in directory.iterdir()) == [
        "expected.yaml",
        "match_claims.parquet",
        "parses.parquet",
        "registry.parquet",
        "tables.tts.yaml",
    ]
    for name, table in (
        ("match_claims.parquet", script.match_claims_table()),
        ("registry.parquet", script.registry_table()),
        ("parses.parquet", script.parses_table()),
    ):
        assert pq.read_table(fixture_path(name)).equals(table), name
    manifest = fixture_path("tables.tts.yaml").read_text(encoding="utf-8")
    assert manifest == dumps(script.manifest(directory))
    expected = fixture_path("expected.yaml").read_text(encoding="utf-8")
    assert expected == dumps(script.EXPECTED)


def _events() -> list[dict[str, Any]]:
    rows = pq.read_table(fixture_path("registry.parquet")).to_pylist()
    return [row for row in rows if row["kind"] not in NON_EVENT_KINDS]


def test_the_manifest_names_its_tables_with_their_size_and_digest() -> None:
    manifest = loads(fixture_path("tables.tts.yaml").read_text(encoding="utf-8"))
    claims = pq.read_table(fixture_path("match_claims.parquet")).to_pylist()
    named = {
        "match_claims.parquet": {
            held["timeline_id"] for row in claims for held in row["nodes"]
        },
        "registry.parquet": {row["timeline_id"] for row in _events()},
    }
    order = ["clt_1", "clt_2", "dpt_1", "cpt_1"]
    resources = manifest["resources"]
    assert [(r["id"], r["type"], r["url"]) for r in resources] == [
        ("#resource_1", "MatchClaim", "match_claims.parquet"),
        ("#resource_2", "Registry", "registry.parquet"),
    ]
    for resource in resources:
        data = fixture_path(resource["url"]).read_bytes()
        assert resource["media_type"] == "application/vnd.apache.parquet"
        assert resource["size"] == len(data)
        assert resource["integrity"] == {
            "algorithm": "SHA-256",
            "digest": hashlib.sha256(data).hexdigest(),
        }
        held = [
            identifier for identifier in order if identifier in named[resource["url"]]
        ]
        assert resource["timelines"] == [f"#{identifier}" for identifier in held]


def test_the_fixture_tables_pass_every_check_against_their_manifest() -> None:
    manifest = loads(fixture_path("tables.tts.yaml").read_text(encoding="utf-8"))
    claims = pq.read_table(fixture_path("match_claims.parquet"))
    registry = pq.read_table(fixture_path("registry.parquet"))
    parses = pq.read_table(fixture_path("parses.parquet"))
    assert claims.num_rows == 20
    assert registry.num_rows == 38
    assert parses.num_rows == 1
    assert match_claim_problems(claims, manifest) == []
    assert registry_problems(registry, manifest) == []
    assert parse_problems(parses) == []


def test_the_registry_holds_rows_of_the_manifest_the_claims_and_the_parse() -> None:
    rows = pq.read_table(fixture_path("registry.parquet")).to_pylist()
    index = [
        (row["location"], row["id"], row["kind"])
        for row in rows
        if row["kind"] in NON_EVENT_KINDS
    ]
    claims = pq.read_table(fixture_path("match_claims.parquet")).column("id")
    assert index == sorted(
        [
            ("parses.parquet", "parse_1", "Parse"),
            *(
                ("tables.tts.yaml", identifier, "Timeline")
                for identifier in ("clt_1", "clt_2", "cpt_1", "dpt_1")
            ),
            ("tables.tts.yaml", "resource_1", "Resource"),
            ("tables.tts.yaml", "resource_2", "Resource"),
            *(
                ("match_claims.parquet", identifier, "MatchClaim")
                for identifier in claims.to_pylist()
            ),
        ]
    )
    assert {(row["kind"], row["location"], row["parse_id"]) for row in _events()} == {
        ("Projection", None, "parse_1")
    }


def test_each_projection_a_claim_names_stands_at_its_anchor() -> None:
    claims = pq.read_table(fixture_path("match_claims.parquet")).to_pylist()
    standing = {row["id"]: row for row in _events()}
    sources = {row["id"]: row["projection_of"] for row in _events()}
    # The child clt_2 starts at the quarter 8 of its root clt_1: a registry
    # position lies on the root's axis, an anchor on the row's own timeline.
    offsets = {"clt_2": Fraction(8)}
    named = set()
    unanchored = []
    for row in claims:
        for index, node in enumerate(row["nodes"]):
            event = node["event_id"]
            if event not in standing:
                continue
            named.add(event)
            held = standing[event]
            timeline = node["timeline_id"]
            assert held["timeline_id"] == timeline
            if node["start"] is None:
                unanchored.append((row["id"], index, event, sources[event]))
                continue
            kind = held["number_type"]
            start = coordinate_value(held["start"], kind) - offsets.get(timeline, 0)
            assert start == coordinate_value(node["start"])
            if node["end"] is None:
                assert held["duration"] is None
            else:
                end = coordinate_value(node["end"])
                assert start + coordinate_value(held["duration"], kind) == end
    assert set(standing) - named == {"projection_10", "projection_11"}
    assert unanchored == [("claim_18", 0, "inserted_1", None)]
    assert [key for key, value in sources.items() if value is None] == ["inserted_1"]
    ten = standing["projection_10"]
    assert (ten["timeline_id"], coordinate_value(ten["start"], "fraction")) == (
        "clt_2",
        Fraction(23, 2),
    )
    sentinels = [
        (row["id"], index, node["event_id"], node["event_name"])
        for row in claims
        for index, node in enumerate(row["nodes"])
        if node["event_id"] in (NOMATCH, CHUNK)
    ]
    assert sentinels == [
        ("claim_11", 0, CHUNK, "downbeat 3"),
        ("claim_11", 1, CHUNK, None),
        ("claim_12", 1, NOMATCH, None),
        ("claim_16", 0, CHUNK, None),
        ("claim_18", 1, NOMATCH, None),
        ("claim_19", 2, CHUNK, None),
    ]


def test_the_event_rows_lie_sorted_by_timeline_start_and_id() -> None:
    order = [
        (
            row["timeline_id"],
            coordinate_value(row["start"], row["number_type"]),
            row["id"],
        )
        for row in _events()
    ]
    assert order == sorted(order)
    assert [(timeline, identifier) for timeline, _, identifier in order] == [
        ("clt_2", "projection_10"),
        ("cpt_1", "projection_12"),
        ("cpt_1", "projection_11"),
        ("dpt_1", "projection_1"),
        ("dpt_1", "projection_2"),
        ("dpt_1", "projection_3"),
        ("dpt_1", "projection_4"),
        ("dpt_1", "projection_5"),
        ("dpt_1", "projection_9"),
        ("dpt_1", "projection_8"),
        ("dpt_1", "inserted_1"),
    ]


# The rows of other manifests


def _foreign_claim(identifier: str, first: str = "dpt_8") -> dict[str, Any]:
    """A MatchClaim on two timelines the manifest lacks, its first node's
    on ``first``."""
    row = claim(identifier, "note_9", "note_10", (q(0), smp(0)))
    row["nodes"][0]["timeline_id"] = first
    row["nodes"][1]["timeline_id"] = "dpt_9"
    return row


def _foreign_event(identifier: str) -> dict[str, Any]:
    """An event row on a timeline the manifest lacks."""
    return event(identifier, smp(0), timeline_id="dpt_9")


def _interleaved(own: list[dict], foreign: list[dict]) -> list[dict]:
    """The foreign rows before, between and after the manifest's own."""
    return [foreign[0], own[0], own[1], foreign[1], *own[2:], foreign[2]]


def test_the_rows_of_other_manifests_are_passed_over() -> None:
    foreign = [_foreign_claim(f"claim_{n}") for n in (7, 8, 9)]
    claims = claims_table(_interleaved(CLAIMS, foreign))
    assert match_claim_problems(claims, MANIFEST) == []
    assert match_claim_problems(claims) == []
    foreign = [_foreign_event(f"projection_{n}") for n in (7, 8, 9)]
    registry = registry_table(_interleaved(EVENTS, foreign))
    assert registry_problems(registry, MANIFEST) == []
    assert registry_problems(registry) == []


def test_a_passed_over_row_still_keeps_the_rules_of_a_row() -> None:
    # Passing over spares a row its timeline, not the rules of the row itself.
    lone = _foreign_claim("claim_8")
    lone["nodes"] = lone["nodes"][:1]
    foreign = [_foreign_claim("claim_7"), lone, _foreign_claim("claim_9")]
    claims = claims_table(_interleaved(CLAIMS, foreign))
    for manifest in (MANIFEST, None):
        assert found(match_claim_problems(claims, manifest)) == [
            ("claim_nodes", 3, ("nodes",))
        ]
    foreign = [_foreign_event(f"projection_{n}") for n in (7, 8, 9)]
    foreign[1]["duration"] = number(smp(-1))
    registry = registry_table(_interleaved(EVENTS, foreign))
    for manifest in (MANIFEST, None):
        assert found(registry_problems(registry, manifest)) == [
            ("invalid_duration", 3, ("duration",))
        ]


def test_a_claim_half_in_the_manifest_keeps_its_own_side_on_the_axis() -> None:
    rows = [*CLAIMS, _foreign_claim("claim_9", first="clt_1")]
    assert match_claim_problems(claims_table(rows), MANIFEST) == []
    rows[4]["nodes"][0]["start"] = sec(0.0)
    problems = match_claim_problems(claims_table(rows), MANIFEST)
    assert found(problems) == [("axis_mismatch", 4, ("nodes", 0, "start"))]
    assert problems[0].message == (
        "a coordinate in seconds (float) on the timeline 'clt_1' in quarters (fraction)"
    )


def test_a_null_timeline_is_refused_with_a_manifest() -> None:
    rows = changed(REGISTRY, put(1, "timeline_id", value=None))
    for manifest in (MANIFEST, None):
        problems = registry_problems(registry_table(rows), manifest)
        assert found(problems) == [("schema_violation", 1, ("timeline_id",))]
        assert problems[0].message == "'timeline_id' is null"
    rows = changed(CLAIMS, _nodes_of(1, timeline_id=None))
    for manifest in (MANIFEST, None):
        problems = match_claim_problems(claims_table(rows), manifest)
        assert found(problems) == [
            ("schema_violation", 1, ("nodes", 0, "timeline_id")),
            ("schema_violation", 1, ("nodes", 1, "timeline_id")),
        ]
        assert problems[0].message == "'nodes[0].timeline_id' is null"
