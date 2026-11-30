"""The registry: its non-event rows, resolving an ID, writing it.

A registry is the table of the type ``Registry`` a manifest's resource
names, the one a package's ``package.yaml`` lists for all its manifests:
one Parquet file, or a folder whose Parquet files are its parts, read as
one table, one row per resolvable ID. An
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
:class:`RegistryWriter` writes a registry file in the order its rows are given,
:func:`write_registry` a table of them at once.
:func:`resolve` finds every row of an ID, through a package or through one
manifest, each with the content the manifests and tables hold about the ID.

A ``location`` is a URI reference resolved against the root: the package
root, the folder of ``package.yaml``, or, for a manifest standing alone,
which no ``package.yaml`` lists, the root of the manifest, the nearest
folder holding the manifest and every file and folder its table resources
name (:func:`package_root_of`).
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import os
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .._urls import PACKAGE_FILE, manifest_files, package_path
from ..ids import HASH, from_file_id, with_bare_ids
from ..serialization import dumps, loads
from ..validate import (
    SCHEMA_VERSION,
    SchemaValidationError,
    UnsupportedVersionError,
    validate,
)
from ..validation.diagnostics import entries_of, manifest_ids
from .checks import TableError, _dense, _firsts, _schema_problems, is_non_event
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
    _resolved_locations,
    _StaleRows,
    _strings,
    _table_schema,
    _table_type,
    _unified,
    is_table_resource,
    non_event_rows_of,
    read_table,
    table_files,
    table_non_event_rows,
)
from .package import (
    _batches as _table_batches,
)

__all__ = [
    "RegistryWriter",
    "Resolution",
    "non_event_rows",
    "package_root_of",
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
class _Table:
    """A MatchClaim or Parse table of a package, read: its files, the schema
    they are read in and its entry's URL."""

    files: list[Path]
    schema: pa.Schema
    kind: str
    url: str


@dataclass(frozen=True)
class _Sources:
    """The non-event rows a package's sources give: those of its manifests,
    held, and those of its MatchClaim and Parse tables, read batch by batch
    (:meth:`batches`); with the paths from the root of the manifests and
    tables listed that could not be read. For a manifest acted on alone,
    ``own`` is its path from the root, and ``manifests`` holds its rows
    and those of the MatchClaims of its MatchClaim resources, every row
    it gives."""

    manifests: pa.Table
    tables: tuple[_Table, ...]
    unread: frozenset[str]
    own: str | None = None

    def kept(self, rows: pa.Table) -> pa.Array:
        """Where a non-event row the registry holds is kept as it is, neither
        rebuilt nor compared: one at a manifest or table that could not be
        read; for a manifest alone, every row but its own, those at its
        location and those it gives (by ``location`` and ``id``)."""
        if self.own is None:
            return _at_unread(rows, self.unread)
        resolved = _resolved_locations(_strings(rows, "location"))
        at_own = pc.fill_null(pc.equal(resolved, self.own), False)
        given = pc.fill_null(
            pc.is_in(_row_keys(rows), value_set=_row_keys(self.manifests)), False
        )
        return pc.invert(pc.or_(at_own, given))

    @property
    def rows(self) -> pa.Table:
        """Every non-event row, as one table."""
        return pa.concat_tables(self.batches())

    def batches(self) -> Iterator[pa.Table]:
        """The non-event rows in their order, the manifests' first (always
        one table, perhaps empty), then each table's, batch by batch."""
        yield self.manifests
        for table in self.tables:
            for batch in _table_batches(table.files, table.schema, ["id"]):
                ids = _strings(pa.Table.from_batches([batch]), "id")
                yield table_non_event_rows(ids, table.kind, table.url)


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
        parts = [_NON_EVENT_ROW.empty_table()]
        tables = []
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
                if path is None or not (self.root / path).exists():
                    unread.update([path] if path is not None else [])
                    continue
                files = table_files(self.root / path)
                if any(map(_is_lfs_pointer, files)):
                    unread.add(path)
                    continue
                schemas = [pq.read_schema(file) for file in files]
                try:
                    schema = _table_schema(
                        files, schemas, _table_type(files, schemas, kind)
                    )
                except TableError:
                    unread.add(path)
                    continue
                if "id" in schema.names and files:
                    tables.append(_Table(files, schema, kind, url))
        return _Sources(pa.concat_tables(parts), tuple(tables), frozenset(unread))

    def registry_file(self) -> tuple[Path, str]:
        """The registry, a file or a folder of parts: its path, and its path
        from the package root (a folder's ending in ``/``)."""
        url = self.registry()
        path = package_path(url)
        if path is None:
            raise ValueError(f"the registry '{url}' lies outside the package")
        return self.root / path, path


@dataclass(frozen=True)
class _Lone:
    """A manifest acted on alone: its root and its path from it
    (:func:`package_root_of`), and its value, IDs bare."""

    root: Path
    location: str
    value: Mapping[str, Any]

    @classmethod
    def at(cls, file: str | os.PathLike[str]) -> _Lone:
        """The manifest at ``file``.

        Raises:
            ValueError: If the file is no valid manifest.
        """
        root, location = package_root_of(file)
        value = loads(Path(file).read_text(encoding="utf-8"))
        try:
            validate(value)
        except (SchemaValidationError, UnsupportedVersionError) as error:
            raise ValueError(f"'{location}' is no valid manifest: {error}") from error
        return cls(root, location, with_bare_ids(value))

    def resources(self, kind: str) -> list[tuple[str, list[str]]]:
        """The path from the root of each table resource of ``kind``, with
        the timelines it lists; ``None`` for a URL leading outside."""
        found = []
        for resource in entries_of(self.value, "resources"):
            if resource["type"] != kind or not is_table_resource(resource):
                continue
            path = package_path(resource["url"], self.location)
            found.append((path, list(resource["timelines"])))
        return found

    def registry_file(self) -> tuple[Path, str]:
        """The registry the manifest's one Registry resource names: its path,
        and its path from the root.

        Raises:
            ValueError: If the manifest names no resource, or several, of the
                type ``Registry``, or the registry lies outside the root.
        """
        found = self.resources("Registry")
        if len(found) != 1:
            many = "no resource" if not found else f"{len(found)} resources"
            raise ValueError(
                f"the manifest '{self.location}' names {many} of the type Registry"
            )
        path = found[0][0]
        if path is None:
            raise ValueError(
                f"the registry of the manifest '{self.location}' is no file or "
                "folder under its root"
            )
        return self.root / path, path

    def sources(self) -> _Sources:
        """The non-event rows the manifest gives: its elements', at its
        location, then those of the MatchClaims of each MatchClaim resource
        that belong to it (:func:`~timetoshare.tables.read_table` with the
        timelines the resource lists), at the table's path from the root. A
        table that is missing, holds a Git LFS pointer or cannot be read
        gives none."""
        parts = [non_event_rows_of(self.value, self.location)]
        for path, timelines in self.resources("MatchClaim"):
            if path is None or not (self.root / path).exists():
                continue
            files = table_files(self.root / path)
            if any(map(_is_lfs_pointer, files)):
                continue
            try:
                ids = read_table(
                    self.root / path,
                    timelines=timelines,
                    columns=["id"],
                    type="MatchClaim",
                )
            except TableError:
                continue
            if "id" in ids.column_names:
                ids = _strings(ids, "id")
                parts.append(table_non_event_rows(ids, "MatchClaim", path))
        rows = pa.concat_tables(parts)
        own = package_path(self.location) or self.location
        return _Sources(rows, (), frozenset(), own)


def _source_of(path: str | os.PathLike[str]) -> _Package | _Lone:
    """A package root (a folder holding ``package.yaml``), or a manifest file
    acted on alone.

    Raises:
        FileNotFoundError: If ``path`` is a folder holding no
            ``package.yaml``, or neither a folder nor a file.
    """
    path = Path(path)
    if path.is_file():
        return _Lone.at(path)
    if not path.is_dir():
        raise FileNotFoundError(f"no package or manifest lies at '{path}'")
    return _Package.at(path)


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


def non_event_rows(path: str | os.PathLike[str]) -> pa.Table:
    """The non-event rows of a package, as its manifests and tables give them,
    or those a manifest gives alone.

    One row per element with an ID of each valid manifest ``package.yaml``
    lists (``kind`` the schema's name of the element, ``location`` the
    manifest's URL as ``package.yaml`` lists it, ``timeline_id`` the timeline
    holding a region or a flow-control element and the ``timeline`` of a
    named timestamp or an elision), one per row of each MatchClaim table and
    of the Parse table (``location`` the table entry's URL); built by
    :func:`~timetoshare.tables.package.non_event_rows_of` and
    :func:`~timetoshare.tables.package.table_non_event_rows`, as the package
    check builds them. Every other column is null. Given a manifest file,
    the rows it gives alone: its elements', at its path from its root
    (:func:`package_root_of`), then those of the MatchClaims belonging to it
    in the tables its MatchClaim resources name, at each table's path from
    the root; no Parse rows, since only a ``package.yaml`` lists the Parse
    table.

    Args:
        path: A folder holding ``package.yaml``, or a manifest file.

    Raises:
        FileNotFoundError: If ``path`` is a folder holding no
            ``package.yaml``, or neither a folder nor a file.
        ValueError: If a manifest file is no valid manifest.
    """
    return _as_registry(_source_of(path).sources().rows)


# Writing the registry.


def _held_non_events(path: Path, at: str) -> pa.Table:
    """The non-event rows of a registry as written, a file or the parts of a
    folder (``at``, its path from the package root, ending in ``/``), in the
    columns of :func:`~timetoshare.tables.package.non_event_rows_of`, with
    each row's ``row`` in its file and the ``file`` holding it (its path from
    the package root). The registry is read batch by batch, only those
    columns; none where nothing lies at ``path`` or its columns are not the
    registry's, which its table check reports.

    Raises:
        ValueError: If a file of the registry is a Git LFS pointer, its
            content not fetched.
        TableError: If the files cannot be read as one registry
            (``table_type``, ``column_type_mismatch``).
    """
    parts = [
        _NON_EVENT_ROW.empty_table()
        .append_column("row", pa.array([], pa.int64()))
        .append_column("file", pa.array([], pa.string()))
    ]
    folder = at.endswith("/")
    if not (path.is_dir() if folder else path.is_file()):
        return parts[0]
    _fetched(path, at)
    files = table_files(path)
    schemas = [pq.read_schema(file) for file in files]
    schema = _table_schema(files, schemas, _table_type(files, schemas, "Registry"))
    if _schema_problems(schema.empty_table(), REGISTRY_SCHEMA):
        return parts[0]
    for file in files:
        held_at = f"{at}{file.name}" if folder else at
        offset = 0
        for batch in _table_batches([file], schema, _NON_EVENT_ROW.names):
            rows = pa.Table.from_batches([batch])
            kept = pc.indices_nonzero(is_non_event(_strings(rows, "kind")))
            parts.append(
                pa.table(
                    {
                        **{
                            name: _strings(rows, name).take(kept)
                            for name in _NON_EVENT_ROW.names
                        },
                        "row": pc.add(kept.cast(pa.int64()), offset),
                        "file": pa.repeat(pa.scalar(held_at), len(kept)),
                    }
                )
            )
            offset += len(rows)
    return pa.concat_tables(parts)


_ROW_GROUP_SIZE = 65_536
"""The most rows a row group of a written registry holds, so that a reader
filtering by ID or timeline skips the row groups whose statistics exclude
them."""


class RegistryWriter:
    """Write a registry file row by row, in the order the rows are given.

    Each :meth:`write` appends its rows. A column of the registry the rows
    lack is written null; the registry's columns come first, in its order,
    then any further column, every value as given. The first write fixes
    the file's columns: a later one whose rows, so completed, have another
    schema is refused. Rows are buffered into row groups of at most 65,536
    rows, zstd-compressed, with the statistics of every column and the page
    index, so that a reader filtering by ID or timeline reads only the row
    groups and pages that may hold them; no sorting columns are declared,
    since the rows keep the order they were given in and readers never rely
    on it. The file states the type ``Registry`` and the format version in
    its metadata, beside the first rows' own.

    The file is written under a name starting with ``.`` beside ``path`` and
    renamed over it by :meth:`close`. As a context manager the writer closes
    on success and removes the unfinished file on an error.

    Args:
        path: The registry file.
    """

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._target = Path(path)
        self._temporary = self._target.with_name(f".{self._target.name}")
        self._sink: pa.NativeFile | None = None
        self._writer: pq.ParquetWriter | None = None
        self._schema: pa.Schema | None = None
        self._buffer: list[pa.Table] = []
        self._buffered = 0
        self._written = 0
        self._closed = False

    def __enter__(self) -> RegistryWriter:
        return self

    def __exit__(self, kind: type[BaseException] | None, *_: object) -> None:
        if kind is None:
            self.close()
        else:
            self._discard()

    @property
    def bytes_written(self) -> int:
        """The bytes of the file written so far: those handed to the file
        while it is open (a row group's last pages may still be held), the
        whole file's after :meth:`close`."""
        if self._sink is not None and not self._sink.closed:
            return self._sink.tell()
        return self._written

    def write(self, rows: pa.Table | pa.RecordBatch) -> None:
        """Append rows, in their order.

        Raises:
            ValueError: If the writer is closed, or the rows, completed with
                the registry's columns, have another schema than the first
                rows written.
        """
        if self._closed:
            raise ValueError(f"the registry writer of '{self._target}' is closed")
        table = rows if isinstance(rows, pa.Table) else pa.Table.from_batches([rows])
        table = _with_registry_columns(table)
        if self._writer is None:
            self._open(table.schema)
        assert self._schema is not None
        if not table.schema.equals(self._schema, check_metadata=False):
            raise ValueError(
                f"rows of another schema than the first rows of '{self._target}': "
                f"{table.schema.remove_metadata()} is not "
                f"{self._schema.remove_metadata()}"
            )
        if not len(table):
            return
        self._buffer.append(table.replace_schema_metadata(self._schema.metadata))
        self._buffered += len(table)
        if self._buffered >= _ROW_GROUP_SIZE:
            self._flush(whole_groups=True)

    def close(self) -> Path:
        """Finish the file and rename it over ``path``.

        Returns:
            The path written.
        """
        if self._closed:
            return self._target
        try:
            if self._writer is None:
                self._open(REGISTRY_SCHEMA)
            self._flush(whole_groups=False)
            assert self._writer is not None and self._sink is not None
            self._writer.close()
            self._written = self._sink.tell()
            self._sink.close()
            os.replace(self._temporary, self._target)
        except BaseException:
            self._discard()
            raise
        self._closed = True
        return self._target

    def _open(self, schema: pa.Schema) -> None:
        self._schema = schema.with_metadata(
            {
                **(schema.metadata or {}),
                TYPE_METADATA_KEY.encode(): b"Registry",
                VERSION_METADATA_KEY.encode(): SCHEMA_VERSION.encode(),
            }
        )
        self._target.parent.mkdir(parents=True, exist_ok=True)
        self._sink = pa.OSFile(str(self._temporary), "wb")
        self._writer = pq.ParquetWriter(
            self._sink,
            self._schema,
            compression="zstd",
            write_statistics=True,
            write_page_index=True,
        )

    def _flush(self, whole_groups: bool) -> None:
        """Write the buffered rows as row groups of 65,536 rows; with
        ``whole_groups`` keep the rows short of one, else write them too."""
        if not self._buffered:
            return
        assert self._writer is not None
        table = pa.concat_tables(self._buffer)
        size = (
            self._buffered - self._buffered % _ROW_GROUP_SIZE
            if whole_groups
            else self._buffered
        )
        self._writer.write_table(table.slice(0, size), row_group_size=_ROW_GROUP_SIZE)
        rest = table.slice(size)
        self._buffer = [rest] if len(rest) else []
        self._buffered = len(rest)

    def _discard(self) -> None:
        """Abandon the file: close what is open and remove the unfinished file."""
        self._closed = True
        self._buffer, self._buffered = [], 0
        try:
            if self._writer is not None:
                self._writer.close()
        except Exception:  # noqa: BLE001 - the file is removed below either way
            pass
        finally:
            if self._sink is not None and not self._sink.closed:
                self._sink.close()
            self._temporary.unlink(missing_ok=True)


def write_registry(rows: pa.Table, path: str | os.PathLike[str]) -> Path:
    """Write a registry file: every row, in the order given.

    Every value is written as given, a further column included; a column of
    the registry the table lacks is written null. The file is written as
    :class:`RegistryWriter` writes it: row groups of at most 65,536 rows,
    zstd, statistics and the page index, the type ``Registry`` and the
    format version in its metadata, beside the table's own, under a name
    starting with ``.`` beside ``path``, then renamed over it.

    Args:
        rows: The registry's rows, every one, non-event and event rows alike.
        path: The registry file.

    Returns:
        The path written.
    """
    with RegistryWriter(path) as writer:
        writer.write(rows)
    return Path(path)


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


def write_non_event_rows(
    path: str | os.PathLike[str], *, max_bytes: int | None = None
) -> Path:
    """Rewrite the non-event rows inside the registry from the package's
    sources, or those of one manifest alone.

    The registry then holds the non-event rows of :func:`non_event_rows`,
    with the non-event rows it held at a manifest or table that could not
    be read, which cannot be rebuilt and are kept as they were; and every
    row it held that is no non-event row, each with its values unchanged,
    so that no event row is lost.

    The registry, the MatchClaim tables and the Parse table are read batch
    by batch and the registry written through :class:`RegistryWriter`, so no
    more than a batch of their rows is held at once; a registry in parts
    also holds the key (``location`` and ``id``) of each of its non-event
    rows while it places the derived ones. A registry that is one file is
    written anew: the rebuilt non-event rows first, then every row it held
    and keeps, in its order, its further columns kept; a missing file is
    written with the non-event rows alone. In a registry that is a folder of
    parts each row stays in the part holding it: a non-event row still
    derived is rewritten in that part (the first part holding it, in
    file-name order, where two do), one no longer derived is removed from
    it, and a new one goes into the first part in file-name order; event
    rows are never moved. Each part whose non-event rows change is written
    anew, those rows first, then its event rows in their order, its own
    further columns kept; a part whose rows do not change is not written,
    its bytes unchanged.

    With ``max_bytes``, a part written anew is rolled over into further
    parts as it is written: once the bytes written to it
    (:attr:`RegistryWriter.bytes_written`) reach ``max_bytes`` after a row
    group of 65,536 rows is flushed, its next rows go into a new part. The
    part keeps its name, so that the first part (``part_0000000000000`` in
    a folder whose parts are named so) goes on taking every new non-event
    row; each further part is named from its content: ``part_``, then the
    first 13 characters of the SHA-256 digest of the finished file's bytes
    written in base 36 (``0-9a-z``, the digest read as a big-endian integer
    and left-padded with ``0`` to 50 digits), then ``.parquet``, the name
    given when the file is closed. A part may thus exceed ``max_bytes`` by
    at most one row group and its footer. Every part is written under a
    name starting with ``.`` and renamed into place once all its rows are
    written. A registry that is one file is written whole whatever
    ``max_bytes``.

    Given a manifest file, the registry is the one its Registry resource
    names, and only the manifest's own non-event rows are rebuilt: those
    at its location and those it gives (:func:`non_event_rows`); every
    other row is kept as it is, as are the rows at a manifest or table that
    could not be read, so that the rows of other manifests sharing the
    registry stay untouched. The rows keep their held order: a row the
    manifest gives takes the place of the first held row of its key, in
    the parts' order, its other own rows are removed, and a row no held row
    has goes after the rows of the file, or of the first part. A file or
    part whose rows do not change is not written, so that its bytes stay as
    they are.

    Args:
        path: The folder holding ``package.yaml``, or a manifest file.
        max_bytes: The bytes after which a part written anew rolls over
            into a further part; ``None`` writes each part whole.

    Returns:
        The path of the registry, a file or a folder.

    Raises:
        FileNotFoundError: If ``path`` is a folder holding no
            ``package.yaml``, or neither a folder nor a file, or the
            registry is a folder that does not exist.
        ValueError: If ``package.yaml`` lists no table, or two tables, of the
            type ``Registry``, or a manifest file is no valid manifest or
            names no resource, or several, of that type, or the registry
            lies outside the package, or
            is a folder holding no part, or a file of it is a Git LFS
            pointer, or its parts cannot be read as one table
            (``TableError``), or a column of the registry's has another
            type than the format's, which no rewrite converts, or
            ``max_bytes`` is not positive, or a part named from its content
            would replace a part already there.
    """
    if max_bytes is not None and max_bytes <= 0:
        raise ValueError(f"max_bytes must be positive, not {max_bytes}")
    package = _source_of(path)
    file, at = package.registry_file()
    folder = at.endswith("/")
    if folder and not file.is_dir():
        raise FileNotFoundError(f"no folder lies at '{at}' in the package")
    if folder and not table_files(file):
        raise ValueError(
            f"the registry '{at}' is a folder holding no part to write the "
            "non-event rows into"
        )
    sources = package.sources()
    held = _held_schema(file, at)
    if sources.own is not None and (folder or held is not None):
        _write_alone(file, folder, sources, max_bytes)
        return file
    if folder:
        _write_parts(file, sources, max_bytes)
        return file
    schema = REGISTRY_SCHEMA if held is None else _with_registry_fields(held)
    with RegistryWriter(file) as writer:
        for rows in sources.batches():
            writer.write(_aligned(_as_registry(rows), schema))
        if held is not None:
            for rows in _batches(file):
                non_event = is_non_event(_strings(rows, "kind"))
                kept = pc.or_(pc.invert(non_event), sources.kept(rows))
                writer.write(_aligned(rows.filter(kept), schema))
    return file


def _held_schema(path: Path, at: str) -> pa.Schema | None:
    """The schema a registry, a file or the parts of a folder (``at``, its
    path from the package root), is read as one table in, as
    :func:`~timetoshare.tables.read_table` reads it; ``None`` where nothing
    lies at ``path``. Only the files' footers are read.

    Raises:
        ValueError: If a file of the registry is a Git LFS pointer, its
            content not fetched, or a column of the format's has another
            type (:func:`_refuse_other_column_types`).
        TableError: If the files cannot be read as one registry
            (``table_type``, ``column_type_mismatch``).
    """
    if not (path.is_dir() if at.endswith("/") else path.is_file()):
        return None
    _fetched(path, at)
    files = table_files(path)
    schemas = [pq.read_schema(file) for file in files]
    _table_type(files, schemas, "Registry")
    schema = _unified(files, schemas).remove_metadata()
    _refuse_other_column_types(schema, at)
    return schema


def _with_registry_fields(schema: pa.Schema) -> pa.Schema:
    """A schema with every column of the registry, those it lacks of the
    format's type, in the registry's order, then its further columns."""
    return _with_registry_columns(schema.empty_table()).schema


def _aligned(table: pa.Table, schema: pa.Schema) -> pa.Table:
    """A table in the columns of ``schema``: each column it holds cast to the
    column's type (its own, for a file's rows), each it lacks null."""
    return pa.table(
        [
            table.column(field.name).cast(field.type)
            if field.name in table.column_names
            else pa.nulls(len(table), field.type)
            for field in schema
        ],
        schema=schema,
    )


def _batches(file: Path) -> Iterator[pa.Table]:
    """The rows of a Parquet file, batch by batch, in its order."""
    with pq.ParquetFile(file) as reader:
        for batch in reader.iter_batches(batch_size=_ROW_GROUP_SIZE):
            yield pa.Table.from_batches([batch])


def _non_event_batches(
    file: Path, columns: Sequence[str] | None = None
) -> Iterator[pa.Table]:
    """The non-event rows of a Parquet file, batch by batch, in its order:
    every column, or only those of ``columns`` it holds (``kind`` among
    them)."""
    names = pq.read_schema(file).names
    read = None if columns is None else [name for name in columns if name in names]
    with pq.ParquetFile(file) as reader:
        for batch in reader.iter_batches(batch_size=_ROW_GROUP_SIZE, columns=read):
            rows = pa.Table.from_batches([batch]).replace_schema_metadata(None)
            yield rows.filter(is_non_event(_strings(rows, "kind")))


class _PartRows:
    """The non-event rows of a part, every column, taken run by run in its
    order; a batch of them held at a time."""

    def __init__(self, file: Path) -> None:
        self._rows = pq.read_schema(file).remove_metadata().empty_table()
        self._batches = _non_event_batches(file)

    def take(self, count: int) -> pa.Table:
        """The next ``count`` rows, fewer where the part ends."""
        while len(self._rows) < count:
            rows = next(self._batches, None)
            if rows is None:
                break
            self._rows = pa.concat_tables([self._rows, rows])
        taken, self._rows = self._rows.slice(0, count), self._rows.slice(count)
        return taken


def _refuse_other_column_types(schema: pa.Schema, at: str) -> None:
    """Refuse a registry (``at``, its path from the package root) holding a
    column of the format's with another type, as its table check reports
    it (``schema_violation``); a column it lacks is written null.

    Raises:
        ValueError: Naming the first such column and both types.
    """
    for problem in _schema_problems(schema.empty_table(), REGISTRY_SCHEMA):
        if problem.column[0] in schema.names:
            raise ValueError(
                f"the registry '{at}' cannot be rewritten: {problem.message}"
            )


def _row_keys(table: pa.Table) -> pa.Array:
    """A key per non-event row, its ``location`` resolved against the
    package root and its ``id``; null where either is."""
    return pc.binary_join_element_wise(
        _resolved_locations(_strings(table, "location")),
        _strings(table, "id"),
        pa.scalar("\x00"),
    )


def _same_rows(before: pa.Table, after: pa.Table) -> bool:
    """Whether a run of a part's non-event rows and the run of rows written
    in their place hold the same rows in the same order, cell for cell,
    ``after`` read in the columns of ``before``, a column it lacks null. A
    rewrite writes its rows in an order that depends only on the package's
    sources, so that an unchanged part compares equal; rows merely in
    another order cost one rewrite."""
    if len(before) != len(after):
        return False
    try:
        after = _aligned(after, before.schema)
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
        return False
    return before.equals(after)


@dataclass
class _PartState:
    """What the rewrite knows of a part's non-event rows: how many it holds,
    how many lie at a manifest or table that could not be read, whether
    those come first, and how many derived rows go into it."""

    rows: int = 0
    unread: int = 0
    unread_first: bool = True
    derived: int = 0
    differs: bool = False


def _count(mask: pa.Array) -> int:
    """How many rows a mask without nulls flags."""
    return pc.sum(mask.cast(pa.int64())).as_py() or 0


class _Placing:
    """The part of each derived non-event row: that of the first held row of
    its key (:func:`_row_keys`), in the parts' order, else the first part.
    Only the held rows' keys are held, each with its part."""

    def __init__(
        self, files: Sequence[Path], kept: Callable[[pa.Table], pa.Array]
    ) -> None:
        keys = [pa.array([], pa.string())]
        parts = [pa.array([], pa.int64())]
        self.states = [_PartState() for _ in files]
        for index, file in enumerate(files):
            state = self.states[index]
            for rows in _non_event_batches(file, ("kind", "location", "id")):
                key = _row_keys(rows)
                valid = pc.is_valid(key)
                keys.append(key.filter(valid))
                parts.append(pa.repeat(pa.scalar(index, pa.int64()), _count(valid)))
                at = kept(rows)
                others = pc.cumulative_sum(pc.invert(at).cast(pa.int64()))
                before = pc.add(others, state.rows - state.unread)
                if pc.any(pc.and_(at, pc.greater(before, 0))).as_py():
                    state.unread_first = False
                state.rows += len(rows)
                state.unread += _count(at)
        held = pa.concat_arrays(keys)
        firsts = _firsts(_dense(held))
        self._keys = held.take(firsts)
        self._parts = pa.concat_arrays(parts).take(firsts)

    def parts(self, derived: pa.Table) -> pa.Array:
        """The part of each derived row, by its index."""
        found = pc.index_in(_row_keys(derived), value_set=self._keys)
        return pc.fill_null(self._parts.take(found), 0)


_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def _content_name(file: Path) -> str:
    """The name of a part from its bytes: ``part_``, the first 13 base-36
    digits of the SHA-256 digest of the file (a big-endian integer, 50
    digits left-padded with ``0``), ``.parquet``."""
    with file.open("rb") as handle:
        value = int.from_bytes(hashlib.file_digest(handle, "sha256").digest(), "big")
    digits = []
    for _ in range(50):
        value, digit = divmod(value, 36)
        digits.append(_BASE36[digit])
    return f"part_{''.join(reversed(digits))[:13]}.parquet"


class _RollingPart:
    """Write a part of a registry folder through :class:`RegistryWriter`,
    rolling over into further parts once ``max_bytes`` are written
    (:func:`write_non_event_rows`).

    Rows are handed to the open writer no further than the end of its
    current row group, so that its bytes are measured after each flushed
    row group. Every file is written under a name starting with ``.``; on
    success the first is renamed to the part's own name, the others to
    their content's names (:func:`_content_name`); on an error every file
    written is removed.
    """

    def __init__(self, part: Path, max_bytes: int | None) -> None:
        self._part = part
        self._max = max_bytes
        self._writer: RegistryWriter | None = None
        self._rows = 0
        self._closed: list[Path] = []

    def __enter__(self) -> _RollingPart:
        return self

    def __exit__(self, kind: type[BaseException] | None, *_: object) -> None:
        if kind is None:
            self._finish()
        else:
            self._abandon()

    def write(self, rows: pa.Table) -> None:
        while len(rows) or self._writer is None:
            if self._writer is None:
                hidden = f".rolling-{len(self._closed)}-{self._part.name}"
                self._writer = RegistryWriter(self._part.with_name(hidden))
                self._rows = 0
            room = (
                len(rows)
                if self._max is None
                else _ROW_GROUP_SIZE - self._rows % _ROW_GROUP_SIZE
            )
            head, rows = rows.slice(0, room), rows.slice(room)
            self._writer.write(head)
            self._rows += len(head)
            if (
                self._max is not None
                and len(head)
                and self._rows % _ROW_GROUP_SIZE == 0
                and self._writer.bytes_written >= self._max
            ):
                self._closed.append(self._writer.close())
                self._writer = None

    def _finish(self) -> None:
        try:
            if self._writer is not None and (self._rows or not self._closed):
                self._closed.append(self._writer.close())
            elif self._writer is not None:
                self._writer._discard()
            first, *further = self._closed
            named = [(file, file.with_name(_content_name(file))) for file in further]
            for _, target in named:
                if target.exists():
                    raise ValueError(
                        f"a part named '{target.name}' from its content "
                        "already lies in the registry folder"
                    )
            for file, target in named:
                os.replace(file, target)
            os.replace(first, self._part)
        except BaseException:
            self._abandon()
            raise

    def _abandon(self) -> None:
        if self._writer is not None:
            self._writer._discard()
        for file in self._closed:
            file.unlink(missing_ok=True)


def _write_parts(folder: Path, sources: _Sources, max_bytes: int | None) -> None:
    """Rewrite the non-event rows of a registry in parts, in the parts
    holding them (:func:`write_non_event_rows`).

    The parts' non-event rows and the derived rows are read batch by batch:
    once to place each derived row and find the parts it changes, once more
    for each part written. Only the held rows' keys with their parts are
    held, and a batch of rows of each part compared or written."""
    files = table_files(folder)
    placing = _Placing(files, sources.kept)
    states = placing.states
    readers: dict[int, _PartRows] = {}
    for rows in sources.batches():
        rows = _as_registry(rows)
        parts = placing.parts(rows)
        for index in pc.unique(parts).to_pylist():
            state = states[index]
            mine = rows.filter(pc.equal(parts, index))
            state.derived += len(mine)
            if state.differs or not state.unread_first:
                continue
            if index not in readers:
                readers[index] = _PartRows(files[index])
                readers[index].take(state.unread)
            if not _same_rows(readers[index].take(len(mine)), mine):
                state.differs = True
    readers.clear()
    for index, (file, state) in enumerate(zip(files, states, strict=True)):
        if (
            state.unread_first
            and not state.differs
            and state.rows == state.unread + state.derived
        ):
            continue
        schema = _with_registry_fields(pq.read_schema(file).remove_metadata())
        with _RollingPart(file, max_bytes) as writer:
            for rows in _non_event_batches(file):
                writer.write(_aligned(rows.filter(sources.kept(rows)), schema))
            for rows in sources.batches():
                rows = _as_registry(rows)
                writer.write(
                    _aligned(rows.filter(pc.equal(placing.parts(rows), index)), schema)
                )
            for rows in _batches(file):
                events = pc.invert(is_non_event(_strings(rows, "kind")))
                writer.write(_aligned(rows.filter(events), schema))


class _InPlace:
    """The rows of a registry rewritten for a manifest alone, in their held
    order (:func:`write_non_event_rows`): each row the manifest gives in
    place of the first held row of its key (:func:`_row_keys`), its other
    own rows removed, every other row kept where it is. The rows it gives,
    which a manifest's are few, are held, with which of them took a place
    so far."""

    def __init__(self, sources: _Sources) -> None:
        self._sources = sources
        self._given = _as_registry(sources.manifests)
        self._keys = _row_keys(self._given)
        self._placed = [False] * len(self._given)

    def rows(self, held: pa.Table, schema: pa.Schema) -> pa.Table:
        """A batch of held rows, every column, as it is rewritten, in the
        columns of ``schema``."""
        count = len(held)
        own = pc.and_(
            is_non_event(_strings(held, "kind")), pc.invert(self._sources.kept(held))
        )
        found = pc.index_in(_row_keys(held), value_set=self._keys).filter(own)
        places: list[int | None] = []
        for given in found.to_pylist():
            if given is None or self._placed[given]:
                places.append(None)
            else:
                self._placed[given] = True
                places.append(count + given)
        order = pc.subtract(
            pc.cumulative_sum(pa.repeat(pa.scalar(1, pa.int64()), count)), 1
        )
        order = pc.replace_with_mask(order, own, pa.array(places, pa.int64()))
        both = pa.concat_tables([_aligned(held, schema), _aligned(self._given, schema)])
        return both.take(order.drop_null())

    def rest(self, schema: pa.Schema) -> pa.Table:
        """The rows the manifest gives that took no place, in its order, in
        the columns of ``schema``."""
        unplaced = pa.array([not placed for placed in self._placed], pa.bool_())
        return _aligned(self._given.filter(unplaced), schema)


def _write_alone(
    path: Path, folder: bool, sources: _Sources, max_bytes: int | None
) -> None:
    """Rewrite one manifest's non-event rows in a registry, a file or a
    folder of parts (``path``), keeping the held order (:class:`_InPlace`);
    a file whose rows do not change is not written.

    The files are read batch by batch twice: once to find the files that
    change and the rows that take no place, once to write those files."""
    files = table_files(path) if folder else [path]
    schemas = [
        _with_registry_fields(pq.read_schema(file).remove_metadata()) for file in files
    ]
    placing = _InPlace(sources)
    changed = []
    for file, schema in zip(files, schemas, strict=True):
        same = [
            placing.rows(rows, schema).equals(_aligned(rows, schema))
            for rows in _batches(file)
        ]
        changed.append(not all(same))
    rest = placing.rest(schemas[0])
    changed[0] = changed[0] or len(rest) > 0
    placing = _InPlace(sources)
    for index, (file, schema) in enumerate(zip(files, schemas, strict=True)):
        if not changed[index]:
            for rows in _batches(file):
                placing.rows(rows, schema)
            continue
        with _writer_of(file, folder, max_bytes) as writer:
            for rows in _batches(file):
                writer.write(placing.rows(rows, schema))
            if index == 0:
                writer.write(rest)


def _writer_of(
    file: Path, part: bool, max_bytes: int | None
) -> RegistryWriter | _RollingPart:
    """The writer of a registry's one file, or of one of its parts."""
    return _RollingPart(file, max_bytes) if part else RegistryWriter(file)


def stale_non_event_rows(path: str | os.PathLike[str]) -> list[PackageProblem]:
    """Where the registry's non-event rows disagree with the package's
    sources, or with one manifest's.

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

    Given a manifest file, only the manifest's own rows are compared, in the
    registry its Registry resource names: a row at its location that it
    does not give is extra, a row it gives is missing or differs; every
    other row may be another manifest's and is passed over, so that
    neither the rows needed by no manifest nor IDs across manifests are
    checked, which only a ``package.yaml`` listing the manifests affords.

    Args:
        path: The folder holding ``package.yaml``, or a manifest file.

    Raises:
        FileNotFoundError: If ``path`` is a folder holding no
            ``package.yaml``, or neither a folder nor a file.
        ValueError: If ``package.yaml`` lists no table, or two tables, of the
            type ``Registry``, or a manifest file is no valid manifest or
            names no resource, or several, of that type, or the registry
            lies outside the package, or a file of it is a Git LFS pointer,
            or its parts cannot be read as one table (``TableError``).
    """
    package = _source_of(path)
    file, at = package.registry_file()
    sources = package.sources()
    held = _held_non_events(file, at)
    held = held.filter(pc.invert(sources.kept(held)))
    stale = _StaleRows(held, at, sources.unread)
    for rows in sources.batches():
        stale.feed(rows)
    return stale.problems()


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


def package_root_of(manifest: str | os.PathLike[str]) -> tuple[Path, str]:
    """The root a manifest file's URLs and its registry's locations are
    resolved against, and the manifest's URL from it.

    The root is the nearest folder above the manifest whose ``package.yaml``
    lists it, the URL then as ``package.yaml`` lists it. A manifest no
    ``package.yaml`` lists stands alone: its root is the nearest folder
    holding the manifest and every file and folder its table resources
    name (a relative URL; an absolute URI names a table outside), so that a
    manifest in a folder of manifests naming ``../tables/registry.parquet``
    has the folder above as its root, as a ``package.yaml`` there would;
    its URL is then its path from that root.

    Args:
        manifest: The manifest file.

    Returns:
        The root, a resolved path, and the manifest's URL from it.
    """
    resolved = Path(manifest).resolve()
    for folder in resolved.parents:
        if not (folder / PACKAGE_FILE).is_file():
            continue
        for url in _Package.at(folder).urls("manifests"):
            path = package_path(url)
            if path is not None and (folder / path).resolve() == resolved:
                return folder, url
    places = [resolved.parent]
    try:
        value = loads(resolved.read_text(encoding="utf-8"))
    except ValueError:
        value = None
    resources = entries_of(value, "resources") if isinstance(value, Mapping) else []
    for resource in resources:
        url = resource.get("url") if isinstance(resource, Mapping) else None
        if not isinstance(url, str) or not isinstance(resource.get("type"), str):
            continue
        parts = urlsplit(url)
        if (
            parts.scheme
            or parts.netloc
            or parts.query
            or parts.path.startswith("/")
            or not is_table_resource(resource)
        ):
            continue
        places.append(Path(os.path.normpath(resolved.parent / unquote(parts.path))))
    root = Path(os.path.commonpath(places))
    return root, resolved.relative_to(root).as_posix()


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


def _belongs(root: Path, path: str, resource: Mapping[str, Any], id: str) -> bool:
    """Whether the MatchClaim table at ``path`` (from ``root``) holds the
    MatchClaim ``id`` belonging to a manifest holding the timelines the
    MatchClaim resource lists (:func:`~timetoshare.tables.read_table`); a
    table that is missing, or whose MatchClaims cannot be read with the
    timelines (``TableError``), is taken to, its registry row then resolved
    by its location alone, as before belonging could be read.

    Raises:
        ValueError: If a file of the table is a Git LFS pointer.
    """
    if not (root / path).exists():
        return True
    _fetched(root / path, path)
    timelines = [
        timeline
        for timeline in entries_of(resource, "timelines")
        if isinstance(timeline, str)
    ]
    try:
        found = read_table(
            root / path,
            timelines=timelines,
            ids=[id],
            columns=["id"],
            type="MatchClaim",
        )
    except TableError:
        return True
    return "id" in found.column_names and id in _strings(found, "id").to_pylist()


def _through_manifest(file: Path, id: str) -> list[Resolution]:
    root, location = package_root_of(file)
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
    claim_rows = pc.equal(kinds, "MatchClaim")
    held = set(resolved.filter(pc.fill_null(claim_rows, False)).drop_null().to_pylist())
    tables = pa.array(
        sorted(
            {
                path
                for resource in resources
                if resource.get("type") == "MatchClaim"
                and (path := package_path(resource["url"], at)) in held
                and _belongs(root, path, resource, id)
            }
        ),
        pa.string(),
    )
    claims = pc.and_(
        claim_rows, pc.fill_null(pc.is_in(resolved, value_set=tables), False)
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
    folder holding no ``package.yaml``: through each manifest file under it,
    at any depth outside ``.git`` and named ``<name>.tts.yaml``
    (``.tts.yml``, ``.tts.json``), alone, in the order of their paths.
    Through a manifest file, resolved against its root
    (:func:`package_root_of`): the element of the manifest with the ID
    first (with its non-event row, or ``None`` without a registry or where
    the registry lacks it),
    then the rows of its Registry resources' registries that belong to it:
    an event row on a timeline those resources list, a MatchClaim row of a
    table its MatchClaim resources name whose MatchClaim belongs to it
    (``read_table`` with the resource's timelines; the row of a table
    that is missing or cannot be read so by its location alone), a Parse
    row one of its event rows names; each
    with the manifest. The ID is bare; a written ``#id`` is read as the bare
    ID, one ``#`` stripped. Each registry is read with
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
        FileNotFoundError: If ``path`` is neither a folder nor a file, or a
            folder holding neither ``package.yaml`` nor a manifest file.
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
    if path.is_dir() and (path / PACKAGE_FILE).is_file():
        return _through_package(path, bare)
    if path.is_dir():
        files = manifest_files(path)
        if not files:
            raise FileNotFoundError(
                f"no {PACKAGE_FILE} and no manifest file lies in '{path}'"
            )
        return [found for file in files for found in _through_manifest(file, bare)]
    if not path.is_file():
        raise FileNotFoundError(f"no package or manifest lies at '{path}'")
    return _through_manifest(path, bare)
