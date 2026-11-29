"""Builders for fixtures containing alignment bundles."""

from __future__ import annotations

import json
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

from timetoalign import (
    AlignmentBundle,
    ContinuousLogicalTimeline,
    ContinuousPhysicalTimeline,
    DiscreteGraphicalTimeline,
    DiscretePhysicalTimeline,
    Timeline,
    TimelineGroup,
)
from timetoalign.loader.alignment import (
    Ieee1599Loader,
    ListenHereLoader,
    MatchfileLoader,
    MpmLoader,
    ParangonadaLoader,
)
from timetoalign.loader.alignment.tilia import TiliaJsonLoader
from timetoalign.testdata import ensure_data
from timetoalign.timelines import SegmentLine
from timetoalign.timelines.flowcontrol import (
    Break,
    DestinationReference,
    FlowCondition,
    Jump,
)

from . import parts
from .timelines import pages_timeline

LISTEN_HERE: dict[str, Any] = {
    "header": {"ref": "rec-ref.mp3", "createdBy": "Listen Here! v0.20.0"},
    "body": {
        "audio": {
            "rec-a.mp3": {"times": [0.0, 0.02, 0.04], "peaks": [], "duration": 0.04},
            "rec-ref.mp3": {"times": [0.0, 0.025, 0.05], "peaks": [], "duration": 0.05},
        }
    },
}

"""A Listen Here! export of two recordings on a three-column reference grid.

No corpus holds a Listen Here! export, so the script writes this one to a
temporary directory and loads it.
"""


def _segments(line: Timeline, *segments: Timeline) -> Timeline:
    """Append ``segments`` in order to the segment line ``line`` and return it."""
    for segment in segments:
        line.append_segment(segment)
    return line


def bundle_mixed() -> AlignmentBundle:
    """Build ``bundle_mixed``, the constructed bundle of mixed domains.

    ``bundle_mixed`` ("Mixed") holds two groups, a score with its performance
    and a page with an excerpt of a recording, and one ungrouped timeline. The
    score ``score`` (12 quarters) carries a map to ticks, then a tempo map to
    seconds (half a second per quarter), and a repeat from 8 back to 0;
    the performance ``performance`` (12.5 seconds) a map to samples; the page
    ``page`` (1920 pixels) a map to points; the recording ``recording``
    (441000 samples) and its excerpt ``excerpt`` (88200 samples at 44100) a
    map to seconds each; the ungrouped ``annotations`` (12 quarters) the
    regions "Verse" from 0 to 4 and "Chorus" from 4 to 12, and no map. No
    group names ``recording``, but it contains the member ``excerpt`` and so
    is drawn as its ancestor line and, whole with its map, in an ancestor
    card behind the frame of ``excerpt``. The maps are ``cmap_1`` to
    ``cmap_6`` in that order, the repeat is ``jump_1``, the regions are
    ``region_1`` and ``region_2`` and the groups ``group_1`` ("Performance")
    and ``group_2`` ("Facsimile").
    """
    score = parts.with_maps(
        ContinuousLogicalTimeline(
            length=Fraction(12), unit="quarters", uid="score", name="Score"
        ),
        parts.ticks("cmap_1"),
        parts.tempo("cmap_2"),
    )
    parts.with_repeat(score, 8, "jump_1")
    performance = parts.with_maps(
        ContinuousPhysicalTimeline(
            length=12.5, unit="seconds", uid="performance", name="Performance"
        ),
        parts.to_samples("cmap_3"),
    )
    page = parts.with_maps(
        DiscreteGraphicalTimeline(
            length=Fraction(1920), unit="pixels", uid="page", name="Page"
        ),
        parts.to_points("cmap_4"),
    )
    recording = parts.with_maps(
        DiscretePhysicalTimeline(
            length=Fraction(441000), unit="samples", uid="recording", name="Recording"
        ),
        parts.to_seconds("cmap_5"),
    )
    excerpt = parts.with_maps(
        DiscretePhysicalTimeline(
            length=Fraction(88200), unit="samples", uid="excerpt", name="Excerpt"
        ),
        parts.to_seconds("cmap_6"),
    )
    recording.add_child(excerpt, Fraction(44100))
    annotations = ContinuousLogicalTimeline(
        length=Fraction(12), unit="quarters", uid="annotations", name="Annotations"
    )
    annotations.create_region(0, 4, id="region_1", name="Verse")
    annotations.create_region(4, 12, id="region_2", name="Chorus")
    bundle = AlignmentBundle(name="Mixed")
    bundle.add_group(
        TimelineGroup(id="group_1", name="Performance", timelines=[score, performance])
    )
    bundle.add_group(
        TimelineGroup(id="group_2", name="Facsimile", timelines=[page, excerpt])
    )
    bundle.add_timeline(annotations)
    return bundle


def bundle_shared_parent() -> AlignmentBundle:
    """Build a bundle whose two groups hold two children of one root.

    The score ``score`` ("Score", 32 quarters) carries a map to ticks, the
    region "Development" from 12 to 20 and a repeat from 12 back to 0. It
    holds two segment lines: the exposition ``exposition`` ("Exposition", 12
    quarters) at 0, which carries a map to ticks, of the segments
    ``exposition_first`` ("First theme") and ``exposition_second`` ("Second
    theme"), 6 quarters each, the second carrying a tempo map to seconds (half
    a second per quarter); and the recapitulation ``recapitulation``
    ("Recapitulation", 12 quarters) at 20, of two segment lines of 6 quarters,
    each of two segments of 3 quarters: ``recapitulation_first`` ("First
    theme") of ``recapitulation_first_1`` ("Phrase 1") and
    ``recapitulation_first_2`` ("Phrase 2"), and ``recapitulation_second``
    ("Second theme"), which carries a map to ticks, of
    ``recapitulation_second_1`` ("Phrase 1") and ``recapitulation_second_2``
    ("Phrase 2"). The bundle "Sonata" groups ``exposition`` with the take
    ``take_1`` ("Take 1", 30.0 seconds) as "Exposition" and ``recapitulation``
    with the take ``take_2`` ("Take 2", 28.5 seconds) as "Recapitulation".
    ``take_1`` is a segment line, which carries a map to samples, of
    ``take_1_first`` ("First theme", 14.0 seconds) and ``take_1_second``
    ("Second theme", 16.0 seconds); ``take_2`` is a plain timeline. The page
    ``page`` ("Page", 1754 pixels) is ungrouped. No group names ``score``, but
    it contains both members and so is drawn as their ancestor line and,
    whole with its map, region and repeat, in an ancestor card behind each of
    the two frames. The maps are ``cmap_1`` (the score's) to ``cmap_5`` (the
    take's) in the order above, the region is ``region_1``, the repeat
    ``jump_1`` and the groups ``group_1`` ("Exposition") and ``group_2``
    ("Recapitulation").
    """

    def quarters(uid: str, name: str, length: int) -> Timeline:
        return parts.named(ContinuousLogicalTimeline, uid, name, Fraction(length))

    def line(uid: str, name: str, *segments: Timeline) -> Timeline:
        return _segments(
            SegmentLine[ContinuousLogicalTimeline](
                length=0, unit="quarters", uid=uid, name=name
            ),
            *segments,
        )

    score = parts.with_maps(
        parts.named(ContinuousLogicalTimeline, "score", "Score", Fraction(32)),
        parts.ticks("cmap_1"),
    )
    score.create_region(12, 20, id="region_1", name="Development")
    parts.with_repeat(score, 12, "jump_1")
    exposition = parts.holding(
        score,
        parts.with_maps(
            line(
                "exposition",
                "Exposition",
                quarters("exposition_first", "First theme", 6),
                parts.with_maps(
                    quarters("exposition_second", "Second theme", 6),
                    parts.tempo("cmap_3"),
                ),
            ),
            parts.ticks("cmap_2"),
        ),
        Fraction(0),
    )
    recapitulation_first = line(
        "recapitulation_first",
        "First theme",
        quarters("recapitulation_first_1", "Phrase 1", 3),
        quarters("recapitulation_first_2", "Phrase 2", 3),
    )
    recapitulation_second = parts.with_maps(
        line(
            "recapitulation_second",
            "Second theme",
            quarters("recapitulation_second_1", "Phrase 1", 3),
            quarters("recapitulation_second_2", "Phrase 2", 3),
        ),
        parts.ticks("cmap_4"),
    )
    recapitulation = parts.holding(
        score,
        line(
            "recapitulation",
            "Recapitulation",
            recapitulation_first,
            recapitulation_second,
        ),
        Fraction(20),
    )
    take_1 = parts.with_maps(
        _segments(
            SegmentLine[ContinuousPhysicalTimeline](
                length=0.0, unit="seconds", uid="take_1", name="Take 1"
            ),
            parts.named(
                ContinuousPhysicalTimeline, "take_1_first", "First theme", 14.0
            ),
            parts.named(
                ContinuousPhysicalTimeline, "take_1_second", "Second theme", 16.0
            ),
        ),
        parts.to_samples("cmap_5"),
    )
    take_2 = parts.named(ContinuousPhysicalTimeline, "take_2", "Take 2", 28.5)
    page = parts.named(DiscreteGraphicalTimeline, "page", "Page", Fraction(1754))
    bundle = AlignmentBundle(name="Sonata")
    bundle.add_group(
        TimelineGroup(id="group_1", name="Exposition", timelines=[exposition, take_1])
    )
    bundle.add_group(
        TimelineGroup(
            id="group_2", name="Recapitulation", timelines=[recapitulation, take_2]
        )
    )
    bundle.add_timeline(page)
    return bundle


def bundle_ungrouped() -> AlignmentBundle:
    """Build a bundle of three ungrouped roots, one of them a segment line.

    The bundle "Sketches" holds the score ``score`` ("Score", 16 quarters),
    the recording ``recording`` ("Recording", 441000 samples) and the
    segment line ``pages`` of ``pages_timeline`` with three pages (5262
    pixels), and no group; the manifest writes them by id, ``pages`` first.
    The score carries a map to ticks and a da capo al fine: the jump at 16,
    whose destination "D.C. al Fine" (manifestation ``da_capo_al_fine``)
    names the score itself, its start, and the break "Fine" at 8
    (manifestation ``fine``), which ends the flow after that da capo. The
    recording carries a map to
    seconds, the segment line ``pages`` a map to points; its pages carry
    none. The maps are ``cmap_1`` (the score's), ``cmap_2`` (the
    recording's) and ``cmap_3`` (the pages'), the jump is ``jump_1`` and the
    break ``break_1``.
    """
    score = parts.with_maps(
        parts.named(ContinuousLogicalTimeline, "score", "Score", Fraction(16)),
        parts.ticks("cmap_1"),
    )
    da_capo = score.flow_control.add(
        Jump(
            score.make_coordinate(16),
            [parts.leap(score, "da_capo_al_fine", label="D.C. al Fine")],
            id="jump_1",
        )
    )
    score.flow_control.add(
        Break(
            score.make_coordinate(8),
            manifestation="fine",
            ends=FlowCondition(after=DestinationReference(jump=da_capo.id)),
            label="Fine",
            id="break_1",
        )
    )
    bundle = AlignmentBundle(name="Sketches")
    bundle.add_timeline(score)
    bundle.add_timeline(
        parts.with_maps(
            parts.named(
                DiscretePhysicalTimeline, "recording", "Recording", Fraction(441000)
            ),
            parts.to_seconds("cmap_2"),
        )
    )
    bundle.add_timeline(parts.with_maps(pages_timeline(3), parts.to_points("cmap_3")))
    return bundle


def bundle_shared_member() -> AlignmentBundle:
    """Build a bundle whose two groups share one member.

    The score ``t`` ("Score", 8 quarters) is a member of the group ``g1``
    ("Performance") beside the performance ``u`` ("Performance", 4.0 seconds)
    and of the group ``g2`` ("Page") beside the page ``v`` ("Page", 800
    pixels). The bundle "Shared" holds the three roots and the two groups;
    ``t`` is drawn once in each group's frame, in a card of its own.
    """
    score = parts.named(ContinuousLogicalTimeline, "t", "Score", Fraction(8))
    performance = parts.named(ContinuousPhysicalTimeline, "u", "Performance", 4.0)
    page = parts.named(DiscreteGraphicalTimeline, "v", "Page", Fraction(800))
    bundle = AlignmentBundle(name="Shared")
    bundle.add_group(
        TimelineGroup(id="g1", name="Performance", timelines=[score, performance])
    )
    bundle.add_group(TimelineGroup(id="g2", name="Page", timelines=[score, page]))
    return bundle


def bundle_free_ids() -> AlignmentBundle:
    """Build a bundle whose ids are free strings, each given and kept as given.

    The score ``https://example.org/piece/score`` ("Score", 8 quarters) holds
    the region ``https://example.org/piece/score#exposition`` ("Exposition")
    from 0 to 4; the performance ``perf/take 2`` ("Take 2", 4.0 seconds) holds
    the region ``take 2/intro`` ("Intro") from 0.0 to 1.0. The bundle "Free
    IDs" holds both roots in the group ``group_1`` ("Piece").
    """
    score = parts.named(
        ContinuousLogicalTimeline,
        "https://example.org/piece/score",
        "Score",
        Fraction(8),
    )
    score.create_region(
        0, 4, id="https://example.org/piece/score#exposition", name="Exposition"
    )
    take = parts.named(ContinuousPhysicalTimeline, "perf/take 2", "Take 2", 4.0)
    take.create_region(0.0, 1.0, id="take 2/intro", name="Intro")
    bundle = AlignmentBundle(name="Free IDs")
    bundle.add_group(TimelineGroup(id="group_1", name="Piece", timelines=[score, take]))
    return bundle


def corpus_parangonada_bundle() -> AlignmentBundle:
    """Load the Parangonada alignment bundle from its corpus specimen."""
    parangonar = ensure_data("parangonar") / "Beethoven_Eroica_op35-cpjku"
    return ParangonadaLoader.from_file(parangonar).create_bundle()


def corpus_matchfile_bundle() -> AlignmentBundle:
    """Load the Matchfile alignment bundle from its corpus specimen."""
    vienna = ensure_data("vienna_1x22") / "Chopin_op10_no3_p01.match"
    return MatchfileLoader.from_file(vienna).create_bundle()


def corpus_mpm_bundle() -> AlignmentBundle:
    """Load the MPM performance bundle from its corpus specimen."""
    mpm = (
        ensure_data("mpm_toolbox")
        / "MPRproject_1971Curzon_VariationXIV"
        / "Beethoven_op35_1971Curzon_Var14only.mpr"
    )
    return MpmLoader.from_file(mpm).create_bundle()


def corpus_ieee1599_bundle() -> AlignmentBundle:
    """Load the IEEE 1599 alignment bundle from its corpus specimen."""
    ieee1599 = ensure_data("ieee1599") / "Khorus Music/khomus.xml"
    return Ieee1599Loader.from_file(ieee1599).create_bundle()


def corpus_listen_here_bundle() -> AlignmentBundle:
    """Load the synthetic two-recording Listen Here! export."""
    with tempfile.TemporaryDirectory() as directory:
        listen_here_path = Path(directory) / "alignment.json"
        listen_here_path.write_text(json.dumps(LISTEN_HERE), encoding="utf-8")
        return ListenHereLoader.from_file(listen_here_path).create_bundle()


def corpus_tilia_bundle() -> AlignmentBundle:
    """Load the TiLiA alignment bundle from its corpus specimen."""
    tilia = ensure_data("score") / parts.TILIA
    return TiliaJsonLoader.from_file(tilia).create_bundle()


def bundle_resources() -> AlignmentBundle:
    """Build a bundle naming its MatchClaim table and its registry.

    The bundle "Resources" holds the score ``score`` ("Score", 8 quarters)
    and the recording ``take_1`` ("Take 1", 352800 samples), ungrouped. Its
    resources, added when the manifest is composed (``RESOURCES``), name the
    MatchClaim table ``match_claims.parquet`` holding data for both
    timelines, with its media type, and the registry ``registry.parquet``
    holding rows of ``take_1`` alone, with nothing optional. Neither file
    lies beside the fixture, so neither states a size or a digest; the table
    fixture's manifest states both of its own tables'.
    """
    bundle = AlignmentBundle(name="Resources")
    bundle.add_timeline(
        parts.named(ContinuousLogicalTimeline, "score", "Score", Fraction(8))
    )
    bundle.add_timeline(
        parts.named(DiscretePhysicalTimeline, "take_1", "Take 1", Fraction(352800))
    )
    return bundle


def bundle_matchstamps() -> AlignmentBundle:
    """Build a bundle of three timelines with two named MatchStamps.

    The bundle "MatchStamps" holds the score ``score`` ("Score", 8
    quarters) and the recordings ``take_1`` ("Take 1", 352800 samples) and
    ``take_2`` ("Take 2", 396900 samples), ungrouped. Its ``graphical``
    entry (``GRAPHICAL``) names the downbeat of bar 2, quarter 4, as one
    match timestamp shared by two MatchStamps: one joining it to sample
    88200 of ``take_1``, one to sample 99225 of ``take_2``.
    """
    bundle = AlignmentBundle(name="MatchStamps")
    bundle.add_timeline(
        parts.named(ContinuousLogicalTimeline, "score", "Score", Fraction(8))
    )
    for uid, name, length in (
        ("take_1", "Take 1", Fraction(352800)),
        ("take_2", "Take 2", Fraction(396900)),
    ):
        bundle.add_timeline(parts.named(DiscretePhysicalTimeline, uid, name, length))
    return bundle


def bundle_matchstamp_cards() -> AlignmentBundle:
    """Build a bundle whose named MatchStamps join timelines drawn in two cards.

    The score ``score`` ("Score", 8 quarters) holds the child
    ``second-half`` ("Second half", 4 quarters at 4), so its member drawings
    have a children band. It is a member of the group ``group_1``
    ("Performance") beside the performance ``performance`` ("Performance",
    4.0 seconds) and of the group ``group_2`` ("Page") beside the page
    ``page`` ("Page", 800 pixels), so the score and its child are drawn in a
    card in each frame. The bundle "MatchStamp cards" holds the three roots
    and the two groups. Its ``graphical`` entry (``GRAPHICAL``) names three
    match timestamps, quarter 4 of the score, second 1.0 of the performance
    and quarter 2 of the child, and two MatchStamps: one joining the
    performance to the score, which is drawn in two cards, one joining the
    score to its child, whose lines lie in one card.
    """
    score = parts.score_with_second_half()
    performance = parts.named(
        ContinuousPhysicalTimeline, "performance", "Performance", 4.0
    )
    page = parts.named(DiscreteGraphicalTimeline, "page", "Page", Fraction(800))
    bundle = AlignmentBundle(name="MatchStamp cards")
    bundle.add_group(
        TimelineGroup(id="group_1", name="Performance", timelines=[score, performance])
    )
    bundle.add_group(TimelineGroup(id="group_2", name="Page", timelines=[score, page]))
    return bundle


def bundle_elisions_stored() -> AlignmentBundle:
    """Build a bundle whose ``graphical`` entry stores elisions of every kind.

    The score ``score`` ("Score", 64 quarters) holds the theme ``theme``
    ("Theme", 8 quarters) at 16 and the coda ``coda`` ("Coda", 8 quarters)
    at 56; the session ``session`` ("Session", 90.0 seconds) holds the take
    ``take`` ("Take", 25.5 seconds) at 30.0. The bundle "Elisions" groups
    ``theme``, ``take`` and the recording ``recording`` ("Recording", 10.0
    seconds) as the group ``group_1`` ("Theme") and holds the page ``page``
    ("Page", 1754 pixels) ungrouped. Its ``graphical`` entry
    (``GRAPHICAL``) stores the elisions and the three rules.
    """
    score = parts.named(ContinuousLogicalTimeline, "score", "Score", Fraction(64))
    theme = parts.holding(
        score,
        parts.named(ContinuousLogicalTimeline, "theme", "Theme", Fraction(8)),
        Fraction(16),
    )
    parts.holding(
        score,
        parts.named(ContinuousLogicalTimeline, "coda", "Coda", Fraction(8)),
        Fraction(56),
    )
    session = parts.named(ContinuousPhysicalTimeline, "session", "Session", 90.0)
    take = parts.holding(
        session,
        parts.named(ContinuousPhysicalTimeline, "take", "Take", 25.5),
        30.0,
    )
    recording = parts.named(ContinuousPhysicalTimeline, "recording", "Recording", 10.0)
    bundle = AlignmentBundle(name="Elisions")
    bundle.add_group(
        TimelineGroup(id="group_1", name="Theme", timelines=[theme, take, recording])
    )
    bundle.add_timeline(
        parts.named(DiscreteGraphicalTimeline, "page", "Page", Fraction(1754))
    )
    return bundle


LAYERIT_EXCERPTS = (
    ("clt_2", "Prelude", 0, 356, "clt_6", "Prelude mm. 1–4", 0, 16, "cpt_1", 14.0),
    ("clt_3", "Menuet", 356, 312, "clt_7", "Menuet mm. 41–44", 120, 12, "cpt_2", 6.5),
    (
        "clt_4",
        "Clair de Lune",
        668,
        324,
        "clt_8",
        "Clair de Lune mm. 1–6",
        0,
        27,
        "cpt_3",
        33.35,
    ),
    (
        "clt_5",
        "Passepied",
        992,
        624,
        "clt_9",
        "Passepied mm. 153–156",
        608,
        16,
        "cpt_4",
        5.5,
    ),
)

"""The movements of the Suite bergamasque and one excerpt of each, with its
recording: the movement's id, name, offset and length in quarters; the
excerpt's id, name, offset on the movement and length in quarters; the
recording's id and length in seconds."""


def bundle_elided_layerit() -> AlignmentBundle:
    """Build the Suite bergamasque with one excerpt of each movement in a group.

    The suite ``clt_1`` ("Suite bergamasque", 1616 quarters) holds its four
    movements, locked and without maps (``LAYERIT_EXCERPTS``): Prelude 0 to
    356, Menuet 356 to 668, Clair de Lune 668 to 992 and Passepied 992 to
    1616. Each movement holds one excerpt on its own axis: Prelude [0, 16],
    Menuet [120, 132], Clair de Lune [0, 27] and Passepied [608, 624]. The
    bundle "Suite bergamasque" holds four groups, each named as its excerpt
    and listing the excerpt and a short recording in seconds, so the suite
    is drawn in an ancestor card behind each frame: the opening of the work,
    an excerpt inside a movement, the opening of a later movement and the
    ending. The groups are ``group_1`` to ``group_4``, in that order.
    """
    suite = parts.named(
        ContinuousLogicalTimeline, "clt_1", "Suite bergamasque", Fraction(1616)
    )
    bundle = AlignmentBundle(name="Suite bergamasque")
    for number, (
        movement_id,
        movement_name,
        offset,
        length,
        excerpt_id,
        excerpt_name,
        excerpt_offset,
        excerpt_length,
        recording_id,
        recording_length,
    ) in enumerate(LAYERIT_EXCERPTS, start=1):
        movement = parts.holding(
            suite,
            parts.named(
                ContinuousLogicalTimeline, movement_id, movement_name, Fraction(length)
            ),
            Fraction(offset),
        )
        excerpt = parts.holding(
            movement,
            parts.named(
                ContinuousLogicalTimeline,
                excerpt_id,
                excerpt_name,
                Fraction(excerpt_length),
            ),
            Fraction(excerpt_offset),
        )
        recording = parts.named(
            ContinuousPhysicalTimeline,
            recording_id,
            f"{movement_name} recording",
            recording_length,
        )
        bundle.add_group(
            TimelineGroup(
                id=f"group_{number}", name=excerpt_name, timelines=[excerpt, recording]
            )
        )
    return bundle


def bundle_arranged_roots() -> AlignmentBundle:
    """Build a bundle whose groups stand side by side along two roots.

    The score ``score`` ("Score", 48 quarters) holds three movements that
    touch, the exposition ``exposition`` ("Exposition", 16 quarters) at 0,
    the development ``development`` ("Development", 16 quarters) at 16 and
    the recapitulation ``recapitulation`` ("Recapitulation", 16 quarters) at
    32; the session ``session`` ("Session", 130.0 seconds) holds the takes
    ``take_a`` ("Take A", 30.0 seconds) at 0.0 and ``take_b`` ("Take B", 30.0
    seconds) at 100.0. The bundle "Arranged" groups ``exposition`` and
    ``take_a`` as "Exposition", ``development`` and the notes ``notes``
    ("Notes", 800 pixels) as "Development", and ``recapitulation``, the
    annotations ``annotations`` ("Annotations", 600 pixels) and ``take_b`` as
    "Recapitulation", and holds the page ``page`` ("Page", 1754 pixels)
    ungrouped. Side by side the three groups follow one another along the
    score, touching, and "Exposition" and "Recapitulation" hang on the
    session too, with "Development" between them; the annotations lie
    between the score's and the session's members in "Recapitulation", so
    "Exposition" is padded above ``take_a``. The groups are ``group_1`` to
    ``group_3``, in that order.
    """

    def quarters(parent: Timeline, uid: str, name: str, offset: int) -> Timeline:
        child = parts.named(ContinuousLogicalTimeline, uid, name, Fraction(16))
        return parts.holding(parent, child, Fraction(offset))

    def seconds(uid: str, name: str, offset: float) -> Timeline:
        take = parts.named(ContinuousPhysicalTimeline, uid, name, 30.0)
        return parts.holding(session, take, offset)

    def pixels(uid: str, name: str, length: int) -> Timeline:
        return parts.named(DiscreteGraphicalTimeline, uid, name, Fraction(length))

    score = parts.named(ContinuousLogicalTimeline, "score", "Score", Fraction(48))
    session = parts.named(ContinuousPhysicalTimeline, "session", "Session", 130.0)
    exposition = quarters(score, "exposition", "Exposition", 0)
    development = quarters(score, "development", "Development", 16)
    recapitulation = quarters(score, "recapitulation", "Recapitulation", 32)
    take_a = seconds("take_a", "Take A", 0.0)
    take_b = seconds("take_b", "Take B", 100.0)
    bundle = AlignmentBundle(name="Arranged")
    bundle.add_group(
        TimelineGroup(id="group_1", name="Exposition", timelines=[exposition, take_a])
    )
    bundle.add_group(
        TimelineGroup(
            id="group_2",
            name="Development",
            timelines=[development, pixels("notes", "Notes", 800)],
        )
    )
    bundle.add_group(
        TimelineGroup(
            id="group_3",
            name="Recapitulation",
            timelines=[
                recapitulation,
                pixels("annotations", "Annotations", 600),
                take_b,
            ],
        )
    )
    bundle.add_timeline(pixels("page", "Page", 1754))
    return bundle


def bundle_arranged_conflict() -> AlignmentBundle:
    """Build a bundle whose two groups overlap on one root.

    The score ``score`` ("Score", 32 quarters) holds the themes ``theme_a``
    ("Theme A", 16 quarters) at 0 and ``theme_b`` ("Theme B", 16 quarters) at
    8. The bundle "Conflict" groups each theme alone, as "Theme A" and
    "Theme B": their stretches on the score overlap from 8 to 16, so the two
    groups cannot stand side by side. The groups are ``group_1`` ("Theme A")
    and ``group_2`` ("Theme B").
    """
    score = parts.named(ContinuousLogicalTimeline, "score", "Score", Fraction(32))
    bundle = AlignmentBundle(name="Conflict")
    for number, (uid, name, offset) in enumerate(
        (("theme_a", "Theme A", 0), ("theme_b", "Theme B", 8)), start=1
    ):
        theme = parts.holding(
            score,
            parts.named(ContinuousLogicalTimeline, uid, name, Fraction(16)),
            Fraction(offset),
        )
        bundle.add_group(
            TimelineGroup(id=f"group_{number}", name=name, timelines=[theme])
        )
    return bundle


def bundle_metric_maps() -> AlignmentBundle:
    """Build the bundle "Metric maps", whose roots the metric maps name.

    It holds five ungrouped roots of unknown length: the score
    ``clt_0g4k1m9p2qz7c`` ("Beethoven, Symphony No. 9, ii"), the score
    ``clt_3g7h1j5k9lz0x`` ("Meters of one bar"), both of quarters, and the
    recordings ``cpt_0w6b2n8v4xj3l`` ("Bass Kick"), ``cpt_1h5j9k3l7zx2c``
    ("See Me Coming") and ``cpt_2n6m0q4w8er1t`` ("RWC C025B"), of seconds.
    Their metric maps are added when the manifest is composed, from
    ``metric_maps/bundle_metric_maps.yaml``.
    """
    bundle = AlignmentBundle(name="Metric maps")
    for uid, name in (
        ("clt_0g4k1m9p2qz7c", "Beethoven, Symphony No. 9, ii"),
        ("clt_3g7h1j5k9lz0x", "Meters of one bar"),
    ):
        bundle.add_timeline(parts.named(ContinuousLogicalTimeline, uid, name, None))
    for uid, name in (
        ("cpt_0w6b2n8v4xj3l", "Bass Kick"),
        ("cpt_1h5j9k3l7zx2c", "See Me Coming"),
        ("cpt_2n6m0q4w8er1t", "RWC C025B"),
    ):
        bundle.add_timeline(parts.named(ContinuousPhysicalTimeline, uid, name, None))
    return bundle
