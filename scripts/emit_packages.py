#!/usr/bin/env python
"""Write the package fixtures: a package of two manifests sharing their
registry and tables, the packages that change it and pass the package check,
and one package per rule of the package check that breaks it, to
``fixtures/packages/<version>/``.

Every value is written here by hand: the rows, the manifests, the rows
``read_table`` returns for each resource, the resolutions of some IDs and
the problems expected of each broken package are literal data, never
computed by the code they test; the script checks that the package check
agrees before it writes anything. The one value read from bytes is the
digest of the source file of the first parse. A Parquet file is
rewritten only when its table changes, and the files of a released
version, whose tag ``v<version>`` exists, are never overwritten.

Run it from ``python/`` with ``uv run python ../scripts/emit_packages.py``;
pyarrow is a development dependency of the package.

The package ``shared/``: two manifests, ``bach.tts.yaml`` (a score
``clt_1`` in quarters and a performance ``dpt_1`` in samples) and
``handel.tts.yaml`` (a score ``clt_2`` with a child ``clt_3`` starting
at the quarter 4, and a performance ``dpt_2``), share the registry
``registry.parquet``, one file holding every row: first the non-event rows of
both manifests' elements, the MatchClaims and the parses, sorted by
location and ID, then the event rows, sorted by timeline, start and ID:
the notes of Bach's score, made by a score editor without a source file
(``parse_3``), and of Handel's, made by an aligner without a source file
(``parse_2``), Bach's Projections, made from ``bach/alignment.csv``
(``parse_1``), each with its locator, and Handel's, made by the aligner
(``parse_2``), the two on ``clt_3`` at their positions on the root
``clt_2``. A Projection's row names the event it stands for in its
``projection_of`` and its ``location`` is null: a Projection holds nothing
but its ID and that event, so it has no pre-parsed table. The
Parse table ``tables/parses.parquet`` records the three runs. The
pre-parsed ScoreNote table ``tables/ScoreNote/`` holds Bach's notes, each
spelled on the line of fifths with its octave, on a staff, in a voice, in
two files; the pre-parsed MidiNote table ``tables/MidiNote/`` Handel's, each
a MIDI pitch with its velocity, channel and track, in one file. The folder of
MatchClaims ``tables/MatchClaim/`` one file, each of whose rows states the
one provenance they share in its own cell. Each manifest's resources name the registry,
with the timelines whose event rows it keeps, and the MatchClaims, with the
timelines whose MatchClaims it reads.

The folder ``unlisted/``: the same two manifests and tables without a
``package.yaml``, laid out as a dataset repository lays them out: the
manifests in ``manifests/`` (``manifests/bach.tts.yaml``,
``manifests/handel.tts.yaml``), every table in ``tables/``, the registry
the file ``tables/registry.parquet`` and the MatchClaims the file
``tables/MatchClaim.parquet``, which each manifest's resources name as
``../tables/...``, and the source file of the first parse and its log
in ``build/`` (``build/alignment.csv``, ``build/alignment.log``), which
its Parse row names. Each manifest's root is thus the folder above
``manifests/``, and the registry's locations are written from it. Beside
the shared rows lie two stray rows of a timeline no manifest holds,
``dpt_9``: the onset ``onset_9`` in the registry and the MatchClaim
``claim_7`` between Bach's ``note_1`` and that onset, with its non-event
row. Its ``expected.yaml`` gives the ``package.yaml`` a test adds
(``package``) and exactly the problems the package check then reports
(``problems``): the two stray rows. Each manifest checked alone passes
them over and has no problem.

Each acceptance under ``acceptances/<case>/`` is ``shared/`` with one
change the package check accepts, beside an ``expected.yaml`` listing no
problem and, where the case concerns them, the resolutions of some IDs or
the rows each manifest's resources read.
Each rejection under ``rejections/<case>/`` is ``shared/`` with one change,
beside an ``expected.yaml`` listing exactly the problems the package check
reports, in order. A change that adds or alters an element of a manifest
changes its non-event row too, so that the non-event rows are stale only
where a case says so.
"""

from __future__ import annotations

import copy
import hashlib
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from fixtures.tables import table_of

from timetoshare import SCHEMA_VERSION, dumps, validate, validate_package, with_file_ids
from timetoshare.tables import (
    CHUNK_SENTINEL,
    MATCH_CLAIM_SCHEMA,
    NOMATCH_SENTINEL,
    PARSE_SCHEMA,
    REGISTRY_SCHEMA,
    TYPE_METADATA_KEY,
    VERSION_METADATA_KEY,
    package_problems,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = REPOSITORY_ROOT / "fixtures" / "packages" / SCHEMA_VERSION

PARQUET = "application/vnd.apache.parquet"
REGISTRY = "registry.parquet"
PARSES = "tables/parses.parquet"
SCORE_NOTES = "tables/ScoreNote/"
MIDI_NOTES = "tables/MidiNote/"
MATCH_CLAIMS = "tables/MatchClaim/"
PART_A_FILE = f"{SCORE_NOTES}part_a.parquet"
PART_B_FILE = f"{SCORE_NOTES}part_b.parquet"
MIDI_FILE = f"{MIDI_NOTES}part_a.parquet"
CLAIM_FILE = f"{MATCH_CLAIMS}part_a.parquet"
REGISTRY_PARTS = "registry/"
"""The registry as a folder of parts, in the cases that write it so."""
NON_EVENT_PART = f"{REGISTRY_PARTS}part_a.parquet"
EVENT_PART = f"{REGISTRY_PARTS}part_b.parquet"
BACH_FILE = "bach.tts.yaml"
HANDEL_FILE = "handel.tts.yaml"
SOURCE = "bach/alignment.csv"
SOURCE_TEXT = "onset,sample\n0,0\n1,44100\n2,88200\n3,132300\n"
"""The source file of the first parse, Bach's alignment."""
LOG = "bach/alignment.log"
"""The file holding the log of the run over Bach's alignment."""
LOG_TEXT = (
    "row 1: header read as the columns onset and sample\n"
    "rows 2-5: four onsets read, none left out\n"
)
"""The log of the run over Bach's alignment, in its column and in its file."""

BACH: dict[str, Any] = {
    "timetoshare": SCHEMA_VERSION,
    "name": "Bach",
    "timelines": [
        {"id": "clt_1", "unit": "quarters", "length": [8, 1]},
        {"id": "dpt_1", "unit": "samples", "length": 352800},
    ],
    "resources": [
        {
            "id": "resource_1",
            "type": "MatchClaim",
            "timelines": ["clt_1", "dpt_1"],
            "url": MATCH_CLAIMS,
            "media_type": PARQUET,
        },
        {
            "id": "resource_2",
            "type": "Registry",
            "timelines": ["clt_1", "dpt_1"],
            "url": REGISTRY,
            "media_type": PARQUET,
        },
    ],
}
"""The first manifest, IDs bare as in memory."""

HANDEL: dict[str, Any] = {
    "timetoshare": SCHEMA_VERSION,
    "name": "Handel",
    "timelines": [
        {
            "id": "clt_2",
            "unit": "quarters",
            "length": [8, 1],
            "children": [
                {"id": "clt_3", "unit": "quarters", "offset": [4, 1], "length": [4, 1]}
            ],
        },
        {"id": "dpt_2", "unit": "samples", "length": 352800},
    ],
    "resources": [
        {
            "id": "resource_1",
            "type": "MatchClaim",
            "timelines": ["clt_2", "dpt_2"],
            "url": MATCH_CLAIMS,
            "media_type": PARQUET,
        },
        {
            "id": "resource_2",
            "type": "Registry",
            "timelines": ["clt_2", "clt_3", "dpt_2"],
            "url": REGISTRY,
            "media_type": PARQUET,
        },
    ],
}
"""The second manifest, IDs bare; its child ``clt_3`` holds event rows of
its own beside its parent's."""

PACKAGE: dict[str, Any] = {
    "timetoshare": SCHEMA_VERSION,
    "name": "Two manifests sharing their registry and tables",
    "manifests": [
        {"url": BACH_FILE, "media_type": "application/yaml"},
        {"url": HANDEL_FILE, "media_type": "application/yaml"},
    ],
    "tables": [
        {"type": "Registry", "url": REGISTRY, "media_type": PARQUET},
        {"type": "Parse", "url": PARSES, "media_type": PARQUET},
        {"type": "MatchClaim", "url": MATCH_CLAIMS, "media_type": PARQUET},
        {"type": "ScoreNote", "url": SCORE_NOTES, "media_type": PARQUET},
        {"type": "MidiNote", "url": MIDI_NOTES, "media_type": PARQUET},
    ],
}
"""The package's ``package.yaml``."""

PROVENANCE = {
    "method": "imported",
    "service": "https://example.org/aligner",
    "date": "2026-11-20",
}
"""The provenance every row of the MatchClaim file states in its cell."""


def number(value: int | Fraction | float, number_type: str) -> dict[str, Any]:
    """A number's members, filled by its number type alone."""
    if number_type == "int":
        return {"numerator": value, "denominator": None, "value": None}
    if number_type == "float":
        return {"numerator": None, "denominator": None, "value": value}
    fraction = Fraction(value)
    return {
        "numerator": fraction.numerator,
        "denominator": fraction.denominator,
        "value": None,
    }


SAMPLES = ("samples", "int")
QUARTERS = ("quarters", "fraction")
_NULLS = dict.fromkeys(REGISTRY_SCHEMA.names)


def at_row(row: int) -> list[dict[str, str]]:
    """The locator of a row of a CSV file without an ID column of its own: one
    step, the row's number."""
    return [{"name": "row", "value": str(row)}]


def event(
    identifier: str,
    timeline: str,
    axis: tuple[str, str],
    start: Any,
    parse: str,
    duration: Any = None,
    locator: list[dict[str, str]] | None = None,
    kind: str = "Projection",
    location: str | None = None,
    of: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """An event row, its position on its root's axis; a Projection's names the
    event it stands for (``of``)."""
    unit, number_type = axis
    return {
        **_NULLS,
        "id": identifier,
        "kind": kind,
        "location": location,
        "timeline_id": timeline,
        "unit": unit,
        "number_type": number_type,
        "start": number(start, number_type),
        "duration": None if duration is None else number(duration, number_type),
        "parse_id": parse,
        "locator": locator,
        "projection_of": None
        if of is None
        else {"timeline_id": of[0], "event_id": of[1]},
    }


def note(identifier: str, timeline: str, start: Any) -> dict[str, Any]:
    """A note's event row, a quarter long: Bach's (on ``clt_1``) a ScoreNote of
    the score editor's parse, its content in the pre-parsed ScoreNote table,
    Handel's a MidiNote of the aligner's, its content in the MidiNote table."""
    bach = timeline == "clt_1"
    return event(
        identifier,
        timeline,
        QUARTERS,
        start,
        "parse_3" if bach else "parse_2",
        Fraction(1),
        kind="ScoreNote" if bach else "MidiNote",
        location=SCORE_NOTES if bach else MIDI_NOTES,
    )


def non_event(
    identifier: str, kind: str, location: str, **members: Any
) -> dict[str, Any]:
    """A non-event row."""
    return {**_NULLS, "id": identifier, "kind": kind, "location": location, **members}


BACH_NOTES: list[dict[str, Any]] = [
    note("note_1", "clt_1", 0),
    note("note_2", "clt_1", 1),
    note("note_4", "clt_1", 2),
    note("note_3", "clt_1", 3),
]
"""Bach's notes, sorted by start."""

HANDEL_NOTES: list[dict[str, Any]] = [
    note("note_5", "clt_2", 0),
    note("note_6", "clt_2", 2),
    note("note_7", "clt_2", 3),
]
"""Handel's notes, sorted by start."""


def _bach(identifier: str, start: int, row: int, of: str) -> dict[str, Any]:
    return event(
        identifier,
        "dpt_1",
        SAMPLES,
        start,
        "parse_1",
        locator=at_row(row),
        of=("clt_1", of),
    )


BACH_EVENTS: list[dict[str, Any]] = [
    _bach("projection_1", 0, 1, "note_1"),
    _bach("projection_2", 44100, 2, "note_2"),
    _bach("projection_9", 88200, 3, "note_4"),
    _bach("projection_7", 132300, 4, "note_3"),
]
"""Bach's Projections, sorted by timeline, start and ID, each of a note."""

HANDEL_EVENTS: list[dict[str, Any]] = [
    event(
        "projection_5",
        "clt_3",
        QUARTERS,
        Fraction(9, 2),
        "parse_2",
        Fraction(1, 2),
        of=("dpt_2", "onset_1"),
    ),
    event(
        "projection_8",
        "clt_3",
        QUARTERS,
        Fraction(11, 2),
        "parse_2",
        of=("dpt_2", "onset_2"),
    ),
    event("projection_3", "dpt_2", SAMPLES, 0, "parse_2", of=("clt_2", "note_5")),
    event(
        "projection_4",
        "dpt_2",
        SAMPLES,
        88200,
        "parse_2",
        44100,
        of=("clt_2", "note_6"),
    ),
    event("projection_6", "dpt_2", SAMPLES, 132300, "parse_2", of=("clt_2", "note_7")),
]
"""Handel's Projections, sorted by timeline, start and ID; the two on the
child ``clt_3`` lie at 1/2 and 3/2 on it, 9/2 and 11/2 on its root, and
stand for onsets of the performance the package does not hold."""

EVENTS: list[dict[str, Any]] = [
    *BACH_NOTES,
    *HANDEL_NOTES,
    *HANDEL_EVENTS[:2],
    *BACH_EVENTS,
    *HANDEL_EVENTS[2:],
]
"""Every event row, sorted by timeline, start and ID: Bach's four notes on
``clt_1``, Handel's three on ``clt_2``, Handel's two Projections on
``clt_3``, Bach's four on ``dpt_1``, Handel's three on ``dpt_2``."""

NON_EVENTS: list[dict[str, Any]] = [
    non_event("clt_1", "Timeline", BACH_FILE),
    non_event("dpt_1", "Timeline", BACH_FILE),
    non_event("resource_1", "Resource", BACH_FILE),
    non_event("resource_2", "Resource", BACH_FILE),
    non_event("clt_2", "Timeline", HANDEL_FILE),
    non_event("clt_3", "Timeline", HANDEL_FILE),
    non_event("dpt_2", "Timeline", HANDEL_FILE),
    non_event("resource_1", "Resource", HANDEL_FILE),
    non_event("resource_2", "Resource", HANDEL_FILE),
    *(
        non_event(f"claim_{number}", "MatchClaim", MATCH_CLAIMS)
        for number in (1, 2, 3, 4, 5)
    ),
    non_event("parse_1", "Parse", PARSES),
    non_event("parse_2", "Parse", PARSES),
    non_event("parse_3", "Parse", PARSES),
]
"""The non-event rows, sorted by location and ID: each element of the two
manifests, each MatchClaim and each parse."""


SCORE_NOTE_SCHEMA = pa.schema(
    [
        pa.field("id", pa.string()),
        pa.field(
            "specific_pitch",
            pa.struct([pa.field("fifths", pa.int64()), pa.field("octave", pa.int64())]),
        ),
        pa.field("staff", pa.int64()),
        pa.field("voice", pa.int64()),
    ]
)
"""The columns of the pre-parsed ScoreNote table: a note's ID, its spelled
pitch (its position on the line of fifths, C 0, G 1, F -1, and its
scientific-pitch octave, C4 the middle C), its staff and its voice. No
source states a deviation in cents, so the table has no ``cents`` column."""


def spelled(identifier: str, fifths: int, octave: int) -> dict[str, Any]:
    """A pre-parsed score note: its ID and its spelled pitch, on the first
    staff, in the first voice."""
    return {
        "id": identifier,
        "specific_pitch": {"fifths": fifths, "octave": octave},
        "staff": 1,
        "voice": 1,
    }


PART_A: list[dict[str, Any]] = [
    spelled("note_1", 0, 4),
    spelled("note_2", 2, 4),
]
"""The first file of Bach's score notes: C4 and D4."""

PART_B: list[dict[str, Any]] = [
    spelled("note_3", -1, 4),
    spelled("note_4", 4, 4),
]
"""The second file of Bach's score notes: F4 and E4, the note ``note_4``
sounding before ``note_3``."""

MIDI_NOTE_SCHEMA = pa.schema(
    [
        pa.field("id", pa.string()),
        pa.field("midi_pitch", pa.int64()),
        pa.field("velocity", pa.int64()),
        pa.field("channel", pa.int64()),
        pa.field("track", pa.int64()),
    ]
)
"""The columns of the pre-parsed MidiNote table: a note's ID, its MIDI pitch,
its velocity, and the channel and track of its message."""


def keyed(identifier: str, midi_pitch: int, velocity: int) -> dict[str, Any]:
    """A pre-parsed MIDI note: its ID, its MIDI pitch and its velocity, on the
    first channel (0) of the first track after the tempo track (1)."""
    return {
        "id": identifier,
        "midi_pitch": midi_pitch,
        "velocity": velocity,
        "channel": 0,
        "track": 1,
    }


MIDI_PART: list[dict[str, Any]] = [
    keyed("note_5", 67, 80),
    keyed("note_6", 69, 72),
    keyed("note_7", 71, 64),
]
"""Handel's MIDI notes: G4, A4 and B4, each softer than the one before."""


def parses() -> list[dict[str, Any]]:
    """The three runs: a parser over Bach's alignment, keeping its log, an
    aligner without a source, a score editor without a source, both keeping
    none."""
    digest = hashlib.sha256(SOURCE_TEXT.encode("utf-8")).hexdigest()
    return [
        {
            "id": "parse_1",
            "source": SOURCE,
            "source_integrity": {"algorithm": "SHA-256", "digest": digest},
            "parser": "https://example.org/alignment-reader",
            "parser_version": "1.2.0",
            "parameters": '{"delimiter":","}',
            "minter": "1",
            "id_length": 8,
            "seed": None,
            "date": "2026-11-27T21:30:00Z",
            "log": LOG_TEXT,
            "log_url": LOG,
        },
        {
            "id": "parse_2",
            "source": None,
            "source_integrity": None,
            "parser": "https://example.org/aligner",
            "parser_version": "0.4",
            "parameters": None,
            "minter": "1",
            "id_length": 8,
            "seed": "handel",
            "date": "2026-11-27T21:31:00Z",
            "log": None,
            "log_url": None,
        },
        {
            "id": "parse_3",
            "source": None,
            "source_integrity": None,
            "parser": "https://example.org/score-editor",
            "parser_version": "2.0",
            "parameters": None,
            "minter": "1",
            "id_length": 8,
            "seed": None,
            "date": "2026-11-27T21:29:00Z",
            "log": None,
            "log_url": None,
        },
    ]


def coordinate(value: Any, axis: tuple[str, str]) -> dict[str, Any]:
    unit, number_type = axis
    return {**number(value, number_type), "unit": unit, "number_type": number_type}


def node(
    event: tuple[str, str],
    start: dict[str, Any] | None,
    end: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A node of a MatchClaim: an event ``(timeline, event ID)`` and its
    coordinates, read from no file (no parse)."""
    return {
        "timeline_id": event[0],
        "event_id": event[1],
        "event_name": None,
        "start": start,
        "end": end,
        "parse_id": None,
    }


def claim(
    identifier: str,
    a: tuple[str, str],
    b: tuple[str, str],
    start: tuple[dict[str, Any], dict[str, Any]],
    end: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A synchronous MatchClaim of two nodes, ``a`` then ``b``, each an event
    with its coordinate of ``start`` and ``end``, of the aligner's
    provenance."""
    return {
        "id": identifier,
        "is_synchronous": True,
        "nodes": [
            node(event, start[index], None if end is None else end[index])
            for index, event in enumerate((a, b))
        ],
        "certainty": 1.0,
        "provenance": dict(PROVENANCE),
    }


CLAIMS: list[dict[str, Any]] = [
    claim(
        "claim_1",
        ("clt_1", "note_1"),
        ("dpt_1", "projection_1"),
        (coordinate(0, QUARTERS), coordinate(0, SAMPLES)),
    ),
    claim(
        "claim_2",
        ("clt_1", "note_2"),
        ("dpt_1", "projection_2"),
        (coordinate(1, QUARTERS), coordinate(44100, SAMPLES)),
    ),
    claim(
        "claim_3",
        ("clt_2", "note_5"),
        ("dpt_2", "projection_3"),
        (coordinate(0, QUARTERS), coordinate(0, SAMPLES)),
    ),
    claim(
        "claim_4",
        ("clt_2", "note_6"),
        ("dpt_2", "projection_4"),
        (coordinate(2, QUARTERS), coordinate(88200, SAMPLES)),
        (coordinate(3, QUARTERS), coordinate(132300, SAMPLES)),
    ),
    claim(
        "claim_5",
        ("dpt_1", "projection_7"),
        ("clt_1", "note_3"),
        (coordinate(132300, SAMPLES), coordinate(3, QUARTERS)),
    ),
]
"""The MatchClaim file: Bach's, Handel's, then Bach's again, its nodes
written in the other order."""

READ: dict[str, dict[str, list[str]]] = {
    BACH_FILE: {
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
    HANDEL_FILE: {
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
"""For each manifest and resource, the IDs of the rows ``read_table`` returns
for the resource's timelines, sorted: a reader never relies on their order."""


def resolution(
    kind: str, location: str | None, manifest: str | None, row: dict[str, Any] | None
) -> dict[str, Any]:
    return {"kind": kind, "location": location, "manifest": manifest, "row": row}


RESOLUTIONS: list[dict[str, Any]] = [
    {
        "path": BACH_FILE,
        "id": "dpt_1",
        "found": [
            resolution(
                "Timeline",
                BACH_FILE,
                BACH_FILE,
                non_event("dpt_1", "Timeline", BACH_FILE),
            )
        ],
    },
    {
        "path": BACH_FILE,
        "id": "projection_1",
        "found": [resolution("Projection", None, BACH_FILE, BACH_EVENTS[0])],
    },
    {"path": BACH_FILE, "id": "projection_3", "found": []},
    {
        "path": BACH_FILE,
        "id": "claim_1",
        "found": [
            resolution(
                "MatchClaim",
                MATCH_CLAIMS,
                BACH_FILE,
                non_event("claim_1", "MatchClaim", MATCH_CLAIMS),
            )
        ],
    },
    {
        "path": BACH_FILE,
        "id": "parse_1",
        "found": [
            resolution(
                "Parse",
                PARSES,
                BACH_FILE,
                non_event("parse_1", "Parse", PARSES),
            )
        ],
    },
    {"path": BACH_FILE, "id": "parse_2", "found": []},
    {
        "path": HANDEL_FILE,
        "id": "projection_5",
        "found": [resolution("Projection", None, HANDEL_FILE, HANDEL_EVENTS[0])],
    },
    {
        "path": ".",
        "id": "resource_1",
        "found": [
            resolution(
                "Resource",
                BACH_FILE,
                BACH_FILE,
                non_event("resource_1", "Resource", BACH_FILE),
            ),
            resolution(
                "Resource",
                HANDEL_FILE,
                HANDEL_FILE,
                non_event("resource_1", "Resource", HANDEL_FILE),
            ),
        ],
    },
    {
        "path": ".",
        "id": "projection_5",
        "found": [resolution("Projection", None, None, HANDEL_EVENTS[0])],
    },
    {"path": ".", "id": "ghost", "found": []},
]
"""For each path (a manifest, or ``.``, the package's root) and ID, every
resolution, sorted by location: through a manifest, its element, then the
registry rows belonging to it; through the package, every registry row."""


class Package:
    """A package's files as data: its ``package.yaml``, its manifests, its
    Parquet files with their metadata and its other files."""

    def __init__(self) -> None:
        self.package = copy.deepcopy(PACKAGE)
        self.manifests = {
            BACH_FILE: copy.deepcopy(BACH),
            HANDEL_FILE: copy.deepcopy(HANDEL),
        }
        self.tables: dict[str, tuple[list[dict[str, Any]], pa.Schema]] = {
            REGISTRY: (copy.deepcopy([*NON_EVENTS, *EVENTS]), REGISTRY_SCHEMA),
            PARSES: (parses(), PARSE_SCHEMA),
            PART_A_FILE: (copy.deepcopy(PART_A), SCORE_NOTE_SCHEMA),
            PART_B_FILE: (copy.deepcopy(PART_B), SCORE_NOTE_SCHEMA),
            MIDI_FILE: (copy.deepcopy(MIDI_PART), MIDI_NOTE_SCHEMA),
            CLAIM_FILE: (copy.deepcopy(CLAIMS), MATCH_CLAIM_SCHEMA),
        }
        self.metadata = {
            REGISTRY: _metadata("Registry"),
            PARSES: _metadata("Parse"),
            PART_A_FILE: _metadata("ScoreNote"),
            PART_B_FILE: _metadata("ScoreNote"),
            MIDI_FILE: _metadata("MidiNote"),
            CLAIM_FILE: _metadata("MatchClaim"),
        }
        self.texts = {SOURCE: SOURCE_TEXT, LOG: LOG_TEXT}

    @property
    def registry(self) -> list[dict[str, Any]]:
        """The rows of the registry file, in their order."""
        return self.tables[REGISTRY][0]

    def event(self, identifier: str) -> dict[str, Any]:
        """The event row of an ID in the registry."""
        (row,) = (
            row for row in self.registry[len(NON_EVENTS) :] if row["id"] == identifier
        )
        return row

    def insert_after(self, identifier: str, row: dict[str, Any]) -> None:
        """Insert an event row after the event row of an ID."""
        self.registry.insert(self.registry.index(self.event(identifier)) + 1, row)

    def table(self, name: str) -> pa.Table:
        rows, schema = self.tables[name]
        return table_of(rows, schema).replace_schema_metadata(self.metadata[name])

    def write(self, directory: Path, *, listed: bool = True) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        if listed:
            _write_text(directory / "package.yaml", dumps(self.package))
        for name, manifest in self.manifests.items():
            _write_text(directory / name, dumps(with_file_ids(manifest)))
        for name, text in self.texts.items():
            _write_text(directory / name, text)
        for name in self.tables:
            _write_table(directory / name, self.table(name))


def _metadata(kind: str) -> dict[str, str]:
    return {TYPE_METADATA_KEY: kind, VERSION_METADATA_KEY: SCHEMA_VERSION}


def problem(
    code: str, file: str, row: int | None, path: list[Any], message: str
) -> dict[str, Any]:
    return {"code": code, "file": file, "row": row, "path": path, "message": message}


# The folder of manifests without a package.yaml.

UNLISTED_BACH = "manifests/bach.tts.yaml"
UNLISTED_HANDEL = "manifests/handel.tts.yaml"
UNLISTED_REGISTRY = "tables/registry.parquet"
UNLISTED_CLAIMS = "tables/MatchClaim.parquet"

UNLISTED_PACKAGE: dict[str, Any] = {
    "timetoshare": SCHEMA_VERSION,
    "name": "Two manifests in a folder of manifests sharing their tables",
    "manifests": [
        {"url": UNLISTED_BACH, "media_type": "application/yaml"},
        {"url": UNLISTED_HANDEL, "media_type": "application/yaml"},
    ],
    "tables": [
        {"type": "Registry", "url": UNLISTED_REGISTRY, "media_type": PARQUET},
        {"type": "Parse", "url": PARSES, "media_type": PARQUET},
        {"type": "MatchClaim", "url": UNLISTED_CLAIMS, "media_type": PARQUET},
        {"type": "ScoreNote", "url": SCORE_NOTES, "media_type": PARQUET},
        {"type": "MidiNote", "url": MIDI_NOTES, "media_type": PARQUET},
    ],
}
"""The ``package.yaml`` a test adds to ``unlisted/`` at its root."""

UNLISTED_PROBLEMS: list[dict[str, Any]] = [
    problem(
        "unknown_timeline",
        UNLISTED_REGISTRY,
        34,
        ["timeline_id"],
        "no manifest of the package has the timeline 'dpt_9'",
    ),
    problem(
        "unknown_timeline",
        UNLISTED_CLAIMS,
        5,
        ["nodes", 1, "timeline_id"],
        "no manifest of the package has the timeline 'dpt_9'",
    ),
]
"""The problems of ``unlisted/`` with its ``package.yaml``: the stray onset,
the last of the 35 registry rows, and the stray MatchClaim's node on
``dpt_9``, the last of the six MatchClaims."""

UNLISTED_SOURCE = "build/alignment.csv"
UNLISTED_LOG = "build/alignment.log"
"""The source file of the first parse and its log in ``unlisted/``, in
``build/`` with the other files a dataset's build reads."""
UNLISTED_LOCATIONS = {
    BACH_FILE: UNLISTED_BACH,
    HANDEL_FILE: UNLISTED_HANDEL,
    MATCH_CLAIMS: UNLISTED_CLAIMS,
}
"""The locations of the shared registry's non-event rows, and where they lie
in ``unlisted/``."""


def _unlisted() -> Package:
    """``unlisted/``: the shared package's manifests in ``manifests/``, its
    registry and MatchClaims as single files in ``tables/``, the source and
    log of the first parse in ``build/``, and the two stray rows of
    ``dpt_9``."""
    package = Package()
    package.package = copy.deepcopy(UNLISTED_PACKAGE)
    for name, moved in ((BACH_FILE, UNLISTED_BACH), (HANDEL_FILE, UNLISTED_HANDEL)):
        manifest = package.manifests.pop(name)
        manifest["resources"][0]["url"] = f"../{UNLISTED_CLAIMS}"
        manifest["resources"][1]["url"] = f"../{UNLISTED_REGISTRY}"
        package.manifests[moved] = manifest
    rows = package.tables.pop(REGISTRY)[0]
    for row in rows[: len(NON_EVENTS)]:
        row["location"] = UNLISTED_LOCATIONS.get(row["location"], row["location"])
    rows.insert(14, non_event("claim_7", "MatchClaim", UNLISTED_CLAIMS))
    rows.append(
        event(
            "onset_9",
            "dpt_9",
            SAMPLES,
            0,
            "parse_1",
            locator=at_row(5),
            kind="Onset",
            location=None,
        )
    )
    package.tables[UNLISTED_REGISTRY] = (rows, REGISTRY_SCHEMA)
    package.metadata[UNLISTED_REGISTRY] = package.metadata.pop(REGISTRY)
    claims = package.tables.pop(CLAIM_FILE)[0]
    claims.append(
        claim(
            "claim_7",
            ("clt_1", "note_1"),
            ("dpt_9", "onset_9"),
            (coordinate(0, QUARTERS), coordinate(0, SAMPLES)),
        )
    )
    package.tables[UNLISTED_CLAIMS] = (claims, MATCH_CLAIM_SCHEMA)
    package.metadata[UNLISTED_CLAIMS] = package.metadata.pop(CLAIM_FILE)
    (bach_parse, *_) = package.tables[PARSES][0]
    bach_parse["source"] = UNLISTED_SOURCE
    bach_parse["log_url"] = UNLISTED_LOG
    package.texts = {UNLISTED_SOURCE: SOURCE_TEXT, UNLISTED_LOG: LOG_TEXT}
    return package


# The acceptances: each a change to the shared package that the package
# check accepts, with its reason.


EXTERNAL = "https://example.org/events/note_1"
"""An absolute URI naming the content of an event outside the package."""


def _external_location(package: Package) -> None:
    package.event("note_1")["location"] = EXTERNAL
    rows = package.tables[PART_A_FILE][0]
    rows[:] = [row for row in rows if row["id"] != "note_1"]


def _recording_resource(package: Package) -> None:
    package.manifests[BACH_FILE]["resources"].append(
        {
            "id": "resource_3",
            "type": "Audio",
            "timelines": ["dpt_1"],
            "url": "bach/recording.flac",
            "media_type": "audio/flac",
        }
    )
    package.registry.insert(4, non_event("resource_3", "Resource", BACH_FILE))


def _timeline_in_two_manifests(package: Package) -> None:
    handel = package.manifests[HANDEL_FILE]
    handel["timelines"].insert(1, {"id": "dpt_1", "unit": "samples", "length": 352800})
    handel["resources"][1]["timelines"].append("dpt_1")
    package.registry.insert(6, non_event("dpt_1", "Timeline", HANDEL_FILE))


def _three_node_claim(
    identifier: str, third: tuple[str, str], at: int
) -> dict[str, Any]:
    """A synchronous MatchClaim of Bach's fourth note, its performance
    and Handel's performance at its sample ``132300``, then a node on a
    third timeline: a CHUNK, a position without an event, at sample ``at``."""
    return {
        "id": identifier,
        "is_synchronous": True,
        "nodes": [
            node(("clt_1", "note_4"), coordinate(2, QUARTERS)),
            node(("dpt_2", "projection_6"), coordinate(132300, SAMPLES)),
            node(third, coordinate(at, SAMPLES)),
        ],
        "certainty": 1.0,
        "provenance": dict(PROVENANCE),
    }


def _claim_on_three_timelines(package: Package) -> None:
    _claims(package).append(
        _three_node_claim("claim_6", ("dpt_1", CHUNK_SENTINEL), 88200)
    )
    package.registry.insert(14, non_event("claim_6", "MatchClaim", MATCH_CLAIMS))


def _re_parsable_event(package: Package) -> None:
    package.insert_after(
        "projection_7",
        event(
            "onset_9",
            "dpt_1",
            SAMPLES,
            176400,
            "parse_1",
            locator=at_row(5),
            kind="Onset",
            location=None,
        ),
    )


EXTERNAL_TABLE = "https://example.org/tables/score_notes.parquet"
"""An absolute URI naming a table of score notes outside the package."""


def _registry_in_parts(package: Package) -> None:
    """The registry written as a folder of two parts, its non-event rows in
    the first and its event rows in the second, named so by ``package.yaml``
    and both manifests."""
    rows, schema = package.tables.pop(REGISTRY)
    metadata = package.metadata.pop(REGISTRY)
    package.tables[NON_EVENT_PART] = (rows[: len(NON_EVENTS)], schema)
    package.tables[EVENT_PART] = (rows[len(NON_EVENTS) :], schema)
    package.metadata[NON_EVENT_PART] = dict(metadata)
    package.metadata[EVENT_PART] = dict(metadata)
    package.package["tables"][0]["url"] = REGISTRY_PARTS
    for manifest in package.manifests.values():
        manifest["resources"][1]["url"] = REGISTRY_PARTS


SUBFOLDER_BACH = "manifests/baroque/bach.tts.yaml"
"""Bach's manifest in a subfolder of ``manifests/``, two levels below the
package root."""


def _manifest_in_a_subfolder(package: Package) -> None:
    """Bach's manifest moved to ``manifests/baroque/``, its resources naming
    the tables up to the package root (``../../``), ``package.yaml`` and the
    registry's rows at its location following it."""
    manifest = package.manifests.pop(BACH_FILE)
    for resource in manifest["resources"]:
        resource["url"] = f"../../{resource['url']}"
    package.manifests[SUBFOLDER_BACH] = manifest
    package.package["manifests"][0]["url"] = SUBFOLDER_BACH
    for row in package.registry[: len(NON_EVENTS)]:
        if row["location"] == BACH_FILE:
            row["location"] = SUBFOLDER_BACH


def _external_table_entry(package: Package) -> None:
    package.package["tables"].append(
        {"type": "ScoreNote", "url": EXTERNAL_TABLE, "media_type": PARQUET}
    )


ACCEPTANCES: dict[
    str,
    tuple[
        Callable[[Package], None],
        str,
        list[dict[str, Any]] | None,
        dict[str, dict[str, list[str]]] | None,
    ],
] = {
    "external_location": (
        _external_location,
        "The content of Bach's first note lies outside the package: its "
        "location is an absolute URI, which the package check does not follow, "
        "and the pre-parsed tables hold no row of it.",
        [
            {
                "path": BACH_FILE,
                "id": "note_1",
                "found": [
                    resolution(
                        "ScoreNote",
                        EXTERNAL,
                        BACH_FILE,
                        {**BACH_NOTES[0], "location": EXTERNAL},
                    )
                ],
            }
        ],
        None,
    ),
    "external_table_entry": (
        _external_table_entry,
        "package.yaml lists, beside the local table of score notes, an external "
        "one: its URL is an absolute URI, which the package check does not "
        "follow, and a type has one local table and any number of external "
        "ones; each resource reads the rows it reads in the shared package.",
        None,
        READ,
    ),
    "registry_in_parts": (
        _registry_in_parts,
        "The registry is a folder registry/ of two parts, the non-event rows "
        "in part_a and the event rows in part_b, read as one table: every "
        "resource reads the rows it reads in the shared package, and every ID "
        "resolves as there.",
        RESOLUTIONS,
        READ,
    ),
    "manifest_in_a_subfolder": (
        _manifest_in_a_subfolder,
        "Bach's manifest lies in manifests/baroque/ and names its tables up to "
        "the package root, ../../tables/MatchClaim/ and ../../registry.parquet: "
        "a URL leading up to the package root stays inside the package, and its "
        "IDs resolve through the manifest at its new path.",
        [
            {
                "path": SUBFOLDER_BACH,
                "id": "dpt_1",
                "found": [
                    resolution(
                        "Timeline",
                        SUBFOLDER_BACH,
                        SUBFOLDER_BACH,
                        non_event("dpt_1", "Timeline", SUBFOLDER_BACH),
                    )
                ],
            },
            {
                "path": SUBFOLDER_BACH,
                "id": "note_1",
                "found": [
                    resolution("ScoreNote", SCORE_NOTES, SUBFOLDER_BACH, BACH_NOTES[0])
                ],
            },
            {
                "path": SUBFOLDER_BACH,
                "id": "claim_1",
                "found": [
                    resolution(
                        "MatchClaim",
                        MATCH_CLAIMS,
                        SUBFOLDER_BACH,
                        non_event("claim_1", "MatchClaim", MATCH_CLAIMS),
                    )
                ],
            },
        ],
        None,
    ),
    "recording_resource": (
        _recording_resource,
        "Bach's manifest names a recording beside it, a resource naming no "
        "table, which package.yaml does not list and the package check "
        "passes over; the registry holds its non-event row.",
        None,
        None,
    ),
    "timeline_in_two_manifests": (
        _timeline_in_two_manifests,
        "Handel's manifest holds a timeline dpt_1, as Bach's does, and keeps its "
        "event rows too: manifests sharing a timeline ID share its event rows, "
        "and the ID resolves through each.",
        [
            {
                "path": BACH_FILE,
                "id": "dpt_1",
                "found": [
                    resolution(
                        "Timeline",
                        BACH_FILE,
                        BACH_FILE,
                        non_event("dpt_1", "Timeline", BACH_FILE),
                    )
                ],
            },
            {
                "path": HANDEL_FILE,
                "id": "dpt_1",
                "found": [
                    resolution(
                        "Timeline",
                        HANDEL_FILE,
                        HANDEL_FILE,
                        non_event("dpt_1", "Timeline", HANDEL_FILE),
                    )
                ],
            },
            {
                "path": HANDEL_FILE,
                "id": "projection_1",
                "found": [resolution("Projection", None, HANDEL_FILE, BACH_EVENTS[0])],
            },
            {
                "path": ".",
                "id": "dpt_1",
                "found": [
                    resolution(
                        "Timeline",
                        BACH_FILE,
                        BACH_FILE,
                        non_event("dpt_1", "Timeline", BACH_FILE),
                    ),
                    resolution(
                        "Timeline",
                        HANDEL_FILE,
                        HANDEL_FILE,
                        non_event("dpt_1", "Timeline", HANDEL_FILE),
                    ),
                ],
            },
        ],
        None,
    ),
    "claim_on_three_timelines": (
        _claim_on_three_timelines,
        "A MatchClaim joins Bach's score and performance with Handel's "
        "performance: it belongs to Bach's manifest, which holds two of its "
        "timelines, and not to Handel's, which holds one; the package check "
        "finds no problem.",
        None,
        None,
    ),
    "re_parsable_event": (
        _re_parsable_event,
        "An onset of Bach's parse has no pre-parsed content: its location "
        "is null, its content re-parsable from the parse's source file.",
        [
            {
                "path": BACH_FILE,
                "id": "onset_9",
                "found": [
                    resolution(
                        "Onset",
                        None,
                        BACH_FILE,
                        event(
                            "onset_9",
                            "dpt_1",
                            SAMPLES,
                            176400,
                            "parse_1",
                            locator=at_row(5),
                            kind="Onset",
                            location=None,
                        ),
                    )
                ],
            }
        ],
        None,
    ),
}
"""Each acceptance: the change, its reason, the resolutions it lists (or
none) and the rows each manifest's resources read (or none stated); the
package check finds no problem."""


# The rejections: each a change to the shared package, with its reason and
# the problems expected, written by hand.


def _row_of_no_manifest(package: Package) -> None:
    package.insert_after(
        "projection_6",
        event(
            "onset_9",
            "dpt_9",
            SAMPLES,
            0,
            "parse_1",
            locator=at_row(5),
            kind="Onset",
            location=None,
        ),
    )


def _claim_across_manifests(package: Package) -> None:
    package.tables[CLAIM_FILE][0].insert(
        2,
        claim(
            "claim_6",
            ("clt_1", "note_4"),
            ("dpt_2", "projection_6"),
            (coordinate(3, QUARTERS), coordinate(132300, SAMPLES)),
        ),
    )
    package.registry.insert(14, non_event("claim_6", "MatchClaim", MATCH_CLAIMS))


CORELLI_FILE = "corelli.tts.yaml"


def _claim_across_three_manifests(package: Package) -> None:
    package.package["manifests"].append(
        {"url": CORELLI_FILE, "media_type": "application/yaml"}
    )
    package.manifests[CORELLI_FILE] = {
        "timetoshare": SCHEMA_VERSION,
        "name": "Corelli",
        "timelines": [{"id": "dpt_3", "unit": "samples", "length": 352800}],
        "resources": [
            {
                "id": "resource_1",
                "type": "MatchClaim",
                "timelines": ["dpt_3"],
                "url": MATCH_CLAIMS,
                "media_type": PARQUET,
            }
        ],
    }
    package.registry[4:4] = [
        non_event("dpt_3", "Timeline", CORELLI_FILE),
        non_event("resource_1", "Resource", CORELLI_FILE),
    ]
    _claims(package).append(
        _three_node_claim("claim_6", ("dpt_3", CHUNK_SENTINEL), 44100)
    )
    package.registry.insert(16, non_event("claim_6", "MatchClaim", MATCH_CLAIMS))


def _column_in_two_types(package: Package) -> None:
    for name, kind in ((PART_A_FILE, pa.int64()), (PART_B_FILE, pa.string())):
        rows, schema = package.tables[name]
        for row in rows:
            row["stem"] = 1 if kind == pa.int64() else "up"
        package.tables[name] = (rows, schema.append(pa.field("stem", kind)))


def _version_mismatch(package: Package) -> None:
    package.metadata[PART_B_FILE][VERSION_METADATA_KEY] = "0.1.0"


def _resource_naming_no_table(package: Package) -> None:
    package.manifests[BACH_FILE]["resources"].append(
        {
            "id": "resource_3",
            "type": "Box",
            "timelines": ["clt_1"],
            "url": "tables/Box/",
        }
    )
    package.registry.insert(4, non_event("resource_3", "Resource", BACH_FILE))


def _folder_with_size(package: Package) -> None:
    package.package["tables"][3]["size"] = 1024


def _timeline_unlisted(package: Package) -> None:
    package.manifests[HANDEL_FILE]["resources"][1]["timelines"] = ["clt_2", "dpt_2"]


def _axis_mismatch(package: Package) -> None:
    rows = package.registry
    rows[rows.index(package.event("projection_7"))] = event(
        "projection_7",
        "dpt_1",
        ("seconds", "float"),
        3.0,
        "parse_1",
        locator=at_row(4),
        of=("clt_1", "note_3"),
    )


def _file_of_another_type(package: Package) -> None:
    package.metadata[PART_B_FILE][TYPE_METADATA_KEY] = "MatchClaim"


def _table_listed_twice(package: Package) -> None:
    package.package["tables"].append(
        {"type": "ScoreNote", "url": SCORE_NOTES, "media_type": PARQUET}
    )


def _file_in_a_listed_folder(package: Package) -> None:
    package.package["tables"].append(
        {"type": "ScoreNote", "url": PART_B_FILE, "media_type": PARQUET}
    )


def _registry_missing(package: Package) -> None:
    del package.package["tables"][0]
    del package.tables[REGISTRY]
    del package.metadata[REGISTRY]
    for manifest in package.manifests.values():
        del manifest["resources"][1]


def _registry_listed_twice(package: Package) -> None:
    package.package["tables"].append(
        {"type": "Registry", "url": "old/registry.parquet", "media_type": PARQUET}
    )
    package.tables["old/registry.parquet"] = ([], REGISTRY_SCHEMA)
    package.metadata["old/registry.parquet"] = _metadata("Registry")


def _event_table_listed_twice(package: Package) -> None:
    package.package["tables"].append(
        {"type": "ScoreNote", "url": "old/score_notes.parquet", "media_type": PARQUET}
    )
    package.tables["old/score_notes.parquet"] = ([], SCORE_NOTE_SCHEMA)
    package.metadata["old/score_notes.parquet"] = _metadata("ScoreNote")


def _parse_table_listed_twice(package: Package) -> None:
    package.package["tables"].append(
        {"type": "Parse", "url": "old/parses.parquet", "media_type": PARQUET}
    )
    package.tables["old/parses.parquet"] = ([], PARSE_SCHEMA)
    package.metadata["old/parses.parquet"] = _metadata("Parse")


def _unknown_parse(package: Package) -> None:
    package.event("projection_3")["parse_id"] = "parse_9"


def _unknown_location(package: Package) -> None:
    package.event("note_2")["location"] = "tables/Box/"


def _missing_content(package: Package) -> None:
    package.insert_after("note_3", note("note_8", "clt_1", 4))


def _unregistered_id(package: Package) -> None:
    package.tables[PART_B_FILE][0].append(spelled("note_9", 0, 5))


def _locator_twice(package: Package) -> None:
    package.event("projection_7")["locator"] = at_row(1)


def _registry_id_twice(package: Package) -> None:
    package.insert_after(
        "projection_6",
        event(
            "claim_1",
            "dpt_2",
            SAMPLES,
            176400,
            "parse_2",
            kind="Onset",
            location=None,
        ),
    )


def _non_event_row_with_a_position(package: Package) -> None:
    row = package.registry[0]
    row.update(unit="quarters", number_type="fraction", start=number(0, "fraction"))


def _stale_non_event_row(package: Package) -> None:
    rows = package.registry
    rows[0]["kind"] = "VirtualTimeline"
    rows.insert(4, non_event("region_9", "Region", BACH_FILE, timeline_id="clt_1"))
    package.manifests[HANDEL_FILE]["groups"] = [
        {"id": "group_1", "members": ["clt_2", "dpt_2"]}
    ]


def _registry_id_in_two_parts(package: Package) -> None:
    _registry_in_parts(package)
    package.tables[NON_EVENT_PART][0].append(copy.deepcopy(HANDEL_EVENTS[0]))


LFS_POINTER = (
    "version https://git-lfs.github.com/spec/v1\n"
    "oid sha256:4b1d1c6f0e3a5d7b9c2e4f6a8b0d2c4e6f8a0b2d4c6e8f0a2b4d6c8e0f2a4b6d\n"
    "size 5395\n"
)
"""A Git LFS pointer: what a clone holds in place of a file whose content
it did not fetch."""


def _registry_lfs_pointer(package: Package) -> None:
    del package.tables[REGISTRY]
    del package.metadata[REGISTRY]
    package.texts[REGISTRY] = LFS_POINTER


FEATURES = "tables/features.parquet"
"""A carried table of audio features, its rows keyed by no ID."""


def _foreign_table(package: Package) -> None:
    package.package["tables"].append(
        {"type": "Features", "url": FEATURES, "media_type": PARQUET}
    )
    package.tables[FEATURES] = (
        [{"x": 0.25}, {"x": 0.5}],
        pa.schema([pa.field("x", pa.float64())]),
    )
    package.metadata[FEATURES] = _metadata("Features")


def _projection_of_its_own_timeline(package: Package) -> None:
    package.event("projection_1")["projection_of"] = {
        "timeline_id": "dpt_1",
        "event_id": "note_1",
    }


def _projection_of_no_timeline(package: Package) -> None:
    package.event("projection_7")["projection_of"] = {
        "timeline_id": "clt_9",
        "event_id": "note_3",
    }


def _projection_of_on_another_kind(package: Package) -> None:
    package.event("note_1")["projection_of"] = {
        "timeline_id": "dpt_1",
        "event_id": "projection_1",
    }


def _claims(package: Package) -> list[dict[str, Any]]:
    """The rows of the MatchClaim file, in their order."""
    return package.tables[CLAIM_FILE][0]


def _claim_of_one_node(package: Package) -> None:
    del _claims(package)[1]["nodes"][1]


def _claim_repeating_a_node(package: Package) -> None:
    nodes = _claims(package)[1]["nodes"]
    nodes.append(copy.deepcopy(nodes[0]))


def _not_synchronous(package: Package) -> list[dict[str, Any]]:
    """claim_2 made a claim that is not synchronous; its nodes."""
    row = _claims(package)[1]
    row["is_synchronous"] = False
    return row["nodes"]


def _second_nomatch(package: Package) -> None:
    nodes = _not_synchronous(package)
    for held in nodes:
        held["start"] = None
    nodes[1]["event_id"] = NOMATCH_SENTINEL
    nodes.append(copy.deepcopy(nodes[1]))


def _nomatch_with_coordinates(package: Package) -> None:
    _not_synchronous(package)[1]["event_id"] = NOMATCH_SENTINEL


def _end_on_some_nodes(package: Package) -> None:
    _claims(package)[3]["nodes"][1]["end"] = None


def _chunk_without_start(package: Package) -> None:
    _claims(package)[1]["nodes"][1].update(event_id=CHUNK_SENTINEL, start=None)


def _unknown_node_parse(package: Package) -> None:
    _claims(package)[0]["nodes"][1]["parse_id"] = "parse_9"


REJECTIONS: dict[str, tuple[Callable[[Package], None], str, list[dict[str, Any]]]] = {
    "row_of_no_manifest": (
        _row_of_no_manifest,
        "An event row lies on dpt_9, a timeline no manifest of the package holds.",
        [
            problem(
                "unknown_timeline",
                REGISTRY,
                33,
                ["timeline_id"],
                "no manifest of the package has the timeline 'dpt_9'",
            ),
        ],
    ),
    "claim_across_manifests": (
        _claim_across_manifests,
        "A MatchClaim joins Bach's score and Handel's performance; a MatchClaim "
        "belongs to a manifest holding two of its timelines.",
        [
            problem(
                "claim_across_manifests",
                CLAIM_FILE,
                2,
                ["nodes"],
                "no manifest of the package holds two of the timelines of the "
                "MatchClaim: 'clt_1', 'dpt_2'",
            ),
        ],
    ),
    "claim_across_three_manifests": (
        _claim_across_three_manifests,
        "A third manifest, Corelli's, holds a performance dpt_3; a MatchClaim "
        "joins Bach's score, Handel's performance and Corelli's: no manifest "
        "holds two of its timelines, so it belongs to none.",
        [
            problem(
                "claim_across_manifests",
                CLAIM_FILE,
                5,
                ["nodes"],
                "no manifest of the package holds two of the timelines of the "
                "MatchClaim: 'clt_1', 'dpt_2', 'dpt_3'",
            ),
        ],
    ),
    "column_in_two_types": (
        _column_in_two_types,
        "The further column stem is an integer in part_a and a string in "
        "part_b; one column name has one Arrow type in the files of a folder.",
        [
            problem(
                "column_type_mismatch",
                SCORE_NOTES,
                None,
                ["stem"],
                "the column 'stem' is int64 in 'part_a.parquet' and string in "
                "'part_b.parquet'",
            ),
        ],
    ),
    "version_mismatch": (
        _version_mismatch,
        "part_b declares the format version 0.1.0 in its metadata, the package 0.2.0.",
        [
            problem(
                "version_mismatch",
                PART_B_FILE,
                None,
                [],
                "the file declares the version '0.1.0', the package '0.2.0'",
            ),
        ],
    ),
    "resource_naming_no_table": (
        _resource_naming_no_table,
        "Bach's manifest names a folder of Box events that package.yaml does not list.",
        [
            problem(
                "unknown_table",
                BACH_FILE,
                None,
                ["resources", 2, "url"],
                "the resource 'resource_3' names 'tables/Box/', which is no table "
                "of the type Box in the package",
            ),
        ],
    ),
    "folder_with_size": (
        _folder_with_size,
        "package.yaml states a size for the folder of score notes; a folder has none.",
        [
            problem(
                "folder_descriptor",
                "package.yaml",
                None,
                ["tables", 3, "size"],
                "'tables/ScoreNote/' names a folder, which has no size",
            ),
        ],
    ),
    "timeline_unlisted": (
        _timeline_unlisted,
        "Handel's Registry resource no longer lists its child clt_3, whose event "
        "rows the registry holds; a reader of the manifest would not find them.",
        [
            problem(
                "unlisted_timeline",
                REGISTRY,
                24,
                ["timeline_id"],
                "the timeline 'clt_3' of 'handel.tts.yaml' is listed by no "
                "resource of the type Registry naming this table",
            ),
            problem(
                "unlisted_timeline",
                REGISTRY,
                25,
                ["timeline_id"],
                "the timeline 'clt_3' of 'handel.tts.yaml' is listed by no "
                "resource of the type Registry naming this table",
            ),
        ],
    ),
    "axis_mismatch": (
        _axis_mismatch,
        "An event row on the samples timeline dpt_1 is written in seconds.",
        [
            problem(
                "axis_mismatch",
                REGISTRY,
                29,
                ["unit"],
                "a coordinate in seconds (float) on the timeline 'dpt_1' in samples "
                "(int)",
            ),
        ],
    ),
    "file_of_another_type": (
        _file_of_another_type,
        "part_b, in the folder of score notes, states the type MatchClaim.",
        [
            problem(
                "table_type",
                PART_B_FILE,
                None,
                [],
                "the file holds the type MatchClaim, its table the type ScoreNote",
            ),
        ],
    ),
    "table_listed_twice": (
        _table_listed_twice,
        "package.yaml lists the folder of score notes twice; a table is listed "
        "once under its URL and type.",
        [
            problem(
                "duplicate_url",
                "package.yaml",
                None,
                ["tables", 5, "url"],
                "the table 'tables/ScoreNote/' of the type ScoreNote is listed "
                "twice, first at #/tables/3/url",
            ),
        ],
    ),
    "file_in_a_listed_folder": (
        _file_in_a_listed_folder,
        "package.yaml lists part_b, a file of the listed folder of score notes, "
        "as a table of its own: a second local table of score notes, whose rows "
        "would be read twice.",
        [
            problem(
                "duplicate_table",
                "package.yaml",
                None,
                ["tables", 5, "type"],
                "the package lists a second local table of the type ScoreNote, "
                "first at #/tables/3/type",
            ),
            problem(
                "duplicate_url",
                "package.yaml",
                None,
                ["tables", 5, "url"],
                "the file 'tables/ScoreNote/part_b.parquet' is read by the table "
                "'tables/ScoreNote/' already",
            ),
        ],
    ),
    "registry_missing": (
        _registry_missing,
        "package.yaml lists no registry; the manifests name none and no event "
        "has content.",
        [
            problem(
                "missing_registry",
                "package.yaml",
                None,
                ["tables"],
                "the package lists no table of the type Registry",
            ),
        ],
    ),
    "registry_listed_twice": (
        _registry_listed_twice,
        "package.yaml lists a second registry; a package has one.",
        [
            problem(
                "duplicate_registry",
                "package.yaml",
                None,
                ["tables", 5, "type"],
                "the package lists a second table of the type Registry, first at "
                "#/tables/0/type",
            ),
        ],
    ),
    "parse_table_listed_twice": (
        _parse_table_listed_twice,
        "package.yaml lists a second local Parse table; a type has one local table.",
        [
            problem(
                "duplicate_table",
                "package.yaml",
                None,
                ["tables", 5, "type"],
                "the package lists a second local table of the type Parse, first at "
                "#/tables/1/type",
            ),
        ],
    ),
    "event_table_listed_twice": (
        _event_table_listed_twice,
        "package.yaml lists a second local table of score notes, a file beside "
        "the listed folder; a type has one local table, which may be a folder.",
        [
            problem(
                "duplicate_table",
                "package.yaml",
                None,
                ["tables", 5, "type"],
                "the package lists a second local table of the type ScoreNote, "
                "first at #/tables/3/type",
            ),
        ],
    ),
    "unknown_parse": (
        _unknown_parse,
        "An event row of Handel's names parse_9, which the Parse table does not hold.",
        [
            problem(
                "unknown_parse",
                REGISTRY,
                30,
                ["parse_id"],
                "no parse of the package has the ID 'parse_9'",
            ),
        ],
    ),
    "unknown_location": (
        _unknown_location,
        "A note's event row names tables/Box/ as its content's table, which "
        "package.yaml does not list.",
        [
            problem(
                "unknown_location",
                REGISTRY,
                18,
                ["location"],
                "the location 'tables/Box/' names no table of the type ScoreNote in the "
                "package",
            ),
        ],
    ),
    "missing_content": (
        _missing_content,
        "A note's event row names the pre-parsed score notes, which hold no row "
        "of its ID.",
        [
            problem(
                "missing_content",
                REGISTRY,
                21,
                ["location"],
                "the table 'tables/ScoreNote/' holds no row of the ID 'note_8'",
            ),
        ],
    ),
    "unregistered_id": (
        _unregistered_id,
        "A pre-parsed score note has an ID no event row of the registry has.",
        [
            problem(
                "unregistered_id",
                PART_B_FILE,
                2,
                ["id"],
                "no event row of the type ScoreNote in the registry has the ID "
                "'note_9'",
            ),
        ],
    ),
    "locator_twice": (
        _locator_twice,
        "Two event rows of Bach's parse give the locator of row 1 of its source file.",
        [
            problem(
                "duplicate_locator",
                REGISTRY,
                29,
                ["locator"],
                "the locator 'row=1' is given twice in the parse 'parse_1'",
            ),
        ],
    ),
    "registry_id_twice": (
        _registry_id_twice,
        "An onset of Handel's has the ID claim_1, a MatchClaim's; an event ID and "
        "a MatchClaim ID are held once among the registry's rows.",
        [
            problem(
                "duplicate_id",
                REGISTRY,
                33,
                ["id"],
                "the ID 'claim_1' is given twice, first in 'registry.parquet' at row 9",
            ),
        ],
    ),
    "non_event_row_with_a_position": (
        _non_event_row_with_a_position,
        "A non-event row states a position; an element's position lies in its "
        "manifest.",
        [
            problem(
                "schema_violation",
                REGISTRY,
                0,
                ["unit"],
                "a non-event row has no 'unit'",
            ),
            problem(
                "schema_violation",
                REGISTRY,
                0,
                ["number_type"],
                "a non-event row has no 'number_type'",
            ),
            problem(
                "schema_violation",
                REGISTRY,
                0,
                ["start"],
                "a non-event row has no 'start'",
            ),
        ],
    ),
    "stale_non_event_row": (
        _stale_non_event_row,
        "The registry gives Bach's score timeline the kind of a virtual "
        "timeline, holds a region the manifest does not hold, and lacks the "
        "group Handel's manifest gained.",
        [
            problem(
                "stale_non_event_row",
                REGISTRY,
                0,
                ["kind"],
                "the non-event row of the ID 'clt_1' at 'bach.tts.yaml' has the "
                "kind 'VirtualTimeline', not 'Timeline'",
            ),
            problem(
                "stale_non_event_row",
                REGISTRY,
                4,
                ["id"],
                "the registry holds the non-event row of the ID 'region_9' at "
                "'bach.tts.yaml', which no manifest or table holds there",
            ),
            problem(
                "stale_non_event_row",
                REGISTRY,
                None,
                ["id"],
                "the registry lacks the non-event row of the ID 'group_1' at "
                "'handel.tts.yaml'",
            ),
        ],
    ),
    "registry_id_in_two_parts": (
        _registry_id_in_two_parts,
        "The registry is a folder of two parts, and both hold the event row of "
        "Handel's projection_5; an event ID is held once among the rows of "
        "every part.",
        [
            problem(
                "duplicate_id",
                EVENT_PART,
                7,
                ["id"],
                "the ID 'projection_5' is given twice, first in "
                "'registry/part_a.parquet' at row 17",
            ),
        ],
    ),
    "registry_lfs_pointer": (
        _registry_lfs_pointer,
        "The registry is a Git LFS pointer, its content never fetched: the "
        "package check reports it and reads no row of it.",
        [
            problem(
                "lfs_pointer",
                "package.yaml",
                None,
                ["tables", 0, "url"],
                "the file 'registry.parquet' is a Git LFS pointer: its content was "
                "not fetched; run git lfs pull",
            ),
        ],
    ),
    "foreign_table": (
        _foreign_table,
        "The package carries a table of audio features, whose rows have no ID: "
        "neither registry, Parse table, MatchClaims nor pre-parsed events.",
        [
            problem(
                "foreign_table",
                FEATURES,
                None,
                [],
                "the table 'tables/features.parquet' of type 'Features' has no 'id' "
                "column: a package's tables hold the registry, the Parse table, "
                "MatchClaim tables and pre-parsed tables of events keyed by 'id'",
            ),
        ],
    ),
    "projection_of_its_own_timeline": (
        _projection_of_its_own_timeline,
        "A Projection of Bach's on dpt_1 stands for an event of dpt_1.",
        [
            problem(
                "invalid_projection_of",
                REGISTRY,
                26,
                ["projection_of", "timeline_id"],
                "a Projection stands for an event of another timeline than 'dpt_1'",
            ),
        ],
    ),
    "projection_of_no_timeline": (
        _projection_of_no_timeline,
        "A Projection of Bach's stands for an event of clt_9, a timeline no "
        "manifest holds.",
        [
            problem(
                "unknown_timeline",
                REGISTRY,
                29,
                ["projection_of", "timeline_id"],
                "no manifest of the package has the timeline 'clt_9'",
            ),
        ],
    ),
    "projection_of_on_another_kind": (
        _projection_of_on_another_kind,
        "A note's event row names an event it would stand for; only a "
        "Projection's row states its projection_of.",
        [
            problem(
                "invalid_projection_of",
                REGISTRY,
                17,
                ["projection_of"],
                "'projection_of' is set on a row of the kind 'ScoreNote'",
            ),
        ],
    ),
    "claim_of_one_node": (
        _claim_of_one_node,
        "A MatchClaim of Bach's keeps one node; a MatchClaim has at least two.",
        [
            problem(
                "claim_nodes",
                CLAIM_FILE,
                1,
                ["nodes"],
                "a MatchClaim has at least two nodes, this one 1",
            ),
        ],
    ),
    "claim_repeating_a_node": (
        _claim_repeating_a_node,
        "A MatchClaim of Bach's holds its first node twice.",
        [
            problem(
                "claim_nodes",
                CLAIM_FILE,
                1,
                ["nodes", 2],
                "the node repeats nodes[0]",
            ),
        ],
    ),
    "second_nomatch_on_a_timeline": (
        _second_nomatch,
        "A MatchClaim of Bach's that is not synchronous states the absence of "
        "note_2 twice on dpt_1; at most one NOMATCH node stands on a timeline.",
        [
            problem(
                "claim_events",
                CLAIM_FILE,
                1,
                ["nodes", 2, "event_id"],
                "a second NOMATCH node on the timeline 'dpt_1'",
            ),
            problem(
                "claim_nodes",
                CLAIM_FILE,
                1,
                ["nodes", 2],
                "the node repeats nodes[1]",
            ),
        ],
    ),
    "nomatch_with_coordinates": (
        _nomatch_with_coordinates,
        "A MatchClaim of Bach's that is not synchronous holds NOMATCH on dpt_1 "
        "with a start; a NOMATCH node has no coordinates.",
        [
            problem(
                "claim_anchors",
                CLAIM_FILE,
                1,
                ["nodes", 1, "start"],
                "a NOMATCH node has no coordinates",
            ),
        ],
    ),
    "end_on_some_nodes": (
        _end_on_some_nodes,
        "An interval MatchClaim of Handel's holds an end on its first node alone; "
        "the nodes of a synchronous MatchClaim have an end all or none.",
        [
            problem(
                "claim_anchors",
                CLAIM_FILE,
                3,
                ["nodes", 1, "end"],
                "the nodes of a synchronous MatchClaim have an end all or none",
            ),
        ],
    ),
    "chunk_without_start": (
        _chunk_without_start,
        "A MatchClaim of Bach's holds CHUNK on dpt_1 without a start; a CHUNK "
        "node states a position.",
        [
            problem(
                "claim_anchors",
                CLAIM_FILE,
                1,
                ["nodes", 1, "start"],
                "the CHUNK node nodes[1] has no start",
            ),
        ],
    ),
    "unknown_node_parse": (
        _unknown_node_parse,
        "A node of a MatchClaim of Bach's names parse_9, which the Parse table "
        "does not hold.",
        [
            problem(
                "unknown_parse",
                CLAIM_FILE,
                0,
                ["nodes", 1, "parse_id"],
                "no parse of the package has the ID 'parse_9'",
            ),
        ],
    ),
}
"""Each rejection: the change, its reason, and every problem expected, in order."""


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.write_bytes(text.encode("utf-8"))


def _write_table(path: Path, table: pa.Table) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or not pq.read_table(path).equals(table, check_metadata=True):
        pq.write_table(table, path)


def _prune(directory: Path, package: Package) -> None:
    """Remove the files of a case's folder that its package no longer has."""
    kept = {
        "package.yaml",
        "expected.yaml",
        *package.manifests,
        *package.tables,
        *package.texts,
    }
    for path in sorted(directory.rglob("*"), reverse=True):
        name = path.relative_to(directory).as_posix()
        if path.is_file() and name not in kept:
            path.unlink()
        elif path.is_dir() and not any(path.iterdir()):
            path.rmdir()


def _found(directory: Path) -> list[dict[str, Any]]:
    return [
        problem(found.code, found.file, found.row, list(found.path), found.message)
        for found in package_problems(directory / "package.yaml")
    ]


def _emit_unlisted(directory: Path) -> None:
    """Write ``unlisted/`` without its ``package.yaml``, after checking in a
    copy that the package check reports exactly the stray rows once the
    ``package.yaml`` is added, and that each manifest checked alone has no
    stale non-event row."""
    from timetoshare.tables import stale_non_event_rows

    package = _unlisted()
    validate_package(package.package)
    for manifest in package.manifests.values():
        validate(with_file_ids(manifest))
    package.write(directory, listed=False)
    _prune(directory, package)
    (directory / "package.yaml").unlink(missing_ok=True)
    _write_text(
        directory / "expected.yaml",
        dumps({"package": UNLISTED_PACKAGE, "problems": UNLISTED_PROBLEMS}),
    )
    for name in package.manifests:
        stale = stale_non_event_rows(directory / name)
        if stale:
            raise SystemExit(f"unlisted: {name} alone has stale rows: {stale}")
    with tempfile.TemporaryDirectory() as scratch:
        listed = Path(scratch) / "unlisted"
        shutil.copytree(directory, listed)
        _write_text(listed / "package.yaml", dumps(UNLISTED_PACKAGE))
        found = _found(listed)
    if found != UNLISTED_PROBLEMS:
        raise SystemExit(f"unlisted: expected {UNLISTED_PROBLEMS},\n found {found}")


def main() -> int:
    """Check every package and write every file that changed."""
    tag = f"v{SCHEMA_VERSION}"
    tagged = subprocess.run(
        ["git", "-C", str(REPOSITORY_ROOT), "tag", "--list", tag],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    if tag in tagged:
        raise SystemExit(
            f"{tag} is released; its packages in {PACKAGE_DIR} are frozen."
        )
    shared = Package()
    validate_package(shared.package)
    for manifest in shared.manifests.values():
        validate(with_file_ids(manifest))
    shared.write(PACKAGE_DIR / "shared")
    _prune(PACKAGE_DIR / "shared", shared)
    _write_text(
        PACKAGE_DIR / "shared" / "expected.yaml",
        dumps({"read": READ, "resolutions": RESOLUTIONS}),
    )
    found = _found(PACKAGE_DIR / "shared")
    if found:
        raise SystemExit(f"the shared package has problems: {found}")
    _emit_unlisted(PACKAGE_DIR / "unlisted")
    accepted = PACKAGE_DIR / "acceptances"
    for stale in accepted.iterdir() if accepted.is_dir() else ():
        if stale.name not in ACCEPTANCES:
            shutil.rmtree(stale)
    for name, (change, reason, resolutions, read) in ACCEPTANCES.items():
        package = Package()
        change(package)
        directory = accepted / name
        package.write(directory)
        _prune(directory, package)
        expected = {"problems": [], "reason": reason}
        if read is not None:
            expected["read"] = read
        if resolutions is not None:
            expected["resolutions"] = resolutions
        _write_text(directory / "expected.yaml", dumps(expected))
        found = _found(directory)
        if found:
            raise SystemExit(f"{name}: expected no problem, found {found}")
    failed: list[str] = []
    cases = PACKAGE_DIR / "rejections"
    for stale in cases.iterdir() if cases.is_dir() else ():
        if stale.name not in REJECTIONS:
            shutil.rmtree(stale)
    for name, (change, reason, expected) in REJECTIONS.items():
        package = Package()
        change(package)
        directory = cases / name
        package.write(directory)
        _prune(directory, package)
        _write_text(
            directory / "expected.yaml", dumps({"problems": expected, "reason": reason})
        )
        found = _found(directory)
        if found != expected:
            failed.append(f"{name}: expected {expected},\n found {found}")
    if failed:
        raise SystemExit("\n".join(failed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
