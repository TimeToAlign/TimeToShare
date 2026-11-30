"""Packages: ``package.yaml``, tables read from folders, and the package check.

The strategy is the README's section "Packages".
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import sys
from fractions import Fraction
from importlib import import_module
from pathlib import Path
from typing import Any

import pytest

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")
pc = pytest.importorskip("pyarrow.compute")

from timetoshare import (  # noqa: E402
    SchemaValidationError,
    UnsupportedVersionError,
    dumps,
    load_package_schema,
    load_schema,
    loads,
    package_schema_path,
    validate_package,
    with_bare_ids,
    with_file_ids,
)
from timetoshare.tables import (  # noqa: E402
    MATCH_CLAIM_SCHEMA,
    NON_EVENT_KINDS,
    REGISTRY_SCHEMA,
    TYPE_METADATA_KEY,
    VERSION_METADATA_KEY,
    Resolution,
    TableError,
    check_match_claims,
    check_registry,
    is_table_resource,
    match_claim_problems,
    package_fixture_path,
    package_problems,
    read_table,
    registry_problems,
    resolve,
    table_files,
    write_non_event_rows,
)

bundle_package_schema = import_module("timetoshare.validate").bundle_package_schema
package_module = import_module("timetoshare.tables.package")

SHARED = package_fixture_path("shared")
CASES = sorted(path.name for path in package_fixture_path("rejections").iterdir())
ACCEPTED = sorted(path.name for path in package_fixture_path("acceptances").iterdir())


def _read(path: Path) -> Any:
    return loads(path.read_text(encoding="utf-8"))


def _problems(path: Path) -> list[dict[str, Any]]:
    return [
        {
            "code": problem.code,
            "file": problem.file,
            "row": problem.row,
            "path": list(problem.path),
            "message": problem.message,
        }
        for problem in package_problems(path / "package.yaml")
    ]


def _refusal(call: Any) -> tuple[Any, ...]:
    with pytest.raises(SchemaValidationError) as raised:
        call()
    return raised.value.code, raised.value.path, raised.value.message


# The package schema


def test_the_package_schema_lies_beside_the_manifest_schema() -> None:
    document = json.loads(package_schema_path().read_text(encoding="utf-8"))
    assert package_schema_path().name == "package.schema.json"
    assert package_schema_path().parent.name == "0.2.0"
    assert document["$id"] == (
        "https://timetoalign.github.io/timetoshare/0.2.0/package.schema.json"
    )
    assert document["required"] == ["timetoshare", "manifests", "tables"]
    assert list(document["properties"]) == [
        "timetoshare",
        "id",
        "name",
        "meta",
        "manifests",
        "tables",
    ]
    outside = sorted(
        {
            node["$ref"]
            for node in _nodes(document)
            if isinstance(node, dict) and not node.get("$ref", "#").startswith("#")
        }
    )
    assert outside == [
        "timetoshare.schema.json#/$defs/Descriptor",
        "timetoshare.schema.json#/$defs/IriReference",
        "timetoshare.schema.json#/$defs/Meta",
        "timetoshare.schema.json#/$defs/Name",
    ]


def _nodes(value: Any) -> list[Any]:
    found = [value]
    if isinstance(value, dict):
        for item in value.values():
            found.extend(_nodes(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_nodes(item))
    return found


def test_the_package_schema_is_bundled_with_what_it_reaches() -> None:
    document = json.loads(package_schema_path().read_text(encoding="utf-8"))
    bundled = load_package_schema()
    assert bundled == bundle_package_schema(document, load_schema())
    assert list(bundled["$defs"]) == [
        "Table",
        "Descriptor",
        "Name",
        "Meta",
        "IriReference",
    ]
    for name in ("Descriptor", "Name", "Meta", "IriReference"):
        assert bundled["$defs"][name] == load_schema()["$defs"][name]
    references = [
        node["$ref"]
        for node in _nodes(bundled)
        if isinstance(node, dict) and "$ref" in node
    ]
    assert references
    assert all(reference.startswith("#/$defs/") for reference in references)
    assert all(
        reference.removeprefix("#/$defs/") in bundled["$defs"]
        for reference in references
    )


def test_a_package_schema_reaching_elsewhere_or_redefining_is_refused() -> None:
    other = {"properties": {"a": {"$ref": "https://example.org/other.json"}}}
    with pytest.raises(ValueError) as raised:
        bundle_package_schema(other, load_schema())
    assert str(raised.value) == (
        "reference 'https://example.org/other.json' leads to no definition of the "
        "manifest schema"
    )
    clash = {
        "properties": {"a": {"$ref": "timetoshare.schema.json#/$defs/Descriptor"}},
        "$defs": {"Descriptor": {}},
    }
    with pytest.raises(ValueError) as raised:
        bundle_package_schema(clash, load_schema())
    assert str(raised.value) == "both schemas define 'Descriptor'"


def test_one_descriptor_for_resources_and_tables() -> None:
    definitions = load_schema()["$defs"]
    descriptor = definitions["Descriptor"]
    assert list(descriptor["properties"]) == ["url", "media_type", "size", "integrity"]
    assert descriptor["required"] == ["url"]
    resource = definitions["Resource"]
    assert resource["allOf"] == [{"$ref": "#/$defs/Descriptor"}]
    assert list(resource["properties"]) == ["id", "type", "timelines"]
    assert resource["required"] == ["id", "type", "timelines"]
    table = load_package_schema()["$defs"]["Table"]
    assert table["allOf"] == [{"$ref": "#/$defs/Descriptor"}]
    assert list(table["properties"]) == ["type"]
    assert table["required"] == ["type"]


# validate_package


def test_the_shared_and_the_smallest_package_validate() -> None:
    validate_package(_read(SHARED / "package.yaml"))
    validate_package({"timetoshare": "0.2.0", "manifests": [], "tables": []})


def _package(**members: Any) -> dict[str, Any]:
    return {
        "timetoshare": "0.2.0",
        "manifests": [{"url": "a.yaml"}],
        "tables": [],
        **members,
    }


FOLDER = {"type": "ScoreNote", "url": "tables/ScoreNote/"}
FILE = {"type": "MatchClaim", "url": "match_claims.parquet"}
DIGEST = {"algorithm": "SHA-256", "digest": "00ff"}

PACKAGE_REFUSALS = [
    (
        {"manifests": [], "tables": []},
        ("not_a_package", (), "not a TimeToShare package"),
    ),
    ([], ("not_a_package", (), "not a TimeToShare package")),
    (
        {"timetoshare": "0.2.0", "manifests": []},
        ("schema", (), "'tables' is a required property"),
    ),
    (
        _package(tables=[{"url": "x.parquet"}]),
        ("schema", ("tables", 0), "'type' is a required property"),
    ),
    (
        _package(manifests=[{"url": "a.yaml", "size": -1}]),
        ("schema", ("manifests", 0, "size"), "-1 is less than the minimum of 0"),
    ),
    (
        _package(manifests=[{"url": "a.yaml"}, {"url": "a.yaml"}]),
        (
            "duplicate_url",
            ("manifests", 1, "url"),
            "the manifest 'a.yaml' is listed twice, first at #/manifests/0/url",
        ),
    ),
    (
        _package(tables=[FOLDER, FOLDER]),
        (
            "duplicate_url",
            ("tables", 1, "url"),
            "the table 'tables/ScoreNote/' of the type ScoreNote is listed "
            "twice, first at #/tables/0/url",
        ),
    ),
    (
        _package(tables=[FILE, {**FOLDER, "size": 1024}]),
        (
            "folder_descriptor",
            ("tables", 1, "size"),
            "'tables/ScoreNote/' names a folder, which has no size",
        ),
    ),
    (
        _package(tables=[{**FOLDER, "integrity": DIGEST}]),
        (
            "folder_descriptor",
            ("tables", 0, "integrity"),
            "'tables/ScoreNote/' names a folder, which has no integrity",
        ),
    ),
    (
        _package(manifests=[{"url": "manifests/", "size": 3}]),
        (
            "folder_descriptor",
            ("manifests", 0, "size"),
            "'manifests/' names a folder, which has no size",
        ),
    ),
]


@pytest.mark.parametrize(("value", "expected"), PACKAGE_REFUSALS)
def test_each_package_refusal(value: Any, expected: tuple[Any, ...]) -> None:
    assert _refusal(lambda: validate_package(value)) == expected


def test_a_package_of_another_version() -> None:
    with pytest.raises(UnsupportedVersionError) as raised:
        validate_package(_package(timetoshare="0.1.0"))
    assert str(raised.value) == (
        'unsupported TimeToShare version "0.1.0"; this package reads 0.2.0 only'
    )


def test_a_file_with_size_and_integrity_validates() -> None:
    validate_package(_package(tables=[{**FILE, "size": 1024, "integrity": DIGEST}]))


def test_one_url_under_two_types_validates() -> None:
    validate_package(_package(tables=[FOLDER, {**FOLDER, "type": "Box"}]))


# read_table


def _resources() -> list[tuple[str, dict[str, Any]]]:
    return [
        (manifest, resource)
        for manifest in _read(SHARED / "expected.yaml")["read"]
        for resource in with_bare_ids(_read(SHARED / manifest))["resources"]
    ]


@pytest.mark.parametrize(
    ("manifest", "resource"),
    _resources(),
    ids=lambda value: value if isinstance(value, str) else value["id"],
)
def test_a_resource_reads_its_rows_from_a_shared_folder(
    manifest: str, resource: dict[str, Any]
) -> None:
    expected = _read(SHARED / "expected.yaml")["read"][manifest][resource["id"]]
    folder = (SHARED / manifest).parent / resource["url"]
    table = read_table(folder, timelines=resource["timelines"])
    assert sorted(table.column("id").to_pylist()) == expected
    assert table.schema.metadata == {
        TYPE_METADATA_KEY.encode(): resource["type"].encode()
    }
    check = check_match_claims if resource["type"] == "MatchClaim" else check_registry
    check(table, _read(SHARED / manifest))
    if resource["type"] == "Registry":
        notes = "ScoreNote" if manifest == "bach.tts.yaml" else "MidiNote"
        assert set(table.column("kind").to_pylist()) == {notes, "Projection"}


def test_the_expected_reads_are_stated() -> None:
    assert _read(SHARED / "expected.yaml")["read"] == {
        "bach.tts.yaml": {
            "resource_1": ["claim_1", "claim_2", "claim_5"],
            "resource_2": [
                "note_1",
                "note_2",
                "note_3",
                "note_4",
                "projection_1",
                "projection_2",
                "projection_7",
                "projection_9",
            ],
        },
        "handel.tts.yaml": {
            "resource_1": ["claim_3", "claim_4"],
            "resource_2": [
                "note_5",
                "note_6",
                "note_7",
                "projection_3",
                "projection_4",
                "projection_5",
                "projection_6",
                "projection_8",
            ],
        },
    }


def test_a_folder_reads_the_provenance_each_row_states() -> None:
    table = read_table(SHARED / "tables" / "MatchClaim")
    assert (
        table.column("provenance").to_pylist()
        == [
            {
                "stated_by": None,
                "date": "2026-11-20",
                "method": "imported",
                "service": "https://example.org/aligner",
                "basis": None,
                "match": None,
                "note": None,
                "beliefs": None,
            }
        ]
        * 5
    )


def test_a_match_claim_is_kept_where_two_of_its_timelines_are_listed() -> None:
    # claim_1, claim_2 and claim_5 lie on clt_1 and dpt_1, claim_3 and
    # claim_4 on clt_2 and dpt_2: one listed timeline of a claim on two does
    # not make it belong to a manifest.
    folder = SHARED / "tables" / "MatchClaim"
    assert read_table(folder, timelines=["dpt_1"]).column("id").to_pylist() == []
    both = read_table(folder, timelines=["clt_1", "dpt_1", "dpt_2"])
    assert sorted(both.column("id").to_pylist()) == ["claim_1", "claim_2", "claim_5"]


def test_a_match_claim_on_one_timeline_is_kept_where_it_is_listed(
    tmp_path: Path,
) -> None:
    whole = read_table(SHARED / "tables" / "MatchClaim")
    rows = whole.filter(pc.equal(whole["id"], "claim_1")).to_pylist()
    for node in rows[0]["nodes"]:
        node["timeline_id"] = "dpt_1"
    rows[0]["nodes"][1]["event_id"] = "note_other"
    pq.write_table(
        pa.Table.from_pylist(rows, schema=whole.schema), tmp_path / "c.parquet"
    )
    kept = read_table(tmp_path / "c.parquet", timelines=["dpt_1"])
    assert kept.column("id").to_pylist() == ["claim_1"]
    assert len(read_table(tmp_path / "c.parquet", timelines=["dpt_2"])) == 0


def test_without_timelines_every_row_and_with_none_no_row() -> None:
    assert len(read_table(SHARED / "tables" / "MatchClaim")) == 5
    assert len(read_table(SHARED / "tables" / "ScoreNote")) == 4
    assert len(read_table(SHARED / "tables" / "MidiNote")) == 3
    assert len(read_table(SHARED / "registry.parquet")) == 33
    assert len(read_table(SHARED / "registry.parquet", timelines=[])) == 0


def test_ids_keep_the_rows_of_those_ids() -> None:
    registry = SHARED / "registry.parquet"
    table = read_table(registry, ids=["resource_1", "note_5", "projection_5", "ghost"])
    assert sorted(
        zip(
            table.column("id").to_pylist(),
            table.column("location").to_pylist(),
            strict=True,
        )
    ) == [
        ("note_5", "tables/MidiNote/"),
        ("projection_5", None),
        ("resource_1", "bach.tts.yaml"),
        ("resource_1", "handel.tts.yaml"),
    ]
    assert table.schema.metadata == {TYPE_METADATA_KEY.encode(): b"Registry"}
    both = read_table(
        registry, ids=["projection_5", "projection_1"], timelines=["clt_3"]
    )
    assert both.column("id").to_pylist() == ["projection_5"]
    assert len(read_table(registry, ids=[])) == 0
    content = read_table(SHARED / "tables" / "ScoreNote", ids=["note_4"])
    assert content.to_pylist() == [
        {
            "id": "note_4",
            "specific_pitch": {"fifths": 4, "octave": 4},
            "staff": 1,
            "voice": 1,
        }
    ]


def test_each_resolution_states_a_row_of_the_registry() -> None:
    cases = [
        (SHARED, _read(SHARED / "expected.yaml")["resolutions"]),
        *(
            (directory, expected["resolutions"])
            for directory in sorted(package_fixture_path("acceptances").iterdir())
            if "resolutions" in (expected := _read(directory / "expected.yaml"))
        ),
    ]
    assert [directory.name for directory, _ in cases] == [
        "shared",
        "external_location",
        "re_parsable_event",
        "registry_in_parts",
        "timeline_in_two_manifests",
    ]
    for directory, resolutions in cases:
        registry = next(
            directory / entry["url"]
            for entry in _read(directory / "package.yaml")["tables"]
            if entry["type"] == "Registry"
        )
        for case in resolutions:
            rows = read_table(registry, ids=[case["id"]]).to_pylist()
            for found in case["found"]:
                assert found["row"] in rows, (directory.name, case)
                assert found["kind"] == found["row"]["kind"]
                assert found["location"] == found["row"]["location"]
            if case["path"] == ".":
                assert sorted((row["location"] or "", row["kind"]) for row in rows) == [
                    (found["location"] or "", found["kind"]) for found in case["found"]
                ]
            resolved = resolve(directory / case["path"], case["id"])
            assert resolved == [
                Resolution(
                    found["kind"], found["location"], found["manifest"], found["row"]
                )
                for found in case["found"]
            ], (directory.name, case)


def test_a_folder_holds_its_parquet_files_alone(tmp_path: Path) -> None:
    source = SHARED / "tables" / "ScoreNote"
    assert [file.name for file in table_files(source)] == [
        "part_a.parquet",
        "part_b.parquet",
    ]
    folder = tmp_path / "ScoreNote"
    shutil.copytree(source, folder)
    for name in (".part_c.parquet", "_part_d.parquet"):
        shutil.copy(source / "part_a.parquet", folder / name)
    (folder / "notes.txt").write_text("not a table\n", encoding="utf-8")
    (folder / "sub").mkdir()
    shutil.copy(source / "part_a.parquet", folder / "sub" / "part_e.parquet")
    assert [file.name for file in table_files(folder)] == [
        "part_a.parquet",
        "part_b.parquet",
    ]
    assert read_table(folder).equals(read_table(source))
    single = read_table(source / "part_b.parquet")
    assert single.column("id").to_pylist() == ["note_3", "note_4"]


def _copied(tmp_path: Path) -> Path:
    shutil.copytree(SHARED, tmp_path / "package")
    return tmp_path / "package"


def _rewrite(path: Path, change: Any = None, **metadata: str | None) -> None:
    """Rewrite a Parquet file with its table changed and its metadata merged
    (a ``None`` value drops a key)."""
    table = pq.read_table(path)
    merged = {
        key.decode(): value.decode()
        for key, value in (table.schema.metadata or {}).items()
    }
    if change is not None:
        table = change(table)
    merged.update(metadata)
    pq.write_table(
        table.replace_schema_metadata(
            {k: v for k, v in merged.items() if v is not None}
        ),
        path,
    )


def _table_refusal(call: Any) -> tuple[Any, ...]:
    with pytest.raises(TableError) as raised:
        call()
    problem = raised.value.problem
    return problem.code, problem.row, problem.column, problem.message


def _with_stem(kind: Any) -> Any:
    def change(table: Any) -> Any:
        values = [1] * len(table) if kind == pa.int64() else ["up"] * len(table)
        return table.append_column(pa.field("stem", kind), pa.array(values, kind))

    return change


def test_a_column_of_two_types_in_one_folder_is_refused(tmp_path: Path) -> None:
    folder = _copied(tmp_path) / "tables" / "ScoreNote"
    _rewrite(folder / "part_a.parquet", _with_stem(pa.int64()))
    _rewrite(folder / "part_b.parquet", _with_stem(pa.string()))
    assert _table_refusal(lambda: read_table(folder)) == (
        "column_type_mismatch",
        None,
        ("stem",),
        "the column 'stem' is int64 in 'part_a.parquet' and string in 'part_b.parquet'",
    )


def test_a_locator_of_text_in_one_part_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "package"
    shutil.copytree(package_fixture_path("acceptances", "registry_in_parts"), root)

    def as_text(table: Any) -> Any:
        index = table.column_names.index("locator")
        text = pa.array([None] * len(table), pa.string())
        return table.set_column(index, "locator", text)

    _rewrite(root / "registry" / "part_b.parquet", as_text)
    assert _table_refusal(lambda: read_table(root / "registry")) == (
        "column_type_mismatch",
        None,
        ("locator",),
        "the column 'locator' is list<element: struct<name: string, value: "
        "string>> in 'part_a.parquet' and string in 'part_b.parquet'",
    )


def test_a_column_a_file_lacks_reads_as_null(tmp_path: Path) -> None:
    folder = _copied(tmp_path) / "tables" / "ScoreNote"
    _rewrite(folder / "part_a.parquet", _with_stem(pa.int64()))
    assert read_table(folder).column("stem").to_pylist() == [1] * 2 + [None] * 2


def test_the_type_of_a_table(tmp_path: Path) -> None:
    folder = _copied(tmp_path) / "tables" / "ScoreNote"
    assert _table_refusal(lambda: read_table(folder, type="MatchClaim")) == (
        "table_type",
        None,
        (),
        "'part_a.parquet' holds the type ScoreNote, not MatchClaim",
    )
    _rewrite(folder / "part_b.parquet", **{TYPE_METADATA_KEY: "MatchClaim"})
    assert _table_refusal(lambda: read_table(folder)) == (
        "table_type",
        None,
        (),
        "'part_a.parquet' holds the type ScoreNote and 'part_b.parquet' the type "
        "MatchClaim",
    )
    for name in ("part_a.parquet", "part_b.parquet"):
        _rewrite(folder / name, **{TYPE_METADATA_KEY: None})
    assert _table_refusal(lambda: read_table(folder)) == (
        "table_type",
        None,
        (),
        "the table names no type: no file states 'timetoshare:type'",
    )
    table = read_table(folder, type="ScoreNote", ids=["note_3", "note_1"])
    assert sorted(table.column("id").to_pylist()) == ["note_1", "note_3"]


def test_timelines_need_the_column_naming_a_rows_timeline(tmp_path: Path) -> None:
    package = _copied(tmp_path)
    # A pre-parsed table holds no timeline: its rows are read by ID.
    assert _table_refusal(
        lambda: read_table(package / "tables" / "ScoreNote", timelines=["dpt_1"])
    ) == (
        "schema_violation",
        None,
        ("timeline_id",),
        "the table has no column 'timeline_id'",
    )
    registry = package / "registry.parquet"
    _rewrite(registry, lambda table: table.drop_columns(["timeline_id", "id"]))
    assert len(read_table(registry)) == 33
    assert _table_refusal(lambda: read_table(registry, timelines=["dpt_1"])) == (
        "schema_violation",
        None,
        ("timeline_id",),
        "the table has no column 'timeline_id'",
    )
    assert _table_refusal(lambda: read_table(registry, ids=["projection_1"])) == (
        "schema_violation",
        None,
        ("id",),
        "the table has no column 'id'",
    )


def test_a_missing_table_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_table(tmp_path / "missing")


_READ_IN_A_CHILD = """
import json, sys
from timetoshare.tables import read_table
timelines = json.loads(sys.argv[2])
table = read_table(sys.argv[1], timelines=timelines)
print(json.dumps({
    "rows": table.num_rows,
    "columns": table.schema.names,
    "metadata": {k.decode(): v.decode() for k, v in table.schema.metadata.items()},
}))
"""
"""Read a table in a child process and print what it holds, so that a crash
fails the test instead of ending the test run."""


def _read_in_a_child(path: Path, timelines: list[str] | None) -> Any:
    done = subprocess.run(
        [sys.executable, "-c", _READ_IN_A_CHILD, str(path), json.dumps(timelines)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stderr) == (0, "")
    return json.loads(done.stdout)


_NO_MATCH_CLAIM = {
    "rows": 0,
    "columns": MATCH_CLAIM_SCHEMA.names,
    "metadata": {TYPE_METADATA_KEY: "MatchClaim"},
}


def test_a_filter_keeping_no_match_claim() -> None:
    folder = SHARED / "tables" / "MatchClaim"
    assert _read_in_a_child(folder, ["clt_3"]) == _NO_MATCH_CLAIM


def test_a_match_claim_file_without_rows(
    tmp_path: Path,
) -> None:
    path = tmp_path / "empty.parquet"
    metadata = pq.read_schema(SHARED / "tables" / "MatchClaim" / "part_a.parquet")
    pq.write_table(
        MATCH_CLAIM_SCHEMA.empty_table().replace_schema_metadata(metadata.metadata),
        path,
    )
    assert _read_in_a_child(path, None) == _NO_MATCH_CLAIM


# package_problems


def test_the_shared_package_has_no_problem() -> None:
    assert _problems(SHARED) == []


def test_every_acceptance_is_stated() -> None:
    assert ACCEPTED == [
        "claim_on_three_timelines",
        "external_location",
        "external_table_entry",
        "re_parsable_event",
        "recording_resource",
        "registry_in_parts",
        "timeline_in_two_manifests",
    ]


@pytest.mark.parametrize("case", ACCEPTED)
def test_each_accepted_package(case: str) -> None:
    directory = package_fixture_path("acceptances", case)
    assert _read(directory / "expected.yaml")["problems"] == []
    assert _problems(directory) == []


def test_a_claim_belongs_to_a_manifest_holding_two_of_its_timelines() -> None:
    # claim_6 lies on clt_1 and dpt_1 (Bach's) and dpt_2 (Handel's). Read for
    # Bach's manifest it is kept whole, its node on dpt_2 included, and is
    # no problem there; read for Handel's, which holds one of its timelines,
    # it is not kept. Checked against Handel's manifest, its two other nodes
    # name timelines Handel's manifest lacks.
    directory = package_fixture_path("acceptances", "claim_on_three_timelines")
    tables = directory / "tables/MatchClaim"
    read = {}
    for name in ("bach.tts.yaml", "handel.tts.yaml"):
        timelines = with_bare_ids(_read(directory / name))["resources"][0]["timelines"]
        read[name] = read_table(tables, timelines=timelines)
    held = read["bach.tts.yaml"]
    bach = held.filter(pc.equal(held["id"], "claim_6"))
    assert [node["timeline_id"] for node in bach.column("nodes")[0].as_py()] == [
        "clt_1",
        "dpt_2",
        "dpt_1",
    ]
    assert match_claim_problems(bach, _read(directory / "bach.tts.yaml")) == []
    assert "claim_6" not in read["handel.tts.yaml"].column("id").to_pylist()
    whole = read_table(tables)
    claim = whole.filter(pc.equal(whole["id"], "claim_6"))
    found = [
        (problem.code, problem.column, problem.message)
        for problem in match_claim_problems(claim, _read(directory / "handel.tts.yaml"))
    ]
    assert found == [
        (
            "unknown_timeline",
            ("nodes", 0, "timeline_id"),
            "the manifest has no timeline 'clt_1'",
        ),
        (
            "unknown_timeline",
            ("nodes", 2, "timeline_id"),
            "the manifest has no timeline 'dpt_1'",
        ),
    ]


def test_an_external_table_entry_changes_no_read() -> None:
    directory = package_fixture_path("acceptances", "external_table_entry")
    tables = _read(directory / "package.yaml")["tables"]
    assert tables == [
        *_read(SHARED / "package.yaml")["tables"],
        {
            "media_type": "application/vnd.apache.parquet",
            "type": "ScoreNote",
            "url": "https://example.org/tables/score_notes.parquet",
        },
    ]
    expected = _read(directory / "expected.yaml")["read"]
    assert expected == _read(SHARED / "expected.yaml")["read"]
    for manifest, by_resource in expected.items():
        for resource in with_bare_ids(_read(directory / manifest))["resources"]:
            folder = (directory / manifest).parent / resource["url"]
            table = read_table(folder, timelines=resource["timelines"])
            assert sorted(table.column("id").to_pylist()) == by_resource[resource["id"]]


def test_a_registry_in_parts_reads_as_the_shared_one() -> None:
    directory = package_fixture_path("acceptances", "registry_in_parts")
    assert [file.name for file in table_files(directory / "registry")] == [
        "part_a.parquet",
        "part_b.parquet",
    ]
    assert not (directory / "registry.parquet").exists()
    whole = read_table(SHARED / "registry.parquet")
    parts = read_table(directory / "registry")
    assert parts.to_pylist() == whole.to_pylist()
    expected = _read(directory / "expected.yaml")
    assert expected["read"] == _read(SHARED / "expected.yaml")["read"]
    assert expected["resolutions"] == _read(SHARED / "expected.yaml")["resolutions"]
    for manifest, by_resource in expected["read"].items():
        for resource in with_bare_ids(_read(directory / manifest))["resources"]:
            folder = (directory / manifest).parent / resource["url"]
            table = read_table(folder, timelines=resource["timelines"])
            assert sorted(table.column("id").to_pylist()) == by_resource[resource["id"]]


def test_the_recording_is_the_one_change() -> None:
    directory = package_fixture_path("acceptances", "recording_resource")
    bach = _read(directory / "bach.tts.yaml")
    assert bach["resources"][:2] == _read(SHARED / "bach.tts.yaml")["resources"]
    assert bach["resources"][2:] == [
        {
            "id": "#resource_3",
            "type": "Audio",
            "timelines": ["#dpt_1"],
            "url": "bach/recording.flac",
            "media_type": "audio/flac",
        }
    ]
    assert not (directory / "bach" / "recording.flac").exists()


def test_a_shared_timeline_keeps_its_event_rows_in_both_manifests() -> None:
    directory = package_fixture_path("acceptances", "timeline_in_two_manifests")
    package = ["clt_1", "dpt_1", "clt_2", "dpt_2"]
    for name in ("bach.tts.yaml", "handel.tts.yaml"):
        manifest = with_bare_ids(_read(directory / name))
        resource = manifest["resources"][1]
        assert "dpt_1" in resource["timelines"]
        table = read_table(directory / "registry.parquet", timelines=["dpt_1"])
        assert sorted(table.column("id").to_pylist()) == [
            "projection_1",
            "projection_2",
            "projection_7",
            "projection_9",
        ]
        check_registry(table, _read(directory / name), projected_timelines=package)
    # The Projections on dpt_1 stand for Bach's notes on clt_1: read for
    # Handel without the package's timelines, they name a timeline Handel's
    # manifest lacks.
    check_registry(table, _read(directory / "bach.tts.yaml"))
    with pytest.raises(TableError) as error:
        check_registry(table, _read(directory / "handel.tts.yaml"))
    assert str(error.value) == "the manifest has no timeline 'clt_1'"


def test_every_rejection_is_stated() -> None:
    assert CASES == [
        "axis_mismatch",
        "chunk_without_start",
        "claim_across_manifests",
        "claim_across_three_manifests",
        "claim_of_one_node",
        "claim_repeating_a_node",
        "column_in_two_types",
        "end_on_some_nodes",
        "event_table_listed_twice",
        "file_in_a_listed_folder",
        "file_of_another_type",
        "folder_with_size",
        "foreign_table",
        "locator_twice",
        "missing_content",
        "nomatch_with_coordinates",
        "non_event_row_with_a_position",
        "parse_table_listed_twice",
        "projection_of_its_own_timeline",
        "projection_of_no_timeline",
        "projection_of_on_another_kind",
        "registry_id_in_two_parts",
        "registry_id_twice",
        "registry_lfs_pointer",
        "registry_listed_twice",
        "registry_missing",
        "resource_naming_no_table",
        "row_of_no_manifest",
        "second_nomatch_on_a_timeline",
        "stale_non_event_row",
        "table_listed_twice",
        "timeline_unlisted",
        "unknown_location",
        "unknown_node_parse",
        "unknown_parse",
        "unregistered_id",
        "version_mismatch",
    ]


@pytest.mark.parametrize("case", CASES)
def test_each_rejected_package(case: str) -> None:
    directory = package_fixture_path("rejections", case)
    assert _problems(directory) == _read(directory / "expected.yaml")["problems"]


EXPECTED = {
    "row_of_no_manifest": [
        ("unknown_timeline", "registry.parquet", 33, ["timeline_id"])
    ],
    "claim_across_manifests": [
        ("claim_across_manifests", "tables/MatchClaim/part_a.parquet", 2, ["nodes"])
    ],
    "claim_across_three_manifests": [
        ("claim_across_manifests", "tables/MatchClaim/part_a.parquet", 5, ["nodes"])
    ],
    "claim_of_one_node": [
        ("claim_nodes", "tables/MatchClaim/part_a.parquet", 1, ["nodes"])
    ],
    "claim_repeating_a_node": [
        ("claim_nodes", "tables/MatchClaim/part_a.parquet", 1, ["nodes", 2])
    ],
    "second_nomatch_on_a_timeline": [
        (
            "claim_events",
            "tables/MatchClaim/part_a.parquet",
            1,
            ["nodes", 2, "event_id"],
        ),
        ("claim_nodes", "tables/MatchClaim/part_a.parquet", 1, ["nodes", 2]),
    ],
    "nomatch_with_coordinates": [
        ("claim_anchors", "tables/MatchClaim/part_a.parquet", 1, ["nodes", 1, "start"])
    ],
    "end_on_some_nodes": [
        ("claim_anchors", "tables/MatchClaim/part_a.parquet", 3, ["nodes", 1, "end"])
    ],
    "chunk_without_start": [
        ("claim_anchors", "tables/MatchClaim/part_a.parquet", 1, ["nodes", 1, "start"])
    ],
    "unknown_node_parse": [
        (
            "unknown_parse",
            "tables/MatchClaim/part_a.parquet",
            0,
            ["nodes", 1, "parse_id"],
        )
    ],
    "column_in_two_types": [
        ("column_type_mismatch", "tables/ScoreNote/", None, ["stem"])
    ],
    "version_mismatch": [
        ("version_mismatch", "tables/ScoreNote/part_b.parquet", None, [])
    ],
    "resource_naming_no_table": [
        ("unknown_table", "bach.tts.yaml", None, ["resources", 2, "url"])
    ],
    "folder_with_size": [
        ("folder_descriptor", "package.yaml", None, ["tables", 3, "size"])
    ],
    "timeline_unlisted": [
        ("unlisted_timeline", "registry.parquet", 24, ["timeline_id"]),
        ("unlisted_timeline", "registry.parquet", 25, ["timeline_id"]),
    ],
    "axis_mismatch": [("axis_mismatch", "registry.parquet", 29, ["unit"])],
    "file_of_another_type": [
        ("table_type", "tables/ScoreNote/part_b.parquet", None, [])
    ],
    "table_listed_twice": [
        ("duplicate_url", "package.yaml", None, ["tables", 5, "url"])
    ],
    "file_in_a_listed_folder": [
        ("duplicate_table", "package.yaml", None, ["tables", 5, "type"]),
        ("duplicate_url", "package.yaml", None, ["tables", 5, "url"]),
    ],
    "registry_missing": [("missing_registry", "package.yaml", None, ["tables"])],
    "registry_listed_twice": [
        ("duplicate_registry", "package.yaml", None, ["tables", 5, "type"])
    ],
    "parse_table_listed_twice": [
        ("duplicate_table", "package.yaml", None, ["tables", 5, "type"])
    ],
    "event_table_listed_twice": [
        ("duplicate_table", "package.yaml", None, ["tables", 5, "type"])
    ],
    "unknown_parse": [("unknown_parse", "registry.parquet", 30, ["parse_id"])],
    "unknown_location": [("unknown_location", "registry.parquet", 18, ["location"])],
    "missing_content": [("missing_content", "registry.parquet", 21, ["location"])],
    "unregistered_id": [
        ("unregistered_id", "tables/ScoreNote/part_b.parquet", 2, ["id"])
    ],
    "locator_twice": [("duplicate_locator", "registry.parquet", 29, ["locator"])],
    "registry_id_twice": [("duplicate_id", "registry.parquet", 33, ["id"])],
    "registry_id_in_two_parts": [
        ("duplicate_id", "registry/part_b.parquet", 7, ["id"])
    ],
    "registry_lfs_pointer": [
        ("lfs_pointer", "package.yaml", None, ["tables", 0, "url"])
    ],
    "foreign_table": [("foreign_table", "tables/features.parquet", None, [])],
    "non_event_row_with_a_position": [
        ("schema_violation", "registry.parquet", 0, [column])
        for column in ("unit", "number_type", "start")
    ],
    "stale_non_event_row": [
        ("stale_non_event_row", "registry.parquet", 0, ["kind"]),
        ("stale_non_event_row", "registry.parquet", 4, ["id"]),
        ("stale_non_event_row", "registry.parquet", None, ["id"]),
    ],
    "projection_of_its_own_timeline": [
        (
            "invalid_projection_of",
            "registry.parquet",
            26,
            ["projection_of", "timeline_id"],
        )
    ],
    "projection_of_no_timeline": [
        ("unknown_timeline", "registry.parquet", 29, ["projection_of", "timeline_id"])
    ],
    "projection_of_on_another_kind": [
        ("invalid_projection_of", "registry.parquet", 17, ["projection_of"])
    ],
}
"""The problems of each case, as the README's table states them."""


@pytest.mark.parametrize("case", sorted(EXPECTED))
def test_each_case_is_the_readmes(case: str) -> None:
    found = _problems(package_fixture_path("rejections", case))
    assert [(p["code"], p["file"], p["row"], p["path"]) for p in found] == EXPECTED[
        case
    ]


def test_every_case_is_in_the_readmes_table() -> None:
    assert sorted(EXPECTED) == CASES


def test_the_package_check_words_its_new_rules() -> None:
    def first(case: str) -> str:
        return _problems(package_fixture_path("rejections", case))[0]["message"]

    assert (
        first("registry_missing") == "the package lists no table of the type Registry"
    )
    assert first("registry_listed_twice") == (
        "the package lists a second table of the type Registry, first at "
        "#/tables/0/type"
    )
    assert first("parse_table_listed_twice") == (
        "the package lists a second local table of the type Parse, first at "
        "#/tables/1/type"
    )
    assert first("event_table_listed_twice") == (
        "the package lists a second local table of the type ScoreNote, first at "
        "#/tables/3/type"
    )
    assert [
        problem["message"]
        for problem in _problems(
            package_fixture_path("rejections", "file_in_a_listed_folder")
        )
    ] == [
        "the package lists a second local table of the type ScoreNote, first at "
        "#/tables/3/type",
        "the file 'tables/ScoreNote/part_b.parquet' is read by the table "
        "'tables/ScoreNote/' already",
    ]
    assert first("claim_across_manifests") == (
        "no manifest of the package holds two of the timelines of the MatchClaim: "
        "'clt_1', 'dpt_2'"
    )
    assert first("unknown_parse") == ("no parse of the package has the ID 'parse_9'")
    assert first("unknown_location") == (
        "the location 'tables/Box/' names no table of the type ScoreNote in the package"
    )
    assert first("missing_content") == (
        "the table 'tables/ScoreNote/' holds no row of the ID 'note_8'"
    )
    assert first("unregistered_id") == (
        "no event row of the type ScoreNote in the registry has the ID 'note_9'"
    )
    assert first("projection_of_its_own_timeline") == (
        "a Projection stands for an event of another timeline than 'dpt_1'"
    )
    assert first("projection_of_no_timeline") == (
        "no manifest of the package has the timeline 'clt_9'"
    )
    assert first("projection_of_on_another_kind") == (
        "'projection_of' is set on a row of the kind 'ScoreNote'"
    )
    assert first("registry_lfs_pointer") == (
        "the file 'registry.parquet' is a Git LFS pointer: its content was not "
        "fetched; run git lfs pull"
    )
    assert first("registry_id_in_two_parts") == (
        "the ID 'projection_5' is given twice, first in 'registry/part_a.parquet' "
        "at row 17"
    )
    assert first("registry_id_twice") == (
        "the ID 'claim_1' is given twice, first in 'registry.parquet' at row 9"
    )
    assert [
        problem["message"]
        for problem in _problems(
            package_fixture_path("rejections", "stale_non_event_row")
        )
    ] == [
        "the non-event row of the ID 'clt_1' at 'bach.tts.yaml' has the kind "
        "'VirtualTimeline', not 'Timeline'",
        "the registry holds the non-event row of the ID 'region_9' at "
        "'bach.tts.yaml', which no manifest or table holds there",
        "the registry lacks the non-event row of the ID 'group_1' at 'handel.tts.yaml'",
    ]
    assert first("foreign_table") == (
        "the table 'tables/features.parquet' of type 'Features' has no 'id' column: "
        "a package's tables hold the registry, the Parse table, MatchClaim "
        "tables and pre-parsed tables of events keyed by 'id'"
    )


def _write_yaml(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(dumps(value).encode("utf-8"))


def _listing(directory: Path, change: Any) -> None:
    value = _read(directory / "package.yaml")
    change(value)
    _write_yaml(directory / "package.yaml", value)


POINTER = (
    b"version https://git-lfs.github.com/spec/v1\n"
    b"oid sha256:" + b"ab" * 32 + b"\nsize 2048\n"
)
"""A Git LFS pointer file, written by hand."""


def test_a_part_that_is_a_git_lfs_pointer_leaves_its_table_unread(
    tmp_path: Path,
) -> None:
    directory = _copied(tmp_path)
    (directory / "tables" / "ScoreNote" / "part_b.parquet").write_bytes(POINTER)
    assert _problems(directory) == [
        {
            "code": "lfs_pointer",
            "file": "package.yaml",
            "row": None,
            "path": ["tables", 3, "url"],
            "message": "the file 'tables/ScoreNote/part_b.parquet' is a Git LFS "
            "pointer: its content was not fetched; run git lfs pull",
        }
    ]
    # Written with carriage returns, a pointer is still one.
    (directory / "tables" / "ScoreNote" / "part_b.parquet").write_bytes(
        POINTER.replace(b"\n", b"\r\n")
    )
    assert [problem["code"] for problem in _problems(directory)] == ["lfs_pointer"]


def test_an_unread_parse_table_is_its_one_problem(tmp_path: Path) -> None:
    pointed = _copied(tmp_path / "pointer")
    (pointed / "tables" / "parses.parquet").write_bytes(POINTER)
    assert _problems(pointed) == [
        {
            "code": "lfs_pointer",
            "file": "package.yaml",
            "row": None,
            "path": ["tables", 1, "url"],
            "message": "the file 'tables/parses.parquet' is a Git LFS pointer: "
            "its content was not fetched; run git lfs pull",
        }
    ]
    missing = _copied(tmp_path / "missing")
    (missing / "tables" / "parses.parquet").unlink()
    assert _problems(missing) == [
        {
            "code": "missing_file",
            "file": "package.yaml",
            "row": None,
            "path": ["tables", 1, "url"],
            "message": "no file lies at 'tables/parses.parquet' in the package",
        }
    ]


def test_another_unreadable_parquet_file_is_no_pointer(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    part = directory / "tables" / "ScoreNote" / "part_b.parquet"
    # A pointer is smaller than 1024 bytes: a file of the pointer's first line
    # padded to 1024 bytes is read as Parquet, and raises as any other file
    # that is no Parquet file does.
    part.write_bytes(POINTER.ljust(1024, b" "))
    with pytest.raises(pa.ArrowInvalid):
        package_problems(directory / "package.yaml")
    part.write_bytes(b"version https://git-lfs.github.com/spec/v2\n")
    with pytest.raises(pa.ArrowInvalid):
        package_problems(directory / "package.yaml")


def test_a_missing_manifest_and_a_missing_folder(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    _listing(
        directory,
        lambda value: (
            value["manifests"].append({"url": "gone.yaml"}),
            value["tables"].append({"type": "Box", "url": "tables/Box/"}),
        ),
    )
    assert _problems(directory) == [
        {
            "code": "missing_file",
            "file": "package.yaml",
            "row": None,
            "path": ["manifests", 2, "url"],
            "message": "no manifest lies at 'gone.yaml' in the package",
        },
        {
            "code": "missing_file",
            "file": "package.yaml",
            "row": None,
            "path": ["tables", 5, "url"],
            "message": "no folder lies at 'tables/Box/' in the package",
        },
    ]


def test_a_url_leaving_the_package_names_no_table(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    _listing(
        directory,
        lambda value: value["tables"].append({"type": "Box", "url": "../outside/"}),
    )
    bach = _read(directory / "bach.tts.yaml")
    bach["resources"].append(
        {
            "id": "#resource_3",
            "type": "Box",
            "timelines": ["#clt_1"],
            "url": "../outside/",
        }
    )
    _write_yaml(directory / "bach.tts.yaml", bach)
    assert _problems(directory) == [
        {
            "code": "missing_file",
            "file": "package.yaml",
            "row": None,
            "path": ["tables", 5, "url"],
            "message": "no folder lies at '../outside/' in the package",
        },
        {
            "code": "unknown_table",
            "file": "bach.tts.yaml",
            "row": None,
            "path": ["resources", 2, "url"],
            "message": "the resource 'resource_3' names '../outside/', which is "
            "no table of the type Box in the package",
        },
        _lacks("resource_3"),
    ]


def _lacks(identifier: str, location: str = "bach.tts.yaml") -> dict:
    """The missing non-event row of a manifest element added in a test."""
    return {
        "code": "stale_non_event_row",
        "file": "registry.parquet",
        "row": None,
        "path": ["id"],
        "message": (
            f"the registry lacks the non-event row of the ID '{identifier}' at "
            f"'{location}'"
        ),
    }


def test_external_entries_and_one_leaving_the_package_are_no_local_table(
    tmp_path: Path,
) -> None:
    directory = _copied(tmp_path)
    _listing(
        directory,
        lambda value: value["tables"].extend(
            [
                {
                    "type": "ScoreNote",
                    "url": "https://example.org/tables/score_notes.parquet",
                },
                {"type": "ScoreNote", "url": "https://example.org/tables/ScoreNote/"},
                {"type": "Parse", "url": "https://example.org/parses.parquet"},
                {"type": "ScoreNote", "url": "../elsewhere/score_notes.parquet"},
            ]
        ),
    )
    assert _problems(directory) == [
        {
            "code": "missing_file",
            "file": "package.yaml",
            "row": None,
            "path": ["tables", 8, "url"],
            "message": "no file lies at '../elsewhere/score_notes.parquet' in the "
            "package",
        }
    ]


def test_only_a_table_resource_names_a_table(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    bach = _read(directory / "bach.tts.yaml")
    added = [
        ("Image", "#clt_1", "score.png", None),
        ("Text", "#dpt_1", "notes.txt", "text/plain"),
        ("Recording", "#dpt_1", "take.parquet", None),
        ("Scan", "#clt_1", "scans/", None),
        ("Sheet", "#dpt_1", "sheet.bin", "application/vnd.apache.parquet"),
        ("Parse", "#clt_1", "more.arrow", None),
    ]
    for number, (kind, timeline, url, media_type) in enumerate(added, start=3):
        resource = {
            "id": f"#resource_{number}",
            "type": kind,
            "timelines": [timeline],
            "url": url,
        }
        if media_type is not None:
            resource["media_type"] = media_type
        bach["resources"].append(resource)
    _write_yaml(directory / "bach.tts.yaml", bach)
    assert _problems(directory) == [
        {
            "code": "unknown_table",
            "file": "bach.tts.yaml",
            "row": None,
            "path": ["resources", index, "url"],
            "message": f"the resource 'resource_{index + 1}' names '{url}', which "
            f"is no table of the type {kind} in the package",
        }
        for index, (kind, url) in (
            (4, ("Recording", "take.parquet")),
            (5, ("Scan", "scans/")),
            (6, ("Sheet", "sheet.bin")),
            (7, ("Parse", "more.arrow")),
        )
    ] + [_lacks(f"resource_{number}") for number in range(3, 9)]


def test_the_rule_is_public_and_answers_each_branch() -> None:
    resources = [
        {"type": "Image", "url": "score.png"},
        {"type": "Text", "url": "notes.txt", "media_type": "text/plain"},
        {"type": "Recording", "url": "take.parquet"},
        {"type": "Scan", "url": "scans/"},
        {
            "type": "Sheet",
            "url": "sheet.bin",
            "media_type": "application/vnd.apache.parquet",
        },
        {"type": "MatchClaim", "url": "claims.arrow"},
        {"type": "MidiNote", "url": "MidiNote.parquet?v=1#rows"},
        {"type": "Registry", "url": "registry.arrow"},
        {"type": "Parse", "url": "runs.arrow"},
    ]
    assert [is_table_resource(resource) for resource in resources] == [
        False,
        False,
        True,
        True,
        True,
        True,
        True,
        True,
        True,
    ]


def test_a_null_timeline_is_reported_at_its_row(tmp_path: Path) -> None:
    directory = _copied(tmp_path)

    def nulled(*columns: str, row: int = 0) -> Any:
        def change(table: Any) -> Any:
            for column in columns:
                index = table.schema.get_field_index(column)
                values = table.column(column).to_pylist()
                values[row] = None
                table = table.set_column(
                    index, table.schema.field(index), pa.array(values, pa.string())
                )
            return table

        return change

    # Row 18 of the registry is the event row of projection_1.
    _rewrite(directory / "registry.parquet", nulled("timeline_id", row=18))

    def nodes_nulled(table: Any) -> Any:
        rows = table.to_pylist()
        for held in rows[0]["nodes"]:
            held["timeline_id"] = None
        replaced = pa.Table.from_pylist(rows, schema=table.schema)
        return replaced.replace_schema_metadata(table.schema.metadata)

    _rewrite(directory / "tables" / "MatchClaim" / "part_a.parquet", nodes_nulled)
    assert _problems(directory) == [
        {
            "code": "schema_violation",
            "file": "registry.parquet",
            "row": 18,
            "path": ["timeline_id"],
            "message": "'timeline_id' is null",
        },
        {
            "code": "schema_violation",
            "file": "tables/MatchClaim/part_a.parquet",
            "row": 0,
            "path": ["nodes", 0, "timeline_id"],
            "message": "'nodes[0].timeline_id' is null",
        },
        {
            "code": "schema_violation",
            "file": "tables/MatchClaim/part_a.parquet",
            "row": 0,
            "path": ["nodes", 1, "timeline_id"],
            "message": "'nodes[1].timeline_id' is null",
        },
    ]


EXTRA = {
    "timetoshare": "0.2.0",
    "timelines": [{"id": "dlt_1", "unit": "ticks", "length": 960}],
}


def test_a_manifest_of_another_version_and_an_invalid_manifest(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    _write_yaml(
        directory / "old.tts.yaml",
        with_file_ids({**EXTRA, "timetoshare": "0.1.0"}),
    )
    invalid = {
        **EXTRA,
        "resources": [
            {
                "id": "resource_1",
                "type": "Box",
                "timelines": ["dlt_9"],
                "url": "boxes.parquet",
            }
        ],
    }
    _write_yaml(directory / "invalid.tts.yaml", with_file_ids(invalid))
    _listing(
        directory,
        lambda value: value["manifests"].extend(
            [{"url": "old.tts.yaml"}, {"url": "invalid.tts.yaml"}]
        ),
    )
    assert _problems(directory) == [
        {
            "code": "version_mismatch",
            "file": "old.tts.yaml",
            "row": None,
            "path": ["timetoshare"],
            "message": "the manifest declares the version '0.1.0', the package '0.2.0'",
        },
        {
            "code": "resource_timeline",
            "file": "invalid.tts.yaml",
            "row": None,
            "path": ["resources", 0, "timelines", 0],
            "message": "'dlt_9' names no timeline or virtual timeline of this manifest",
        },
    ]


def _write_table(
    path: Path, rows: list[dict[str, Any]], schema: Any, kind: str
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(rows, schema=schema)
    pq.write_table(
        table.replace_schema_metadata(
            {TYPE_METADATA_KEY: kind, VERSION_METADATA_KEY: "0.2.0"}
        ),
        path,
    )


def test_a_match_claim_id_twice_is_reported_once(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    claims = pq.read_table(directory / "tables" / "MatchClaim" / "part_a.parquet")
    _write_table(
        directory / "tables" / "MatchClaim" / "part_b.parquet",
        claims.slice(0, 1).to_pylist(),
        MATCH_CLAIM_SCHEMA,
        "MatchClaim",
    )
    assert _problems(directory) == [
        {
            "code": "duplicate_id",
            "file": "tables/MatchClaim/part_b.parquet",
            "row": 0,
            "path": ["id"],
            "message": "the MatchClaim ID 'claim_1' is given twice, first in "
            "'tables/MatchClaim/part_a.parquet' at row 0",
        }
    ]


def test_the_package_check_holds_the_ids_it_compares_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = _copied(tmp_path)
    claims = pq.read_table(directory / "tables" / "MatchClaim" / "part_a.parquet")
    _write_table(
        directory / "tables" / "MatchClaim" / "part_b.parquet",
        claims.slice(0, 1).to_pylist(),
        MATCH_CLAIM_SCHEMA,
        "MatchClaim",
    )
    roots = [
        package_fixture_path("rejections", "registry_id_twice"),
        package_fixture_path("rejections", "registry_id_in_two_parts"),
        directory,
    ]
    made: list[Any] = []
    originals = {
        name: getattr(package_module, name)
        for name in ("_RegistryCheck", "_MatchClaimCheck")
    }

    def recording(cls: type, forced: bool | None) -> type:
        class Recorded(cls):  # type: ignore[misc, valid-type]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                if forced is not None:
                    kwargs["duplicates"] = forced
                super().__init__(*args, **kwargs)
                made.append(self)

        return Recorded

    def checked(forced: bool | None) -> list[list[Any]]:
        for name, original in originals.items():
            monkeypatch.setattr(package_module, name, recording(original, forced))
        return [package_problems(root / "package.yaml") for root in roots]

    found = checked(None)
    assert {type(check).__mro__[1].__name__ for check in made} == {
        "_RegistryCheck",
        "_MatchClaimCheck",
    }
    assert all(not check._ids for check in made)
    assert all(not check._elements for check in made if hasattr(check, "_elements"))
    assert [[problem.code for problem in problems] for problems in found] == [
        ["duplicate_id"],
        ["duplicate_id"],
        ["duplicate_id"],
    ]
    assert found == checked(True)


BOX = pa.schema([("id", pa.string()), ("label", pa.string())])
"""A pre-parsed table of another type: its IDs and a column of its own."""


def test_an_event_id_is_unique_across_every_type(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    _write_table(
        directory / "tables" / "Box" / "part_a.parquet",
        [{"id": "note_1", "label": "a box"}],
        BOX,
        "Box",
    )
    _listing(
        directory,
        lambda value: value["tables"].append({"type": "Box", "url": "tables/Box/"}),
    )
    assert _problems(directory) == [
        {
            "code": "duplicate_id",
            "file": "tables/Box/part_a.parquet",
            "row": 0,
            "path": ["id"],
            "message": "the event ID 'note_1' is given twice, first in "
            "'tables/ScoreNote/part_a.parquet' at row 0",
        },
        {
            "code": "unregistered_id",
            "file": "tables/Box/part_a.parquet",
            "row": 0,
            "path": ["id"],
            "message": "no event row of the type Box in the registry has the ID "
            "'note_1'",
        },
    ]


def _foreign(url: str, kind: str) -> dict[str, Any]:
    return {
        "code": "foreign_table",
        "file": url,
        "row": None,
        "path": [],
        "message": f"the table '{url}' of type '{kind}' has no 'id' column: a "
        "package's tables hold the registry, the Parse table, MatchClaim "
        "tables and pre-parsed tables of events keyed by 'id'",
    }


def test_a_table_without_ids_of_strings_is_foreign(tmp_path: Path) -> None:
    directory = _copied(tmp_path)
    _write_table(
        directory / "tables" / "Box" / "part_a.parquet",
        [{"id": "box_1", "label": "a box"}],
        BOX,
        "Box",
    )
    _write_table(
        directory / "tables" / "Box" / "part_b.parquet",
        [{"label": "a box without an ID"}],
        pa.schema([("label", pa.string())]),
        "Box",
    )
    _write_table(
        directory / "tables" / "scores.parquet",
        [{"id": 1, "x": 0.5}, {"id": 2, "x": 0.75}],
        pa.schema([("id", pa.int64()), ("x", pa.float64())]),
        "Score",
    )
    _listing(
        directory,
        lambda value: value["tables"].extend(
            [
                {"type": "Box", "url": "tables/Box/"},
                {"type": "Score", "url": "tables/scores.parquet"},
            ]
        ),
    )
    assert _problems(directory) == [
        _foreign("tables/Box/", "Box"),
        _foreign("tables/scores.parquet", "Score"),
    ]


def test_a_large_package_checks_each_row_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = _copied(tmp_path)
    for notes in ("ScoreNote", "MidiNote"):
        for file in (directory / "tables" / notes).iterdir():
            file.unlink()
    registry = directory / "registry.parquet"
    non_events = [
        row
        for row in pq.read_table(registry).to_pylist()
        if row["kind"] in NON_EVENT_KINDS
    ]
    rows = [
        {
            **dict.fromkeys(REGISTRY_SCHEMA.names),
            "id": f"onset_{index}",
            "kind": "Onset",
            "timeline_id": "dpt_1" if index % 2 else "dpt_2",
            "unit": "samples",
            "number_type": "int",
            "start": {"numerator": index, "denominator": None, "value": None},
            "parse_id": "parse_1",
        }
        for index in range(20000)
    ]
    rows[15000] = {**rows[15000], "id": "onset_11"}
    _write_table(registry, [*non_events, *rows], REGISTRY_SCHEMA, "Registry")
    calls: list[tuple[str, str | None, int, set[str]]] = []
    projected: list[list[str]] = []

    class Recorded(package_module._RegistryCheck):
        def __init__(
            self, schema: Any, *, projected_timelines: list[str], duplicates: bool
        ) -> None:
            projected.append(projected_timelines)
            super().__init__(
                schema, projected_timelines=projected_timelines, duplicates=duplicates
            )

        def feed(self, batch: Any) -> None:
            seen = set(batch.column("timeline_id").to_pylist())
            calls.append(("Registry", None, len(batch), seen))
            super().feed(batch)

    class Claims(package_module._MatchClaimCheck):
        def __init__(self, schema: Any, manifest: Any, *, duplicates: bool) -> None:
            self.name = manifest.get("name")
            super().__init__(schema, manifest, duplicates=duplicates)

        def feed(self, batch: Any) -> None:
            seen = {
                held["timeline_id"]
                for nodes in batch.column("nodes").to_pylist()
                for held in nodes
            }
            calls.append(("MatchClaim", self.name, len(batch), seen))
            super().feed(batch)

    monkeypatch.setattr(package_module, "_RegistryCheck", Recorded)
    monkeypatch.setattr(package_module, "_BATCH_ROWS", 8192)
    monkeypatch.setattr(package_module, "_MatchClaimCheck", Claims)
    found = _problems(directory)
    assert found == [
        {
            "code": "duplicate_id",
            "file": "registry.parquet",
            "row": 15017,
            "path": ["id"],
            "message": "the ID 'onset_11' is given twice, first in "
            "'registry.parquet' at row 28",
        }
    ]
    assert calls == [
        ("Registry", None, 8192, {"dpt_1", "dpt_2", None}),
        ("Registry", None, 8192, {"dpt_1", "dpt_2"}),
        ("Registry", None, 3633, {"dpt_1", "dpt_2"}),
        ("MatchClaim", "Bach", 3, {"clt_1", "dpt_1"}),
        ("MatchClaim", "Handel", 2, {"clt_2", "dpt_2"}),
    ]
    assert projected == [["clt_1", "dpt_1", "clt_2", "clt_3", "dpt_2"]]


def _registry_row(row: int) -> dict[str, Any]:
    """Row ``row`` of the registry folder the batch test reads."""
    if row in (4, 10, 16):
        location = "b.tts.yaml" if row == 16 else "a.tts.yaml"
        return {
            **dict.fromkeys(REGISTRY_SCHEMA.names),
            "id": "dpt_1",
            "kind": "Timeline",
            "location": location,
            "timeline_id": "dpt_1",
        }
    seconds = row == 6
    return {
        **dict.fromkeys(REGISTRY_SCHEMA.names),
        "id": f"onset_{1 if row == 13 else row}",
        "kind": "Onset",
        "timeline_id": "dpt_1",
        "unit": "seconds" if seconds else "samples",
        "number_type": "float" if seconds else "int",
        "start": (
            {"numerator": None, "denominator": None, "value": float(row)}
            if seconds
            else {"numerator": row, "denominator": None, "value": None}
        ),
        "parse_id": "parse_1",
        "locator": [{"name": "row", "value": str(2 if row == 15 else row)}],
    }


def test_the_registry_is_checked_batch_by_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "registry"
    folder.mkdir()
    for part in range(3):
        rows = [_registry_row(row) for row in range(6 * part, 6 * part + 6)]
        pq.write_table(
            pa.Table.from_pylist(rows, schema=REGISTRY_SCHEMA),
            folder / f"part_{part}.parquet",
            row_group_size=4,
        )
    files = table_files(folder)
    schema = package_module._table_schema(
        files, [pq.read_schema(file) for file in files], "Registry"
    )
    monkeypatch.setattr(package_module, "_BATCH_ROWS", 4)
    check = package_module._RegistryCheck(schema)
    lengths = []
    for batch in package_module._batches(files, schema):
        lengths.append(len(batch))
        check.feed(batch)
    assert lengths == [4, 2, 4, 2, 4, 2]
    expected = [
        (
            "axis_mismatch",
            6,
            ("unit",),
            "the timeline 'dpt_1' has coordinates "
            "in samples (int) and in seconds (float)",
        ),
        ("duplicate_id", 10, ("id",), "the ID 'dpt_1' is given twice at 'a.tts.yaml'"),
        ("duplicate_id", 13, ("id",), "the ID 'onset_1' is given twice"),
        (
            "duplicate_locator",
            15,
            ("locator",),
            "the locator 'row=2' is given twice in the parse 'parse_1'",
        ),
    ]
    found = check.problems()
    assert [
        (problem.code, problem.row, problem.column, problem.message)
        for problem in found
    ] == expected
    assert found == registry_problems(read_table(folder, type="Registry"))


def test_the_fixture_files_are_the_scripts() -> None:
    package = _read(SHARED / "package.yaml")
    assert package["tables"] == [
        {
            "media_type": "application/vnd.apache.parquet",
            "type": "Registry",
            "url": "registry.parquet",
        },
        {
            "media_type": "application/vnd.apache.parquet",
            "type": "Parse",
            "url": "tables/parses.parquet",
        },
        {
            "media_type": "application/vnd.apache.parquet",
            "type": "MatchClaim",
            "url": "tables/MatchClaim/",
        },
        {
            "media_type": "application/vnd.apache.parquet",
            "type": "ScoreNote",
            "url": "tables/ScoreNote/",
        },
        {
            "media_type": "application/vnd.apache.parquet",
            "type": "MidiNote",
            "url": "tables/MidiNote/",
        },
    ]
    for name, kind in (
        ("registry.parquet", "Registry"),
        ("tables/parses.parquet", "Parse"),
        ("tables/MatchClaim/part_a.parquet", "MatchClaim"),
        ("tables/ScoreNote/part_a.parquet", "ScoreNote"),
        ("tables/ScoreNote/part_b.parquet", "ScoreNote"),
        ("tables/MidiNote/part_a.parquet", "MidiNote"),
    ):
        metadata = pq.read_schema(SHARED / name).metadata
        assert metadata[TYPE_METADATA_KEY.encode()] == kind.encode()
        assert metadata[VERSION_METADATA_KEY.encode()] == b"0.2.0"
        assert sorted(key for key in metadata if key.startswith(b"timetoshare:")) == [
            TYPE_METADATA_KEY.encode(),
            VERSION_METADATA_KEY.encode(),
        ]
    rows = pq.read_table(SHARED / "registry.parquet").to_pylist()
    assert len(rows) == 33
    kinds = [row["kind"] in NON_EVENT_KINDS for row in rows]
    # The non-event rows first, then the event rows.
    assert kinds == sorted(kinds, reverse=True)
    non_events = [row for row in rows if row["kind"] in NON_EVENT_KINDS]
    events = rows[len(non_events) :]
    keys = [(row["location"], row["id"]) for row in non_events]
    assert keys == sorted(keys)
    assert {row["kind"] for row in non_events} == {
        "Timeline",
        "Resource",
        "MatchClaim",
        "Parse",
    }
    order = [
        (
            row["timeline_id"],
            Fraction(row["start"]["numerator"], row["start"]["denominator"] or 1),
            row["id"],
        )
        for row in events
    ]
    assert order == sorted(order)
    for parse, located in (("parse_1", True), ("parse_2", False), ("parse_3", False)):
        made = [row for row in events if row["parse_id"] == parse]
        assert made
        assert all((row["locator"] is not None) is located for row in made)
    # The first parse read the rows of a CSV file without an ID column.
    assert [
        (row["id"], row["locator"]) for row in events if row["parse_id"] == "parse_1"
    ] == [
        (id, [{"name": "row", "value": str(number)}])
        for id, number in (
            ("projection_1", 1),
            ("projection_2", 2),
            ("projection_9", 3),
            ("projection_7", 4),
        )
    ]
    assert {row["parse_id"] for row in events} == {"parse_1", "parse_2", "parse_3"}
    # A Projection lies in the registry alone, a note's content in the table
    # of its type: Bach's notes are score notes, Handel's MIDI notes.
    assert {
        (row["timeline_id"], row["kind"], row["location"])
        for row in events
        if row["kind"] != "Projection"
    } == {
        ("clt_1", "ScoreNote", "tables/ScoreNote/"),
        ("clt_2", "MidiNote", "tables/MidiNote/"),
    }
    assert all(row["location"] is None for row in events if row["kind"] == "Projection")
    assert all(
        (row["projection_of"] is not None) is (row["kind"] == "Projection")
        for row in rows
    )
    child = [row for row in events if row["timeline_id"] == "clt_3"]
    assert [(row["id"], row["timeline_id"], row["start"]) for row in child] == [
        ("projection_5", "clt_3", {"numerator": 9, "denominator": 2, "value": None}),
        ("projection_8", "clt_3", {"numerator": 11, "denominator": 2, "value": None}),
    ]
    runs = pq.read_table(SHARED / "tables" / "parses.parquet").to_pylist()
    source = (SHARED / runs[0]["source"]).read_bytes()
    assert runs[0]["source_integrity"] == {
        "algorithm": "SHA-256",
        "digest": hashlib.sha256(source).hexdigest(),
    }
    assert runs[1]["source"] is None
    assert runs[2]["source"] is None
    pitch = pa.struct([("fifths", pa.int64()), ("octave", pa.int64())])
    score_notes = pa.schema(
        [
            ("id", pa.string()),
            ("specific_pitch", pitch),
            ("staff", pa.int64()),
            ("voice", pa.int64()),
        ]
    )

    def spelled(id: str, fifths: int) -> dict[str, Any]:
        # On the line of fifths, C 0, D 2, E 4, F -1; every note in octave 4.
        return {
            "id": id,
            "specific_pitch": {"fifths": fifths, "octave": 4},
            "staff": 1,
            "voice": 1,
        }

    for name, expected in (
        ("part_a.parquet", [spelled("note_1", 0), spelled("note_2", 2)]),
        ("part_b.parquet", [spelled("note_3", -1), spelled("note_4", 4)]),
    ):
        table = pq.read_table(SHARED / "tables" / "ScoreNote" / name)
        assert table.schema.remove_metadata() == score_notes
        assert table.to_pylist() == expected
    midi = pq.read_table(SHARED / "tables" / "MidiNote" / "part_a.parquet")
    assert [file.name for file in table_files(SHARED / "tables" / "MidiNote")] == [
        "part_a.parquet"
    ]
    assert midi.schema.remove_metadata() == pa.schema(
        [
            ("id", pa.string()),
            ("midi_pitch", pa.int64()),
            ("velocity", pa.int64()),
            ("channel", pa.int64()),
            ("track", pa.int64()),
        ]
    )
    assert midi.to_pylist() == [
        {"id": id, "midi_pitch": pitch_, "velocity": velocity, "channel": 0, "track": 1}
        for id, pitch_, velocity in (
            ("note_5", 67, 80),
            ("note_6", 69, 72),
            ("note_7", 71, 64),
        )
    ]


def _node(timeline: str, event: str, start: dict[str, Any]) -> dict[str, Any]:
    """A node of an event at ``start``, read from no file."""
    return {
        "timeline_id": timeline,
        "event_id": event,
        "event_name": None,
        "start": start,
        "end": None,
        "parse_id": None,
    }


def _claim_row(row: int) -> dict[str, Any]:
    """Row ``row`` of the MatchClaim folder the batch test reads."""
    samples = {
        "numerator": row,
        "denominator": None,
        "value": None,
        "unit": "samples",
        "number_type": "int",
    }
    seconds = {
        "numerator": None,
        "denominator": None,
        "value": float(row),
        "unit": "seconds",
        "number_type": "float",
    }
    quarters = {
        "numerator": row,
        "denominator": 1,
        "value": None,
        "unit": "quarters",
        "number_type": "fraction",
    }
    return {
        **dict.fromkeys(MATCH_CLAIM_SCHEMA.names),
        "id": f"claim_{1 if row == 13 else row}",
        "is_synchronous": True,
        "nodes": [
            _node("clt_1", f"note_{row}", quarters),
            _node("dpt_1", f"onset_{row}", seconds if row == 6 else samples),
        ],
        "certainty": 1.5 if row == 11 else 1.0,
    }


def _interleaved_claim(base: dict[str, Any], row: int) -> dict[str, Any]:
    """Row ``row`` of the interleaved MatchClaim folder: ``base`` renamed
    ``claim_<row>``, with the certainty 1.5 at rows 7 and 14 and the start
    of its second node in seconds at rows 3 and 16."""
    claim = {
        **copy.deepcopy(base),
        "id": f"claim_{row}",
        "certainty": 1.5 if row in (7, 14) else 1.0,
    }
    if row in (3, 16):
        claim["nodes"][1]["start"] = {
            "numerator": None,
            "denominator": None,
            "value": 1.0,
            "unit": "seconds",
            "number_type": "float",
        }
    return claim


def test_two_manifests_share_a_match_claim_table_across_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = _copied(tmp_path)
    folder = directory / "tables" / "MatchClaim"
    fixture = {row["id"]: row for row in pq.read_table(folder).to_pylist()}
    for file in folder.iterdir():
        file.unlink()
    for part in range(3):
        rows = [
            _interleaved_claim(fixture["claim_4" if row % 2 else "claim_1"], row)
            for row in range(6 * part, 6 * part + 6)
        ]
        pq.write_table(
            pa.Table.from_pylist(
                rows, schema=MATCH_CLAIM_SCHEMA
            ).replace_schema_metadata(
                {TYPE_METADATA_KEY: "MatchClaim", VERSION_METADATA_KEY: "0.2.0"}
            ),
            folder / f"part_{part}.parquet",
            row_group_size=4,
        )
    write_non_event_rows(directory)
    fed: list[tuple[str, list[str]]] = []

    class Claims(package_module._MatchClaimCheck):
        def __init__(self, schema: Any, manifest: Any, *, duplicates: bool) -> None:
            self.name = manifest.get("name")
            super().__init__(schema, manifest, duplicates=duplicates)

        def feed(self, batch: Any) -> None:
            fed.append((self.name, batch.column("id").to_pylist()))
            super().feed(batch)

    monkeypatch.setattr(package_module, "_BATCH_ROWS", 4)
    monkeypatch.setattr(package_module, "_MatchClaimCheck", Claims)
    found = _problems(directory)
    batches = [
        range(0, 4),
        range(4, 6),
        range(6, 10),
        range(10, 12),
        range(12, 16),
        range(16, 18),
    ]
    assert fed == [
        (name, [f"claim_{row}" for row in rows if row % 2 == parity])
        for rows in batches
        for name, parity in (("Bach", 0), ("Handel", 1))
    ]
    certainty = "the certainty 1.5 lies outside [0, 1]"
    assert found == [
        {
            "code": "invalid_certainty",
            "file": "tables/MatchClaim/part_2.parquet",
            "row": 2,
            "path": ["certainty"],
            "message": certainty,
        },
        {
            "code": "axis_mismatch",
            "file": "tables/MatchClaim/part_2.parquet",
            "row": 4,
            "path": ["nodes", 1, "start"],
            "message": "a coordinate in seconds (float) on the timeline 'dpt_1' "
            "in samples (int)",
        },
        {
            "code": "axis_mismatch",
            "file": "tables/MatchClaim/part_0.parquet",
            "row": 3,
            "path": ["nodes", 1, "start"],
            "message": "a coordinate in seconds (float) on the timeline 'dpt_2' "
            "in samples (int)",
        },
        {
            "code": "invalid_certainty",
            "file": "tables/MatchClaim/part_1.parquet",
            "row": 1,
            "path": ["certainty"],
            "message": certainty,
        },
    ]


def test_a_match_claim_table_is_checked_batch_by_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "match_claims"
    folder.mkdir()
    for part in range(3):
        rows = [_claim_row(row) for row in range(6 * part, 6 * part + 6)]
        pq.write_table(
            pa.Table.from_pylist(rows, schema=MATCH_CLAIM_SCHEMA),
            folder / f"part_{part}.parquet",
            row_group_size=4,
        )
    files = table_files(folder)
    schema = package_module._table_schema(
        files, [pq.read_schema(file) for file in files], "MatchClaim"
    )
    monkeypatch.setattr(package_module, "_BATCH_ROWS", 4)
    check = package_module._MatchClaimCheck(schema)
    lengths = []
    for batch in package_module._batches(files, schema, MATCH_CLAIM_SCHEMA.names):
        lengths.append(len(batch))
        check.feed(batch)
    assert lengths == [4, 2, 4, 2, 4, 2]
    expected = [
        (
            "axis_mismatch",
            6,
            ("nodes", 1, "start"),
            "the timeline 'dpt_1' has coordinates "
            "in samples (int) and in seconds (float)",
        ),
        (
            "invalid_certainty",
            11,
            ("certainty",),
            "the certainty 1.5 lies outside [0, 1]",
        ),
        ("duplicate_id", 13, ("id",), "the ID 'claim_1' is given twice"),
    ]
    found = check.problems()
    assert [
        (problem.code, problem.row, problem.column, problem.message)
        for problem in found
    ] == expected
    assert found == match_claim_problems(read_table(folder, type="MatchClaim"))
