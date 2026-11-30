"""The version step a change of a repository of manifests requires."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from timetoshare import (
    STEPS,
    Finding,
    StepReport,
    dumps,
    fixture_paths,
    git_step,
    loads,
    manifest_step,
    tree_step,
)
from timetoshare._urls import package_path
from timetoshare.validate import data_root, validate
from timetoshare.version_step import _declares_format

VERSIONS = data_root() / "fixtures" / "versions"
CASES = sorted(path.name for path in VERSIONS.iterdir() if path.is_dir())


def summary(report: StepReport) -> dict[str, Any]:
    """A report as ``expected.yaml`` writes it."""
    return {
        "step": report.step,
        "scope": report.scope,
        "refused": report.refused,
        "undetermined": report.undetermined,
        "findings": [
            {"kind": f.kind, "step": f.step, "id": f.id} for f in report.findings
        ],
    }


def base() -> dict[str, Any]:
    """The base manifest of the cases, as read from its file."""
    return loads((VERSIONS / "region_added" / "old" / "base.tts.yaml").read_text())


def git_environment(home: Path) -> dict[str, str]:
    """An environment for git with no global or system configuration."""
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.org",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.org",
        "HOME": str(home),
    }


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=git_environment(repo.parent),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def test_the_steps_are_ordered() -> None:
    assert STEPS == ("none", "patch", "minor", "major")


@pytest.mark.parametrize("case", CASES)
def test_each_rule(case: str) -> None:
    directory = VERSIONS / case
    expected = loads((directory / "expected.yaml").read_text())
    assert summary(tree_step(directory / "old", directory / "new")) == expected


def test_the_cases_cover_the_table() -> None:
    assert CASES == [
        "anchor_removed",
        "belief_added",
        "belief_changed",
        "child_removed",
        "chunks_edited",
        "comments_only",
        "conversion_map_removed",
        "coordinate_edited",
        "elision_added",
        "elision_edited",
        "elision_removed",
        "flow_control_removed",
        "flow_map_removed",
        "graphical_rule_changed",
        "group_removed",
        "id_changed",
        "id_reused",
        "length_edited",
        "manifest_added",
        "manifest_removed",
        "map_numbers_edited",
        "matchstamp_removed",
        "measure_map_removed",
        "member_added",
        "member_removed",
        "meta_changed",
        "minimal_to_complete",
        "name_changed",
        "number_type_edited",
        "numbers_respelled",
        "offset_edited",
        "pair_added",
        "pair_removed",
        "pair_replaced",
        "prefix_added",
        "prefix_iri_edited",
        "prefix_removed",
        "projection_row_edited",
        "projection_row_removed",
        "region_added",
        "registry_non_event_rows_only",
        "registry_projection_moved",
        "registry_row_added",
        "registry_row_removed",
        "resource_moved",
        "resource_removed",
        "timeline_removed",
        "timestamp_display_edited",
        "timestamp_removed",
        "unit_edited",
        "virtual_timeline_removed",
        "yaml_to_json",
    ]


CASE_MANIFESTS = sorted(
    path
    for path in VERSIONS.rglob("*")
    if path.name.endswith((".tts.yaml", ".tts.json"))
)
PACKAGES = sorted(path.parent for path in VERSIONS.rglob("package.yaml"))


@pytest.mark.parametrize(
    "path", CASE_MANIFESTS, ids=lambda path: path.relative_to(VERSIONS).as_posix()
)
def test_every_case_manifest_validates(path: Path) -> None:
    assert validate(loads(path.read_text(encoding="utf-8"))) is None


@pytest.mark.parametrize(
    "root", PACKAGES, ids=lambda path: path.relative_to(VERSIONS).as_posix()
)
def test_every_case_package_has_fresh_non_event_rows(root: Path) -> None:
    pytest.importorskip("pyarrow")
    from timetoshare.tables.registry import stale_non_event_rows

    assert stale_non_event_rows(root) == []


def test_the_case_tables_are_the_scripts(monkeypatch: pytest.MonkeyPatch) -> None:
    pa = pytest.importorskip("pyarrow")
    pc = pytest.importorskip("pyarrow.compute")
    pq = pytest.importorskip("pyarrow.parquet")
    import importlib.util

    from timetoshare.tables import NON_EVENT_KINDS

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "emit_versions.py"
    monkeypatch.syspath_prepend(str(script_path.parent))
    spec = importlib.util.spec_from_file_location("emit_versions", script_path)
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert sorted(script.CASES) == sorted(
        path.parent.name for path in PACKAGES if path.name == "old"
    )
    for name, change in script.CASES.items():
        for side in ("old", "new"):
            tree = script.Tree()
            if side == "new":
                change(tree)
            root = VERSIONS / name / side
            for file, (rows, schema, kind) in tree.tables.items():
                table = script.table_of(rows, schema)
                table = table.replace_schema_metadata(
                    {"timetoshare:type": kind, "timetoshare:version": "0.2.0"}
                )
                held = pq.read_table(root / file)
                if kind == "Registry":
                    # The registry file holds the case's event rows after the
                    # non-event rows written from its manifest and tables.
                    held = held.filter(
                        pc.invert(
                            pc.is_in(held["kind"], value_set=pa.array(NON_EVENT_KINDS))
                        )
                    )
                # A Parquet file names a list's items ``element``, a type
                # alike whatever the name of its items.
                assert held.schema.metadata == table.schema.metadata
                assert held.cast(table.schema).equals(table, check_metadata=True), (
                    name,
                    side,
                    file,
                )


def tempo(manifest: dict[str, Any]) -> dict[str, Any]:
    (score,) = [t for t in manifest["timelines"] if t["id"] == "#score"]
    return score["conversion_maps"][0]


@pytest.mark.parametrize(
    ("scalar", "offset"), [(2, [1, 2]), ([2, 1], [2, 4]), ([4, 2], 0.5)]
)
def test_a_map_number_compares_by_value(scalar: Any, offset: Any) -> None:
    new = base()
    tempo(new).update(scalar=scalar, offset=offset)
    assert manifest_step(base(), new) == ()


def test_a_float_and_a_fraction_of_another_value_differ() -> None:
    new = base()
    tempo(new)["offset"] = 0.1
    old = base()
    tempo(old)["offset"] = [1, 10]
    assert manifest_step(old, new, "base.tts.yaml") == (
        Finding(
            "edited", "minor", "base.tts.yaml", "tempo", "ConversionMap #tempo: offset"
        ),
    )


def test_two_integers_where_no_pair_stands_are_two_numbers() -> None:
    old, new = base(), base()
    for manifest, passes in ((old, [1, 2]), (new, [2, 4])):
        (score,) = [t for t in manifest["timelines"] if t["id"] == "#score"]
        score["flow_control"][0]["ends"] = {"passes": passes}
    assert manifest_step(old, new, "base.tts.yaml") == (
        Finding(
            "edited", "minor", "base.tts.yaml", "fine", "FlowControlElement #fine: ends"
        ),
    )


def test_meta_and_statement_literals_compare_as_written() -> None:
    new = base()
    new["meta"] = {"source": "first edition", "pages": 1.0}
    old = base()
    old["meta"] = {"source": "first edition", "pages": 1}
    assert manifest_step(old, new, "base.tts.yaml") == (
        Finding("meta", "patch", "base.tts.yaml", None, "the meta of the manifest"),
    )


@pytest.mark.parametrize(
    "path",
    [path for path in fixture_paths() if not path.name.endswith(".minimal.yaml")],
    ids=lambda path: path.name,
)
def test_a_fixture_and_its_twin_are_one_state(path: Path) -> None:
    manifest = loads(path.read_text())
    twin_path = path.with_name(path.name[: -len(".yaml")] + ".minimal.yaml")
    twin = loads(twin_path.read_text())
    assert manifest_step(manifest, twin) == ()
    assert manifest_step(manifest, manifest) == ()


def test_another_format_version_is_undetermined() -> None:
    old = base()
    new = {**base(), "timetoshare": "0.1.0", "timelines": []}
    assert manifest_step(old, new, "base.tts.yaml") == (
        Finding(
            "unsupported_version",
            "undetermined",
            "base.tts.yaml",
            None,
            "a manifest declares the version '0.1.0'; this package reads 0.2.0",
        ),
    )
    report = StepReport.of(manifest_step(old, new, "base.tts.yaml"))
    assert (report.step, report.undetermined, report.refused) == (
        "none",
        True,
        False,
    )


def write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(value), encoding="utf-8")


def renamed(value: dict[str, Any], name: str) -> dict[str, Any]:
    return {**value, "name": name}


def test_the_scope_is_one_directory(tmp_path: Path) -> None:
    for side in ("old", "new"):
        name = "Sonata" if side == "old" else "Sonata, revised"
        write(tmp_path / side / "bpsd" / "op106.tts.yaml", renamed(base(), name))
        write(tmp_path / side / "bpsd" / "op110.tts.yaml", renamed(base(), name))
    report = tree_step(tmp_path / "old", tmp_path / "new")
    assert report.scope == "bpsd"
    assert [(f.path, f.kind) for f in report.findings] == [
        ("bpsd/op106.tts.yaml", "label"),
        ("bpsd/op110.tts.yaml", "label"),
    ]


def renamed_trees(root: Path, *paths: str) -> StepReport:
    """The report of renaming the base manifest at each of ``paths``."""
    for side in ("old", "new"):
        name = "Sonata" if side == "old" else "Sonata, revised"
        for path in paths:
            write(root / side / path, renamed(base(), name))
    return tree_step(root / "old", root / "new")


@pytest.mark.parametrize(
    ("paths", "scope"),
    [
        (["bpsd/op106.tts.yaml"], "op106"),
        (["bpsd/op106.tts.json"], "op106"),
        (["op106.tts.yml"], "op106"),
        (["bpsd/op106.minimal.tts.yaml"], "op106.minimal"),
        (["bach/bwv1007/manifest.yaml"], "bwv1007"),
        (["bach/bwv1007/manifest.yml"], "bwv1007"),
        (["bach/bwv1007/manifest.json"], "bwv1007"),
        (["bpsd/op106.tts.yaml", "bpsd/op110.tts.yaml"], "bpsd"),
        (["bpsd/op106.tts.yaml", "mtd/op1.tts.yaml"], None),
    ],
)
def test_one_manifest_gives_its_name_without_tts_ext(
    tmp_path: Path, paths: list[str], scope: str | None
) -> None:
    assert renamed_trees(tmp_path, *paths).scope == scope


WORKFLOW = "on: push\njobs:\n  check:\n    steps:\n    - run: timetoshare validate\n"
"""A workflow holding the word ``timetoshare`` only nested."""

CONFIG = '{"packages": {".": {"package-name": "timetoshare-data"}}}\n'
"""A release-please configuration holding the word only nested."""

OLD_NAME = "bach/bwv1007/manifest.yaml"


def found(report: StepReport) -> list[tuple[str, str, str]]:
    return [(f.kind, f.step, f.path) for f in report.findings]


def test_which_files_are_manifests(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    for side in (old, new):
        write(side / "x.tts.yaml", base())
    write(old / "package.yaml", base())
    write(old / OLD_NAME, base())
    (old / ".github" / "workflows").mkdir(parents=True)
    (old / ".github" / "workflows" / "check.yml").write_text(WORKFLOW, "utf-8")
    (old / "release-please-config.json").write_text(CONFIG, encoding="utf-8")
    assert found(tree_step(old, new)) == [("removed_manifest", "major", OLD_NAME)]
    (new / "bach" / "bwv1007").mkdir(parents=True)
    broken = new / OLD_NAME
    broken.write_text('timetoshare: "0.2.0"\ntimelines: [\n', encoding="utf-8")
    assert found(tree_step(old, new)) == [
        ("unreadable_manifest", "undetermined", OLD_NAME)
    ]
    broken.write_text("timelines: [\n", encoding="utf-8")
    assert found(tree_step(old, new)) == [("removed_manifest", "major", OLD_NAME)]


def test_a_fault_before_the_key_leaves_a_manifest(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    write(old / OLD_NAME, base())
    text = (old / OLD_NAME).read_text(encoding="utf-8")
    # The canonical text writes @context and the timelines before the key.
    assert text.index("\ntimelines:") < text.index("\ntimetoshare:")
    stray = text.replace("\ntimelines:", "\ntimelines: [", 1)
    markers = f"<<<<<<< HEAD\n{text}=======\n{text}>>>>>>> other\n"
    for broken in (stray, markers):
        (new / OLD_NAME).parent.mkdir(parents=True, exist_ok=True)
        (new / OLD_NAME).write_text(broken, encoding="utf-8")
        assert found(tree_step(old, new)) == [
            ("unreadable_manifest", "undetermined", OLD_NAME)
        ]


@pytest.mark.parametrize(
    ("text", "declares"),
    [
        ('{"timelines": [], "timetoshare": "0.2.0"}\n', True),
        ('\ufefftimetoshare: "0.2.0"\ntimelines: []\n', True),
        ('# a timetoshare manifest\n# by hand\ntimetoshare: "0.2.0"\n', True),
        ('{timelines: [], timetoshare: "0.2.0"}\n', True),
        ('"timetoshare": "0.2.0"\n', True),
        ('{"timetoshare": "0.2.0", "timelines": [}\n', True),
        ('meta:\n  timetoshare: "0.2.0"\n', False),
        ("meta:\n  timetoshare: [\n", False),
        ('- timetoshare: "0.2.0"\n', False),
        ("timetoshare\n", False),
        ("name: timetoshare\n", False),
        ("# timetoshare\nname: x\n", False),
        ('{"timelines": [, "timetoshare": "0.2.0"}\n', False),
        ("name: x\n", False),
    ],
)
def test_the_content_test(text: str, declares: bool) -> None:
    assert _declares_format(text.encode("utf-8")) is declares


def test_a_manifest_named_as_before_is_matched_without_its_extension(
    tmp_path: Path,
) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    write(old / OLD_NAME, base())
    (new / "bach" / "bwv1007").mkdir(parents=True)
    (new / "bach" / "bwv1007" / "manifest.json").write_text(
        dumps(base(), serialization="json"), encoding="utf-8"
    )
    assert tree_step(old, new).findings == ()
    shutil.rmtree(new)
    write(new / "bach" / "bwv1007" / "manifest.tts.yaml", base())
    assert tree_step(old, new).findings == ()
    shutil.rmtree(new)
    write(new / "bach" / "bwv1007.tts.yaml", base())
    report = tree_step(old, new)
    assert found(report) == [
        ("added_manifest", "minor", "bach/bwv1007.tts.yaml"),
        ("removed_manifest", "major", OLD_NAME),
    ]
    assert report.step == "major"


def test_the_first_file_of_a_key_that_reads_is_compared(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    write(old / "x.tts.yaml", base())
    write(new / "x.tts.yaml", base())
    (new / "x.tts.json").write_text("{\n", encoding="utf-8")
    assert tree_step(old, new).findings == ()
    shutil.rmtree(old)
    shutil.rmtree(new)
    case = VERSIONS / "region_added"
    folder = "bach/bwv1007"
    held = {
        old: [("new", "manifest.tts.yaml")],
        new: [("new", "manifest.tts.yaml"), ("old", "manifest.yaml")],
    }
    for side, files in held.items():
        (side / folder).mkdir(parents=True)
        for state, name in files:
            shutil.copy(case / state / "base.tts.yaml", side / folder / name)
    assert tree_step(old, new).findings == ()
    (new / folder / "manifest.tts.yaml").write_text("timelines: [\n", "utf-8")
    assert [(f.kind, f.step, f.path, f.id) for f in tree_step(old, new).findings] == [
        ("removed", "major", OLD_NAME, "region_2")
    ]


def test_no_scope_over_two_top_level_manifests(tmp_path: Path) -> None:
    for side in ("old", "new"):
        name = "Sonata" if side == "old" else "Sonata, revised"
        write(tmp_path / side / "op106.tts.yaml", renamed(base(), name))
        write(tmp_path / side / "op110.tts.yaml", renamed(base(), name))
    assert tree_step(tmp_path / "old", tmp_path / "new").scope is None


def test_findings_are_sorted_by_path_kind_and_id() -> None:
    findings = [
        Finding("removed", "major", "b.yaml", "x", "x"),
        Finding("added", "minor", "b.yaml", "z", "z"),
        Finding("added", "minor", "b.yaml", "y", "y"),
        Finding("label", "patch", "a.yaml", None, "name"),
    ]
    report = StepReport.of(findings)
    assert [(f.path, f.kind, f.id) for f in report.findings] == [
        ("a.yaml", "label", None),
        ("b.yaml", "added", "y"),
        ("b.yaml", "added", "z"),
        ("b.yaml", "removed", "x"),
    ]
    assert (report.step, report.scope) == ("major", None)


def test_no_findings_is_no_step(tmp_path: Path) -> None:
    report = tree_step(tmp_path / "missing", tmp_path / "also_missing")
    assert report == StepReport("none", (), False, False, None)


# Tables --------------------------------------------------------------------


def table_manifest(kind: str = "MatchClaim", url: str = "match_claims.parquet") -> dict:
    return {
        "timetoshare": "0.2.0",
        "timelines": [{"id": "#clt_1", "unit": "quarters", "length": [8, 1]}],
        "resources": [
            {"id": "#claims", "type": kind, "timelines": ["#clt_1"], "url": url}
        ],
    }


def table_trees(tmp_path: Path, old_rows: Any, new_rows: Any) -> StepReport:
    pq = pytest.importorskip("pyarrow.parquet")
    pa = pytest.importorskip("pyarrow")
    from timetoshare.tables import fixture_path

    schema = pq.read_table(fixture_path("match_claims.parquet")).schema
    for side, rows in (("old", old_rows), ("new", new_rows)):
        write(tmp_path / side / "claims.tts.yaml", table_manifest())
        table = pa.Table.from_pylist(rows, schema=schema)
        pq.write_table(table, tmp_path / side / "match_claims.parquet")
    return tree_step(tmp_path / "old", tmp_path / "new")


def claim_rows() -> list[dict[str, Any]]:
    pq = pytest.importorskip("pyarrow.parquet")
    from timetoshare.tables import fixture_path

    return pq.read_table(fixture_path("match_claims.parquet")).to_pylist()


def test_a_removed_row_is_major(tmp_path: Path) -> None:
    rows = claim_rows()
    fewer = [row for row in rows if row["id"] != "claim_18"]
    report = table_trees(tmp_path, rows, fewer)
    assert summary(report) == {
        "step": "major",
        "scope": "claims",
        "refused": False,
        "undetermined": False,
        "findings": [{"kind": "removed_row", "step": "major", "id": "claim_18"}],
    }


def test_a_table_a_manifest_named_as_before_names_is_compared(tmp_path: Path) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    pa = pytest.importorskip("pyarrow")
    from timetoshare.tables import fixture_path

    rows = claim_rows()
    fewer = [row for row in rows if row["id"] != "claim_18"]
    schema = pq.read_table(fixture_path("match_claims.parquet")).schema
    for side, held in (("old", rows), ("new", fewer)):
        write(tmp_path / side / "claims.yaml", table_manifest())
        table = pa.Table.from_pylist(held, schema=schema)
        pq.write_table(table, tmp_path / side / "match_claims.parquet")
    report = tree_step(tmp_path / "old", tmp_path / "new")
    assert [(f.kind, f.step, f.path, f.id) for f in report.findings] == [
        ("removed_row", "major", "claims.yaml", "claim_18")
    ]


def test_an_added_row_is_minor(tmp_path: Path) -> None:
    rows = claim_rows()
    fewer = [row for row in rows if row["id"] != "claim_18"]
    report = table_trees(tmp_path, fewer, rows)
    assert summary(report) == {
        "step": "minor",
        "scope": "claims",
        "refused": False,
        "undetermined": False,
        "findings": [{"kind": "added_row", "step": "minor", "id": "claim_18"}],
    }


def test_a_belief_on_a_row_is_a_patch(tmp_path: Path) -> None:
    rows = claim_rows()
    changed = claim_rows()
    (row,) = [row for row in changed if row["id"] == "claim_6"]
    row["provenance"]["beliefs"][0]["belief"] = "false"
    report = table_trees(tmp_path, rows, changed)
    assert summary(report)["findings"] == [
        {"kind": "belief", "step": "patch", "id": "claim_6"}
    ]
    assert report.step == "patch"


def test_an_edited_row_is_minor(tmp_path: Path) -> None:
    rows = claim_rows()
    changed = claim_rows()
    (row,) = [row for row in changed if row["id"] == "claim_6"]
    row["nodes"][0]["event_name"] = "D4"
    report = table_trees(tmp_path, rows, changed)
    assert summary(report)["findings"] == [
        {"kind": "edited_row", "step": "minor", "id": "claim_6"}
    ]


def test_without_pyarrow_a_changed_table_is_undetermined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = claim_rows()
    fewer = [row for row in rows if row["id"] != "claim_18"]
    table_trees(tmp_path, rows, fewer)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)
    report = tree_step(tmp_path / "old", tmp_path / "new")
    assert report.findings == (
        Finding(
            "changed_table",
            "undetermined",
            "claims.tts.yaml",
            "claims",
            "match_claims.parquet changed; comparing its rows needs pyarrow: pip "
            'install "timetoshare[tables]"',
        ),
    )
    assert (report.step, report.undetermined) == ("none", True)


def test_a_table_of_another_type_is_undetermined(tmp_path: Path) -> None:
    for side, data in (("old", b"one"), ("new", b"two")):
        manifest = table_manifest("ScoreNote", "notes.csv")
        write(tmp_path / side / "notes.tts.yaml", manifest)
        (tmp_path / side / "notes.csv").write_bytes(data)
    report = tree_step(tmp_path / "old", tmp_path / "new")
    assert report.findings == (
        Finding(
            "changed_table",
            "undetermined",
            "notes.tts.yaml",
            "claims",
            "notes.csv changed; tables of the type ScoreNote are not compared",
        ),
    )


def test_a_claim_file_stating_another_type_is_compared_by_rows(
    tmp_path: Path,
) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    rows = claim_rows()
    fewer = [row for row in rows if row["id"] != "claim_18"]
    table_trees(tmp_path, rows, fewer)
    for side in ("old", "new"):
        file = tmp_path / side / "match_claims.parquet"
        table = pq.read_table(file)
        metadata = {**(table.schema.metadata or {}), b"timetoshare:type": b"Registry"}
        pq.write_table(table.replace_schema_metadata(metadata), file)
    report = tree_step(tmp_path / "old", tmp_path / "new")
    assert report.findings == (
        Finding(
            "removed_row",
            "major",
            "claims.tts.yaml",
            "claim_18",
            "row claim_18 of match_claims.parquet",
        ),
    )
    assert (report.step, report.undetermined) == ("major", False)


def many_claims() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Two states of a MatchClaim table of 3,000 rows, each case of the
    column-wise comparison once (README, "Tables of many rows")."""
    import copy
    import math

    template = claim_rows()[0]

    def row(index: int) -> dict[str, Any]:
        built = copy.deepcopy(template)
        built["id"] = f"claim_{index:04d}"
        built["nodes"][0]["event_name"] = f"n{index}"
        built["nodes"][0]["start"]["numerator"] = index
        if index % 10 == 0:
            built["provenance"] = None
        return built

    old = [row(index) for index in range(3000)]
    new = [row(index) for index in range(3004)]
    stale = row(100)
    stale["nodes"][0]["event_name"] = "stale"
    old.insert(0, stale)
    by_id = {r["id"]: r for r in new}
    for side in (old, new):
        for r in side:
            if r["id"] == "claim_0042":
                r["certainty"] = math.nan
            if r["id"] == "claim_1235":
                r["certainty"] = None
    old_43 = next(r for r in old if r["id"] == "claim_0043")
    old_43["certainty"] = 0.0
    by_id["claim_0043"]["certainty"] = -0.0
    by_id["claim_0003"]["nodes"][1]["event_name"] = "X"
    by_id["claim_1503"]["nodes"].pop()
    by_id["claim_2999"]["nodes"][0]["start"]["numerator"] += 1
    by_id["claim_1234"]["certainty"] = None
    by_id["claim_0011"]["provenance"]["beliefs"][0]["belief"] = "false"
    by_id["claim_0911"]["provenance"]["beliefs"].append(
        {
            "actor": "https://example.org/b",
            "belief": "unlikely",
            "date": None,
            "note": None,
        }
    )
    by_id["claim_2501"]["provenance"]["method"] = "imported"
    by_id["claim_0020"]["provenance"] = copy.deepcopy(template["provenance"])
    removed = {f"claim_{index:04d}" for index in (7, 507, 1007, 1507, 2007, 2507)}
    return old, [r for r in new if r["id"] not in removed]


def many_claims_expected(url: str) -> list[tuple[str, str, str, str]]:
    def rows(kind: str, step: str, ids: list[int]) -> list[tuple[str, str, str, str]]:
        found = []
        for index in ids:
            id = f"claim_{index:04d}"
            words = "the beliefs of row" if kind == "belief" else "row"
            found.append((kind, step, id, f"{words} {id} of {url}"))
        return found

    return [
        *rows("added_row", "minor", [3000, 3001, 3002, 3003]),
        *rows("belief", "patch", [11, 911]),
        *rows("edited_row", "minor", [3, 20, 43, 1234, 1503, 2501, 2999]),
        *rows("removed_row", "major", [7, 507, 1007, 1507, 2007, 2507]),
    ]


def many_claims_findings(report: StepReport) -> list[tuple[str, str, str, str]]:
    assert {f.path for f in report.findings} == {"claims.tts.yaml"}
    return [(f.kind, f.step, f.id or "", f.detail) for f in report.findings]


def test_a_table_of_many_rows_is_compared_cell_by_cell(tmp_path: Path) -> None:
    old, new = many_claims()
    report = table_trees(tmp_path, old, new)
    assert many_claims_findings(report) == many_claims_expected("match_claims.parquet")
    assert (report.step, report.undetermined) == ("major", False)


# Registries ----------------------------------------------------------------


def registry_case(tmp_path: Path, case: str) -> tuple[Path, Path]:
    """A copy of a registry case's two packages."""
    old, new = tmp_path / "old", tmp_path / "new"
    shutil.copytree(VERSIONS / case / "old", old)
    shutil.copytree(VERSIONS / case / "new", new)
    return old, new


def listing(root: Path, name: str, timelines: list[str]) -> None:
    """Write a manifest holding the timeline score whose Registry resource
    lists ``timelines``."""
    manifest = loads((root / "score.tts.yaml").read_text(encoding="utf-8"))
    manifest["resources"][0]["timelines"] = timelines
    write(root / name, manifest)


def test_a_locator_is_compared_step_by_step(tmp_path: Path) -> None:
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    old, new = registry_case(tmp_path, "registry_row_removed")
    shutil.rmtree(new)
    shutil.copytree(old, new)
    table = pq.read_table(new / "registry.parquet")
    rows = table.to_pylist()
    by_id = {row["id"]: row for row in rows}
    assert by_id["note_1"]["locator"] == [
        {"name": "track", "value": "0"},
        {"name": "message", "value": "0"},
    ]
    by_id["note_1"]["locator"][1]["value"] = "5"
    by_id["note_2"]["locator"].append({"name": "key", "value": "n2"})
    assert by_id["proj_1"]["locator"] is None
    changed = pa.Table.from_pylist(rows, schema=table.schema)
    pq.write_table(changed, new / "registry.parquet")
    assert tree_step(old, new).findings == tuple(
        Finding(
            "edited_row", "minor", "score.tts.yaml", id, f"row {id} of registry.parquet"
        )
        for id in ("note_1", "note_2")
    )


@pytest.mark.parametrize(
    ("edit", "expected"),
    [("nan_in_both", ("note_1",)), ("zero_signed", ()), ("int_to_float", ())],
)
def test_registry_cells_compare_as_arrow_compares_them(
    tmp_path: Path, edit: str, expected: tuple[str, ...]
) -> None:
    import math

    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    old, new = registry_case(tmp_path, "registry_row_removed")
    shutil.rmtree(new)
    shutil.copytree(old, new)
    table = pq.read_table(old / "registry.parquet")
    states = {root: (table.schema, table.to_pylist()) for root in (old, new)}
    if edit == "nan_in_both":
        for _, rows in states.values():
            next(r for r in rows if r["id"] == "note_1")["start"]["value"] = math.nan
        schema, rows = states[new]
        for row in rows:
            row["extra"] = None
        states[new] = (schema.append(pa.field("extra", pa.string())), rows)
    elif edit == "zero_signed":
        for root, value in ((old, 0.0), (new, -0.0)):
            rows = states[root][1]
            next(r for r in rows if r["id"] == "note_1")["start"]["value"] = value
    else:
        for root, kind, value in ((old, pa.int64(), 1), (new, pa.float64(), 1.0)):
            schema, rows = states[root]
            for row in rows:
                row["extra"] = value
            states[root] = (schema.append(pa.field("extra", kind)), rows)
    for root, (schema, rows) in states.items():
        changed = pa.Table.from_pylist(rows, schema=schema)
        pq.write_table(changed, root / "registry.parquet")
    assert tree_step(old, new).findings == tuple(
        Finding(
            "edited_row", "minor", "score.tts.yaml", id, f"row {id} of registry.parquet"
        )
        for id in expected
    )


def into_parts(root: Path, cut: int) -> None:
    """Split a package's ``registry.parquet`` into a folder ``registry/`` of
    two parts, the first ``cut`` rows and the rest, its URLs rewritten."""
    pq = pytest.importorskip("pyarrow.parquet")
    table = pq.read_table(root / "registry.parquet")
    (root / "registry.parquet").unlink()
    (root / "registry").mkdir()
    for number, start in enumerate((0, cut)):
        end = cut if number == 0 else len(table)
        pq.write_table(
            table.slice(start, end - start),
            root / "registry" / f"part_{number}.parquet",
        )
    for name in ("score.tts.yaml", "package.yaml"):
        text = (root / name).read_text(encoding="utf-8")
        (root / name).write_text(
            text.replace("registry.parquet", "registry/"), encoding="utf-8"
        )


def test_a_registry_column_of_two_types_compares_over_many_rows(
    tmp_path: Path,
) -> None:
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    old, new = registry_case(tmp_path, "registry_row_removed")
    shutil.rmtree(new)
    shutil.copytree(old, new)
    table = pq.read_table(old / "registry.parquet")
    count = 70_000
    events = pa.table(
        {
            "id": [f"ev_{index:05d}" for index in range(count)],
            "kind": ["MidiNote"] * count,
            "timeline_id": ["score"] * count,
            "unit": ["quarters"] * count,
            "number_type": ["fraction"] * count,
            "start": pa.StructArray.from_arrays(
                [
                    pa.array(range(count), pa.int64()),
                    pa.array([1] * count, pa.int64()),
                    pa.nulls(count, pa.float64()),
                ],
                names=["numerator", "denominator", "value"],
            ),
        }
    )
    events = pa.table(
        {
            name: events.column(name)
            if name in events.column_names
            else pa.nulls(count, table.schema.field(name).type)
            for name in table.column_names
        },
        schema=table.schema,
    )
    table = pa.concat_tables([table, events])
    pq.write_table(table, old / "registry.parquet")
    edited = sorted({*range(0, count, 997), count - 1})
    start = table.column("start").combine_chunks()
    numerators = start.field("numerator").to_pylist()
    first = len(table) - count
    for index in edited:
        numerators[first + index] += 1
    # The later state writes the start's members in another order.
    reordered = pa.StructArray.from_arrays(
        [
            start.field("denominator"),
            pa.array(numerators, pa.int64()),
            start.field("value"),
        ],
        names=["denominator", "numerator", "value"],
        mask=start.is_null(),
    )
    index = table.schema.get_field_index("start")
    later = table.set_column(index, "start", reordered)
    pq.write_table(later, new / "registry.parquet")
    ids = [f"ev_{index:05d}" for index in edited]
    assert len(ids) == 72
    assert tree_step(old, new).findings == tuple(
        Finding(
            "edited_row", "minor", "score.tts.yaml", id, f"row {id} of registry.parquet"
        )
        for id in ids
    )


@pytest.mark.parametrize(
    "case",
    [
        "registry_non_event_rows_only",
        "registry_projection_moved",
        "registry_row_added",
        "registry_row_removed",
    ],
)
def test_a_registry_of_parts_compares_like_its_file(tmp_path: Path, case: str) -> None:
    pytest.importorskip("pyarrow")
    whole = registry_case(tmp_path / "whole", case)
    old, new = registry_case(tmp_path / "parts", case)
    for root, cut in ((old, 1), (new, 2)):
        into_parts(root, cut)
    expected = [
        Finding(
            f.kind,
            f.step,
            f.path,
            f.id,
            f.detail.replace("registry.parquet", "registry/"),
        )
        for f in tree_step(*whole).findings
    ]
    assert list(tree_step(old, new).findings) == expected


def test_a_registry_of_two_types_and_two_column_types_names_its_type(
    tmp_path: Path,
) -> None:
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    old, new = registry_case(tmp_path, "registry_row_removed")
    for root, cut in ((old, 1), (new, 2)):
        into_parts(root, cut)
    part = new / "registry" / "part_1.parquet"
    table = pq.read_table(part)
    table = table.set_column(
        table.schema.get_field_index("unit"), "unit", pa.nulls(len(table), pa.int64())
    )
    metadata = {**table.schema.metadata, b"timetoshare:type": b"MatchClaim"}
    pq.write_table(table.replace_schema_metadata(metadata), part)
    report = tree_step(old, new)
    assert report.findings == (
        Finding(
            "changed_table",
            "undetermined",
            "package.yaml",
            None,
            "registry/ cannot be read by rows: 'part_0.parquet' holds the type "
            "Registry and 'part_1.parquet' the type MatchClaim",
        ),
    )
    assert (report.step, report.undetermined) == ("none", True)


def test_a_row_listed_by_no_manifest_lies_at_the_package(tmp_path: Path) -> None:
    pytest.importorskip("pyarrow")
    old, new = registry_case(tmp_path, "registry_row_removed")
    for root in (old, new):
        listing(root, "score.tts.yaml", [])
    assert tree_step(old, new).findings == (
        Finding(
            "removed_row",
            "major",
            "package.yaml",
            "note_2",
            "row note_2 of registry.parquet",
        ),
    )


def test_a_row_two_manifests_list_lies_at_both(tmp_path: Path) -> None:
    pytest.importorskip("pyarrow")
    old, new = registry_case(tmp_path, "registry_row_removed")
    for root in (old, new):
        listing(root, "other.tts.yaml", ["#score"])
    assert tree_step(old, new).findings == (
        Finding(
            "removed_row",
            "major",
            "other.tts.yaml",
            "note_2",
            "row note_2 of registry.parquet",
        ),
        Finding(
            "removed_row",
            "major",
            "score.tts.yaml",
            "note_2",
            "row note_2 of registry.parquet",
        ),
    )


def test_without_pyarrow_a_changed_registry_is_undetermined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = registry_case(tmp_path, "registry_row_removed")
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)
    report = tree_step(old, new)
    assert report.findings == (
        Finding(
            "changed_table",
            "undetermined",
            "package.yaml",
            None,
            "registry.parquet changed; comparing its rows needs pyarrow: pip install "
            '"timetoshare[tables]"',
        ),
    )
    assert (report.step, report.undetermined) == ("none", True)


@pytest.mark.parametrize(
    ("case", "header"),
    [
        ("registry_row_removed", "remove(score)!: "),
        ("registry_row_added", "feat(score): "),
        ("registry_projection_moved", "feat(score): "),
        ("projection_row_edited", "feat(score): "),
    ],
)
def test_the_commit_type_of_a_registry_change(case: str, header: str) -> None:
    pytest.importorskip("pyarrow")
    from timetoshare.commit_types import suggest_header, suggest_hints

    report = tree_step(VERSIONS / case / "old", VERSIONS / case / "new")
    assert (suggest_header(report), suggest_hints(report)) == (header, [])


# Git -----------------------------------------------------------------------


def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "--quiet")
    return repo


def test_a_repository_without_commits_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    shutil.copy(
        VERSIONS / "region_added" / "old" / "base.tts.yaml", repo / "base.tts.yaml"
    )
    (repo / "bach" / "bwv1007").mkdir(parents=True)
    shutil.copy(repo / "base.tts.yaml", repo / OLD_NAME)
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "check.yml").write_text(WORKFLOW, "utf-8")
    (repo / "release-please-config.json").write_text(CONFIG, encoding="utf-8")
    git(repo, "add", "base.tts.yaml")
    assert summary(git_step("HEAD", None, repo)) == {
        "step": "minor",
        "scope": "base",
        "refused": False,
        "undetermined": False,
        "findings": [{"kind": "added_manifest", "step": "minor", "id": None}],
    }
    git(repo, "add", ".")
    assert found(git_step("HEAD", None, repo)) == [
        ("added_manifest", "minor", OLD_NAME),
        ("added_manifest", "minor", "base.tts.yaml"),
    ]


@pytest.mark.parametrize("variable", ["GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS"])
def test_manifests_named_as_before_are_found_whatever_pathspecs_mean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv(variable, "1")
    write(repo / "base.tts.yaml", base())
    write(repo / OLD_NAME, base())
    (repo / ".github" / "workflows").mkdir(parents=True)
    (repo / ".github" / "workflows" / "check.yml").write_text(WORKFLOW, "utf-8")
    (repo / "release-please-config.json").write_text(CONFIG, encoding="utf-8")
    git(repo, "add", ".")
    assert found(git_step("HEAD", None, repo)) == [
        ("added_manifest", "minor", OLD_NAME),
        ("added_manifest", "minor", "base.tts.yaml"),
    ]


def test_two_commits_and_the_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    case = VERSIONS / "timeline_removed"
    shutil.copy(case / "old" / "base.tts.yaml", repo / "base.tts.yaml")
    git(repo, "add", "base.tts.yaml")
    git(repo, "commit", "--quiet", "-m", "first")
    shutil.copy(case / "new" / "base.tts.yaml", repo / "base.tts.yaml")
    assert git_step("HEAD", None, repo).findings == ()
    git(repo, "add", "base.tts.yaml")
    expected = loads((case / "expected.yaml").read_text())
    assert summary(git_step("HEAD", None, repo)) == expected
    git(repo, "commit", "--quiet", "-m", "second")
    assert summary(git_step("HEAD~1", "HEAD", repo)) == expected
    assert summary(git_step("HEAD~1", "HEAD", repo / ".git" / "..")) == expected
    with pytest.raises(ValueError, match="'v9.9.9' names no commit"):
        git_step("v9.9.9", "HEAD", repo)


def test_a_manifest_that_no_longer_reads_is_undetermined(tmp_path: Path) -> None:
    write(tmp_path / "old" / "base.tts.yaml", base())
    (tmp_path / "new").mkdir()
    (tmp_path / "new" / "base.tts.yaml").write_text("timelines: [\n", encoding="utf-8")
    report = tree_step(tmp_path / "old", tmp_path / "new")
    assert [(f.kind, f.step, f.path, f.id) for f in report.findings] == [
        ("unreadable_manifest", "undetermined", "base.tts.yaml", None)
    ]
    assert report.findings[0].detail.startswith(
        "the manifest cannot be read in the later tree: "
    )
    assert (report.step, report.refused, report.undetermined) == ("none", False, True)
    reverse = tree_step(tmp_path / "new", tmp_path / "old")
    assert [(f.kind, f.step, f.path) for f in reverse.findings] == [
        ("unreadable_manifest", "undetermined", "base.tts.yaml")
    ]
    assert reverse.findings[0].detail.startswith(
        "the manifest cannot be read in the earlier tree: "
    )


def test_only_manifests_and_their_tables_are_read_from_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    shutil.copy(
        VERSIONS / "region_added" / "old" / "base.tts.yaml", repo / "base.tts.yaml"
    )
    (repo / ".gitattributes").write_text("*.yaml export-ignore\n", encoding="utf-8")
    (repo / "take_1.flac").write_bytes(b"one")
    (repo / "notes.txt").write_text("notes\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    (repo / "take_1.flac").write_bytes(b"two")
    git(repo, "add", "take_1.flac")
    written: list[set[str]] = []
    real = tree_step

    def recording(old_root: Path, new_root: Path) -> StepReport:
        written.extend(
            {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
            for root in (old_root, new_root)
        )
        return real(old_root, new_root)

    monkeypatch.setattr("timetoshare.version_step.tree_step", recording)
    report = git_step("HEAD", None, repo)
    assert written == [
        {"base.tts.yaml", "take_1.flac"},
        {"base.tts.yaml", "take_1.flac"},
    ]
    assert [(f.kind, f.step, f.id) for f in report.findings] == [
        ("changed_table", "undetermined", "recording")
    ]


def audio_repository(tmp_path: Path, manifest: str, text: str) -> Path:
    """A repository whose one commit holds a manifest naming ``take_1.flac``
    and that file, the file changed and staged."""
    repo = repository(tmp_path)
    (repo / manifest).write_text(text, encoding="utf-8")
    (repo / "take_1.flac").write_bytes(b"one")
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    (repo / "take_1.flac").write_bytes(b"two")
    git(repo, "add", "take_1.flac")
    return repo


def flow_style(text: str) -> str:
    """The base manifest's YAML with its resources in flow style, the URL
    double-quoted with an escape."""
    resources = dumps({"resources": base()["resources"]}, serialization="json")
    flow = resources.strip()[1:-1].replace('"take_1.flac"', '"take\\x5f1.flac"')
    lines = text.split("\n")
    start = lines.index("resources:")
    end = next(i for i in range(start + 1, len(lines)) if not lines[i].startswith(" "))
    return "\n".join([*lines[:start], flow.strip(), *lines[end:]])


@pytest.mark.parametrize("form", ["json", "flow"])
def test_the_named_files_are_found_in_any_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    text = (VERSIONS / "region_added" / "old" / "base.tts.yaml").read_text()
    if form == "json":
        manifest, text = "base.tts.json", dumps(base(), serialization="json")
    else:
        manifest, text = "base.tts.yaml", flow_style(text)
        assert loads(text) == base()
    repo = audio_repository(tmp_path, manifest, text)
    written: list[set[str]] = []
    real = tree_step

    def recording(old_root: Path, new_root: Path) -> StepReport:
        written.extend(
            {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
            for root in (old_root, new_root)
        )
        return real(old_root, new_root)

    monkeypatch.setattr("timetoshare.version_step.tree_step", recording)
    report = git_step("HEAD", None, repo)
    assert written == [{manifest, "take_1.flac"}, {manifest, "take_1.flac"}]
    assert [(f.kind, f.step, f.id) for f in report.findings] == [
        ("changed_table", "undetermined", "recording")
    ]


def named_by_loads(path: str, text: bytes) -> list[str]:
    """The files a manifest's resources or a package's tables name, its text
    read by ``loads``."""
    value = loads(text.decode("utf-8"))
    if not isinstance(value, dict) or "timetoshare" not in value:
        return []
    package = path.endswith("package.yaml") and isinstance(value.get("tables"), list)
    entries = value["tables"] if package else value.get("resources")
    named = []
    for entry in entries if isinstance(entries, list) else []:
        url = entry.get("url") if isinstance(entry, dict) else None
        found = package_path(url, path) if isinstance(url, str) and url else None
        if found is not None:
            named.append(found)
    return sorted(named)


def test_the_named_files_are_those_loads_reads() -> None:
    from timetoshare.version_step import _named_tables

    fixtures = data_root() / "fixtures"
    documents = sorted(
        path
        for path in fixtures.rglob("*")
        if path.is_file()
        and (
            path.name.endswith((".tts.yaml", ".tts.yml", ".tts.json"))
            or path.name == "package.yaml"
        )
    )
    assert len(documents) == 260
    named = 0
    for path in documents:
        relative = path.relative_to(fixtures).as_posix()
        text = path.read_bytes()
        expected = named_by_loads(relative, text)
        named += len(expected)
        found = _named_tables(relative, text)
        assert (found is not None and sorted(found)) == expected, relative
    assert named == 553


HEADER = "timetoshare: 0.2.0\n"
HOSTILE = {
    "key_before_resources": (
        HEADER + '"[]": 1\nresources:\n- {url: a.flac}\n',
        ["a.flac"],
    ),
    "mapping_of_resources": (HEADER + 'resources: {"[]": {url: x}}\n', []),
    "tag": (HEADER + "resources:\n- !take {url: !!str a.flac}\n", ["a.flac"]),
    "anchor_and_alias": (HEADER + "resources:\n- &r {url: a.flac}\n- *r\n", ["a.flac"]),
    "two_documents": (
        HEADER
        + "resources:\n- {url: a.flac}\n---\n"
        + HEADER
        + "resources:\n- {url: b.flac}\n",
        ["a.flac", "b.flac"],
    ),
}
"""Hostile YAML with the files the scan finds named."""


@pytest.mark.parametrize("case", sorted(HOSTILE))
def test_hostile_yaml_names_every_file_loads_names(case: str) -> None:
    from timetoshare.version_step import _named_tables

    text, scanned = HOSTILE[case]
    try:
        by_loads: list[str] | None = named_by_loads("x.tts.yaml", text.encode())
    except ValueError:
        by_loads = None
    assert _named_tables("x.tts.yaml", text.encode()) == scanned
    if case in ("key_before_resources", "mapping_of_resources"):
        assert by_loads == scanned
    else:
        assert by_loads is None


@pytest.mark.parametrize(
    "text",
    [
        (HEADER + "resources: [\n").encode(),
        (HEADER + "resources:\n- {url: 'http://[x'}\n").encode(),
        b"timetoshare: \xff\n",
    ],
    ids=["no_yaml", "unparsed_url", "no_utf8"],
)
def test_an_unreadable_document_may_name_any_file(text: bytes) -> None:
    from timetoshare.version_step import _named_tables

    assert _named_tables("x.tts.yaml", text) is None


def counted_filter(repo: Path) -> Path:
    """A smudge filter on the Parquet files that counts its runs."""
    count = repo.parent / "runs"
    git(repo, "config", "filter.count.clean", "cat")
    git(repo, "config", "filter.count.smudge", f"sh -c 'echo run >> {count}; cat'")
    (repo / ".gitattributes").write_text("*.parquet filter=count\n", encoding="utf-8")
    return count


def test_a_table_both_states_hold_unchanged_is_read_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pq = pytest.importorskip("pyarrow.parquet")
    pa = pytest.importorskip("pyarrow")
    from timetoshare.tables import fixture_path

    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    count = counted_filter(repo)
    write(repo / "claims.tts.yaml", table_manifest())
    rows = claim_rows()
    schema = pq.read_table(fixture_path("match_claims.parquet")).schema
    table = repo / "match_claims.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), table)
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    count.unlink(missing_ok=True)
    write(repo / "claims.tts.yaml", renamed(table_manifest(), "claims"))
    git(repo, "add", "claims.tts.yaml")
    assert [(f.kind, f.step) for f in git_step("HEAD", None, repo).findings] == [
        ("label", "patch")
    ]
    assert count.read_text(encoding="utf-8") == "run\n"
    count.unlink()
    fewer = [row for row in rows if row["id"] != "claim_18"]
    pq.write_table(pa.Table.from_pylist(fewer, schema=schema), table)
    git(repo, "add", "match_claims.parquet")
    count.unlink(missing_ok=True)
    assert [(f.kind, f.id) for f in git_step("HEAD", None, repo).findings] == [
        ("label", None),
        ("removed_row", "claim_18"),
    ]
    assert count.read_text(encoding="utf-8") == "run\nrun\n"


def test_a_registry_and_its_tables_are_read_from_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("pyarrow")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    for case in ("registry_row_removed", "projection_row_edited"):
        repo = tmp_path / case
        repo.mkdir()
        git(repo, "init", "--quiet")
        shutil.copytree(VERSIONS / case / "old", repo, dirs_exist_ok=True)
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "first")
        shutil.copy(
            VERSIONS / case / "new" / "registry.parquet", repo / "registry.parquet"
        )
        git(repo, "add", ".")
        expected = loads((VERSIONS / case / "expected.yaml").read_text())
        assert summary(git_step("HEAD", None, repo)) == expected


def test_a_table_is_read_through_the_filters_of_its_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filter that stores the table as base64 text stands in for Git LFS,
    which stores a pointer: unfiltered, the stored text is no Parquet file."""
    pq = pytest.importorskip("pyarrow.parquet")
    pa = pytest.importorskip("pyarrow")
    from timetoshare.tables import fixture_path

    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    git(repo, "config", "filter.b64.clean", "base64 -w0")
    git(repo, "config", "filter.b64.smudge", "base64 -d")
    (repo / ".gitattributes").write_text("*.parquet filter=b64\n", encoding="utf-8")
    write(repo / "claims.tts.yaml", table_manifest())
    rows = claim_rows()
    schema = pq.read_table(fixture_path("match_claims.parquet")).schema
    table = repo / "match_claims.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), table)
    git(repo, "add", ".")
    git(repo, "commit", "--quiet", "-m", "first")
    assert git(repo, "cat-file", "-p", "HEAD:match_claims.parquet").startswith("UEFS")
    fewer = [row for row in rows if row["id"] != "claim_18"]
    pq.write_table(pa.Table.from_pylist(fewer, schema=schema), table)
    git(repo, "add", "match_claims.parquet")
    assert [(f.kind, f.step, f.id) for f in git_step("HEAD", None, repo).findings] == [
        ("removed_row", "major", "claim_18")
    ]


def tagged(repo: Path, case: str, side: str, tag: str) -> None:
    shutil.copy(VERSIONS / case / side / "base.tts.yaml", repo / "base.tts.yaml")
    git(repo, "add", "base.tts.yaml")
    git(repo, "commit", "--quiet", "--allow-empty", "-m", tag)
    git(repo, "tag", tag)


def test_history_refuses_an_id_given_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    tagged(repo, "timeline_removed", "old", "v1.0.0")
    tagged(repo, "timeline_removed", "new", "v2.0.0")
    shutil.copy(
        VERSIONS / "timeline_removed" / "old" / "base.tts.yaml", repo / "base.tts.yaml"
    )
    git(repo, "add", "base.tts.yaml")
    plain = git_step("v2.0.0", None, repo)
    assert [(f.kind, f.step, f.id) for f in plain.findings] == [
        ("added", "minor", "sketch")
    ]
    report = git_step("v2.0.0", None, repo, history=True)
    assert summary(report) == {
        "step": "minor",
        "scope": "base",
        "refused": True,
        "undetermined": False,
        "findings": [
            {"kind": "added", "step": "minor", "id": "sketch"},
            {"kind": "reused_id", "step": "refused", "id": "sketch"},
        ],
    }
    assert report.findings[1].detail == (
        "#sketch was a Timeline in v1.0.0, is gone in v2.0.0 and is now a "
        "Timeline again"
    )
    git(repo, "commit", "--quiet", "-m", "restore")
    assert summary(git_step("v2.0.0", "HEAD", repo, history=True)) == summary(report)


def test_history_refuses_an_id_of_another_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    tagged(repo, "id_reused", "old", "v1.0.0")
    without = base()
    (score,) = [t for t in without["timelines"] if t["id"] == "#score"]
    score["regions"] = [r for r in score["regions"] if r["id"] != "#region_1"]
    write(repo / "base.tts.yaml", without)
    git(repo, "commit", "--quiet", "-am", "v1.1.0")
    git(repo, "tag", "v1.1.0")
    tagged(repo, "id_reused", "new", "v2.0.0")
    report = git_step("v1.1.0", "v2.0.0", repo, history=True)
    assert summary(report) == {
        "step": "major",
        "scope": "base",
        "refused": True,
        "undetermined": False,
        "findings": [
            {"kind": "added", "step": "minor", "id": "region_1"},
            {"kind": "removed", "step": "major", "id": "sketch"},
            {"kind": "reused_id", "step": "refused", "id": "region_1"},
        ],
    }
    assert report.findings[2].detail == (
        "#region_1 was a Region in v1.0.0 and is now a Timeline"
    )
    assert summary(git_step("v1.0.0", "v1.1.0", repo, history=True)) == {
        "step": "major",
        "scope": "base",
        "refused": False,
        "undetermined": False,
        "findings": [{"kind": "removed", "step": "major", "id": "region_1"}],
    }


def test_the_command_checks_the_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    from timetoshare.cli import main

    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    tagged(repo, "timeline_removed", "old", "v1.0.0")
    tagged(repo, "timeline_removed", "new", "v2.0.0")
    tagged(repo, "timeline_removed", "old", "v2.1.0")
    assert main(["step", "--repo", str(repo), "v2.0.0", "v2.1.0"]) == 0
    assert main(["step", "--history", "--repo", str(repo), "v2.0.0", "v2.1.0"]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == (
        "refused\treused_id\tbase.tts.yaml\t#sketch\t#sketch was a Timeline in v1.0.0, "
        "is gone in v2.0.0 and is now a Timeline again"
    )
    old, new = VERSIONS / "region_added" / "old", VERSIONS / "region_added" / "new"
    assert main(["step", "--history", str(old), str(new)]) == 1
    assert capsys.readouterr().err == (
        "timetoshare step: --history compares git references, not directories\n"
    )


def test_the_command_compares_with_the_empty_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    from timetoshare.cli import main

    repo = repository(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    tagged(repo, "timeline_removed", "old", "v1.0.0")
    expected = [
        "step: minor",
        "scope: base",
        "minor\tadded_manifest\tbase.tts.yaml\t-\tthe manifest base.tts.yaml",
    ]
    for history in ([], ["--history"]):
        assert main(["step", "--repo", str(repo), *history, "-", "HEAD"]) == 0
        assert capsys.readouterr().out.splitlines() == expected
    new = VERSIONS / "region_added" / "new"
    assert main(["step", "-", str(new)]) == 1
    assert capsys.readouterr().err == (
        "timetoshare step: OLD and NEW are both directories or both git references\n"
    )
