"""The registry of a package: its non-event rows, resolving an ID, writing it.

A package's registry is the table of the type ``Registry`` its
``package.yaml`` lists: one Parquet file, or a folder whose Parquet files
are its parts, read as one table, one row per resolvable ID. An
**event row** gives an event's position on the axis of the root of its
timeline's family, its parse and its locator; a **non-event row** names
an element of a manifest, a MatchClaim or a Parse by its ``kind`` and
its ``location``. The non-event rows are the rows whose ``kind`` is one of
:data:`~timetoshare.tables.NON_EVENT_KINDS`, a filter on the rows. They
are derived: :func:`non_event_rows` builds them from the manifests, the
MatchClaim tables and the Parse table, :func:`write_non_event_rows`
rewrites them inside the registry, a file or the parts holding them,
and :func:`stale_non_event_rows` lists where the registry disagrees with
them, as the package check does.
:func:`write_registry` writes a registry file in the order of the format.
:func:`resolve` finds every row of an ID, through a package or through one
of its manifests, each with the content the package holds about the ID.

A ``location`` is a URI reference resolved against the package root, the
folder of ``package.yaml`` (a manifest alone: its folder).
"""

from __future__ import annotations

import base64
import dataclasses
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .._urls import PACKAGE_FILE, package_path
from ..ids import HASH, from_file_id, with_bare_ids
from ..serialization import dumps, loads
from ..validate import (
    SCHEMA_VERSION,
    SchemaValidationError,
    UnsupportedVersionError,
    validate,
)
from ..validation.diagnostics import entries_of, manifest_ids
from .checks import TableError, _schema_problems, is_non_event
from .columns import (
    COORDINATE_TYPE,
    ELEMENT_KINDS,
    NUMBER_MEMBERS,
    NUMBER_TYPE,
    REGISTRY_SCHEMA,
)
from .package import (
    _KIND_OF,
    _LFS_POINTER_MESSAGE,
    _NON_EVENT_ROW,
    TYPE_METADATA_KEY,
    VERSION_METADATA_KEY,
    PackageProblem,
    _at_path,
    _is_lfs_pointer,
    _origins,
    _read,
    _resolved_locations,
    _strings,
    _table_type,
    non_event_rows_of,
    read_table,
    stale_problems,
    table_files,
    table_non_event_rows,
)

__all__ = [
    "Resolution",
    "non_event_rows",
    "resolve",
    "stale_non_event_rows",
    "write_non_event_rows",
    "write_registry",
]


@dataclass(frozen=True)
class Resolution:
    """What an ID resolves to.

    Attributes:
        kind: The row's ``kind``: an event type, ``MatchClaim``,
            ``Parse`` or the schema's name of a manifest element.
        location: The row's ``location``, a URI reference against the
            package root; ``None`` for an event whose content lies nowhere
            but its registry row (a Projection, any kind whose events hold
            nothing but their IDs) or is only re-parsable from its parse's
            source file.
        manifest: The manifest the resolution belongs to, its path from the
            package root: the manifest resolved through, or, through the
            package, an element's own manifest; ``None`` otherwise.
        row: The registry row as a dictionary of its columns, each cell as
            pyarrow reads it, but a cell of a type JSON has no form for (a
            further column's), which takes its JSON form as in ``content``;
            ``None`` for an element of a manifest without a registry or one
            the registry lacks.
        content: Everything the package holds about the ID, as a JSON
            value (:func:`resolve` builds it): ``registry``, the registry
            row in JSON forms (``None`` where ``row`` is), and for a
            manifest element ``element``, its mapping as its manifest
            writes it, else ``table``, the row of the table at
            ``location`` holding the ID: an event's row of its pre-parsed
            table, a MatchClaim's of its MatchClaim table, a parse's of the
            Parse table, every column; ``None`` where no such row lies in
            the package. A cell's JSON form is its value, a struct an
            object of its members, a list an array, with two exceptions: a
            number is the JSON form its number type selects (a fraction
            ``[numerator, denominator]`` as written, an int a JSON integer,
            a float a JSON number), the number type the registry row's for
            its ``start`` and ``duration``, a number's filled members
            elsewhere; a coordinate cell is the coordinate dict ``{unit,
            number_type, value}``, its value the number in that form. A
            ``locator`` is thus an array of its steps, each ``{name,
            value}``. A further column of a type JSON has no form for takes
            one fixed form: a time stamp its ISO 8601 text, date and time
            joined by ``T``, the fractional digits of its unit and its zone
            as the column states it (``Z`` for ``UTC``, else the offset at
            that instant, ``+01:00``; none without a zone), a date
            ``YYYY-MM-DD``, a time ``HH:MM:SS`` with its unit's fractional
            digits, a duration its integer count of the unit its column's
            type states, a decimal its exact decimal text, binary data its
            base64 text, a map an array of ``[key, value]`` pairs, a
            dictionary-encoded cell its value.
            Resolutions are equal by their other four attributes, which the
            content follows from.
    """

    kind: str
    location: str | None
    manifest: str | None
    row: dict[str, Any] | None
    content: dict[str, Any] | None = dataclasses.field(default=None, compare=False)

    def to_dict(self) -> dict[str, Any]:
        """The resolution as a JSON value: its five attributes by name."""
        return {
            "kind": self.kind,
            "location": self.location,
            "manifest": self.manifest,
            "row": self.row,
            "content": self.content,
        }

    def to_json(self) -> str:
        """The resolution as pretty JSON text (:func:`~timetoshare.dumps`)."""
        return dumps(self.to_dict(), "json")


def _bare(id: str) -> str:
    """An ID as given: bare, or written ``#id``, of which one ``#`` is stripped."""
    return from_file_id(id) if id.startswith(HASH) else id


@dataclass(frozen=True)
class _Sources:
    """The non-event rows a package's sources give, and the paths from the root
    of the manifests and tables listed that could not be read."""

    rows: pa.Table
    unread: frozenset[str]


@dataclass(frozen=True)
class _Package:
    """A package's ``package.yaml`` as read, with its root."""

    root: Path
    value: Mapping[str, Any]

    @classmethod
    def at(cls, root: str | os.PathLike[str]) -> _Package:
        root = Path(root)
        file = root / PACKAGE_FILE
        if not file.is_file():
            raise FileNotFoundError(f"no {PACKAGE_FILE} lies in '{root}'")
        return cls(root, loads(file.read_text(encoding="utf-8")))

    def urls(self, member: str, kind: str | None = None) -> list[str]:
        """The URLs of the entries of ``manifests`` or ``tables`` as
        written, of the type ``kind`` where given."""
        return [
            entry["url"]
            for entry in entries_of(self.value, member)
            if isinstance(entry, Mapping)
            and isinstance(entry.get("url"), str)
            and (kind is None or entry.get("type") == kind)
        ]

    def registry(self) -> str:
        """The URL of the one Registry entry.

        Raises:
            ValueError: If ``package.yaml`` lists no table or two tables of
                the type ``Registry``.
        """
        urls = self.urls("tables", "Registry")
        if len(urls) != 1:
            many = "no table" if not urls else f"{len(urls)} tables"
            raise ValueError(f"{PACKAGE_FILE} lists {many} of the type Registry")
        return urls[0]

    def sources(self) -> _Sources:
        """The non-event rows of the valid manifests (each at its URL as
        ``package.yaml`` lists it) and of the MatchClaim and Parse
        tables (at their entries' URLs), and what could not be read: a
        missing or invalid manifest, a missing or unreadable table."""
        parts = []
        unread: set[str] = set()
        for url in self.urls("manifests"):
            path = package_path(url)
            if path is None or not (self.root / path).is_file():
                unread.update([path] if path is not None else [])
                continue
            manifest = loads((self.root / path).read_text(encoding="utf-8"))
            try:
                validate(manifest)
            except (SchemaValidationError, UnsupportedVersionError):
                unread.add(path)
                continue
            parts.append(non_event_rows_of(with_bare_ids(manifest), url))
        for kind in ("MatchClaim", "Parse"):
            for url in self.urls("tables", kind):
                path = package_path(url)
                if (
                    path is None
                    or not (self.root / path).exists()
                    or any(map(_is_lfs_pointer, table_files(self.root / path)))
                ):
                    unread.update([path] if path is not None else [])
                    continue
                try:
                    table = read_table(self.root / path, type=kind, columns=["id"])
                except TableError:
                    unread.add(path)
                    continue
                parts.append(table_non_event_rows(_strings(table, "id"), kind, url))
        rows = pa.concat_tables(parts) if parts else _NON_EVENT_ROW.empty_table()
        rows = rows.sort_by([("location", "ascending"), ("id", "ascending")])
        return _Sources(rows, frozenset(unread))

    def registry_file(self) -> tuple[Path, str]:
        """The registry, a file or a folder of parts: its path, and its path
        from the package root (a folder's ending in ``/``)."""
        url = self.registry()
        path = package_path(url)
        if path is None:
            raise ValueError(f"the registry '{url}' lies outside the package")
        return self.root / path, path


def _as_registry(table: pa.Table) -> pa.Table:
    """Non-event rows in the registry's columns and order, every other column null."""
    return pa.table(
        {
            field.name: (
                table.column(field.name).cast(field.type)
                if field.name in table.column_names
                else pa.nulls(len(table), field.type)
            )
            for field in REGISTRY_SCHEMA
        },
        schema=REGISTRY_SCHEMA,
    )


def non_event_rows(package_root: str | os.PathLike[str]) -> pa.Table:
    """The non-event rows of a package, as its manifests and tables give them.

    One row per element with an ID of each valid manifest ``package.yaml``
    lists (``kind`` the schema's name of the element, ``location`` the
    manifest's URL as ``package.yaml`` lists it, ``timeline_id`` the timeline
    holding a region or a flow-control element and the ``timeline`` of a
    named timestamp or an elision), one per row of each MatchClaim table and
    of the Parse table (``location`` the table entry's URL); built by
    :func:`~timetoshare.tables.package.non_event_rows_of` and
    :func:`~timetoshare.tables.package.table_non_event_rows`, as the package
    check builds them. Every other column is null. The rows are sorted by
    ``location``, then ``id``, by code point.

    Raises:
        FileNotFoundError: If ``package_root`` holds no ``package.yaml``.
    """
    return _as_registry(_Package.at(package_root).sources().rows)


# Writing the registry.


@dataclass(frozen=True)
class _Held:
    """A registry's rows as written, with each row's file (its path from the
    package root) and its row in that file."""

    table: pa.Table
    files: pa.Array
    rows: pa.Array


def _held_rows(path: Path, at: str) -> _Held | None:
    """The rows of a registry as written, a file or the parts of a folder
    (``at``, its path from the package root, ending in ``/``) read as one
    table, as :func:`~timetoshare.tables.read_table` reads it; ``None`` where
    nothing lies at ``path``.

    Raises:
        ValueError: If a file of the registry is a Git LFS pointer, its
            content not fetched.
        TableError: If the files cannot be read as one registry
            (``table_type``, ``column_type_mismatch``).
    """
    folder = at.endswith("/")
    if not (path.is_dir() if folder else path.is_file()):
        return None
    _fetched(path, at)
    files = table_files(path)
    schemas = [pq.read_schema(file) for file in files]
    read = _read(files, schemas, _table_type(files, schemas, "Registry"))
    names = pa.array(
        [f"{at}{file.name}" if folder else at for file in files], pa.string()
    )
    indices, rows = _origins(0, read.lengths)
    return _Held(read.table, names.take(indices), rows)


def _start_values(starts: pa.Array) -> pa.Array:
    """A double per ``start``, equal for equal values and ordered as they are
    wherever two doubles differ: a float's value, an int's or a fraction's
    quotient as a double; null where the cell holds none of them."""
    numerator = pc.cast(pc.struct_field(starts, "numerator"), pa.float64(), safe=False)
    denominator = pc.cast(
        pc.struct_field(starts, "denominator"), pa.float64(), safe=False
    )
    quotient = pc.divide(numerator, pc.coalesce(denominator, pa.scalar(1.0)))
    return pc.coalesce(pc.struct_field(starts, "value"), quotient)


def _is_number(kind: pa.DataType) -> bool:
    """Whether a column holds numbers: a struct of the members of a number,
    of their types, whatever their nullability."""
    return pa.types.is_struct(kind) and [
        (field.name, field.type) for field in kind
    ] == [(field.name, field.type) for field in NUMBER_TYPE]


_NO_RANKS = pa.table(
    {"row": pa.array([], pa.int64()), "rank": pa.array([], pa.int64())}
)


def _exact_ranks(events: pa.Table, order: pa.Table) -> pa.Table:
    """The rank of the exact value of each event row's ``start`` among the
    rows of its timeline whose double (:func:`_start_values`) is the same,
    for the rows where two distinct values share one; the other rows have
    none. Only those rows are read in Python."""
    starts = events.column("start").combine_chunks()
    members = pa.table(
        {
            "timeline": order["timeline"],
            "double": order["double"],
            "numerator": pc.struct_field(starts, "numerator"),
            "denominator": pc.struct_field(starts, "denominator"),
            "value": pc.struct_field(starts, "value"),
            "row": order["row"],
        }
    )
    keys = ["timeline", "double"]
    spellings = members.group_by(
        [*keys, "numerator", "denominator", "value"]
    ).aggregate([])
    shared = spellings.group_by(keys).aggregate([([], "count_all")])
    shared = shared.filter(pc.greater(shared["count_all"], 1)).select(keys)
    if not len(shared):
        return _NO_RANKS
    ambiguous = members.join(shared, keys=keys, join_type="inner").to_pylist()
    groups: dict[tuple[Any, Any], list[tuple[Fraction, int]]] = {}
    for member in ambiguous:
        value = (
            Fraction(member["value"])
            if member["value"] is not None
            else Fraction(member["numerator"], member["denominator"] or 1)
        )
        groups.setdefault((member["timeline"], member["double"]), []).append(
            (value, member["row"])
        )
    ranked_rows: list[int] = []
    ranks: list[int] = []
    for group in groups.values():
        values = sorted({value for value, _ in group})
        for value, row in group:
            ranked_rows.append(row)
            ranks.append(values.index(value))
    return pa.table(
        {"row": pa.array(ranked_rows, pa.int64()), "rank": pa.array(ranks, pa.int64())}
    )


def _event_order(events: pa.Table) -> pa.Array:
    """The order of event rows: by ``timeline_id`` (code point), the exact
    value of ``start``, then ``id``. A ``start`` column that is no number,
    which the registry's table check reports, takes no part, nor does a
    column of another type than strings."""
    numbers = _is_number(events.schema.field("start").type)
    starts = events.column("start").combine_chunks()
    order = pa.table(
        {
            "timeline": _strings(events, "timeline_id"),
            "double": _start_values(starts)
            if numbers
            else pa.nulls(len(events), pa.float64()),
            "id": _strings(events, "id"),
            "row": pa.array(range(len(events)), pa.int64()),
        }
    )
    ranks = _exact_ranks(events, order) if numbers else _NO_RANKS
    if len(ranks):
        order = order.join(ranks, keys="row", join_type="left outer")
    else:
        order = order.append_column("rank", pa.nulls(len(order), pa.int64()))
    order = order.set_column(
        order.schema.get_field_index("rank"),
        "rank",
        pc.fill_null(order["rank"], 0),
    )
    order = order.sort_by(
        [
            ("timeline", "ascending"),
            ("double", "ascending"),
            ("rank", "ascending"),
            ("id", "ascending"),
        ]
    )
    return order["row"].combine_chunks()


def _in_order(table: pa.Table) -> pa.Table:
    """A registry's rows in the order of the format: the non-event rows by
    ``location``, then ``id``; then the event rows (:func:`_event_order`)."""
    non_event = is_non_event(_strings(table, "kind"))
    non_events = table.filter(non_event).sort_by(
        [("location", "ascending"), ("id", "ascending")]
    )
    events = table.filter(pc.invert(non_event))
    events = events.take(_event_order(events))
    return pa.concat_tables([non_events, events])


_ROW_GROUP_SIZE = 65_536
"""The most rows a row group of a written registry holds, so that a reader
filtering by ID or timeline skips the row groups whose statistics exclude
them."""


def _sorting_columns(table: pa.Table) -> tuple[pq.SortingColumn, ...]:
    """The columns every row group of a registry in the order of the format
    is sorted by, as a Parquet file declares them: ``location``, ``id`` for
    non-event rows alone, ``timeline_id`` for event rows alone (their next
    key, the exact value of ``start``, is no column Parquet orders by), none
    for both, which no one column orders."""
    non_event = is_non_event(_strings(table, "kind"))
    if pc.all(non_event).as_py():
        order = [("location", "ascending"), ("id", "ascending")]
    elif not pc.any(non_event).as_py():
        order = [("timeline_id", "ascending")]
    else:
        return ()
    return pq.SortingColumn.from_ordering(table.schema, order)


def write_registry(rows: pa.Table, path: str | os.PathLike[str]) -> Path:
    """Write a registry file: every row, in the order of the format.

    The non-event rows come first, sorted by ``location``, then ``id``; then
    the event rows, sorted by ``timeline_id``, the exact value of ``start``
    (``2/4`` and ``1/2`` are one value), then ``id``; strings by code point,
    nulls last. Readers never rely on the order. Every value is written as
    given, a further column included; a column of the registry the table
    lacks is written null. The file states the type ``Registry`` and the
    format version in its metadata, beside the table's own, and is written
    under a name starting with ``.`` beside ``path``, then renamed over it.

    The file is written in row groups of at most 65,536 rows,
    zstd-compressed, with the statistics of every column and the page
    index, so that a reader filtering by ID or timeline reads only the row
    groups and pages that may hold them. It declares the columns its row
    groups are sorted by: ``location`` and ``id`` where it holds non-event
    rows alone, ``timeline_id`` where it holds event rows alone, none where
    it holds both, since no column orders the two runs together.

    Args:
        rows: The registry's rows, every one, non-event and event rows alike.
        path: The registry file.

    Returns:
        The path written.
    """
    target = Path(path)
    table = _in_order(_with_registry_columns(rows))
    metadata = {
        **(table.schema.metadata or {}),
        TYPE_METADATA_KEY.encode(): b"Registry",
        VERSION_METADATA_KEY.encode(): SCHEMA_VERSION.encode(),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}")
    try:
        pq.write_table(
            table.replace_schema_metadata(metadata),
            temporary,
            row_group_size=_ROW_GROUP_SIZE,
            compression="zstd",
            write_statistics=True,
            write_page_index=True,
            sorting_columns=_sorting_columns(table),
        )
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def _with_registry_columns(table: pa.Table) -> pa.Table:
    """A table with every column of the registry, those it lacks null, in the
    registry's order, then its further columns."""
    for field in REGISTRY_SCHEMA:
        if field.name not in table.column_names:
            table = table.append_column(field, pa.nulls(len(table), field.type))
    further = [name for name in table.column_names if name not in REGISTRY_SCHEMA.names]
    return table.select([*REGISTRY_SCHEMA.names, *further])


def _at_unread(table: pa.Table, unread: Iterable[str]) -> pa.Array:
    """Where a row's ``location`` resolves to a manifest or table that could
    not be read."""
    paths = _resolved_locations(_strings(table, "location"))
    gone = pa.array(sorted(unread), pa.string())
    return pc.fill_null(pc.is_in(paths, value_set=gone), False)


def write_non_event_rows(package_root: str | os.PathLike[str]) -> Path:
    """Rewrite the non-event rows inside the registry from the package's
    sources.

    The registry then holds the non-event rows of :func:`non_event_rows`,
    with the non-event rows it held at a manifest or table that could not
    be read, which cannot be rebuilt and are kept as they were; and every
    row it held that is no non-event row, each with its values unchanged,
    so that no event row is lost.

    A registry that is one file is written whole by :func:`write_registry`,
    in the order of the format; a missing file is written with the non-event
    rows alone. In a registry that is a folder of parts each row stays in
    the part holding it: a non-event row still derived is rewritten in that
    part (the first part holding it, in file-name order, where two do), one
    no longer derived is removed from it, and a new one goes into the first
    part in file-name order, where a fresh write would place it, since the
    non-event rows come first in the order of the format; event rows are
    never moved. Each part whose rows change is written whole by
    :func:`write_registry`, its own further columns kept; a part whose rows
    do not change is not written, its bytes unchanged.

    Returns:
        The path of the registry, a file or a folder.

    Raises:
        FileNotFoundError: If ``package_root`` holds no ``package.yaml``, or
            the registry is a folder that does not exist.
        ValueError: If ``package.yaml`` lists no table, or two tables, of the
            type ``Registry``, or the registry lies outside the package, or
            is a folder holding no part, or a file of it is a Git LFS
            pointer, or its parts cannot be read as one table
            (``TableError``), or a column of the registry's has another
            type than the format's, which no rewrite converts.
    """
    package = _Package.at(package_root)
    file, at = package.registry_file()
    if at.endswith("/") and not file.is_dir():
        raise FileNotFoundError(f"no folder lies at '{at}' in the package")
    if at.endswith("/") and not table_files(file):
        raise ValueError(
            f"the registry '{at}' is a folder holding no part to write the "
            "non-event rows into"
        )
    sources = package.sources()
    found = _held_rows(file, at)
    if found is not None:
        _refuse_other_column_types(found.table, at)
    if at.endswith("/") and found is not None:
        _write_parts(file, at, found, sources)
        return file
    parts = [_as_registry(sources.rows)]
    if found is not None:
        held = found.table.replace_schema_metadata(None)
        non_event = is_non_event(_strings(held, "kind"))
        non_events = held.filter(non_event)
        parts.append(non_events.filter(_at_unread(non_events, sources.unread)))
        parts.append(held.filter(pc.invert(non_event)))
    rows = pa.concat_tables(parts, promote_options="default")
    return write_registry(rows, file)


def _refuse_other_column_types(table: pa.Table, at: str) -> None:
    """Refuse a registry (``at``, its path from the package root) holding a
    column of the format's with another type, as its table check reports
    it (``schema_violation``); a column it lacks is written null.

    Raises:
        ValueError: Naming the first such column and both types.
    """
    for problem in _schema_problems(table.schema.empty_table(), REGISTRY_SCHEMA):
        if problem.column[0] in table.column_names:
            raise ValueError(
                f"the registry '{at}' cannot be rewritten: {problem.message}"
            )


_PART = "\x00part"
"""The column naming each row's part while the parts are rewritten; its NUL
keeps it apart from the further columns a registry may hold."""


def _row_keys(table: pa.Table) -> pa.Array:
    """A key per non-event row, its ``location`` resolved against the
    package root and its ``id``; null where either is."""
    return pc.binary_join_element_wise(
        _resolved_locations(_strings(table, "location")),
        _strings(table, "id"),
        pa.scalar("\x00"),
    )


def _placed(derived: pa.Table, held: pa.Table, first: str) -> pa.Table:
    """The derived non-event rows, each with the part of the first held row
    of its key (:func:`_row_keys`), in the parts' order, else ``first``."""
    keys = _row_keys(held)
    holding = pa.table({"key": keys, _PART: held[_PART]}).filter(pc.is_valid(keys))
    firsts = holding.group_by("key", use_threads=False).aggregate([(_PART, "first")])
    placing = pa.table(
        {"key": _row_keys(derived), "index": pa.array(range(len(derived)), pa.int64())}
    ).join(firsts, keys="key", join_type="left outer")
    placing = placing.sort_by("index")
    parts = pc.fill_null(placing[f"{_PART}_first"], first)
    return derived.take(placing["index"]).append_column(_PART, parts)


def _of_part(table: pa.Table, part: str) -> pa.Table:
    return table.filter(pc.equal(table[_PART], part)).drop_columns([_PART])


def _same_rows(before: pa.Table, after: pa.Table) -> bool:
    """Whether two runs of non-event rows hold the same rows, cell for cell,
    in the order of the format."""
    if len(before) != len(after):
        return False
    before = _in_order(before)
    try:
        after = _in_order(after).select(before.column_names).cast(before.schema)
    except (KeyError, pa.ArrowInvalid, pa.ArrowNotImplementedError):
        return False
    return before.equals(after)


def _write_parts(folder: Path, at: str, found: _Held, sources: _Sources) -> None:
    """Rewrite the non-event rows of a registry in parts, in the parts
    holding them (:func:`write_non_event_rows`)."""
    held = found.table.replace_schema_metadata(None).append_column(_PART, found.files)
    non_event = is_non_event(_strings(held, "kind"))
    non_events = held.filter(non_event)
    events = held.filter(pc.invert(non_event))
    kept = non_events.filter(_at_unread(non_events, sources.unread))
    files = table_files(folder)
    names = [f"{at}{file.name}" for file in files]
    placed = _placed(_as_registry(sources.rows), non_events, names[0])
    for file, name in zip(files, names, strict=True):
        before = _of_part(non_events, name)
        after = pa.concat_tables(
            [_of_part(kept, name), _of_part(placed, name)], promote_options="default"
        )
        if _same_rows(before, after):
            continue
        own = set(pq.read_schema(file).names) | set(REGISTRY_SCHEMA.names)
        rows = pa.concat_tables(
            [after, _of_part(events, name)], promote_options="default"
        )
        write_registry(rows.select([n for n in rows.column_names if n in own]), file)


def stale_non_event_rows(
    package_root: str | os.PathLike[str],
) -> list[PackageProblem]:
    """Where the registry's non-event rows disagree with the package's
    sources.

    The non-event rows of the registry, a file or every part of a folder,
    are compared with :func:`non_event_rows`
    by :func:`~timetoshare.tables.package.stale_problems`, the comparison the
    package check makes, so that this list is the package check's
    ``stale_non_event_row`` problems, each in the registry's file holding
    the row (its path from the package root) at its row there, a missing
    row at the registry's own path: rows matched by ``id`` and
    ``location`` resolved against the package root, ``kind`` and
    ``timeline_id`` compared, rows at a manifest or table that could not be
    read not compared. A missing registry lacks every row; a registry whose
    columns are not the registry's has none compared, its table check's to
    report.

    Raises:
        FileNotFoundError: If ``package_root`` holds no ``package.yaml``.
        ValueError: If ``package.yaml`` lists no table, or two tables, of the
            type ``Registry``, or the registry lies outside the package, or a
            file of it is a Git LFS pointer, or its parts cannot be read as
            one table (``TableError``).
    """
    package = _Package.at(package_root)
    file, at = package.registry_file()
    sources = package.sources()
    found = _held_rows(file, at)
    empty = REGISTRY_SCHEMA.empty_table()
    if found is None or _schema_problems(
        found.table.schema.empty_table(), REGISTRY_SCHEMA
    ):
        found = _Held(empty, pa.array([], pa.string()), pa.array([], pa.int64()))
    held = found.table
    rows = pc.indices_nonzero(is_non_event(_strings(held, "kind")))
    non_events = pa.table(
        {
            **{name: _strings(held, name).take(rows) for name in _NON_EVENT_ROW.names},
            "row": found.rows.take(rows),
            "file": found.files.take(rows),
        }
    )
    return stale_problems(non_events, sources.rows, at, sources.unread)


# Resolving.


def _same_struct(kind: pa.DataType, declared: pa.DataType) -> bool:
    """Whether a type is the struct ``declared`` is: its members by name
    and type, whatever their nullability."""
    return pa.types.is_struct(kind) and [
        (member.name, member.type) for member in kind
    ] == [(member.name, member.type) for member in declared]


def _filled_type(cell: Mapping[str, Any]) -> str | None:
    """The number type a number's filled members show: a ``value`` a float,
    a ``denominator`` a fraction, a ``numerator`` alone an int."""
    if cell["value"] is not None:
        return "float"
    if cell["denominator"] is not None:
        return "fraction"
    return "int" if cell["numerator"] is not None else None


def _number_json(cell: Mapping[str, Any], number_type: str | None) -> Any:
    """A number in the JSON form of ``number_type``, else of its filled
    members: a fraction ``[numerator, denominator]`` as written, an int
    its numerator, a float its value."""
    kind = number_type if number_type in NUMBER_MEMBERS else _filled_type(cell)
    if kind == "fraction":
        return [cell["numerator"], cell["denominator"]]
    if kind == "int":
        return cell["numerator"]
    return cell["value"] if kind == "float" else None


_OFFSET = re.compile(r"([+-]\d\d)(\d\d)$")
"""A UTC offset as Arrow writes it, ``+0100``, at the end of a time stamp."""


def _is_binary(kind: pa.DataType) -> bool:
    """Whether a type holds bytes: binary, large, fixed-size or a view."""
    return (
        pa.types.is_binary(kind)
        or pa.types.is_large_binary(kind)
        or pa.types.is_fixed_size_binary(kind)
        or pa.types.is_binary_view(kind)
    )


def _json_type(kind: pa.DataType) -> pa.DataType:
    """The type a column is cast to before its cells are read in JSON forms
    (:func:`_json_cell`): a time stamp, a date, a time and a decimal as
    Arrow's text of them, a duration as its integer count, a dictionary as
    its values, every member and item likewise; every other type as it is."""
    if pa.types.is_dictionary(kind):
        return _json_type(kind.value_type)
    if (
        pa.types.is_timestamp(kind)
        or pa.types.is_date(kind)
        or pa.types.is_time(kind)
        or pa.types.is_decimal(kind)
    ):
        return pa.string()
    if pa.types.is_duration(kind):
        return pa.int64()
    if pa.types.is_struct(kind):
        return pa.struct([member.with_type(_json_type(member.type)) for member in kind])
    if pa.types.is_map(kind):
        return pa.map_(
            kind.key_field.with_type(_json_type(kind.key_type)),
            kind.item_field.with_type(_json_type(kind.item_type)),
            kind.keys_sorted,
        )
    if pa.types.is_large_list(kind):
        return pa.large_list(kind.value_field.with_type(_json_type(kind.value_type)))
    if pa.types.is_fixed_size_list(kind):
        item = kind.value_field.with_type(_json_type(kind.value_type))
        return pa.list_(item, kind.list_size)
    if pa.types.is_list(kind):
        return pa.list_(kind.value_field.with_type(_json_type(kind.value_type)))
    return kind


def _json_cell(
    value: Any,
    kind: pa.DataType,
    number_type: str | None,
    at: str,
    *,
    numbers: bool = True,
) -> Any:
    """A cell of the Arrow type ``kind`` as a JSON value (``Resolution.content``),
    ``value`` read from the column cast to :func:`_json_type`.

    A time stamp is its ISO 8601 text, the date and time joined by ``T``,
    as many fractional digits as its unit holds (none for seconds, 3, 6
    or 9), and the time zone as the column states it: ``Z`` for the zone
    ``UTC``, for any other the UTC offset of the column's zone at that
    instant (``+01:00``), none for a time stamp without a zone; a date is ``YYYY-MM-DD``
    and a time ``HH:MM:SS`` with the same fractional digits; a duration is
    its integer count of the unit the column's type states; a decimal its
    exact decimal text, as Arrow writes it; binary data its base64 text
    (RFC 4648, padded); a map an array of ``[key, value]`` pairs in its
    order; a dictionary-encoded cell its value. Where
    ``numbers``, a number and a coordinate take their JSON forms; else
    they stay the objects of their members.

    Raises:
        ValueError: If the cell holds a value of a type JSON has no form
            for here, such as a union (``at`` names its column).
    """
    if value is None:
        return None
    if pa.types.is_dictionary(kind):
        return _json_cell(value, kind.value_type, number_type, at, numbers=numbers)
    if pa.types.is_timestamp(kind):
        text = value.replace(" ", "T", 1)
        return text if kind.tz is None else _OFFSET.sub(r"\1:\2", text)
    if _is_binary(kind):
        return base64.b64encode(value).decode("ascii")
    if numbers and _same_struct(kind, COORDINATE_TYPE):
        return {
            "unit": value["unit"],
            "number_type": value["number_type"],
            "value": _number_json(value, value["number_type"]),
        }
    if numbers and _same_struct(kind, NUMBER_TYPE):
        return _number_json(value, number_type)
    if pa.types.is_struct(kind):
        return {
            member.name: _json_cell(
                value[member.name], member.type, None, at, numbers=numbers
            )
            for member in kind
        }
    if pa.types.is_map(kind):
        return [
            [
                _json_cell(key, kind.key_type, None, at, numbers=numbers),
                _json_cell(item, kind.item_type, None, at, numbers=numbers),
            ]
            for key, item in value
        ]
    if (
        pa.types.is_list(kind)
        or pa.types.is_large_list(kind)
        or pa.types.is_fixed_size_list(kind)
    ):
        return [
            _json_cell(item, kind.value_type, None, at, numbers=numbers)
            for item in value
        ]
    if isinstance(value, (str, bool, int, float)):
        return value
    raise ValueError(f"the column '{at}' holds a value of the type {kind}, not JSON")


def _json_rows(
    table: pa.Table, *, registry: bool, numbers: bool = True
) -> list[dict[str, Any]]:
    """Each row of a table in JSON forms, every column; in a registry a
    number takes the row's ``number_type``. Where not ``numbers``, numbers
    and coordinates stay the objects of their members (``Resolution.row``)."""
    cast = table.cast(
        pa.schema([field.with_type(_json_type(field.type)) for field in table.schema])
    )
    rows = []
    for row in cast.to_pylist():
        number_type = row.get("number_type") if registry else None
        rows.append(
            {
                column.name: _json_cell(
                    row[column.name],
                    column.type,
                    number_type,
                    column.name,
                    numbers=numbers,
                )
                for column in table.schema
            }
        )
    return rows


def _fetched(path: Path, at: str) -> None:
    """Refuse a table, a file or a folder (``at``, its path from the package
    root), one of whose files is a Git LFS pointer, its content not fetched.

    Raises:
        ValueError: With the package check's ``lfs_pointer`` message.
        FileNotFoundError: If ``path`` is neither a file nor a folder.
    """
    folder = at if at.endswith("/") else f"{at}/"
    for file in table_files(path):
        if _is_lfs_pointer(file):
            name = f"{folder}{file.name}" if path.is_dir() else at
            raise ValueError(_LFS_POINTER_MESSAGE.format(name=name))


def _table_row(root: Path, location: str | None, kind: str, id: str) -> Any:
    """The row of the ID in JSON forms of the table at ``location`` of the
    type ``kind``, read with the filter of the ID pushed into the reader;
    ``None`` where the location leads to no table in the package or the
    table holds no row of the ID (of two rows, which the package check
    reports, the first).

    Raises:
        ValueError: If a file of the table is a Git LFS pointer.
    """
    path = None if location is None else package_path(location)
    if path is None or not (root / path).exists():
        return None
    _fetched(root / path, path)
    rows = _json_rows(read_table(root / path, type=kind, ids=[id]), registry=False)
    return rows[0] if rows else None


def _element(manifest: Any, kind: str, id: str) -> Any:
    """The mapping of the element of ``kind`` with the ID as the manifest
    (as read, IDs as written) holds it; the manifest itself for its own ID;
    ``None`` where it holds none."""
    for identifier, path in manifest_ids(with_bare_ids(manifest)):
        own = "Manifest" if path == ("id",) else _KIND_OF.get(str(path[-3]))
        if identifier == id and own == kind:
            return _at_path(manifest, path[:-1])
    return None


def _manifest_at(root: Path, location: str | None) -> Any:
    """The manifest at ``location`` as read, IDs as written; ``None`` where
    no file lies there."""
    path = None if location is None else package_path(location)
    if path is None or not (root / path).is_file():
        return None
    return loads((root / path).read_text(encoding="utf-8"))


def _content(
    root: Path,
    kind: str,
    location: str | None,
    id: str,
    registry: dict[str, Any] | None,
    manifest: Any = None,
) -> dict[str, Any]:
    """The content of a resolution (``Resolution.content``); an element's
    manifest is read at ``location`` unless given."""
    if kind in ELEMENT_KINDS:
        if manifest is None:
            manifest = _manifest_at(root, location)
        held = None if manifest is None else _element(manifest, kind, id)
        return {"registry": registry, "element": held}
    return {"registry": registry, "table": _table_row(root, location, kind, id)}


def _resolution(
    root: Path, row: dict[str, Any], cells: dict[str, Any], manifest: str | None
) -> Resolution:
    content = _content(root, row["kind"], row["location"], row["id"], cells)
    return Resolution(row["kind"], row["location"], manifest, row, content)


def _package_root_of(manifest: Path) -> tuple[Path, str]:
    """The root of the package a manifest file lies in, and the manifest's
    URL from it as ``package.yaml`` lists it: the nearest folder above it
    whose ``package.yaml`` lists it, else its own folder."""
    resolved = manifest.resolve()
    for folder in resolved.parents:
        if not (folder / PACKAGE_FILE).is_file():
            continue
        for url in _Package.at(folder).urls("manifests"):
            path = package_path(url)
            if path is not None and (folder / path).resolve() == resolved:
                return folder, url
    return resolved.parent, resolved.name


def _rows_with(root: Path, paths: Iterable[str], id: str) -> pa.Table:
    """The rows of the ID in each registry, a path from the root, read once
    each, the filter pushed into the reader.

    Raises:
        ValueError: If a file of a registry is a Git LFS pointer.
    """
    found = []
    for path in dict.fromkeys(paths):
        _fetched(root / path, path)
        found.append(read_table(root / path, type="Registry", ids=[id]))
    if not found:
        return REGISTRY_SCHEMA.empty_table()
    return pa.concat_tables(found, promote_options="default")


def _names_parse(root: Path, paths: Iterable[str], id: str, listed: pa.Array) -> bool:
    """Whether an event row of the ``listed`` timelines in one of the
    registries names the parse ``id``: the rows of those timelines read
    in their ``parse_id`` alone, the timeline filter pushed into the
    reader."""
    for path in dict.fromkeys(paths):
        rows = read_table(
            root / path,
            type="Registry",
            timelines=listed.to_pylist(),
            columns=["parse_id"],
        )
        if pc.any(pc.equal(_strings(rows, "parse_id"), id)).as_py():
            return True
    return False


def _through_package(root: Path, id: str) -> list[Resolution]:
    path = package_path(_Package.at(root).registry())
    rows = _rows_with(root, [] if path is None else [path], id)
    found = []
    for row, cells in zip(
        _json_rows(rows, registry=True, numbers=False),
        _json_rows(rows, registry=True),
        strict=True,
    ):
        own = row["location"] if row["kind"] in ELEMENT_KINDS else None
        found.append(_resolution(root, row, cells, own))
    return found


def _through_manifest(file: Path, id: str) -> list[Resolution]:
    root, location = _package_root_of(file)
    written = loads(file.read_text(encoding="utf-8"))
    manifest = with_bare_ids(written)
    at = package_path(location) or location
    resources = [
        resource
        for resource in entries_of(manifest, "resources")
        if isinstance(resource, Mapping)
    ]

    def paths(kind: str) -> list[str]:
        return [
            path
            for resource in resources
            if resource.get("type") == kind
            and (path := package_path(resource["url"], at)) is not None
        ]

    registries = paths("Registry")
    with_id = _rows_with(root, registries, id)
    resolved = _resolved_locations(_strings(with_id, "location"))
    kinds = _strings(with_id, "kind")
    found: list[Resolution] = []
    elements = non_event_rows_of(manifest, location)
    for element in elements.filter(pc.equal(elements["id"], id)).to_pylist():
        held = with_id.filter(
            pc.fill_null(
                pc.and_(pc.equal(resolved, at), pc.equal(kinds, element["kind"])), False
            )
        )
        row = _json_rows(held, registry=True, numbers=False)[0] if len(held) else None
        cells = _json_rows(held, registry=True)[0] if len(held) else None
        content = _content(root, element["kind"], location, id, cells, written)
        found.append(Resolution(element["kind"], location, location, row, content))
    listed = pa.array(
        sorted(
            {
                timeline
                for resource in resources
                if resource.get("type") == "Registry"
                for timeline in entries_of(resource, "timelines")
                if isinstance(timeline, str)
            }
        ),
        pa.string(),
    )
    event = pc.invert(is_non_event(kinds))
    events = pc.and_(
        event, pc.fill_null(pc.is_in(_strings(with_id, "timeline_id"), listed), False)
    )
    tables = pa.array(sorted(set(paths("MatchClaim"))), pa.string())
    claims = pc.and_(
        pc.equal(kinds, "MatchClaim"),
        pc.fill_null(pc.is_in(resolved, value_set=tables), False),
    )
    parse = pc.equal(kinds, "Parse")
    if pc.any(parse).as_py() and not _names_parse(root, registries, id, listed):
        parse = pc.and_(parse, pa.scalar(False))
    for mask in (events, claims, parse):
        rows = with_id.filter(pc.fill_null(mask, False))
        for row, cells in zip(
            _json_rows(rows, registry=True, numbers=False),
            _json_rows(rows, registry=True),
            strict=True,
        ):
            found.append(_resolution(root, row, cells, location))
    return found


def resolve(path: str | os.PathLike[str], id: str) -> list[Resolution]:
    """Every resolution of an ID, through a package or one of its manifests.

    Through a package root (a folder holding ``package.yaml``): every row of
    its registry with the ID, an element's with its manifest. Through a
    manifest file: the element of the manifest with the ID first (with its
    non-event row, or ``None`` without a registry or where the registry
    lacks it),
    then the rows of its Registry resources' registries that belong to it:
    an event row on a timeline those resources list, a MatchClaim row of a
    table its MatchClaim resources name, a Parse row one of its event
    rows names; each with the manifest. The ID is bare; a written ``#id``
    is read as the bare ID, one ``#`` stripped. Each registry is read with
    the filter of the ID pushed into the reader (``read_table(ids=...)``);
    a Parse row found through a manifest is checked against the
    ``parse_id`` of the event rows of the timelines listed, read with
    the timeline filter pushed in.

    Each resolution carries its ``content`` (:class:`Resolution`): the
    registry row in JSON forms and, for a manifest element, its mapping in
    its manifest, read from the manifest file (through a manifest: the file
    resolved through); else the row of the ID of the table its
    ``location`` names, resolved against the package root, read with the
    filter of the ID pushed into the reader.

    Returns:
        The resolutions; an empty list where nothing holds the ID.

    Raises:
        FileNotFoundError: If ``path`` is neither a package root nor a file.
        ValueError: If a package root's ``package.yaml`` lists no table, or
            two tables, of the type ``Registry``; if a file of a registry or
            of a table holding the ID's content is a Git LFS pointer, its
            content not fetched (the package check's ``lfs_pointer``
            message); if such a table cannot be read
            (:class:`~timetoshare.tables.TableError`) or holds a cell of a
            type with no JSON form here, such as a union.
    """
    bare = _bare(id)
    path = Path(path)
    if path.is_dir():
        return _through_package(path, bare)
    if not path.is_file():
        raise FileNotFoundError(f"no package or manifest lies at '{path}'")
    return _through_manifest(path, bare)
