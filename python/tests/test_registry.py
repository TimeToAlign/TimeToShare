"""The registry: non-event rows, resolving an ID, the registry command and its hook.

The strategy is the README's section "The registry: non-event rows, resolving,
the registry command and version steps".
"""

from __future__ import annotations

import copy
import hashlib
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")
pc = pytest.importorskip("pyarrow.compute")

from timetoshare import dumps, with_file_ids  # noqa: E402
from timetoshare._urls import manifest_files  # noqa: E402
from timetoshare.cli import _parser, main  # noqa: E402
from timetoshare.tables import (  # noqa: E402
    NON_EVENT_KINDS,
    PackageProblem,
    package_fixture_path,
    package_problems,
    parse_problems,
    read_table,
    registry,  # noqa: E402
)
from timetoshare.tables.columns import REGISTRY_SCHEMA  # noqa: E402
from timetoshare.tables.registry import (  # noqa: E402
    RegistryWriter,
    Resolution,
    non_event_rows,
    resolve,
    stale_non_event_rows,
    write_non_event_rows,
    write_registry,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

NUMBER = pa.struct(
    [("numerator", pa.int64()), ("denominator", pa.int64()), ("value", pa.float64())]
)
REGISTRY = pa.schema(
    [
        ("id", pa.string()),
        ("kind", pa.string()),
        ("location", pa.string()),
        ("timeline_id", pa.string()),
        ("unit", pa.string()),
        ("number_type", pa.string()),
        ("start", NUMBER),
        ("duration", NUMBER),
        ("parse_id", pa.string()),
        (
            "locator",
            pa.list_(pa.struct([("name", pa.string()), ("value", pa.string())])),
        ),
        (
            "projection_of",
            pa.struct([("timeline_id", pa.string()), ("event_id", pa.string())]),
        ),
    ]
)
"""The registry's columns as the format declares them."""

PARSE = pa.schema(
    [
        ("id", pa.string()),
        ("source", pa.string()),
        (
            "source_integrity",
            pa.struct([("algorithm", pa.string()), ("digest", pa.string())]),
        ),
        ("parser", pa.string()),
        ("parser_version", pa.string()),
        ("parameters", pa.string()),
        ("minter", pa.string()),
        ("id_length", pa.int64()),
        ("seed", pa.string()),
        ("date", pa.string()),
    ]
)
CLAIMS = pa.schema(
    [
        ("id", pa.string()),
        ("timeline_a_id", pa.string()),
        ("timeline_b_id", pa.string()),
    ]
)

BACH = "bach.tts.yaml"
HANDEL = "handel.tts.yaml"
REGISTRY_FILE = "registry.parquet"


def bach() -> dict[str, Any]:
    """Bach's manifest, IDs bare: an element of every kind."""
    return {
        "timetoshare": "0.2.0",
        "id": "bach",
        "name": "Bach",
        "timelines": [
            {
                "id": "score",
                "name": "Score",
                "unit": "quarters",
                "length": [8, 1],
                "children": [
                    {
                        "id": "movement",
                        "unit": "quarters",
                        "length": [4, 1],
                        "offset": [4, 1],
                    }
                ],
                "regions": [
                    {"id": "region_1", "name": "A", "start": [0, 1], "end": [4, 1]}
                ],
                "flow_control": [
                    {
                        "id": "fine",
                        "coordinate": [6, 1],
                        "role": "break",
                        "manifestation": "fine",
                    }
                ],
                "conversion_maps": [
                    {
                        "id": "tempo_chain",
                        "type": "ChainMap",
                        "source_unit": "quarters",
                        "target_unit": "seconds",
                        "maps": [
                            {
                                "id": "tempo",
                                "type": "LinearMap",
                                "scalar": [1, 2],
                                "offset": 0,
                                "source_unit": "quarters",
                                "target_unit": "seconds",
                            }
                        ],
                    }
                ],
            },
            {"id": "shared", "unit": "seconds", "length": 10.0},
        ],
        "groups": [{"id": "pair", "members": ["score", "shared"]}],
        "measure_maps": [
            {
                "id": "bars",
                "rows": [
                    {
                        "actual_length": [4, 1],
                        "count": 2,
                        "nominal_length": [4, 1],
                        "number": 1,
                        "qstamp": [0, 1],
                        "time_signature": "4/4",
                    }
                ],
            }
        ],
        "resources": [
            {
                "id": "registry",
                "type": "Registry",
                "url": "registry.parquet",
                "timelines": ["score", "movement", "shared"],
            },
            {
                "id": "claims",
                "type": "MatchClaim",
                "url": "tables/MatchClaim/",
                "timelines": ["score", "shared"],
            },
        ],
        "flow_maps": [{"id": "reading", "timeline": "score", "chunks": ["region_1"]}],
        "virtual_timelines": [
            {
                "id": "score_read",
                "map": "reading",
                "timeline": "score",
                "unit": "quarters",
                "number_type": "fraction",
                "length": [4, 1],
            }
        ],
        "graphical": {
            "timestamps": [
                {
                    "id": "ts_1",
                    "name": "start",
                    "timeline": "score",
                    "coordinate": [0, 1],
                },
                {
                    "id": "ts_m1",
                    "timeline": "score",
                    "coordinate": [4, 1],
                    "matchstamp": True,
                },
                {
                    "id": "ts_m2",
                    "timeline": "shared",
                    "coordinate": 2.0,
                    "matchstamp": True,
                },
            ],
            "elisions": [
                {"id": "elision_1", "timeline": "score", "start": [5, 1], "end": [6, 1]}
            ],
            "matchstamps": [
                {
                    "id": "ms_1",
                    "name": "Bar 1",
                    "match_claims": ["claim_1"],
                    "alignment_anchors": [
                        {"id": "anchor_1", "timestamps": ["ts_m1", "ts_m2"]}
                    ],
                }
            ],
        },
    }


def handel() -> dict[str, Any]:
    return {
        "timetoshare": "0.2.0",
        "timelines": [
            {"id": "shared", "unit": "seconds", "length": 10.0},
            {"id": "aria", "unit": "quarters", "length": [4, 1]},
        ],
        "resources": [
            {
                "id": "handel_registry",
                "type": "Registry",
                "url": "registry.parquet",
                "timelines": ["shared", "aria"],
            }
        ],
    }


def number(numerator: int | None, denominator: int | None, value: float | None):
    return {"numerator": numerator, "denominator": denominator, "value": value}


def event(
    id: str,
    kind: str,
    timeline: str,
    unit: str,
    number_type: str,
    start: dict,
    parse: str,
    location: str | None = None,
    locator: list[dict[str, str]] | None = None,
    projection_of: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "kind": kind,
        "location": location,
        "timeline_id": timeline,
        "unit": unit,
        "number_type": number_type,
        "start": start,
        "duration": None,
        "parse_id": parse,
        "locator": locator,
        "projection_of": projection_of,
    }


NOTE_1 = event(
    "note_1",
    "MidiNote",
    "score",
    "quarters",
    "fraction",
    number(1, 2, None),
    "ext_1",
    locator=[{"name": "track", "value": "0"}, {"name": "message", "value": "3"}],
)
PROJ_1 = event(
    "proj_1",
    "Projection",
    "shared",
    "seconds",
    "float",
    number(None, None, 1.5),
    "ext_1",
    projection_of={"timeline_id": "score", "event_id": "note_1"},
)
NOTE_2 = event(
    "note_2",
    "MidiNote",
    "aria",
    "quarters",
    "fraction",
    number(1, 1, None),
    "ext_2",
    locator=[{"name": "track", "value": "1"}, {"name": "message", "value": "0"}],
)


def parse(id: str, source: str) -> dict[str, Any]:
    return {
        "id": id,
        "source": source,
        "source_integrity": {"algorithm": "SHA-256", "digest": "00" * 32},
        "parser": "mido",
        "parser_version": "1.3.3",
        "parameters": None,
        "minter": "1",
        "id_length": 8,
        "seed": None,
        "date": "2026-11-27T00:00:00Z",
    }


def parquet(path: Path, rows: list[dict], schema: Any, kind: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(rows, schema=schema).replace_schema_metadata(
        {"timetoshare:type": kind, "timetoshare:version": "0.2.0"}
    )
    pq.write_table(table, path)


def manifest(root: Path, url: str, value: dict[str, Any]) -> None:
    path = root / url
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(with_file_ids(value)), encoding="utf-8")


def package(root: Path, registry: str = "registry.parquet") -> Path:
    """The test package, its registry holding its three event rows, unsorted,
    and no non-event row yet."""
    manifest(root, BACH, bach())
    manifest(root, HANDEL, handel())
    (root / "package.yaml").write_text(
        dumps(
            {
                "timetoshare": "0.2.0",
                "manifests": [{"url": BACH}, {"url": HANDEL}],
                "tables": [
                    {"type": "Registry", "url": registry},
                    {"type": "Parse", "url": "parses.parquet"},
                    {"type": "MatchClaim", "url": "tables/MatchClaim/"},
                ],
            }
        ),
        encoding="utf-8",
    )
    parquet(root / REGISTRY_FILE, [NOTE_1, PROJ_1, NOTE_2], REGISTRY, "Registry")
    parquet(
        root / "parses.parquet",
        [parse("ext_1", "bach/take.mid"), parse("ext_2", "handel/aria.mid")],
        PARSE,
        "Parse",
    )
    parquet(
        root / "tables/MatchClaim/a.parquet",
        [{"id": "claim_1", "timeline_a_id": "score", "timeline_b_id": "shared"}],
        CLAIMS,
        "MatchClaim",
    )
    parquet(
        root / "tables/MatchClaim/b.parquet",
        [{"id": "claim_2", "timeline_a_id": "shared", "timeline_b_id": "score"}],
        CLAIMS,
        "MatchClaim",
    )
    return root


def row(id: str, kind: str, location: str, timeline=None) -> dict:
    return {
        "id": id,
        "kind": kind,
        "location": location,
        "timeline_id": timeline,
        "unit": None,
        "number_type": None,
        "start": None,
        "duration": None,
        "parse_id": None,
        "locator": None,
        "projection_of": None,
    }


NON_EVENTS = [
    row("score", "Timeline", BACH),
    row("tempo_chain", "ConversionMap", BACH),
    row("region_1", "Region", BACH, "score"),
    row("fine", "FlowControlElement", BACH, "score"),
    row("movement", "Timeline", BACH),
    row("tempo", "ConversionMap", BACH),
    row("shared", "Timeline", BACH),
    row("pair", "Group", BACH),
    row("bars", "MeasureMap", BACH),
    row("ts_1", "Timestamp", BACH, "score"),
    row("ts_m1", "Timestamp", BACH, "score"),
    row("ts_m2", "Timestamp", BACH, "shared"),
    row("elision_1", "Elision", BACH, "score"),
    row("ms_1", "MatchStamp", BACH),
    row("anchor_1", "AlignmentAnchor", BACH),
    row("claims", "Resource", BACH),
    row("registry", "Resource", BACH),
    row("reading", "FlowMap", BACH),
    row("score_read", "VirtualTimeline", BACH),
    row("bach", "Manifest", BACH),
    row("aria", "Timeline", HANDEL),
    row("shared", "Timeline", HANDEL),
    row("handel_registry", "Resource", HANDEL),
    row("claim_1", "MatchClaim", "tables/MatchClaim/"),
    row("claim_2", "MatchClaim", "tables/MatchClaim/"),
    row("ext_1", "Parse", "parses.parquet"),
    row("ext_2", "Parse", "parses.parquet"),
]
"""The non-event rows of the test package, by hand, in the order its
sources give them: the manifests as ``package.yaml`` lists them, each
manifest's elements in the order of its IDs, then the MatchClaim and Parse
tables, each table's rows in its order."""


def row_of(rows: list[dict], id: str, location: str = BACH) -> dict:
    (found,) = [r for r in rows if r["id"] == id and r["location"] == location]
    return found


# The non-event rows ----------------------------------------------------------------


def test_the_non_event_rows_of_every_kind(tmp_path: Path) -> None:
    table = non_event_rows(package(tmp_path))
    assert table.schema.names == REGISTRY.names
    assert [field.type for field in table.schema] == list(REGISTRY.types)
    assert table.to_pylist() == NON_EVENTS


def test_a_manifest_that_does_not_validate_gives_no_rows(tmp_path: Path) -> None:
    root = package(tmp_path)
    (root / HANDEL).write_text("timetoshare: '0.2.0'\n", encoding="utf-8")
    assert non_event_rows(root).to_pylist() == [
        r for r in NON_EVENTS if r["location"] != HANDEL
    ]


# Writing -------------------------------------------------------------------------


EVENTS = [NOTE_1, PROJ_1, NOTE_2]
"""The three event rows in the order the test package writes them, which
every rewrite keeps."""


def test_writing_keeps_the_event_rows(tmp_path: Path) -> None:
    root = package(tmp_path)
    written = write_non_event_rows(root)
    assert written == root / REGISTRY_FILE
    table = pq.read_table(written)
    assert table.to_pylist() == [*NON_EVENTS, *EVENTS]
    assert table.schema.metadata == {
        b"timetoshare:type": b"Registry",
        b"timetoshare:version": b"0.2.0",
    }
    assert [p.name for p in root.iterdir() if p.name.startswith(".")] == []


def test_writing_a_missing_registry_file(tmp_path: Path) -> None:
    root = package(tmp_path)
    (root / REGISTRY_FILE).unlink()
    write_non_event_rows(root)
    assert pq.read_table(root / REGISTRY_FILE).to_pylist() == NON_EVENTS


def test_writing_replaces_a_stale_non_event_row(tmp_path: Path) -> None:
    root = package(tmp_path)
    stale = row("gone", "Region", BACH, "score")
    parquet(root / REGISTRY_FILE, [NOTE_1, stale, NOTE_2], REGISTRY, "Registry")
    write_non_event_rows(root)
    assert pq.read_table(root / REGISTRY_FILE).to_pylist() == [
        *NON_EVENTS,
        NOTE_1,
        NOTE_2,
    ]


def test_event_rows_keep_every_value(tmp_path: Path) -> None:
    root = package(tmp_path)
    respelled = {**NOTE_1, "start": number(2, 4, None)}
    unknown = event(
        "blob_1", "Blob", "score", "quarters", "fraction", number(3, 1, None), "ext_1"
    )
    rows = [
        {**respelled, "velocity": 64},
        {**unknown, "velocity": None},
        {**NOTE_2, "velocity": 80},
    ]
    parquet(
        root / REGISTRY_FILE,
        rows,
        REGISTRY.append(pa.field("velocity", pa.int64())),
        "Registry",
    )
    write_non_event_rows(root)
    with_velocity = [{**r, "velocity": None} for r in NON_EVENTS]
    assert pq.read_table(root / REGISTRY_FILE).to_pylist() == [
        *with_velocity,
        {**respelled, "velocity": 64},
        {**unknown, "velocity": None},
        {**NOTE_2, "velocity": 80},
    ]


def _many_events(count: int) -> pa.Table:
    """``count`` event rows on ``score``, IDs and starts out of order."""
    ids = [f"n_{(index * 7919) % count:06d}" for index in range(count)]
    starts = pa.StructArray.from_arrays(
        [
            pa.array(range(count, 0, -1), pa.int64()),
            pa.repeat(pa.scalar(4, pa.int64()), count),
            pa.nulls(count, pa.float64()),
        ],
        fields=list(NUMBER),
    )
    return pa.table(
        {
            "id": pa.array(ids),
            "kind": pa.repeat(pa.scalar("MidiNote"), count),
            "timeline_id": pa.repeat(pa.scalar("score"), count),
            "unit": pa.repeat(pa.scalar("quarters"), count),
            "number_type": pa.repeat(pa.scalar("fraction"), count),
            "start": starts,
            "parse_id": pa.repeat(pa.scalar("ext_1"), count),
        }
    )


def _no_whole_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    from timetoshare.tables import package as package_module

    def refuse(*_: Any, **__: Any) -> Any:
        raise AssertionError("a table was read whole")

    monkeypatch.setattr(package_module, "_read", refuse)


def _gone(file: str) -> PackageProblem:
    """The extra non-event row ``gone`` of :func:`_stale_and_many`, at its row."""
    return PackageProblem(
        "stale_non_event_row",
        file,
        70_000,
        ("id",),
        "the registry holds the non-event row of the ID 'gone' at "
        "'bach.tts.yaml', which no manifest or table holds there",
    )


def _stale_and_many(count: int) -> pa.Table:
    gone = pa.Table.from_pylist([row("gone", "Region", BACH, "score")], REGISTRY)
    many = _many_events(count)
    return pa.concat_tables(
        [many.slice(0, 70_000), gone, many.slice(70_000)], promote_options="default"
    ).select(REGISTRY.names)


def test_writing_streams_a_registry_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = package(tmp_path)
    count = 140_000
    pq.write_table(
        _stale_and_many(count).replace_schema_metadata(
            {"timetoshare:type": "Registry", "timetoshare:version": "0.2.0"}
        ),
        root / REGISTRY_FILE,
    )
    _no_whole_reads(monkeypatch)
    lacking = [
        PackageProblem(
            "stale_non_event_row",
            REGISTRY_FILE,
            None,
            ("id",),
            f"the registry lacks the non-event row of the ID '{row['id']}' at "
            f"'{row['location']}'",
        )
        for row in sorted(NON_EVENTS, key=lambda row: (row["location"], row["id"]))
    ]
    assert stale_non_event_rows(root) == [_gone(REGISTRY_FILE), *lacking]
    write_non_event_rows(root)
    assert stale_non_event_rows(root) == []
    table = pq.read_table(root / REGISTRY_FILE)
    assert table.slice(0, len(NON_EVENTS)).to_pylist() == NON_EVENTS
    events = table.slice(len(NON_EVENTS))
    many = _many_events(count)
    assert events.column("id").equals(many.column("id"))
    assert events.column("start").equals(many.column("start"))


def test_writing_streams_a_registry_in_parts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = folder_package(tmp_path)
    count = 140_000
    pq.write_table(
        _stale_and_many(count).replace_schema_metadata(
            {"timetoshare:type": "Registry", "timetoshare:version": "0.2.0"}
        ),
        root / "registry/part_b.parquet",
    )
    _no_whole_reads(monkeypatch)
    assert stale_non_event_rows(root) == [_gone("registry/part_b.parquet")]
    write_non_event_rows(root)
    assert stale_non_event_rows(root) == []
    assert pq.read_table(root / "registry/part_a.parquet").to_pylist() == NON_EVENTS
    events = pq.read_table(root / "registry/part_b.parquet")
    many = _many_events(count)
    assert events.column("id").equals(many.column("id"))
    assert events.column("start").equals(many.column("start"))


def test_a_package_without_a_registry_is_refused(tmp_path: Path) -> None:
    root = package(tmp_path)
    text = (root / "package.yaml").read_text(encoding="utf-8")
    value = yaml.safe_load(text)
    value["tables"] = [t for t in value["tables"] if t["type"] != "Registry"]
    (root / "package.yaml").write_text(dumps(value), encoding="utf-8")
    with pytest.raises(
        ValueError, match="^package.yaml lists no table of the type Registry$"
    ):
        write_non_event_rows(root)


def folder_package(root: Path) -> Path:
    """The written test package with its registry moved into a folder
    ``registry/`` of two parts, the non-event rows in ``part_a.parquet`` and
    the event rows in ``part_b.parquet``, named so by ``package.yaml`` and
    both manifests' Registry resources."""
    package(root)
    write_non_event_rows(root)
    rows = pq.read_table(root / REGISTRY_FILE).to_pylist()
    (root / REGISTRY_FILE).unlink()
    parquet(root / "registry/part_a.parquet", NON_EVENTS, REGISTRY, "Registry")
    parquet(root / "registry/part_b.parquet", EVENTS, REGISTRY, "Registry")
    assert rows == [*NON_EVENTS, *EVENTS]
    value = yaml.safe_load((root / "package.yaml").read_text(encoding="utf-8"))
    value["tables"][0]["url"] = "registry/"
    (root / "package.yaml").write_text(dumps(value), encoding="utf-8")
    for url, made in ((BACH, bach), (HANDEL, handel)):
        changed = made()
        changed["resources"][0]["url"] = "registry/"
        manifest(root, url, changed)
    return root


def test_a_registry_in_parts_is_read_as_one_table(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    whole = package(tmp_path / "file")
    write_non_event_rows(whole)
    root = folder_package(tmp_path / "parts")
    assert stale_non_event_rows(root) == []
    for id in ("note_1", "shared", "claim_1", "ext_2", "ghost"):
        assert resolve(root, id) == resolve(whole, id), id
    for id in ("score", "note_1", "proj_1", "claim_1", "ext_1", "ext_2"):
        assert resolve(root / BACH, id) == resolve(whole / BACH, id), id
    # Resolutions compare equal without their content: it is held apart.
    shared = {"id": "#shared", "unit": "seconds", "length": 10.0}
    expected = {
        "note_1": [
            {
                "registry": {
                    **NOTE_1,
                    "start": [1, 2],
                    "locator": [
                        {"name": "track", "value": "0"},
                        {"name": "message", "value": "3"},
                    ],
                },
                "table": None,
            }
        ],
        "claim_1": [
            {
                "registry": row("claim_1", "MatchClaim", "tables/MatchClaim/"),
                "table": {
                    "id": "claim_1",
                    "timeline_a_id": "score",
                    "timeline_b_id": "shared",
                },
            }
        ],
        "ext_2": [
            {
                "registry": row("ext_2", "Parse", "parses.parquet"),
                "table": parse("ext_2", "handel/aria.mid"),
            }
        ],
        "shared": [
            {"registry": row("shared", "Timeline", BACH), "element": shared},
            {"registry": row("shared", "Timeline", HANDEL), "element": shared},
        ],
    }
    for id, content in expected.items():
        assert [found.content for found in resolve(root, id)] == content, id
    assert run(capsys, "--check", str(root)) == (0, [], "")


def test_each_stale_row_of_a_registry_in_parts_lies_in_its_part(
    tmp_path: Path,
) -> None:
    root = folder_package(tmp_path)
    gone = row("gone", "Region", BACH, "score")
    parquet(root / "registry/part_a.parquet", NON_EVENTS[1:], REGISTRY, "Registry")
    parquet(root / "registry/part_b.parquet", [*EVENTS, gone], REGISTRY, "Registry")
    expected = [
        PackageProblem(
            "stale_non_event_row",
            "registry/part_b.parquet",
            3,
            ("id",),
            "the registry holds the non-event row of the ID 'gone' at "
            "'bach.tts.yaml', which no manifest or table holds there",
        ),
        PackageProblem(
            "stale_non_event_row",
            "registry/",
            None,
            ("id",),
            f"the registry lacks the non-event row of the ID '{NON_EVENTS[0]['id']}' "
            f"at '{NON_EVENTS[0]['location']}'",
        ),
    ]
    assert stale_non_event_rows(root) == expected
    assert _the_checks_stale(root) == expected


# Writing the non-event rows of a registry in parts -------------------------------


def _parts_copy(tmp_path: Path) -> Path:
    root = tmp_path / "parts"
    shutil.copytree(package_fixture_path("acceptances/registry_in_parts"), root)
    return root


def _bytes(root: Path) -> dict[str, bytes]:
    return {
        name: (root / "registry" / name).read_bytes()
        for name in ("part_a.parquet", "part_b.parquet")
    }


FIXTURE_NON_EVENTS = [
    row("clt_1", "Timeline", "bach.tts.yaml"),
    row("region_1", "Region", "bach.tts.yaml", "clt_1"),
    row("dpt_1", "Timeline", "bach.tts.yaml"),
    row("resource_1", "Resource", "bach.tts.yaml"),
    row("resource_2", "Resource", "bach.tts.yaml"),
    row("clt_2", "Timeline", "handel.tts.yaml"),
    row("clt_3", "Timeline", "handel.tts.yaml"),
    row("dpt_2", "Timeline", "handel.tts.yaml"),
    row("resource_2", "Resource", "handel.tts.yaml"),
    row("claim_1", "MatchClaim", "tables/MatchClaim/"),
    row("claim_2", "MatchClaim", "tables/MatchClaim/"),
    row("claim_3", "MatchClaim", "tables/MatchClaim/"),
    row("claim_4", "MatchClaim", "tables/MatchClaim/"),
    row("claim_5", "MatchClaim", "tables/MatchClaim/"),
    row("parse_1", "Parse", "tables/parses.parquet"),
    row("parse_2", "Parse", "tables/parses.parquet"),
    row("parse_3", "Parse", "tables/parses.parquet"),
]
"""The non-event rows of ``registry_in_parts`` with a region added to
Bach's ``clt_1`` and Handel's MatchClaim resource removed, by hand, in
the order the package's sources give them."""


def test_non_event_rows_are_rewritten_in_the_part_holding_them(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = _parts_copy(tmp_path)
    before = _bytes(root)
    bach_file, handel_file = root / "bach.tts.yaml", root / "handel.tts.yaml"
    bach_manifest = yaml.safe_load(bach_file.read_text(encoding="utf-8"))
    bach_manifest["timelines"][0]["regions"] = [
        {"id": "#region_1", "start": [0, 1], "end": [4, 1]}
    ]
    bach_file.write_text(dumps(bach_manifest), encoding="utf-8")
    handel_manifest = yaml.safe_load(handel_file.read_text(encoding="utf-8"))
    handel_manifest["resources"] = [
        resource
        for resource in handel_manifest["resources"]
        if resource["id"] != "#resource_1"
    ]
    handel_file.write_text(dumps(handel_manifest), encoding="utf-8")
    assert len(stale_non_event_rows(root)) == 2
    assert write_non_event_rows(root) == root / "registry/"
    part_a = pq.read_table(root / "registry" / "part_a.parquet")
    assert part_a.to_pylist() == FIXTURE_NON_EVENTS
    assert part_a.schema.metadata == {
        b"timetoshare:type": b"Registry",
        b"timetoshare:version": b"0.2.0",
    }
    after = _bytes(root)
    assert after["part_b.parquet"] == before["part_b.parquet"]
    assert stale_non_event_rows(root) == []
    assert run(capsys, str(root)) == (0, ["wrote registry"], "")
    assert _bytes(root) == after


def test_an_unchanged_registry_in_parts_is_not_written(tmp_path: Path) -> None:
    root = _parts_copy(tmp_path)
    before = _bytes(root)
    write_non_event_rows(root)
    assert _bytes(root) == before


def test_each_row_stays_in_its_part_and_a_new_one_goes_first(tmp_path: Path) -> None:
    root = folder_package(tmp_path)
    gone = row("gone", "Region", BACH, "score")
    parquet(root / "registry/part_a.parquet", NON_EVENTS[2:], REGISTRY, "Registry")
    parquet(
        root / "registry/part_b.parquet",
        [NON_EVENTS[1], *EVENTS, gone],
        REGISTRY,
        "Registry",
    )
    write_non_event_rows(root)
    assert pq.read_table(root / "registry/part_a.parquet").to_pylist() == [
        NON_EVENTS[0],
        *NON_EVENTS[2:],
    ]
    assert pq.read_table(root / "registry/part_b.parquet").to_pylist() == [
        NON_EVENTS[1],
        *EVENTS,
    ]
    assert stale_non_event_rows(root) == []


FIRST_PART = "part_0000000000000.parquet"


def _rolling_package(root: Path) -> Path:
    """The registry in parts with an empty first part named as the package
    writer names it, the event rows in ``part_b.parquet``."""
    folder_package(root)
    (root / "registry/part_a.parquet").unlink()
    parquet(root / "registry" / FIRST_PART, [], REGISTRY, "Registry")
    return root


def _files(root: Path) -> dict[str, bytes]:
    return {
        file.name: file.read_bytes() for file in sorted((root / "registry").iterdir())
    }


def _named_from(name: str, content: bytes) -> bool:
    """Whether ``name`` is ``part_``, the top 13 of the 50 base-36 digits of
    the SHA-256 digest of ``content``, ``.parquet``: read back by ``int``'s
    own base 36 and compared with the digest divided by 36^37."""
    digest = int.from_bytes(hashlib.sha256(content).digest(), "big")
    digits = name.removeprefix("part_").removesuffix(".parquet")
    return (
        name == f"part_{digits}.parquet"
        and len(digits) == 13
        and digits == digits.lower()
        and int(digits, 36) == digest // 36**37
    )


def test_a_part_rolls_over_by_its_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from timetoshare.tables import package as package_module

    monkeypatch.setattr(registry, "_ROW_GROUP_SIZE", 4)
    monkeypatch.setattr(package_module, "_BATCH_ROWS", 4)
    root = _rolling_package(tmp_path)
    events = (root / "registry/part_b.parquet").read_bytes()
    assert write_non_event_rows(root, max_bytes=1) == root / "registry/"
    order = non_event_rows(root).to_pylist()
    files = _files(root)
    assert len(files) == 8
    assert files.pop("part_b.parquet") == events
    first = files.pop(FIRST_PART)
    assert pq.read_table(root / "registry" / FIRST_PART).to_pylist() == order[:4]
    assert first
    runs = {}
    for name, content in files.items():
        assert _named_from(name, content)
        rows = pq.read_table(root / "registry" / name).to_pylist()
        start = order.index(rows[0])
        assert rows == order[start : start + len(rows)]
        runs[start] = len(rows)
    assert sorted(runs.items()) == [(4, 4), (8, 4), (12, 4), (16, 4), (20, 4), (24, 3)]
    assert sorted(map(str, order)) == sorted(map(str, NON_EVENTS))
    assert stale_non_event_rows(root) == []
    written = _files(root)
    write_non_event_rows(root, max_bytes=1)
    assert _files(root) == written


def test_without_max_bytes_a_part_is_written_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registry, "_ROW_GROUP_SIZE", 4)
    root = _rolling_package(tmp_path)
    events = (root / "registry/part_b.parquet").read_bytes()
    write_non_event_rows(root)
    files = _files(root)
    assert sorted(files) == [FIRST_PART, "part_b.parquet"]
    assert files["part_b.parquet"] == events
    assert (
        pq.read_table(root / "registry" / FIRST_PART).to_pylist()
        == non_event_rows(root).to_pylist()
    )
    assert len(non_event_rows(root)) == 27


def test_max_bytes_must_be_positive(tmp_path: Path) -> None:
    root = _rolling_package(tmp_path)
    before = _files(root)
    with pytest.raises(ValueError) as raised:
        write_non_event_rows(root, max_bytes=0)
    assert str(raised.value) == "max_bytes must be positive, not 0"
    assert _files(root) == before


EMPTY_FOLDER = (
    "the registry 'registry/' is a folder holding no part to write the "
    "non-event rows into"
)


def test_a_registry_folder_without_parts_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = folder_package(tmp_path)
    for part in (root / "registry").iterdir():
        part.unlink()
    with pytest.raises(ValueError) as raised:
        write_non_event_rows(root)
    assert str(raised.value) == EMPTY_FOLDER
    assert run(capsys, str(root)) == (1, [], f"timetoshare: {EMPTY_FOLDER}\n")


def test_a_registry_folder_that_does_not_exist_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = folder_package(tmp_path)
    shutil.rmtree(root / "registry")
    message = "no folder lies at 'registry/' in the package"
    with pytest.raises(FileNotFoundError) as raised:
        write_non_event_rows(root)
    assert str(raised.value) == message
    assert run(capsys, str(root)) == (1, [], f"timetoshare: {message}\n")


def test_a_locator_of_text_is_refused_before_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = package(tmp_path)
    texts = pa.schema(
        [
            pa.field("locator", pa.string()) if field.name == "locator" else field
            for field in REGISTRY
        ]
    )
    rows = [
        {**NOTE_1, "locator": "track=0;message=3"},
        PROJ_1,
        {**NOTE_2, "locator": "track=1;message=0"},
    ]
    parquet(root / REGISTRY_FILE, rows, texts, "Registry")
    before = (root / REGISTRY_FILE).read_bytes()
    message = (
        "the registry 'registry.parquet' cannot be rewritten: the column "
        "'locator' is string, not list<item: struct<name: string, value: string>>"
    )
    with pytest.raises(ValueError) as raised:
        write_non_event_rows(root)
    assert str(raised.value) == message
    assert run(capsys, str(root)) == (1, [], f"timetoshare: {message}\n")
    assert (root / REGISTRY_FILE).read_bytes() == before


# The order of a registry file ---------------------------------------------------


def _unsorted_rows() -> list[dict[str, Any]]:
    """Rows no sort leaves as they are: event rows first, timelines, starts
    and IDs out of every order."""
    near = 6004799503160661

    def at(id: str, timeline: str, number_type: str, start: dict) -> dict:
        return event(id, "MidiNote", timeline, "quarters", number_type, start, "ext_1")

    return [
        at("e_two", "f", "fraction", number(2, 1, None)),
        at("e_third", "f", "fraction", number(1, 3, None)),
        at("e_near", "f", "fraction", number(near, 2**54, None)),
        at("e_half_c", "f", "fraction", number(2, 4, None)),
        at("e_half_b", "f", "fraction", number(1, 2, None)),
        at("e_float", "x", "float", number(None, None, -0.5)),
        at("e_high", "i", "int", number(2**53 + 1, None, None)),
        at("e_low", "i", "int", number(2**53, None, None)),
        row("ext_1", "Parse", "parses.parquet"),
        row("b", "Timeline", "m/a.yaml"),
        row("a", "Timeline", "m/b.yaml"),
        row("a", "Timeline", "m/a.yaml"),
    ]


REGISTRY_METADATA = {
    b"timetoshare:type": b"Registry",
    b"timetoshare:version": b"0.2.0",
}


def test_write_registry_keeps_the_order_given(tmp_path: Path) -> None:
    expected = _unsorted_rows()
    written = write_registry(
        pa.Table.from_pylist(expected, schema=REGISTRY), tmp_path / REGISTRY_FILE
    )
    assert written == tmp_path / REGISTRY_FILE
    table = pq.read_table(written)
    assert table.to_pylist() == expected
    assert table.schema.metadata == REGISTRY_METADATA
    assert [p.name for p in tmp_path.iterdir()] == [REGISTRY_FILE]


def test_a_registry_writer_appends_each_write_in_order(tmp_path: Path) -> None:
    expected = _unsorted_rows()
    table = pa.Table.from_pylist(expected, schema=REGISTRY)
    path = tmp_path / REGISTRY_FILE
    with RegistryWriter(path) as writer:
        writer.write(table.slice(0, 1))
        writer.write(table.slice(1, 4).to_batches()[0])
        writer.write(table.slice(5))
    assert writer.close() == path
    assert pq.read_table(path).to_pylist() == expected
    assert pq.read_table(path).schema.metadata == REGISTRY_METADATA
    with pytest.raises(ValueError):
        writer.write(table)


def test_a_registry_writer_completes_the_columns_and_fixes_them(
    tmp_path: Path,
) -> None:
    path = tmp_path / REGISTRY_FILE
    first = pa.table(
        {
            "velocity": pa.array([64], pa.int64()),
            "kind": ["MidiNote"],
            "id": ["n_1"],
        }
    )
    with RegistryWriter(path) as writer:
        writer.write(first)
        with pytest.raises(ValueError):
            writer.write(
                pa.table(
                    {
                        "velocity": pa.array(["loud"]),
                        "kind": ["MidiNote"],
                        "id": ["n_2"],
                    }
                )
            )
        writer.write(
            first.select(["id", "velocity"]).set_column(0, "id", pa.array(["n_3"]))
        )
    table = pq.read_table(path)
    assert table.column_names == [*REGISTRY.names, "velocity"]
    assert table.schema.field("start").type == REGISTRY.field("start").type
    assert table.to_pylist() == [
        {
            **dict.fromkeys(REGISTRY.names),
            "id": "n_1",
            "kind": "MidiNote",
            "velocity": 64,
        },
        {**dict.fromkeys(REGISTRY.names), "id": "n_3", "velocity": 64},
    ]


def test_a_registry_writer_leaves_nothing_on_an_error(tmp_path: Path) -> None:
    path = tmp_path / REGISTRY_FILE
    with pytest.raises(RuntimeError), RegistryWriter(path) as writer:
        writer.write(pa.Table.from_pylist(EVENTS, schema=REGISTRY))
        raise RuntimeError("stop")
    assert list(tmp_path.iterdir()) == []


def test_a_registry_writer_without_rows_writes_an_empty_registry(
    tmp_path: Path,
) -> None:
    path = RegistryWriter(tmp_path / REGISTRY_FILE).close()
    table = pq.read_table(path)
    assert len(table) == 0
    assert table.schema.remove_metadata().equals(REGISTRY_SCHEMA)
    assert table.schema.metadata == REGISTRY_METADATA


def test_a_registry_of_another_shape_is_written_whole(tmp_path: Path) -> None:
    texts = pa.schema([field for field in REGISTRY if field.name != "start"]).append(
        pa.field("start", pa.string())
    )
    rows = [
        {**event("e_2", "MidiNote", "t", "quarters", "int", None, "x"), "start": "1"},
        {**event("e_1", "MidiNote", "t", "quarters", "int", None, "x"), "start": "2"},
        {**row("a", "Timeline", "m.yaml"), "start": None},
    ]
    written = write_registry(pa.Table.from_pylist(rows, schema=texts), tmp_path / "r")
    assert pq.read_table(written).column("id").to_pylist() == ["e_2", "e_1", "a"]
    assert pq.read_table(written).column("start").to_pylist() == ["1", "2", None]


def test_a_written_registry_is_cut_into_row_groups(tmp_path: Path) -> None:
    count = 200_000
    starts = pa.StructArray.from_arrays(
        [
            pa.array(range(count - 1, -1, -1), pa.int64()),
            pa.nulls(count, pa.int64()),
            pa.nulls(count, pa.float64()),
        ],
        fields=list(NUMBER),
    )
    ids = [f"note_{(index * 7919) % count:06d}" for index in range(count)]
    events = pa.table(
        {
            "id": pa.array(ids),
            "kind": pa.repeat(pa.scalar("MidiNote"), count),
            "timeline_id": pa.repeat(pa.scalar("score"), count),
            "unit": pa.repeat(pa.scalar("quarters"), count),
            "number_type": pa.repeat(pa.scalar("int"), count),
            "start": starts,
            "parse_id": pa.repeat(pa.scalar("ext_1"), count),
        }
    )
    path = tmp_path / REGISTRY_FILE
    writer = RegistryWriter(path)
    sizes = [writer.bytes_written]
    for offset in range(0, count, 100):
        writer.write(events.slice(offset, 100))
        sizes.append(writer.bytes_written)
    assert writer.close() == path
    assert sizes[0] == 0
    assert all(a <= b for a, b in zip(sizes, sizes[1:], strict=False))
    assert sizes[656] > 4
    assert writer.bytes_written == path.stat().st_size
    footer = pq.ParquetFile(path).metadata
    assert footer.num_rows == count
    assert [footer.row_group(i).num_rows for i in range(footer.num_row_groups)] == [
        65_536,
        65_536,
        65_536,
        3_392,
    ]
    for index in range(footer.num_row_groups):
        group = footer.row_group(index)
        assert group.sorting_columns == ()
        for column in range(group.num_columns):
            chunk = group.column(column)
            assert chunk.compression == "ZSTD"
            assert chunk.is_stats_set
            assert chunk.has_column_index
            assert chunk.has_offset_index
    read = pq.read_table(path, columns=["id", "start"])
    assert read.column("id").to_pylist() == ids
    assert pc.struct_field(read.column("start"), "numerator").to_pylist() == list(
        range(count - 1, -1, -1)
    )


def test_the_shared_registry_is_written_in_the_order_given(tmp_path: Path) -> None:
    held = pq.read_table(package_fixture_path("shared") / REGISTRY_FILE)
    reversed_rows = held.take(pa.array(range(len(held) - 1, -1, -1)))
    written = write_registry(reversed_rows, tmp_path / REGISTRY_FILE)
    assert pq.read_table(written).equals(reversed_rows, check_metadata=True)
    root = _shared_copy(tmp_path / "copy")
    write_non_event_rows(root)
    assert pq.read_table(root / REGISTRY_FILE).equals(held, check_metadata=True)


# Stale non-event rows ----------------------------------------------------------

PART = REGISTRY_FILE


def stale_package(root: Path) -> Path:
    """The written package, then a region added, a group removed, a named
    timestamp moved to another timeline, the score renamed (which leaves its
    non-event row as it was: the registry holds no names) and a MatchClaim
    added."""
    package(root)
    write_non_event_rows(root)
    changed = bach()
    changed["timelines"][0]["regions"].append(
        {"id": "region_9", "start": [4, 1], "end": [8, 1]}
    )
    changed["groups"] = []
    changed["graphical"]["timestamps"][0].update(timeline="shared", coordinate=0.0)
    changed["timelines"][0]["name"] = "Partitur"
    manifest(root, BACH, changed)
    parquet(
        root / "tables/MatchClaim/c.parquet",
        [{"id": "claim_3", "timeline_a_id": "score", "timeline_b_id": "shared"}],
        CLAIMS,
        "MatchClaim",
    )
    return root


def test_written_non_event_rows_are_not_stale(tmp_path: Path) -> None:
    root = package(tmp_path)
    write_non_event_rows(root)
    assert stale_non_event_rows(root) == []


def test_each_stale_row_is_one_problem(tmp_path: Path) -> None:
    assert stale_non_event_rows(stale_package(tmp_path)) == [
        PackageProblem(
            "stale_non_event_row",
            PART,
            7,
            ("id",),
            "the registry holds the non-event row of the ID 'pair' at "
            "'bach.tts.yaml', which no manifest or table holds there",
        ),
        PackageProblem(
            "stale_non_event_row",
            PART,
            9,
            ("timeline_id",),
            "the non-event row of the ID 'ts_1' at 'bach.tts.yaml' has the "
            "timeline_id 'score', not 'shared'",
        ),
        PackageProblem(
            "stale_non_event_row",
            PART,
            None,
            ("id",),
            "the registry lacks the non-event row of the ID 'region_9' at "
            "'bach.tts.yaml'",
        ),
        PackageProblem(
            "stale_non_event_row",
            PART,
            None,
            ("id",),
            "the registry lacks the non-event row of the ID 'claim_3' at "
            "'tables/MatchClaim/'",
        ),
    ]


def test_a_registry_of_event_rows_alone_lacks_every_row(tmp_path: Path) -> None:
    problems = stale_non_event_rows(package(tmp_path))
    assert [(p.row, p.message) for p in problems] == [
        (
            None,
            f"the registry lacks the non-event row of the ID '{r['id']}' at "
            f"'{r['location']}'",
        )
        for r in sorted(NON_EVENTS, key=lambda r: (r["location"], r["id"]))
    ]


# One comparison of the non-event rows -----------------------------------------


def _package_fixtures() -> list[Path]:
    """Every package fixture whose package.yaml lists exactly one registry,
    a file or a folder of parts, whose content was fetched (the registry
    that is a Git LFS pointer has its own test below)."""
    base = package_fixture_path()
    roots = [base / "shared"] + [
        case
        for kind in ("acceptances", "rejections")
        for case in sorted((base / kind).iterdir())
    ]

    def registries(root: Path) -> list[str]:
        tables = yaml.safe_load((root / "package.yaml").read_text())["tables"]
        return [entry["url"] for entry in tables if entry["type"] == "Registry"]

    return [
        root
        for root in roots
        if len(registries(root)) == 1 and root.name != "registry_lfs_pointer"
    ]


def _the_checks_stale(root: Path) -> list[PackageProblem]:
    return [
        problem
        for problem in package_problems(root / "package.yaml")
        if problem.code == "stale_non_event_row"
    ]


@pytest.mark.parametrize("root", _package_fixtures(), ids=lambda root: root.name)
def test_the_command_and_the_check_compare_alike(root: Path) -> None:
    assert stale_non_event_rows(root) == _the_checks_stale(root)


def _shared_copy(tmp_path: Path) -> Path:
    root = tmp_path / "shared"
    shutil.copytree(package_fixture_path("shared"), root)
    return root


def _rewrite_parses(root: Path, change: Any) -> None:
    """Rewrite the Parse table of a package with its table changed, its
    metadata kept."""
    path = root / "tables" / "parses.parquet"
    table = pq.read_table(path)
    pq.write_table(change(table).replace_schema_metadata(table.schema.metadata), path)


def test_the_shared_parse_keeps_its_log() -> None:
    root = package_fixture_path("shared")
    table = pq.read_table(root / "tables" / "parses.parquet")
    assert table.column("log").to_pylist() == [
        "row 1: header read as the columns onset and sample\n"
        "rows 2-5: four onsets read, none left out\n",
        None,
        None,
    ]
    assert table.column("log_url").to_pylist() == ["bach/alignment.log", None, None]
    assert (root / "bach" / "alignment.log").read_text(encoding="utf-8") == (
        table.column("log")[0].as_py()
    )
    assert package_problems(root / "package.yaml") == []


def test_a_log_url_is_not_followed_as_a_source_is_not(tmp_path: Path) -> None:
    root = _shared_copy(tmp_path)
    (root / "bach" / "alignment.log").unlink()
    assert package_problems(root / "package.yaml") == []

    def elsewhere(table: Any) -> Any:
        for name, value in (
            ("source", "bach/missing.csv"),
            ("log_url", "bach/missing.log"),
        ):
            index = table.schema.get_field_index(name)
            table = table.set_column(
                index, name, pa.array([value, None, None], pa.string())
            )
        return table

    _rewrite_parses(root, elsewhere)
    assert package_problems(root / "package.yaml") == []


def test_a_parse_table_without_the_log_columns_passes(tmp_path: Path) -> None:
    root = _shared_copy(tmp_path)
    _rewrite_parses(root, lambda table: table.drop_columns(["log", "log_url"]))
    assert package_problems(root / "package.yaml") == []


def test_parts_of_a_parse_folder_may_differ_in_the_log_columns(
    tmp_path: Path,
) -> None:
    root = _shared_copy(tmp_path)
    single = root / "tables" / "parses.parquet"
    table = pq.read_table(single)
    log = table.column("log")[0].as_py()
    folder = root / "tables" / "Parse"
    folder.mkdir()
    metadata = table.schema.metadata
    for name, part, dropped in (
        ("part_a.parquet", table.slice(0, 1), ["log_url"]),
        ("part_b.parquet", table.slice(1), ["log", "log_url"]),
    ):
        part = part.drop_columns(dropped).replace_schema_metadata(metadata)
        pq.write_table(part, folder / name)
    single.unlink()
    package = yaml.safe_load((root / "package.yaml").read_text(encoding="utf-8"))
    for entry in package["tables"]:
        if entry["type"] == "Parse":
            entry["url"] = "tables/Parse/"
    (root / "package.yaml").write_text(dumps(package), encoding="utf-8")
    write_non_event_rows(root)

    for part in ("part_a.parquet", "part_b.parquet"):
        assert parse_problems(pq.read_table(folder / part)) == []
    assert package_problems(root / "package.yaml") == []
    read = read_table(folder)
    assert read.column("id").to_pylist() == ["parse_1", "parse_2", "parse_3"]
    assert read.column("log").to_pylist() == [log, None, None]
    assert "log_url" not in read.schema.names


def test_a_log_column_of_another_type_is_refused_by_the_package_check(
    tmp_path: Path,
) -> None:
    root = _shared_copy(tmp_path)

    def integers(table: Any) -> Any:
        index = table.schema.get_field_index("log")
        return table.set_column(index, "log", pa.array([1, 2, 3], pa.int64()))

    _rewrite_parses(root, integers)
    assert [
        (problem.code, problem.file, problem.row, problem.path, problem.message)
        for problem in package_problems(root / "package.yaml")
    ] == [
        (
            "schema_violation",
            "tables/parses.parquet",
            None,
            ("log",),
            "the column 'log' is int64, not string",
        )
    ]


MEASURES = "measure,start\n1,0\n2,4\n"
"""A file of measures alone, which a reading yields no events from."""

PARSE_4 = {
    "id": "parse_4",
    "source": "bach/measures.csv",
    "source_integrity": {
        "algorithm": "SHA-256",
        "digest": hashlib.sha256(MEASURES.encode("utf-8")).hexdigest(),
    },
    "parser": "https://example.org/measure-reader",
    "parser_version": "0.3",
    "parameters": None,
    "minter": "1",
    "id_length": 8,
    "seed": None,
    "date": "2026-11-27T21:32:00Z",
    "log": "rows 2-3: two measures read, no events made\n",
    "log_url": None,
}
"""A parse that made no events: no event row names it."""


def test_a_parse_no_event_names_passes_and_is_kept(tmp_path: Path) -> None:
    root = _shared_copy(tmp_path)
    (root / "bach" / "measures.csv").write_text(MEASURES, encoding="utf-8")
    parses = root / "tables" / "parses.parquet"
    shared = pq.read_table(parses).to_pylist()
    _rewrite_parses(
        root,
        lambda table: pa.concat_tables(
            [table, pa.Table.from_pylist([PARSE_4], schema=table.schema)]
        ),
    )
    write_non_event_rows(root)

    assert package_problems(root / "package.yaml") == []
    read = read_table(parses)
    assert read.column("id").to_pylist() == ["parse_1", "parse_2", "parse_3", "parse_4"]
    assert read.to_pylist() == [*shared, PARSE_4]
    named = pq.read_table(root / "registry.parquet").column("parse_id").to_pylist()
    assert "parse_1" in named
    assert "parse_4" not in named

    found = resolve(root, "parse_4")
    assert found == [
        Resolution(
            "Parse",
            "tables/parses.parquet",
            None,
            row("parse_4", "Parse", "tables/parses.parquet"),
        )
    ]
    assert found[0].content["table"] == PARSE_4
    assert resolve(root / BACH, "parse_4") == []
    assert [found.kind for found in resolve(root / BACH, "parse_1")] == ["Parse"]


LFS = (
    "the file 'registry.parquet' is a Git LFS pointer: its content was not "
    "fetched; run git lfs pull"
)


def test_a_registry_that_is_a_git_lfs_pointer_is_not_read(
    capsys: pytest.CaptureFixture,
) -> None:
    root = package_fixture_path("rejections", "registry_lfs_pointer")
    with pytest.raises(ValueError) as raised:
        stale_non_event_rows(root)
    assert str(raised.value) == LFS
    assert _the_checks_stale(root) == []
    assert run(capsys, "--check", str(root)) == (1, [], f"timetoshare: {LFS}\n")


def test_a_match_claim_part_that_is_a_git_lfs_pointer_is_not_compared(
    tmp_path: Path,
) -> None:
    root = _shared_copy(tmp_path)
    (root / "tables" / "MatchClaim" / "part_a.parquet").write_bytes(
        b"version https://git-lfs.github.com/spec/v1\n"
        b"oid sha256:" + b"ab" * 32 + b"\nsize 12133\n"
    )
    assert stale_non_event_rows(root) == []
    assert _the_checks_stale(root) == []


def test_an_invalid_manifests_rows_are_not_compared(tmp_path: Path) -> None:
    root = _shared_copy(tmp_path)
    handel = root / HANDEL
    handel.write_text(
        handel.read_text(encoding="utf-8").replace("unit: quarters", "unit: quarter"),
        encoding="utf-8",
    )
    assert stale_non_event_rows(root) == _the_checks_stale(root) == []
    part = root / REGISTRY_FILE
    before = pq.read_table(part).to_pylist()
    write_non_event_rows(root)
    after = pq.read_table(part).to_pylist()
    assert [row for row in after if row["location"] == HANDEL] == [
        row for row in before if row["location"] == HANDEL
    ]
    from timetoshare.tables import NON_EVENT_KINDS

    held = [r for r in before if r["kind"] in NON_EVENT_KINDS]
    assert after == [
        *(r for r in held if r["location"] != HANDEL),
        *(r for r in held if r["location"] == HANDEL),
        *(r for r in before if r["kind"] not in NON_EVENT_KINDS),
    ]
    assert stale_non_event_rows(root) == _the_checks_stale(root) == []


def test_locations_are_compared_resolved(tmp_path: Path) -> None:
    root = _shared_copy(tmp_path)
    file = root / "package.yaml"
    value = yaml.safe_load(file.read_text(encoding="utf-8"))
    for member in ("manifests", "tables"):
        for entry in value[member]:
            entry["url"] = "./" + entry["url"]
    file.write_text(dumps(value), encoding="utf-8")
    assert stale_non_event_rows(root) == _the_checks_stale(root) == []


def test_the_registry_names_are_public() -> None:
    from timetoshare import tables
    from timetoshare.tables import columns, registry

    for name in (
        "Resolution",
        "resolve",
        "non_event_rows",
        "write_non_event_rows",
        "stale_non_event_rows",
        "write_registry",
        "RegistryWriter",
    ):
        assert name in tables.__all__
        assert getattr(tables, name) is getattr(registry, name)
    assert "ELEMENT_KINDS" in tables.__all__
    assert tables.ELEMENT_KINDS is columns.ELEMENT_KINDS
    assert tables.ELEMENT_KINDS == tuple(
        kind for kind in tables.NON_EVENT_KINDS if kind not in ("MatchClaim", "Parse")
    )


# Resolving -----------------------------------------------------------------------


@pytest.fixture
def written(tmp_path: Path) -> Path:
    root = package(tmp_path)
    write_non_event_rows(root)
    return root


def test_resolve_through_the_package(written: Path) -> None:
    assert resolve(written, "note_1") == [Resolution("MidiNote", None, None, NOTE_1)]
    assert resolve(written, "shared") == [
        Resolution("Timeline", BACH, BACH, row_of(NON_EVENTS, "shared")),
        Resolution("Timeline", HANDEL, HANDEL, row_of(NON_EVENTS, "shared", HANDEL)),
    ]
    assert resolve(written, "claim_1") == [
        Resolution(
            "MatchClaim",
            "tables/MatchClaim/",
            None,
            row_of(NON_EVENTS, "claim_1", "tables/MatchClaim/"),
        )
    ]
    assert resolve(written, "ext_2") == [
        Resolution(
            "Parse",
            "parses.parquet",
            None,
            row_of(NON_EVENTS, "ext_2", "parses.parquet"),
        )
    ]
    assert resolve(written, "nothing") == []


def test_resolve_through_a_manifest(written: Path) -> None:
    through_bach = written / BACH
    through_handel = written / HANDEL
    assert resolve(through_bach, "score") == [
        Resolution("Timeline", BACH, BACH, row_of(NON_EVENTS, "score"))
    ]
    assert resolve(through_bach, "shared") == [
        Resolution("Timeline", BACH, BACH, row_of(NON_EVENTS, "shared"))
    ]
    assert resolve(through_bach, "proj_1") == [
        Resolution("Projection", None, BACH, PROJ_1)
    ]
    assert resolve(through_handel, "proj_1") == [
        Resolution("Projection", None, HANDEL, PROJ_1)
    ]
    assert resolve(through_bach, "note_2") == []
    assert resolve(through_handel, "note_2") == [
        Resolution("MidiNote", None, HANDEL, NOTE_2)
    ]
    claim = row_of(NON_EVENTS, "claim_2", "tables/MatchClaim/")
    assert resolve(through_bach, "claim_2") == [
        Resolution("MatchClaim", "tables/MatchClaim/", BACH, claim)
    ]
    assert resolve(through_handel, "claim_2") == []
    first = row_of(NON_EVENTS, "ext_1", "parses.parquet")
    second = row_of(NON_EVENTS, "ext_2", "parses.parquet")
    assert resolve(through_bach, "ext_1") == [
        Resolution("Parse", "parses.parquet", BACH, first)
    ]
    assert resolve(through_bach, "ext_2") == []
    assert resolve(through_handel, "ext_2") == [
        Resolution("Parse", "parses.parquet", HANDEL, second)
    ]
    assert resolve(through_handel, "ext_1") == [
        Resolution("Parse", "parses.parquet", HANDEL, first)
    ]


def test_resolving_reads_filtered(
    written: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from timetoshare.tables import registry

    calls: list[dict[str, Any]] = []
    original = registry.read_table

    def recorded(*arguments: Any, **keywords: Any) -> Any:
        calls.append(keywords)
        return original(*arguments, **keywords)

    monkeypatch.setattr(registry, "read_table", recorded)
    first = row_of(NON_EVENTS, "ext_1", "parses.parquet")
    claim = row_of(NON_EVENTS, "claim_2", "tables/MatchClaim/")
    assert resolve(written, "note_1") == [Resolution("MidiNote", None, None, NOTE_1)]
    assert resolve(written, "claim_2") == [
        Resolution("MatchClaim", "tables/MatchClaim/", None, claim)
    ]
    assert resolve(written / BACH, "ext_1") == [
        Resolution("Parse", "parses.parquet", BACH, first)
    ]
    assert resolve(written / BACH, "claim_2") == [
        Resolution("MatchClaim", "tables/MatchClaim/", BACH, claim)
    ]
    assert resolve(written / HANDEL, "note_2") == [
        Resolution("MidiNote", None, HANDEL, NOTE_2)
    ]
    assert [sorted(call) for call in calls] == [
        ["ids", "type"],
        ["ids", "type"],
        ["ids", "type"],
        ["ids", "type"],
        ["columns", "timelines", "type"],
        ["ids", "type"],
        ["ids", "type"],
        ["columns", "ids", "timelines", "type"],
        ["ids", "type"],
        ["ids", "type"],
    ]
    assert [(call["type"], call.get("ids")) for call in calls] == [
        ("Registry", ["note_1"]),
        ("Registry", ["claim_2"]),
        ("MatchClaim", ["claim_2"]),
        ("Registry", ["ext_1"]),
        ("Registry", None),
        ("Parse", ["ext_1"]),
        ("Registry", ["claim_2"]),
        ("MatchClaim", ["claim_2"]),
        ("MatchClaim", ["claim_2"]),
        ("Registry", ["note_2"]),
    ]
    assert calls[4]["columns"] == ["parse_id"]
    # Whether the MatchClaim belongs to Bach's manifest is read with the
    # filters of its ID and of the timelines its resource lists.
    assert (calls[7]["columns"], calls[7]["timelines"]) == (["id"], ["score", "shared"])


def test_a_written_id_is_read_bare(written: Path) -> None:
    assert resolve(written, "#shared") == resolve(written, "shared")
    assert resolve(written / BACH, "#score") == resolve(written / BACH, "score")


def test_a_manifest_without_a_registry(tmp_path: Path) -> None:
    lone = copy.deepcopy(bach())
    lone["resources"] = []
    manifest(tmp_path, "lone.yaml", lone)
    assert resolve(tmp_path / "lone.yaml", "score") == [
        Resolution("Timeline", "lone.yaml", "lone.yaml", None)
    ]
    assert resolve(tmp_path / "lone.yaml", "note_1") == []


# The command and the hook -------------------------------------------------------


def run(capsys: pytest.CaptureFixture, *arguments: str) -> tuple[int, list[str], str]:
    status = main(["registry", *arguments])
    captured = capsys.readouterr()
    return status, captured.out.splitlines(), captured.err


def test_the_command_writes_the_non_event_rows(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = package(tmp_path)
    assert run(capsys, str(root)) == (
        0,
        [f"wrote {PART}"],
        "",
    )
    assert pq.read_table(root / PART).to_pylist() == [*NON_EVENTS, *EVENTS]


def test_the_command_takes_the_current_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = package(tmp_path)
    monkeypatch.chdir(root)
    assert run(capsys)[0] == 0
    assert run(capsys, "--check") == (0, [], "")


def test_the_check_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = stale_package(tmp_path)
    before = (root / PART).read_bytes()
    assert run(capsys, "--check", str(root)) == (
        1,
        [
            f"{PART}: row 7: stale_non_event_row: the registry holds the non-event "
            "row of the ID 'pair' at 'bach.tts.yaml', which no manifest or "
            "table holds there",
            f"{PART}: row 9: stale_non_event_row: the non-event row of the ID "
            "'ts_1' at 'bach.tts.yaml' has the timeline_id 'score', not 'shared'",
            f"{PART}: stale_non_event_row: the registry lacks the non-event row of "
            "the ID 'region_9' at 'bach.tts.yaml'",
            f"{PART}: stale_non_event_row: the registry lacks the non-event row of "
            "the ID 'claim_3' at 'tables/MatchClaim/'",
        ],
        "",
    )
    assert (root / PART).read_bytes() == before


def test_a_folder_without_a_package(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    status, out, err = run(capsys, "--check", str(tmp_path))
    assert (status, out) == (1, [])
    assert err.splitlines() == [
        f"timetoshare: no package.yaml and no manifest file lies in '{tmp_path}'"
    ]


def test_the_registry_hook() -> None:
    hooks = yaml.safe_load(
        (REPOSITORY_ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    )
    (hook,) = [h for h in hooks if h["id"] == "timetoshare-registry"]
    assert {
        key: hook.get(key)
        for key in (
            "entry",
            "language",
            "additional_dependencies",
            "stages",
            "pass_filenames",
            "always_run",
        )
    } == {
        "entry": "timetoshare registry --check",
        "language": "python",
        "additional_dependencies": ["./python[tables]"],
        "stages": ["pre-commit"],
        "pass_filenames": False,
        "always_run": True,
    }
    command, *arguments = hook["entry"].split()
    assert command == "timetoshare"
    parsed = _parser().parse_args(arguments)
    assert (parsed.run.__name__, parsed.check, parsed.package) == (
        "_registry",
        True,
        ".",
    )


# The elements of a metric map ------------------------------------------------------


def test_the_elements_of_a_metric_map_are_non_event_rows() -> None:
    """A metric map, its readings, their oscillators and its tempo maps each give
    one non-event row of their schema definition's name, after the timelines."""
    from timetoshare import loads, validate
    from timetoshare.ids import with_bare_ids
    from timetoshare.tables.package import non_event_rows_of

    path = REPOSITORY_ROOT / "fixtures/0.2.0/bundles/bundle_metric_maps.minimal.yaml"
    manifest = loads(path.read_text(encoding="utf-8"))
    validate(manifest)
    rows = non_event_rows_of(with_bare_ids(manifest), "bundle.tts.yaml").to_pylist()
    metric = [
        (r["id"], r["kind"]) for r in rows if r["kind"].startswith(("Metric", "Tempo"))
    ]
    # the first map's elements, in the fixture's order
    assert metric[:8] == [
        ("metric_map_0e1r5t8y2ui4o", "MetricMap"),
        ("reading_1p7j3e9y5wb0d", "MetricReading"),
        ("oscillator_0k3f9a2m7xq1b", "MetricOscillator"),
        ("oscillator_1c8v5n0r4hd2e", "MetricOscillator"),
        ("oscillator_2m6t1z9w3yp7s", "MetricOscillator"),
        ("reading_2u4h6c1o8zg3r", "MetricReading"),
        ("oscillator_3h0b7g5k2uj8x", "MetricOscillator"),
        ("reading_3f5n0q7i2lk9a", "MetricReading"),
    ]
    assert metric[8:10] == [
        ("oscillator_4q9d3f6l1ci5n", "MetricOscillator"),
        ("tempo_map_0a9s3d7f1gh5j", "TempoMap"),
    ]
    kinds = [kind for _, kind in metric]
    assert {kind: kinds.count(kind) for kind in set(kinds)} == {
        "MetricMap": 5,
        "MetricReading": 8,
        "MetricOscillator": 15,
        "TempoMap": 5,
    }
    assert {
        r["timeline_id"] for r in rows if r["kind"].startswith(("Metric", "Tempo"))
    } == {None}


# Manifests without a package.yaml --------------------------------------------------

UNLISTED = package_fixture_path("unlisted")
UNLISTED_BACH = "manifests/bach.tts.yaml"
UNLISTED_HANDEL = "manifests/handel.tts.yaml"
UNLISTED_REGISTRY = "tables/registry.parquet"


def _value(path: Path) -> Any:
    from timetoshare import loads

    return loads(path.read_text(encoding="utf-8"))


def _unlisted_copy(tmp_path: Path) -> Path:
    root = tmp_path / "unlisted"
    shutil.copytree(UNLISTED, root)
    (root / "expected.yaml").unlink()
    return root


def _rows_without(path: Path, *keys: tuple[str, str]) -> list[dict[str, Any]]:
    """The registry's rows, without the non-event rows of the given
    ``(location, id)``s."""
    return [
        row
        for row in pq.read_table(path).to_pylist()
        if (row["location"], row["id"]) not in keys
    ]


def test_the_root_of_a_manifest_alone(tmp_path: Path) -> None:
    from timetoshare.tables import package_root_of

    for name in (UNLISTED_BACH, UNLISTED_HANDEL):
        assert package_root_of(UNLISTED / name) == (UNLISTED.resolve(), name)
    shared = package_fixture_path("shared")
    assert package_root_of(shared / "bach.tts.yaml") == (
        shared.resolve(),
        "bach.tts.yaml",
    )
    lone = _value(UNLISTED / UNLISTED_BACH)
    lone["resources"][0]["url"] = "MatchClaim.parquet"
    lone["resources"][1]["url"] = "registry.parquet"
    lone["resources"].append(
        {
            "id": "#resource_3",
            "type": "Audio",
            "timelines": ["#dpt_1"],
            "url": "../media/take.flac",
        }
    )
    lone["resources"].append(
        {
            "id": "#resource_4",
            "type": "ScoreNote",
            "timelines": ["#clt_1"],
            "url": "https://example.org/tables/notes.parquet",
        }
    )
    folder = tmp_path / "data" / "beside"
    folder.mkdir(parents=True)
    (folder / "lone.tts.yaml").write_text(dumps(lone), encoding="utf-8")
    assert package_root_of(folder / "lone.tts.yaml") == (
        folder.resolve(),
        "lone.tts.yaml",
    )


def test_each_manifest_alone_passes(capsys: pytest.CaptureFixture) -> None:
    from timetoshare.ids import with_bare_ids
    from timetoshare.tables import match_claim_problems, registry_problems

    for name in (UNLISTED_BACH, UNLISTED_HANDEL):
        value = _value(UNLISTED / name)
        claims, held = with_bare_ids(value)["resources"]
        registry_rows = read_table(UNLISTED / UNLISTED_REGISTRY)
        claim_rows = read_table(UNLISTED / "tables/MatchClaim.parquet")
        assert "onset_9" in registry_rows.column("id").to_pylist()
        assert "claim_7" in claim_rows.column("id").to_pylist()
        assert registry_problems(registry_rows, value) == []
        assert match_claim_problems(claim_rows, value) == []
        own = read_table(UNLISTED / UNLISTED_REGISTRY, timelines=held["timelines"])
        assert registry_problems(own, value) == []
        own = read_table(
            UNLISTED / "tables/MatchClaim.parquet", timelines=claims["timelines"]
        )
        assert match_claim_problems(own, value) == []
        assert stale_non_event_rows(UNLISTED / name) == []
        assert run(capsys, "--check", str(UNLISTED / name)) == (0, [], "")
    assert run(capsys, "--check", str(UNLISTED)) == (0, [], "")


def test_with_a_package_file_the_full_checks_run(tmp_path: Path) -> None:
    expected = _value(UNLISTED / "expected.yaml")
    root = _unlisted_copy(tmp_path)
    (root / "package.yaml").write_text(dumps(expected["package"]), encoding="utf-8")
    assert [
        {
            "code": problem.code,
            "file": problem.file,
            "row": problem.row,
            "path": list(problem.path),
            "message": problem.message,
        }
        for problem in package_problems(root / "package.yaml")
    ] == expected["problems"]
    assert [(p["code"], p["file"], p["row"]) for p in expected["problems"]] == [
        ("unknown_timeline", UNLISTED_REGISTRY, 34),
        ("unknown_timeline", "tables/MatchClaim.parquet", 5),
    ]


def test_a_manifest_alone_checks_its_own_rows(tmp_path: Path) -> None:
    root = _unlisted_copy(tmp_path)
    bach = _value(root / UNLISTED_BACH)
    bach["timelines"].append({"id": "#clt_8", "unit": "quarters", "length": [4, 1]})
    (root / UNLISTED_BACH).write_text(dumps(bach), encoding="utf-8")
    rows = _rows_without(root / UNLISTED_REGISTRY, (UNLISTED_HANDEL, "clt_2"))
    rows.insert(0, {**dict.fromkeys(rows[0]), "id": "ghost", "kind": "Timeline"})
    rows[0]["location"] = UNLISTED_BACH
    held = pq.read_table(root / UNLISTED_REGISTRY)
    pq.write_table(
        pa.Table.from_pylist(rows, schema=held.schema), root / UNLISTED_REGISTRY
    )
    assert stale_non_event_rows(root / UNLISTED_BACH) == [
        PackageProblem(
            "stale_non_event_row",
            UNLISTED_REGISTRY,
            0,
            ("id",),
            "the registry holds the non-event row of the ID 'ghost' at "
            f"'{UNLISTED_BACH}', which no manifest or table holds there",
        ),
        PackageProblem(
            "stale_non_event_row",
            UNLISTED_REGISTRY,
            None,
            ("id",),
            "the registry lacks the non-event row of the ID 'clt_8' at "
            f"'{UNLISTED_BACH}'",
        ),
    ]
    assert stale_non_event_rows(root / UNLISTED_HANDEL) == [
        PackageProblem(
            "stale_non_event_row",
            UNLISTED_REGISTRY,
            None,
            ("id",),
            "the registry lacks the non-event row of the ID 'clt_2' at "
            f"'{UNLISTED_HANDEL}'",
        ),
    ]


def _keys(rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(row["location"], row["id"]) for row in rows]


def test_writing_alone_touches_one_manifests_rows(
    tmp_path: Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _unlisted_copy(tmp_path)
    path = root / UNLISTED_REGISTRY
    original = pq.read_table(path).to_pylist()
    bach_rows = [
        (UNLISTED_BACH, identifier)
        for identifier in ("clt_1", "dpt_1", "resource_1", "resource_2")
    ]
    claims = [("tables/MatchClaim.parquet", "claim_1")]
    removed = {*bach_rows, *claims}
    others = _rows_without(path, *bach_rows, *claims)
    held = pq.read_table(path)
    pq.write_table(pa.Table.from_pylist(others, schema=held.schema), path)
    monkeypatch.chdir(root)
    assert run(capsys, UNLISTED_BACH) == (0, [f"wrote {UNLISTED_REGISTRY}"], "")
    written = pq.read_table(path).to_pylist()
    # Every held row keeps its place; the rows the manifest gives that no
    # held row had follow them, in the order the manifest gives them.
    by_key = {(row["location"], row["id"]): row for row in original}
    given = _keys(non_event_rows(root / UNLISTED_BACH).to_pylist())
    assert written == [*others, *(by_key[key] for key in given if key in removed)]
    assert [key for key in given if key in removed] == [*bach_rows, *claims]
    assert "onset_9" in [row["id"] for row in written]
    assert ("tables/MatchClaim.parquet", "claim_7") in _keys(written)
    for name in (UNLISTED_BACH, UNLISTED_HANDEL):
        assert stale_non_event_rows(root / name) == []
    before = path.read_bytes()
    assert run(capsys, ".") == (
        0,
        [f"wrote {UNLISTED_REGISTRY}", f"wrote {UNLISTED_REGISTRY}"],
        "",
    )
    assert path.read_bytes() == before


def test_writing_alone_keeps_an_untouched_registry(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = _unlisted_copy(tmp_path)
    path = root / UNLISTED_REGISTRY
    before = path.read_bytes()
    assert before == (UNLISTED / UNLISTED_REGISTRY).read_bytes()
    assert run(capsys, str(root)) == (
        0,
        [f"wrote {UNLISTED_REGISTRY}", f"wrote {UNLISTED_REGISTRY}"],
        "",
    )
    assert path.read_bytes() == before
    for name in (UNLISTED_BACH, UNLISTED_HANDEL):
        write_non_event_rows(root / name)
        assert path.read_bytes() == before


def test_writing_alone_rewrites_a_row_in_its_place(tmp_path: Path) -> None:
    root = _unlisted_copy(tmp_path)
    path = root / UNLISTED_REGISTRY
    original = pq.read_table(path).to_pylist()
    rows = copy.deepcopy(original)
    (at,) = [
        index
        for index, row in enumerate(rows)
        if (row["location"], row["id"]) == (UNLISTED_HANDEL, "clt_2")
    ]
    rows[at]["kind"] = "Region"
    rows.insert(at + 1, {**rows[at], "kind": "Timeline"})
    held = pq.read_table(path)
    pq.write_table(pa.Table.from_pylist(rows, schema=held.schema), path)
    write_non_event_rows(root / UNLISTED_HANDEL)
    # The first held row of the key takes the rebuilt row, the second is
    # removed, and every other row keeps its place.
    assert pq.read_table(path).to_pylist() == original


def test_writing_alone_into_a_registry_in_parts(tmp_path: Path) -> None:
    root = _unlisted_copy(tmp_path)
    rows = pq.read_table(root / UNLISTED_REGISTRY).to_pylist()
    count = sum(row["kind"] in NON_EVENT_KINDS for row in rows)
    schema = pq.read_table(root / UNLISTED_REGISTRY).schema
    (root / UNLISTED_REGISTRY).unlink()
    parts = root / "tables/registry"
    parts.mkdir()
    removed = {(UNLISTED_BACH, "clt_1"), ("tables/MatchClaim.parquet", "claim_1")}
    first = [row for row in rows[:count] if (row["location"], row["id"]) not in removed]
    write_registry(pa.Table.from_pylist(first, schema=schema), parts / "part_a.parquet")
    write_registry(
        pa.Table.from_pylist(rows[count:], schema=schema), parts / "part_b.parquet"
    )
    for name in (UNLISTED_BACH, UNLISTED_HANDEL):
        manifest = _value(root / name)
        manifest["resources"][1]["url"] = "../tables/registry/"
        (root / name).write_text(dumps(manifest), encoding="utf-8")
    second = (parts / "part_b.parquet").read_bytes()
    assert [
        problem.message for problem in stale_non_event_rows(root / UNLISTED_BACH)
    ] == [
        f"the registry lacks the non-event row of the ID 'clt_1' at '{UNLISTED_BACH}'",
        "the registry lacks the non-event row of the ID 'claim_1' at "
        "'tables/MatchClaim.parquet'",
    ]
    assert stale_non_event_rows(root / UNLISTED_HANDEL) == []
    unchanged = (parts / "part_a.parquet").read_bytes()
    write_non_event_rows(root / UNLISTED_HANDEL)
    assert (parts / "part_a.parquet").read_bytes() == unchanged
    write_non_event_rows(root / UNLISTED_BACH)
    # The missing rows go after the first part's rows, the part holding the
    # event rows is not written, and the whole holds every row again.
    by_key = {(row["location"], row["id"]): row for row in rows}
    given = _keys(non_event_rows(root / UNLISTED_BACH).to_pylist())
    assert [file.name for file in sorted(parts.iterdir())] == [
        "part_a.parquet",
        "part_b.parquet",
    ]
    assert (parts / "part_b.parquet").read_bytes() == second
    assert stale_non_event_rows(root / UNLISTED_BACH) == []
    assert stale_non_event_rows(root / UNLISTED_HANDEL) == []
    restored = [by_key[key] for key in given if key in removed]
    assert read_table(parts).to_pylist() == [*first, *restored, *rows[count:]]


def test_resolving_without_a_package_file(capsys: pytest.CaptureFixture) -> None:
    (found,) = resolve(UNLISTED / UNLISTED_BACH, "note_1")
    assert (found.kind, found.location, found.manifest) == (
        "ScoreNote",
        "tables/ScoreNote/",
        UNLISTED_BACH,
    )
    assert found.content["table"] == {
        "id": "note_1",
        "specific_pitch": {"fifths": 0, "octave": 4},
        "staff": 1,
        "voice": 1,
    }
    both = resolve(UNLISTED, "resource_1")
    assert [(r.kind, r.location, r.manifest) for r in both] == [
        ("Resource", UNLISTED_BACH, UNLISTED_BACH),
        ("Resource", UNLISTED_HANDEL, UNLISTED_HANDEL),
    ]
    status = main(["resolve", str(UNLISTED), "resource_1"])
    out, err = capsys.readouterr()
    assert (status, err) == (0, "")
    assert out == dumps([r.to_dict() for r in both], "json")
    assert resolve(UNLISTED, "onset_9") == []
    assert main(["resolve", str(UNLISTED), "onset_9"]) == 1
    capsys.readouterr()


def test_a_claim_resolves_through_the_manifests_it_belongs_to() -> None:
    # claim_1 lies on Bach's clt_1 and dpt_1; claim_7 on Bach's clt_1 and
    # dpt_9, which no manifest holds. Both lie in the MatchClaim table both
    # manifests name, so their table alone would resolve them through each.
    (found,) = resolve(UNLISTED / UNLISTED_BACH, "claim_1")
    assert (found.kind, found.location, found.manifest) == (
        "MatchClaim",
        "tables/MatchClaim.parquet",
        UNLISTED_BACH,
    )
    assert resolve(UNLISTED / UNLISTED_HANDEL, "claim_1") == []
    assert [r.manifest for r in resolve(UNLISTED, "claim_1")] == [UNLISTED_BACH]
    for path in (UNLISTED / UNLISTED_BACH, UNLISTED / UNLISTED_HANDEL, UNLISTED):
        assert resolve(path, "claim_7") == []


def test_a_folder_passes_over_manifests_without_a_registry(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = _unlisted_copy(tmp_path)
    lone = _value(root / UNLISTED_BACH)
    lone["resources"] = []
    (root / "manifests/lone.tts.yaml").write_text(dumps(lone), encoding="utf-8")
    bare = _value(root / UNLISTED_BACH)
    del bare["resources"]
    (root / "manifests/bare.tts.yaml").write_text(dumps(bare), encoding="utf-8")
    assert run(capsys, "--check", str(root)) == (0, [], "")
    assert run(capsys, str(root)) == (
        0,
        [f"wrote {UNLISTED_REGISTRY}", f"wrote {UNLISTED_REGISTRY}"],
        "",
    )
    # A folder holding only a manifest without resources, as a new dataset
    # repository holds its example manifest, has nothing to write or check.
    alone = tmp_path / "alone"
    alone.mkdir()
    (alone / "example.tts.yaml").write_text(dumps(bare), encoding="utf-8")
    assert run(capsys, "--check", str(alone)) == (0, [], "")
    assert run(capsys, str(alone)) == (0, [], "")
    status, out, err = run(capsys, "--check", str(alone / "example.tts.yaml"))
    assert (status, out) == (1, [])
    assert err == (
        "timetoshare: the manifest 'example.tts.yaml' names no resource of the "
        "type Registry\n"
    )
    status, out, err = run(capsys, "--check", str(root / "manifests/lone.tts.yaml"))
    assert (status, out) == (1, [])
    assert err == (
        "timetoshare: the manifest 'lone.tts.yaml' names no resource of the type "
        "Registry\n"
    )


def test_a_folder_walk_passes_over_hidden_folders_and_node_modules(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    root = _unlisted_copy(tmp_path)
    # A manifest whose registry rows are missing, and which holds an ID of
    # its own, in places a walk passes over: a project's .venv, which a wheel
    # bundling manifests fills, and node_modules, deeper down.
    stray = _value(root / UNLISTED_BACH)
    stray["timelines"].append({"id": "#clt_8", "unit": "quarters", "length": [4, 1]})
    for place in (".venv/lib/site-packages/x", "manifests/node_modules/y"):
        (root / place).mkdir(parents=True)
        written = copy.deepcopy(stray)
        for resource in written["resources"]:
            depth = "../" * place.count("/")
            resource["url"] = f"{depth}{resource['url']}"
        (root / place / "x.tts.yaml").write_text(dumps(written), encoding="utf-8")
        status, out, _ = run(capsys, "--check", str(root / place / "x.tts.yaml"))
        # Checked itself, it lacks the rows of its five elements at its own
        # location: Bach's four and clt_8.
        assert (status, len(out)) == (1, 5)
    assert manifest_files(root) == [root / UNLISTED_BACH, root / UNLISTED_HANDEL]
    assert run(capsys, "--check", str(root)) == (0, [], "")
    assert resolve(root, "clt_8") == []
    hidden = tmp_path / "hidden"
    (hidden / ".git").mkdir(parents=True)
    (hidden / ".git" / "x.tts.yaml").write_text(dumps(stray), encoding="utf-8")
    assert manifest_files(hidden) == []
