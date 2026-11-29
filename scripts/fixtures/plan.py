"""The ordered fixture catalogue and the pure plan derived from it."""

from __future__ import annotations

import copy
import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from timetoalign import AlignmentBundle, Timeline, TimelineGroup

from timetoshare import load_catalogue, loads, with_bare_ids, with_file_ids
from timetoshare.statements import subject_path, with_context

from . import bundles, flow, graphical, groups, statements, timelines
from .graphical import GRAPHICAL

DESCRIPTIONS = Path(__file__).resolve().parent / "descriptions"
"""The statements and provenance of the ``statements`` fixtures, one file each."""

METRIC_MAPS = Path(__file__).resolve().parent / "metric_maps"
"""The metric maps of the fixtures that carry them, one file each, ``<name>.yaml``."""


@dataclass(frozen=True)
class FixtureCase:
    """One fixture: its name, directory, reader, builder and ``graphical`` entry.

    The reader is the class that reads the directory's manifests as a whole:
    ``Timeline`` a manifest of one root and no group (the top directory),
    ``TimelineGroup`` an anonymous manifest of one group (``groups``) and
    ``AlignmentBundle`` any manifest (``bundles``, ``statements``); the
    manifests of ``flow`` hold one root and no group each. Cases
    sharing a name and directory write ``<name>__<slug>.yaml`` each, the slug
    spelled from the built object's id. A fixture drawn under ``drawings/``
    names the origin and length of each root it draws (``origin_and_length``),
    as an editor marks them; a corpus fixture, which is not drawn,
    ``timestamps``, whose drawing shows its own timestamps alone, a fixture
    with statements, which is not drawn, and a fixture of ``flow`` do not. A
    fixture with statements (``described``) takes them from
    ``descriptions/<name>.yaml``.
    """

    name: str
    directory: str
    reader: type[Any]
    build: Callable[[], Any]
    graphical: Mapping[str, Any] | None = None
    origin_and_length: bool = True
    described: bool = False
    resources: tuple[Mapping[str, Any], ...] = ()


def _case(directory: str, reader: type[Any]) -> Callable[..., FixtureCase]:
    """Return the constructor of the cases of one directory.

    It takes the fixture's name, its builder and, for a styled fixture, the id
    of the root or group whose ``graphical`` entry ``GRAPHICAL`` holds under
    that name; a name or id it does not hold fails when the catalogue is read.
    ``origin_and_length=False`` leaves out the origin and length timestamps.
    A fixture that ``RESOURCES`` names takes its resources from there.
    """

    def case(
        name: str,
        build: Callable[[], Any],
        styled: str | None = None,
        *,
        origin_and_length: bool = True,
    ) -> FixtureCase:
        graphical = None if styled is None else GRAPHICAL[name][styled]
        return FixtureCase(
            name,
            directory,
            reader,
            build,
            graphical,
            origin_and_length,
            resources=RESOURCES.get(name, ()),
        )

    return case


_root = _case("", Timeline)
_group = _case("groups", TimelineGroup)
_bundle = _case("bundles", AlignmentBundle)


def _described(name: str, build: Callable[[], Any]) -> FixtureCase:
    """Return a case of the ``statements`` directory, which is not drawn."""
    return FixtureCase(
        name, "statements", AlignmentBundle, build, None, False, described=True
    )


def _flow(
    name: str, build: Callable[[], Any], styled: str | None = None
) -> FixtureCase:
    """Return a case of the ``flow`` directory, which names no origin or length.

    A styled case takes the ``graphical`` entry ``GRAPHICAL`` holds under its
    name and the root's id ``styled``.
    """
    graphical = None if styled is None else GRAPHICAL[name][styled]
    return FixtureCase(name, "flow", Timeline, build, graphical, False)


RESOURCES: dict[str, tuple[Mapping[str, Any], ...]] = {
    "bundle_resources": (
        {
            "id": "resource_1",
            "type": "MatchClaim",
            "timelines": ["score", "take_1"],
            "url": "match_claims.parquet",
            "media_type": "application/vnd.apache.parquet",
        },
        {
            "id": "resource_2",
            "type": "Registry",
            "timelines": ["take_1"],
            "url": "registry.parquet",
        },
    ),
}
"""The resources of the fixtures that name files, by fixture name, with bare IDs."""


CATALOGUE = (
    _root("continuous_logical", timelines.continuous_logical_timeline),
    _root("discrete_logical", timelines.discrete_logical_timeline),
    _root("continuous_physical", timelines.continuous_physical_timeline),
    _root("discrete_physical", timelines.discrete_physical_timeline),
    _root("continuous_graphical", timelines.continuous_graphical_timeline),
    _root("discrete_graphical", timelines.discrete_graphical_timeline),
    _root("with_region", timelines.with_region_timeline),
    _root("nested", timelines.nested_timeline),
    _root("conversion_maps", timelines.conversion_maps_quarters),
    _root("conversion_maps", timelines.conversion_maps_ticks),
    _root("conversion_maps", timelines.conversion_maps_samples),
    _root("conversion_maps", timelines.conversion_maps_seconds),
    _root("flow_control", timelines.flow_control_timeline),
    _root("bare", timelines.bare_timeline),
    _root("contiguous", timelines.contiguous_timeline),
    _root("map", timelines.map_timeline),
    _root("styled", timelines.styled_score_timeline, "score"),
    _root("styled", timelines.styled_performance_timeline, "performance"),
    _root("segment_line", timelines.segment_line_timeline),
    _root("locked_root", timelines.locked_root_timeline),
    _root("segment_pages", timelines.pages_timeline),
    _root("segment_pages_locked", timelines.locked_pages_timeline),
    _root("segment_pages_accolades", timelines.accolade_pages_timeline),
    _root("segment_pages_mixed", timelines.mixed_pages_timeline),
    _root("segment_children", timelines.segment_children_timeline),
    _root("skeleton_ordinals", timelines.skeleton_ordinals_timeline),
    _root(
        "corpus_score_ms3", timelines.corpus_score_ms3_timeline, origin_and_length=False
    ),
    _root(
        "corpus_midi_score_midi",
        timelines.corpus_midi_score_timeline,
        origin_and_length=False,
    ),
    _root(
        "corpus_audio_audio", timelines.corpus_audio_timeline, origin_and_length=False
    ),
    _root(
        "corpus_parangonar_parangonada__score_dlt_1",
        timelines.corpus_parangonada_score_timeline,
        origin_and_length=False,
    ),
    _root(
        "corpus_supra_iiif",
        timelines.corpus_supra_iiif_timeline,
        origin_and_length=False,
    ),
    _root("negative_offset", timelines.negative_offset_timeline),
    _root("named_without_id", timelines.named_without_id_bundle),
    _root("unknown_length", timelines.unknown_length_timeline),
    _root("unknown_length_empty", timelines.unknown_length_empty_timeline),
    _root("unknown_length_locked", timelines.unknown_length_locked_timeline),
    _root("unknown_length_child", timelines.unknown_length_child_timeline),
    _root("unknown_length_segments", timelines.unknown_length_segments_timeline),
    _root("map_child_band_order", timelines.map_timeline, "melody"),
    _root("map_root_band_order", timelines.map_timeline, "melody"),
    _root("styled_score_flow_inner", graphical.styled_score_flow_inner, "score"),
    _root("joint_rows", timelines.joint_rows_timeline),
    _root("child_flow_control", timelines.child_flow_control_timeline),
    _root("conversion_maps", timelines.conversion_maps_whole_notes),
    _root("child_jumps", timelines.child_jumps_timeline),
    _root("volta_run", timelines.volta_run_timeline),
    _root("map_row_siblings", timelines.map_row_siblings_timeline),
    _root("map_row_subslots", timelines.map_row_subslots_timeline),
    _root("map_row_moved", timelines.map_row_moved_timeline),
    _root("label_float_rounding", timelines.label_float_rounding_timeline),
    _root("timestamps", graphical.timestamps, "clt_1", origin_and_length=False),
    _root("css_pixels", timelines.css_pixels_timeline),
    _root(
        "timestamp_wedge_rotation",
        graphical.timestamp_wedge_rotation,
        "melody",
    ),
    _root("map_band_order_subset", timelines.map_timeline, "melody"),
    _group("group_number_types", groups.number_types_group),
    _group("group_child_member", groups.group_child_member),
    _group("group_styled", groups.styled_group, "group_1"),
    _group("group_parent_right", groups.group_parent_right),
    _group("group_parent_both", groups.group_parent_both),
    _group("group_parent_exact", groups.group_parent_exact),
    _group("group_parents_mixed", groups.group_parents_mixed),
    _group("group_grandchild", groups.group_grandchild),
    _group("corpus_tilia", groups.corpus_tilia_group, origin_and_length=False),
    _group("group_unknown_length", groups.group_unknown_length),
    _group("group_measure_map", groups.group_measure_map),
    _group("group_groupstamp", groups.group_groupstamp, "group_1"),
    _group(
        "group_groupstamp_child_member",
        groups.group_groupstamp_child_member,
        "group_1",
    ),
    _group("group_child_member_stamps", groups.group_parent_both, "group_1"),
    _group("group_grandchild_parent_on_top", groups.group_grandchild, "group_1"),
    _group("group_elided_inside", groups.group_elided_inside),
    _group("group_elided_members", groups.group_elided_members, "group_1"),
    _group("virtual_member", groups.virtual_member),
    _group("switched_frame", groups.switched_frame, "performance"),
    _bundle("bundle_mixed", bundles.bundle_mixed),
    _bundle("bundle_shared_parent", bundles.bundle_shared_parent),
    _bundle("bundle_ungrouped", bundles.bundle_ungrouped),
    _bundle(
        "corpus_parangonada", bundles.corpus_parangonada_bundle, origin_and_length=False
    ),
    _bundle(
        "corpus_matchfile", bundles.corpus_matchfile_bundle, origin_and_length=False
    ),
    _bundle("corpus_mpm", bundles.corpus_mpm_bundle, origin_and_length=False),
    _bundle("corpus_ieee1599", bundles.corpus_ieee1599_bundle, origin_and_length=False),
    _bundle(
        "corpus_listen_here", bundles.corpus_listen_here_bundle, origin_and_length=False
    ),
    _bundle("corpus_tilia", bundles.corpus_tilia_bundle, origin_and_length=False),
    _bundle("bundle_shared_member", bundles.bundle_shared_member),
    _bundle("bundle_free_ids", bundles.bundle_free_ids, "group_1"),
    _bundle("bundle_resources", bundles.bundle_resources),
    _bundle("bundle_matchstamps", bundles.bundle_matchstamps, "score"),
    _bundle("bundle_matchstamp_cards", bundles.bundle_matchstamp_cards, "score"),
    _bundle(
        "bundle_groupstamp_shared_member",
        bundles.bundle_shared_member,
        "t",
    ),
    _bundle(
        "bundle_matchstamp_groupstamp",
        bundles.bundle_matchstamp_cards,
        "score",
    ),
    _bundle("bundle_elisions_stored", bundles.bundle_elisions_stored, "group_1"),
    _bundle("bundle_elided_layerit", bundles.bundle_elided_layerit),
    _bundle("bundle_arranged_roots", bundles.bundle_arranged_roots),
    _bundle("bundle_arranged_conflict", bundles.bundle_arranged_conflict),
    _bundle("bundle_metric_maps", bundles.bundle_metric_maps, origin_and_length=False),
    _described("op106_work", statements.op106_work),
    _described("layerit_recording", statements.layerit_recording),
    _described("djset_segment", statements.djset_segment),
    _described("nielsen_record", statements.nielsen_record),
    _flow("sonata_exposition", flow.sonata_exposition),
    _flow("dal_segno_al_coda", flow.dal_segno_al_coda),
    _flow("da_capo_al_fine", flow.da_capo_al_fine),
    _flow("repeat_end_and_dal_segno", flow.repeat_end_and_dal_segno),
    _flow("volta_passes", flow.volta_passes),
    _flow("ossia", flow.ossia),
    _flow("sections", flow.sections),
    _flow("loop", flow.loop),
    _flow("flow_map_by_hand", flow.flow_map_by_hand),
    _flow("repairs", flow.repairs),
    _flow("virtual_cards", flow.virtual_cards),
    _flow("switched_card", flow.switched_card, "allegro"),
)
"""The fixture cases in emission order; append new cases within their directory."""


@dataclass(frozen=True)
class PlannedFixture:
    """One fully built fixture ready for writing and verification."""

    path: Path
    reader: type[Any]
    item: Any
    source: dict[str, Any]


def _slug(identifier: str) -> str:
    """Return a file-name-safe spelling of an id."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", identifier)


def _subject(manifest: Mapping[str, Any], name: str, key: str) -> tuple[Any, ...]:
    """Return the path of the subject ``key`` names: the manifest's own ID the
    bundle, any other ID the timeline or region of that ID, written ``#`` +
    the ID; a key naming neither stops the run.
    """
    if key == manifest.get("id"):
        return ()
    try:
        return tuple(subject_path(manifest, key))
    except ValueError as error:
        raise SystemExit(f"descriptions/{name}.yaml: {error}") from None


def _describe(manifest: dict[str, Any], name: str) -> dict[str, str]:
    """Attach the statements and provenance of ``descriptions/<name>.yaml`` to
    ``manifest`` in place and return the prefixes the file declares.

    The file holds ``{prefixes?: {name: IRI}, subjects: {<file ID>:
    {statements?, provenance?}}}``; each subject's members are set as given.
    """
    data = loads((DESCRIPTIONS / f"{name}.yaml").read_text(encoding="utf-8"))
    for key, members in data["subjects"].items():
        element: Any = manifest
        for step in _subject(manifest, name, key):
            element = element[step]
        element.update(copy.deepcopy(members))
    return dict(data.get("prefixes", {}))


def _compose(data: dict[str, Any], generator: str, case: FixtureCase) -> dict[str, Any]:
    """Add the provenance, any ``graphical`` entry, any resources, the origin
    and length timestamps, any metric maps, any statements and the inline
    context to a manifest the library wrote.

    The library writes a manifest in the file form, every ID written ``#`` +
    the ID; the entries are written with bare IDs, so the manifest is composed
    with bare IDs and returned in the file form. Statements are IRI
    references, identical in both forms, and are attached to the file form,
    as are the metric maps of ``metric_maps/<name>.yaml``, written there in
    it; the context then declares the format's terms and every prefix the
    statements use, from the catalogue and the description's own prefixes.
    """
    result = with_bare_ids(data)
    result["meta"]["generator"] = generator
    if case.graphical is not None:
        result.setdefault("graphical", {}).update(copy.deepcopy(case.graphical))
    if case.resources:
        result["resources"] = copy.deepcopy(list(case.resources))
    if case.origin_and_length:
        drawn = graphical.origin_and_length(result)
        written = result.setdefault("graphical", {})
        written["timestamps"] = [*written.get("timestamps", []), *drawn]
    result = with_file_ids(result)
    metric_maps = METRIC_MAPS / f"{case.name}.yaml"
    if metric_maps.exists():
        held = loads(metric_maps.read_text(encoding="utf-8"))
        result["metric_maps"] = held["metric_maps"]
    prefixes = dict(load_catalogue().prefixes)
    if case.described:
        prefixes |= _describe(result, case.name)
    return with_context(result, prefixes)


def plan(output: Path, generator: str) -> tuple[PlannedFixture, ...]:
    """Build the catalogue in order and return every fixture to write.

    Each object is read back by its case's reader from the composed manifest,
    so the library writes every fixture and twin. Two cases whose file names
    collide stop the run before anything is written.
    """
    counts = Counter((case.directory, case.name) for case in CATALOGUE)
    claimed: dict[Path, str] = {}
    planned: list[PlannedFixture] = []
    for case in CATALOGUE:
        item = case.build()
        filename = case.name
        if counts[case.directory, case.name] > 1:
            filename = f"{filename}__{_slug(item.id)}"
        path = output / case.directory / f"{filename}.yaml"
        if path in claimed:
            raise SystemExit(
                f"ids {claimed[path]!r} and {item.id!r} of {case.name!r} both "
                f"produce the file name {path.name}; nothing was written."
            )
        claimed[path] = item.id
        source = _compose(item.to_dict(minimal=False), generator, case)
        planned.append(
            PlannedFixture(path, case.reader, case.reader.from_dict(source), source)
        )
    return tuple(planned)
