"""The content of a resolution, and the command ``timetoshare resolve``.

The strategy is the README's paragraph "The content of a resolution", in the
section "The registry: non-event rows, resolving, the registry command and
version steps". The expected values are written out from the fixture files
as an independent reader sees them (the Parquet cells as pyarrow prints them,
the manifests as their YAML text writes them).
"""

from __future__ import annotations

import datetime
import decimal
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

from timetoshare import dumps  # noqa: E402
from timetoshare.cli import main  # noqa: E402
from timetoshare.tables import (  # noqa: E402
    Resolution,
    package_fixture_path,
    package_problems,
    resolve,
)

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
    kind="ScoreNote",
    location="tables/ScoreNote/",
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
        kind="ScoreNote",
        location="tables/ScoreNote/",
        timeline_id="clt_1",
        unit="quarters",
        number_type="fraction",
        start=[0, 1],
        duration=[1, 1],
        parse_id="parse_3",
    ),
    "table": {
        "id": "note_1",
        "specific_pitch": {"fifths": 0, "octave": 4},
        "staff": 1,
        "voice": 1,
    },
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
        "log": (
            "row 1: header read as the columns onset and sample\n"
            "rows 2-5: four onsets read, none left out\n"
        ),
        "log_url": "bach/alignment.log",
    },
}
DPT_1 = {
    "registry": DPT_1_ROW,
    "element": {"id": "#dpt_1", "length": 352800, "unit": "samples"},
}
CLAIM_13 = {
    "registry": CLAIM_13_ROW,
    "table": {
        "id": "claim_13",
        "is_synchronous": True,
        "nodes": [
            {
                "timeline_id": "clt_1",
                "event_id": "note_11",
                "event_name": "F5",
                "start": {
                    "unit": "quarters",
                    "number_type": "fraction",
                    "value": [10, 1],
                },
                "end": None,
                "parse_id": None,
            },
            {
                "timeline_id": "dpt_1",
                "event_id": "projection_8",
                "event_name": None,
                "start": {"unit": "samples", "number_type": "int", "value": 441000},
                "end": None,
                "parse_id": None,
            },
        ],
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
    },
}
CLAIM_6_STARTS = [
    {"unit": "samples", "number_type": "int", "value": 176400},
    {"unit": "seconds", "number_type": "float", "value": 4.0},
]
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


def typed(value: Any) -> Any:
    """A JSON value with each scalar beside its Python type, so that a
    comparison tells ``4.0`` from ``4`` and ``True`` from ``1``."""
    if isinstance(value, dict):
        return {key: typed(item) for key, item in value.items()}
    if isinstance(value, list):
        return [typed(item) for item in value]
    return (type(value).__name__, value)


def assert_contents(found: list[Resolution], expected: list[Any]) -> None:
    assert typed(contents(found)) == typed(expected)


def test_an_event_with_a_pre_parsed_row() -> None:
    found = resolve(SHARED, "note_1")
    assert found == [Resolution("ScoreNote", "tables/ScoreNote/", None, NOTE_1_ROW)]
    assert_contents(found, [NOTE_1])
    through = resolve(SHARED / BACH, "note_1")
    assert through == [Resolution("ScoreNote", "tables/ScoreNote/", BACH, NOTE_1_ROW)]
    assert_contents(through, [NOTE_1])


def test_an_event_without_a_pre_parsed_row() -> None:
    found = resolve(SHARED, "projection_5")
    assert found == [Resolution("Projection", None, None, PROJECTION_5_ROW)]
    assert_contents(found, [PROJECTION_5])


def test_a_match_claim_with_its_own_provenance() -> None:
    found = resolve(TABLES / TABLES_MANIFEST, "claim_13")
    assert found == [
        Resolution("MatchClaim", "match_claims.parquet", TABLES_MANIFEST, CLAIM_13_ROW)
    ]
    assert_contents(found, [CLAIM_13])
    (seconds_claim,) = contents(resolve(TABLES / TABLES_MANIFEST, "claim_6"))
    assert seconds_claim is not None
    starts = [held["start"] for held in seconds_claim["table"]["nodes"]]
    assert typed(starts) == typed(CLAIM_6_STARTS)
    assert type(starts[0]["value"]) is int
    assert type(starts[1]["value"]) is float


def test_a_parse() -> None:
    found = resolve(SHARED, "parse_1")
    assert found == [Resolution("Parse", "tables/parses.parquet", None, PARSE_1_ROW)]
    assert_contents(found, [PARSE_1])
    assert_contents(resolve(SHARED / BACH, "parse_1"), [PARSE_1])


def test_a_timeline_as_its_manifest_writes_it() -> None:
    found = resolve(SHARED, "dpt_1")
    assert found == [Resolution("Timeline", BACH, BACH, DPT_1_ROW)]
    assert_contents(found, [DPT_1])
    assert_contents(resolve(SHARED / BACH, "dpt_1"), [DPT_1])
    nested = resolve(TABLES / TABLES_MANIFEST, "clt_1")
    assert nested == [
        Resolution("Timeline", TABLES_MANIFEST, TABLES_MANIFEST, CLT_1_ROW)
    ]
    assert_contents(nested, [CLT_1])


def test_a_table_row_is_read_filtered(monkeypatch: pytest.MonkeyPatch) -> None:
    from timetoshare.tables import registry

    calls: list[tuple[Path, dict[str, Any]]] = []
    original = registry.read_table

    def recorded(path: Path, **keywords: Any) -> Any:
        calls.append((Path(path), keywords))
        return original(path, **keywords)

    monkeypatch.setattr(registry, "read_table", recorded)
    assert_contents(resolve(SHARED, "note_1"), [NOTE_1])
    assert_contents(resolve(SHARED, "parse_1"), [PARSE_1])
    assert calls == [
        (SHARED / "registry.parquet", {"type": "Registry", "ids": ["note_1"]}),
        (SHARED / "tables" / "ScoreNote", {"type": "ScoreNote", "ids": ["note_1"]}),
        (SHARED / "registry.parquet", {"type": "Registry", "ids": ["parse_1"]}),
        (SHARED / "tables" / "parses.parquet", {"type": "Parse", "ids": ["parse_1"]}),
    ]


# Numbers in their forms -----------------------------------------------------------

PROJECTION_4 = {
    "registry": registry_row(
        id="projection_4",
        kind="Projection",
        timeline_id="dpt_2",
        unit="samples",
        number_type="int",
        start=88200,
        duration=44100,
        parse_id="parse_2",
        projection_of={"timeline_id": "clt_2", "event_id": "note_6"},
    ),
    "table": None,
}


def test_an_int_start_is_a_json_integer() -> None:
    assert_contents(resolve(SHARED, "projection_4"), [PROJECTION_4])


def copied(tmp_path: Path) -> Path:
    root = tmp_path / "shared"
    shutil.copytree(SHARED, root)
    return root


def rewrite(path: Path, change: Any) -> None:
    """Rewrite a Parquet file with its table changed, its metadata kept."""
    table = pq.read_table(path)
    pq.write_table(change(table).replace_schema_metadata(table.schema.metadata), path)


def test_a_parse_of_a_table_without_the_log_columns(tmp_path: Path) -> None:
    root = copied(tmp_path)
    rewrite(
        root / "tables" / "parses.parquet",
        lambda table: table.drop_columns(["log", "log_url"]),
    )
    table = {
        key: value
        for key, value in PARSE_1["table"].items()
        if key not in ("log", "log_url")
    }
    assert_contents(resolve(root, "parse_1"), [{**PARSE_1, "table": table}])


def test_an_unreduced_fraction_stays_as_written(tmp_path: Path) -> None:
    root = copied(tmp_path)

    def halves(table: Any) -> Any:
        rows = table.to_pylist()
        for row in rows:
            if row["id"] == "note_1":
                row["start"] = {"numerator": 2, "denominator": 4, "value": None}
        return pa.Table.from_pylist(rows, schema=table.schema)

    rewrite(root / "registry.parquet", halves)
    (found,) = resolve(root, "note_1")
    assert typed(found.row) == typed(
        {**NOTE_1_ROW, "start": {"numerator": 2, "denominator": 4, "value": None}}
    )
    assert_contents(
        [found], [{**NOTE_1, "registry": {**NOTE_1["registry"], "start": [2, 4]}}]
    )


# Further columns of types JSON has no form for -------------------------------------

UTC = datetime.UTC
FURTHER = [
    (
        "recorded",
        pa.timestamp("us", "UTC"),
        datetime.datetime(2026, 11, 27, 21, 30, tzinfo=UTC),
        "2026-11-27T21:30:00.000000Z",
    ),
    (
        "local",
        pa.timestamp("s", "Europe/Berlin"),
        datetime.datetime(2026, 11, 27, 21, 30, tzinfo=UTC),
        "2026-11-27T22:30:00.000+01:00",
    ),
    (
        "naive",
        pa.timestamp("ms"),
        datetime.datetime(2026, 11, 27, 21, 30, 0, 250000),
        "2026-11-27T21:30:00.250",
    ),
    ("day", pa.date32(), datetime.date(2026, 11, 27), "2026-11-27"),
    ("clock", pa.time64("us"), datetime.time(21, 30, 0, 5), "21:30:00.000005"),
    ("held", pa.duration("ms"), datetime.timedelta(seconds=1.5), 1500),
    ("price", pa.decimal128(5, 2), decimal.Decimal("1.50"), "1.50"),
    ("blob", pa.binary(), b"\x00\xffMIDI", "AP9NSURJ"),
    (
        "tags",
        pa.map_(pa.string(), pa.int64()),
        [("b", 2), ("a", 1)],
        [["b", 2], ["a", 1]],
    ),
    ("dates", pa.list_(pa.date32()), [datetime.date(2026, 11, 27)], ["2026-11-27"]),
]
"""Each further column: its name, its type, the value of every row, its
JSON form."""


def with_further(table: Any) -> Any:
    for name, kind, value, _ in FURTHER:
        table = table.append_column(
            pa.field(name, kind), pa.array([value] * len(table), kind)
        )
    parts = pa.array(["soprano"] * len(table)).dictionary_encode()
    return table.append_column("part", parts)


CHECKED = "2026-11-28T08:00:00.000Z"


def with_checked(table: Any) -> Any:
    when = datetime.datetime(2026, 11, 28, 8, tzinfo=UTC)
    kind = pa.timestamp("ms", "UTC")
    return table.append_column(
        pa.field("checked", kind), pa.array([when] * len(table), kind)
    )


def further_copy(tmp_path: Path) -> Path:
    root = copied(tmp_path)
    rewrite(root / "tables" / "ScoreNote" / "part_a.parquet", with_further)
    rewrite(root / "registry.parquet", with_checked)
    assert package_problems(root / "package.yaml") == []
    return root


def test_each_further_type_has_one_json_form(tmp_path: Path) -> None:
    root = further_copy(tmp_path)
    table = {
        **NOTE_1["table"],
        **{name: form for name, _, _, form in FURTHER},
        "part": "soprano",
    }
    registry = {**NOTE_1["registry"], "checked": CHECKED}
    (found,) = resolve(root, "note_1")
    assert typed(found.row) == typed({**NOTE_1_ROW, "checked": CHECKED})
    assert_contents([found], [{"registry": registry, "table": table}])
    assert_contents(resolve(root / BACH, "note_1"), [found.content])


def test_a_registry_keeping_vanished_in(tmp_path: Path) -> None:
    root = copied(tmp_path)

    def vanished(table: Any) -> Any:
        values = [
            "parse_9" if id == "note_1" else None for id in table["id"].to_pylist()
        ]
        return table.append_column(
            pa.field("vanished_in", pa.string()), pa.array(values, pa.string())
        )

    rewrite(root / "registry.parquet", vanished)
    assert package_problems(root / "package.yaml") == []
    (found,) = resolve(root, "note_1")
    assert found.row == {**NOTE_1_ROW, "vanished_in": "parse_9"}
    assert_contents(
        [found],
        [{**NOTE_1, "registry": {**NOTE_1["registry"], "vanished_in": "parse_9"}}],
    )


# Git LFS pointers ------------------------------------------------------------------


def pointer_message(name: str) -> str:
    return (
        f"the file '{name}' is a Git LFS pointer: its content was not fetched; "
        "run git lfs pull"
    )


POINTER = (
    b"version https://git-lfs.github.com/spec/v1\n"
    b"oid sha256:" + b"ab" * 32 + b"\nsize 2048\n"
)
"""A Git LFS pointer file, written by hand."""


def pointer_cases(tmp_path: Path) -> list[tuple[Path, str, str]]:
    """Each path resolved through, an ID and the message expected."""
    registry = package_fixture_path("rejections", "registry_lfs_pointer")
    root = copied(tmp_path)
    (root / "tables" / "MatchClaim" / "part_a.parquet").write_bytes(POINTER)
    claims = pointer_message("tables/MatchClaim/part_a.parquet")
    return [
        (registry, "note_1", pointer_message("registry.parquet")),
        (registry / BACH, "note_1", pointer_message("registry.parquet")),
        (root, "claim_1", claims),
        (root / BACH, "claim_1", claims),
    ]


def test_a_git_lfs_pointer_is_refused(tmp_path: Path) -> None:
    for path, id, message in pointer_cases(tmp_path):
        with pytest.raises(ValueError) as raised:
            resolve(path, id)
        assert str(raised.value) == message, path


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
            [
                resolution_json(
                    "ScoreNote", "tables/ScoreNote/", None, NOTE_1_ROW, NOTE_1
                )
            ],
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


def test_the_command_prints_a_further_column(
    capsys: pytest.CaptureFixture, tmp_path: Path
) -> None:
    root = further_copy(tmp_path)
    status, out, err = run(capsys, str(root), "note_1")
    assert (status, err) == (0, "")
    assert out == dumps(
        [resolution.to_dict() for resolution in resolve(root, "note_1")], "json"
    )
    assert json.loads(out)[0]["row"]["checked"] == CHECKED


def test_the_command_on_a_git_lfs_pointer(
    capsys: pytest.CaptureFixture, tmp_path: Path
) -> None:
    for path, id, message in pointer_cases(tmp_path):
        assert run(capsys, str(path), id) == (2, "", f"timetoshare: {message}\n")
