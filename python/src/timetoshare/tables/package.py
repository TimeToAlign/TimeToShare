"""The tables of a package: reading a table, and checking a package whole.

A package is a folder with ``package.yaml`` at its root, which lists the
package's manifests and its tables (:func:`timetoshare.validate_package`),
its registry among them. A table is a file, or a folder of files read as one
table when its URL ends in ``/``: its files are the names ending in
``.parquet`` directly inside it, none starting with ``.`` or ``_``
(:func:`table_files`). Files may hold the rows of several manifests; a
manifest finds its rows by the timelines its resources list, a row by its
ID (:func:`read_table`).

A file states in its metadata its type (``timetoshare:type``) and its format
version (``timetoshare:version``). Nothing else of a file's metadata is
read.
"""

from __future__ import annotations

import os
from bisect import bisect_right
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from .._urls import PACKAGE_FILE, package_path
from ..ids import with_bare_ids
from ..serialization import loads
from ..validate import (
    SCHEMA_VERSION,
    SchemaValidationError,
    UnsupportedVersionError,
    data_root,
    validate,
    validate_package,
)
from ..validation.diagnostics import (
    ValidationCode,
    axes_by_id,
    entries_of,
    json_pointer,
    manifest_ids,
    number_type_of,
)
from .checks import (
    EVENT_TIMELINES,
    TableCode,
    TableError,
    TableProblem,
    _all,
    _array,
    _axis_admitted,
    _BatchedCheck,
    _dense,
    _first_rows,
    _firsts,
    _held,
    _int,
    _MatchClaimCheck,
    _member,
    _ParseCheck,
    _RegistryCheck,
    _schema_problems,
    _shape,
    is_non_event,
)
from .columns import (
    ELEMENT_KINDS,
    MATCH_CLAIM_SCHEMA,
    PARSE_SCHEMA,
    REGISTRY_SCHEMA,
)

__all__ = [
    "PACKAGE_FILE",
    "TYPE_METADATA_KEY",
    "VERSION_METADATA_KEY",
    "PackageCode",
    "PackageProblem",
    "package_fixture_path",
    "package_problems",
    "is_table_resource",
    "non_event_rows_of",
    "read_table",
    "stale_problems",
    "table_files",
    "table_non_event_rows",
]

TYPE_METADATA_KEY = "timetoshare:type"
"""The schema-metadata key holding a file's table type, such as ``Registry``."""

VERSION_METADATA_KEY = "timetoshare:version"
"""The schema-metadata key holding the format version of a file."""

PackageCode = Literal[
    "missing_file",
    "lfs_pointer",
    "missing_registry",
    "duplicate_registry",
    "duplicate_table",
    "table_type",
    "column_type_mismatch",
    "version_mismatch",
    "unknown_table",
    "duplicate_id",
    "unknown_timeline",
    "unlisted_timeline",
    "claim_across_manifests",
    "axis_mismatch",
    "unknown_parse",
    "unknown_location",
    "missing_content",
    "unregistered_id",
    "stale_non_event_row",
    "foreign_table",
]
"""The codes of the package check's own rules. A package problem may also
carry the code of a manifest's validation (``timetoshare.ValidationCode``)
or of a table check (:data:`~timetoshare.tables.TableCode`); two package
rules use such codes as well: ``duplicate_url`` for a file two table entries
reach, ``schema_violation`` for a row whose timeline is null."""

ProblemCode = PackageCode | TableCode | ValidationCode
"""The code of a package problem: a package rule's, a table check's or a
manifest validation's."""

Path_ = tuple[str | int, ...]


@dataclass(frozen=True)
class PackageProblem:
    """One problem of a package: its code, the file it lies in (its path
    from the package's root, ``/``-separated: ``package.yaml``, a manifest,
    a table's file, or a table's folder for what its files share), the row
    of that file (``None`` for no single row), the path of the member at
    fault (a JSON path in ``package.yaml`` or a manifest, the column path of
    a table's row) and its message."""

    code: ProblemCode
    file: str
    row: int | None
    path: Path_
    message: str


def package_fixture_path(*parts: str) -> Path:
    """The path of a package fixture, or of a file in it: ``shared``, the
    package of two manifests sharing their registry and tables,
    ``acceptances/<case>`` or ``rejections/<case>``, each beside an
    ``expected.yaml``."""
    return data_root().joinpath("fixtures", "packages", SCHEMA_VERSION, *parts)


def table_files(path: str | os.PathLike[str]) -> list[Path]:
    """The files of a table: the file itself, or a folder's files.

    A folder's files are the names ending in ``.parquet`` directly inside
    it, not in its subfolders, none starting with ``.`` or ``_`` (a file
    being written, a ``_delta_log``), sorted by code point.

    Raises:
        FileNotFoundError: If ``path`` is neither a file nor a folder.
    """
    path = Path(path)
    if path.is_file():
        return [path]
    if not path.is_dir():
        raise FileNotFoundError(f"no table file or folder at '{path}'")
    return sorted(
        (
            child
            for child in path.iterdir()
            if child.name.endswith(".parquet")
            and not child.name.startswith((".", "_"))
            and child.is_file()
        ),
        key=lambda child: child.name,
    )


def _metadata(schema: pa.Schema, key: str) -> str | None:
    value = (schema.metadata or {}).get(key.encode())
    return None if value is None else value.decode("utf-8", "replace")


def _table_type(
    files: Sequence[Path], schemas: Sequence[pa.Schema], kind: str | None
) -> str:
    """The type of a table: what its files' metadata state, else ``kind``.

    Raises:
        TableError: If two files state two types, a file states another
            type than ``kind``, or neither a file nor ``kind`` states one
            (``table_type``).
    """
    stated: dict[str, str] = {}
    for file, schema in zip(files, schemas, strict=True):
        named = _metadata(schema, TYPE_METADATA_KEY)
        if named is not None:
            stated.setdefault(named, file.name)
    if len(stated) > 1:
        (first, at), (second, again) = list(stated.items())[:2]
        message = f"'{at}' holds the type {first} and '{again}' the type {second}"
    elif stated and kind is not None and kind not in stated:
        ((named, at),) = stated.items()
        message = f"'{at}' holds the type {named}, not {kind}"
    elif stated:
        return next(iter(stated))
    elif kind is None:
        message = f"the table names no type: no file states '{TYPE_METADATA_KEY}'"
    else:
        return kind
    raise TableError(TableProblem("table_type", None, (), message))


def _unified(files: Sequence[Path], schemas: Sequence[pa.Schema]) -> pa.Schema:
    """The schema the files are read as one table in: every column of every
    file, by name, in the order first met.

    Raises:
        TableError: If one column name has two types in two files
            (``column_type_mismatch``); nullability and the names of list
            items are not compared.
    """
    fields: dict[str, tuple[pa.Field, str]] = {}
    for file, schema in zip(files, schemas, strict=True):
        for field in schema:
            held = fields.get(field.name)
            if held is None:
                fields[field.name] = (field, file.name)
            elif _shape(held[0].type) != _shape(field.type):
                raise TableError(
                    TableProblem(
                        "column_type_mismatch",
                        None,
                        (field.name,),
                        f"the column '{field.name}' is {held[0].type} in "
                        f"'{held[1]}' and {field.type} in '{file.name}'",
                    )
                )
    return pa.schema([field for field, _ in fields.values()])


def _timeline_columns(kind: str) -> tuple[str, ...]:
    """The columns naming a row's timelines in a table of ``kind``."""
    return ("nodes",) if kind == "MatchClaim" else EVENT_TIMELINES


def node_rows(table: pa.Table) -> pa.Table:
    """Each node of a MatchClaim table's rows: its ``row``, its index in the
    row (``node``), its ``timeline_id``, its ``parse_id`` and whether the
    node itself is stated (``present``), in the order of
    the rows and of their nodes; none where the table holds no ``nodes`` of
    the declared type, which its table check reports. A null node has a
    null timeline and parse."""
    if "nodes" not in table.column_names or _shape(
        table.schema.field("nodes").type
    ) != _shape(MATCH_CLAIM_SCHEMA.field("nodes").type):
        return _NODE_ROWS.empty_table()
    nodes = table.column("nodes").combine_chunks()
    count = pc.coalesce(pc.list_value_length(nodes), pa.scalar(0, pa.int32()))
    count = count.cast(pa.int64())
    first = pc.subtract(pc.cumulative_sum(count), count)
    row = pc.list_parent_indices(nodes).cast(pa.int64())
    flat = pc.list_flatten(nodes)
    return pa.table(
        {
            "row": row,
            "node": pc.subtract(_arange(len(flat)), first.take(row)),
            "timeline_id": _member(flat, "timeline_id"),
            "parse_id": _member(flat, "parse_id"),
            "present": pc.is_valid(flat),
        },
        schema=_NODE_ROWS,
    )


_NODE_ROWS = pa.schema(
    [
        pa.field("row", pa.int64()),
        pa.field("node", pa.int64()),
        pa.field("timeline_id", pa.string()),
        pa.field("parse_id", pa.string()),
        pa.field("present", pa.bool_()),
    ]
)
"""The columns of :func:`node_rows`."""


def _row_timelines(kind: str, table: pa.Table) -> pa.Table:
    """Each timeline a row of ``kind`` names, with its ``row``: an event
    row's own, every node's of a MatchClaim; a null timeline is none."""
    if kind == "MatchClaim":
        held = node_rows(table)
        timelines, rows = held.column("timeline_id"), held.column("row")
    else:
        timelines = _strings(table, EVENT_TIMELINES[0])
        rows = _arange(len(table))
    held = pa.table({"timeline": timelines, "row": rows})
    return held.filter(pc.is_valid(held.column("timeline")))


def _holding(kind: str, table: pa.Table, listed: pa.Array) -> pa.Array:
    """Where a row of ``kind`` names one of the ``listed`` timelines."""
    named = _row_timelines(kind, table)
    rows = named.filter(pc.is_in(named.column("timeline"), value_set=listed))
    return pc.is_in(_arange(len(table)), value_set=rows.column("row").combine_chunks())


def _rows_of(
    kind: str, timelines: Iterable[str] | None, ids: Iterable[str] | None = None
) -> ds.Expression | None:
    """The filter keeping the rows of ``timelines`` (an event row's own
    timeline; a MatchClaim's are kept after reading, :func:`_holding`) and
    of ``ids``, both where both are given."""
    expression = None
    if timelines is not None and kind != "MatchClaim":
        listed = pa.array(list(timelines), pa.string())
        expression = ds.field(EVENT_TIMELINES[0]).isin(listed)
    if ids is not None:
        kept = ds.field("id").isin(pa.array(list(ids), pa.string()))
        expression = kept if expression is None else expression & kept
    return expression


@dataclass(frozen=True)
class _Read:
    """A table read from its files, each part with its file and its length."""

    table: pa.Table
    lengths: list[int]


def _read(
    files: Sequence[Path],
    schemas: Sequence[pa.Schema],
    kind: str,
    timelines: Iterable[str] | None = None,
    columns: Sequence[str] | None = None,
    ids: Iterable[str] | None = None,
) -> _Read:
    """The files read as one table of ``kind``, file by file in order.

    The files' schemas are unified by name, a column a file lacks read as
    null, and no file reads as no row in the columns of a type the format
    declares; the filter of ``timelines`` and ``ids`` is pushed into the
    reader, and only ``columns`` (those the files hold) are read where
    given.
    """
    schema = _table_schema(files, schemas, kind)
    expression = _rows_of(kind, timelines, ids)
    needed = (*(_timeline_columns(kind) if timelines is not None else ()),)
    needed += ("id",) if ids is not None else ()
    for name in needed:
        if name not in schema.names:
            raise TableError(
                TableProblem(
                    "schema_violation",
                    None,
                    (name,),
                    f"the table has no column '{name}'",
                )
            )
    names = None
    if columns is not None:
        names = [name for name in columns if name in schema.names]
    claims = kind == "MatchClaim" and timelines is not None
    reading = names
    if claims and names is not None and "nodes" not in names:
        reading = [*names, "nodes"]
    dataset = ds.dataset([str(file) for file in files], schema=schema, format="parquet")
    parts = [
        fragment.to_table(schema=schema, columns=reading, filter=expression)
        for fragment in dataset.get_fragments()
    ]
    if claims:
        listed = pa.array(list(timelines or ()), pa.string())
        parts = [part.filter(_holding(kind, part, listed)) for part in parts]
        if reading is not names:
            parts = [part.select(names) for part in parts]
    if parts:
        table = pa.concat_tables(parts)
    else:
        table = (
            schema.empty_table()
            if names is None
            else schema.empty_table().select(names)
        )
    return _Read(table, [len(part) for part in parts])


def _table_schema(
    files: Sequence[Path], schemas: Sequence[pa.Schema], kind: str
) -> pa.Schema:
    """The schema the files are read in: theirs unified by name, or with no
    file the columns the format declares for ``kind``.

    Raises:
        TableError: If a column is of two Arrow types in two files.
    """
    return _unified(files, schemas) if files else _DECLARED.get(kind, pa.schema([]))


_BATCH_ROWS = 65_536
"""The most rows of a batch the table checks read at once."""


def _batches(
    files: Sequence[Path], schema: pa.Schema, columns: Sequence[str] | None = None
) -> Iterator[pa.RecordBatch]:
    """The files' rows, batch by batch in the order of the files and of their
    rows, in ``schema``, every column or only ``columns``; one batch read at
    a time."""
    dataset = ds.dataset([str(file) for file in files], schema=schema, format="parquet")
    names = None if columns is None else list(columns)
    for fragment in dataset.get_fragments():
        yield from fragment.to_batches(
            schema=schema,
            columns=names,
            batch_size=_BATCH_ROWS,
            batch_readahead=0,
            fragment_readahead=0,
        )


_DECLARED = {
    "Registry": REGISTRY_SCHEMA,
    "Parse": PARSE_SCHEMA,
    "MatchClaim": MATCH_CLAIM_SCHEMA,
}
"""The table types the format defines, with their declared columns."""


def read_table(
    path: str | os.PathLike[str],
    *,
    timelines: Iterable[str] | None = None,
    ids: Iterable[str] | None = None,
    columns: Sequence[str] | None = None,
    type: str | None = None,  # noqa: A002 - the word the format uses
) -> pa.Table:
    """Read a table, a file or a folder of files, as one Arrow table.

    The files of a folder are :func:`table_files`'; they are read through
    ``pyarrow.dataset``, their schemas unified by name, a column a file
    lacks read as null. ``timelines`` (bare IDs) keeps the rows of those
    timelines: a registry row whose ``timeline_id`` is listed (in the
    reader), a MatchClaim any of whose nodes' timelines is (after reading
    each file), so that a check sees a MatchClaim reaching outside them.
    ``ids`` (bare IDs) keeps, in the reader, the rows whose ``id`` is
    listed: a registry's rows of an ID, a pre-parsed table's content of some
    events; given both, a row is kept
    where both keep it. ``columns`` reads only those columns, of those the
    files hold, in their order; the filters may name others. The order of
    the rows is the files' order, then each file's; readers never rely on
    it.

    The table's type is what its files state (``timetoshare:type``), else
    ``type``; where both are stated they agree. The table returned states
    its type alone in its metadata. An empty folder gives no rows, in the
    declared columns of a type the format declares (``Registry``,
    ``Parse``, ``MatchClaim``), in none for another
    type.

    Raises:
        FileNotFoundError: If ``path`` is neither a file nor a folder.
        TableError: If the files state two types, or another type than
            ``type``, or neither states one (``table_type``); if one column
            has two Arrow types in two files (``column_type_mismatch``); if
            ``timelines`` is given and the files lack a column naming a
            row's timeline, or ``ids`` is given and they lack ``id``
            (``schema_violation``).
    """
    files = table_files(path)
    schemas = [pq.read_schema(file) for file in files]
    kind = _table_type(files, schemas, type)
    if not files:
        table = _DECLARED.get(kind, pa.schema([])).empty_table()
        if columns is not None:
            table = table.select(
                [name for name in columns if name in table.column_names]
            )
    else:
        table = _read(files, schemas, kind, timelines, columns=columns, ids=ids).table
    return table.replace_schema_metadata({TYPE_METADATA_KEY: kind})


# The package check.

_PARQUET = "application/vnd.apache.parquet"
"""The media type of a Parquet file."""


def is_table_resource(resource: Mapping[str, Any]) -> bool:
    """Whether a resource of a manifest names a table.

    A resource names a table when its type is one the format declares
    (``Registry``, ``Parse``, ``MatchClaim``), its URL
    names a folder (ends in ``/``) or a Parquet file
    (ends in ``.parquet``), or its media type is Parquet's. Any other
    resource, a recording, an image or a score file, is carried with its
    manifest and names no table. This is the one rule of the format; a
    package lists a table entry for every table resource of its manifests.

    Args:
        resource: The resource as a manifest holds it: its ``type`` and
            ``url``, and its ``media_type`` where stated.

    Returns:
        ``True`` if the resource names a table.

    Examples:
        >>> is_table_resource({"type": "MidiNote", "url": "MidiNote.parquet"})
        True
        >>> is_table_resource({"type": "Audio", "url": "take.flac"})
        False
    """
    if resource["type"] in _DECLARED or resource.get("media_type") == _PARQUET:
        return True
    return urlsplit(resource["url"]).path.endswith(("/", ".parquet"))


@dataclass(frozen=True)
class _Manifest:
    """A manifest of the package: its path, as read, and with bare IDs."""

    file: str
    value: Mapping[str, Any]
    bare: Mapping[str, Any]


@dataclass
class _Entry:
    """A table entry of ``package.yaml`` whose files could be read."""

    index: int
    kind: str
    url: str
    files: list[Path]
    names: list[str]
    schemas: list[pa.Schema]


class _Problems:
    """The problems found, in the order they are added."""

    def __init__(self) -> None:
        self.found: list[PackageProblem] = []

    def add(
        self, code: ProblemCode, file: str, row: int | None, path: Path_, message: str
    ) -> None:
        self.found.append(PackageProblem(code, file, row, path, message))


def _axis(timeline: Mapping[str, Any]) -> tuple[str | None, str | None]:
    try:
        return timeline.get("unit"), number_type_of(timeline)
    except (KeyError, TypeError):
        return timeline.get("unit"), None


def _arange(length: int) -> pa.Array:
    return pa.array(range(length), pa.int64())


def _version_text(version: Any) -> str:
    return repr(version) if isinstance(version, str) else str(version)


def package_problems(path: str | os.PathLike[str]) -> list[PackageProblem]:
    """Every problem of a package, ``path`` its ``package.yaml``.

    First ``package.yaml`` itself (:func:`timetoshare.validate_package`; a
    problem there ends the check, another version being
    ``version_mismatch``), then its registry: no table of the type
    ``Registry`` (``missing_registry``, at ``tables``) or a second one
    (``duplicate_registry``), at the later entry's ``type``; only the first
    is read. Of every other type a package lists at most one local table,
    an entry whose URL is a relative reference inside the package (a file or
    a folder), and any number of external ones, whose URL is an absolute
    URI, which the check does not follow; a second local one is
    ``duplicate_table``, at its ``type``. A relative URL leading outside
    the package is neither, and names no table (``missing_file``). The
    registry, like every table, is a file or a folder of parts (its URL
    ending in ``/``), whose parts are read as one table: every rule below
    holds over all of them together. Then, manifest by manifest as listed,
    a file that is missing (``missing_file``) or that is no valid manifest (its
    validation's code and path; another version ``version_mismatch``).
    Then, table by table and file by file, a file or folder that is missing
    (``missing_file``), a file an earlier entry of the same type reaches
    already, a file entry inside a listed folder for instance
    (``duplicate_url``, at the later entry's ``url``; the later entry reads
    its other files only), a file that is a Git LFS pointer, whose content
    was not fetched (``lfs_pointer``, at the entry's ``url``; no file of
    the entry is read, and its rows are not checked), a file stating
    another type (``table_type``) or
    another version (``version_mismatch``) than its entry and the package,
    a column of two Arrow types in two files (``column_type_mismatch``, at
    the folder; its rows are not read), and a table of another type than
    ``Registry``, ``Parse`` and ``MatchClaim`` whose files hold no
    ``id`` column of strings, a carried table of audio features for instance
    (``foreign_table``, at the table; its rows are not read, and no location
    or resource naming it is checked against its rows). Then the rules the manifests and
    the rows keep together, each over every row in the order of the
    entries, their files and their rows:

    - ``unknown_table``: a manifest's table resource whose URL names no
      table entry of the resource's type, or leads outside the package
      (:func:`is_table_resource`); any other resource, a recording, an
      image or a score file, is carried and not checked against the tables;
    - ``duplicate_id``: in the registry, an event, MatchClaim or Parse
      ID held twice among all of these rows, a manifest element's ID twice
      at one ``location``; an event ID twice among the rows of the
      pre-parsed tables, every type and file; a MatchClaim ID twice among
      the MatchClaims; each at the later row;
    - ``schema_violation``, then ``unknown_timeline``: an event row's
      timeline, and a MatchClaim's either, column by column, that is null
      (``'timeline_id' is null``) or that no manifest holds;
    - ``unlisted_timeline``: an event row's timeline that no manifest's
      ``Registry`` resource naming the registry lists, a MatchClaim's that
      no manifest's ``MatchClaim`` resource naming its table lists;
    - ``axis_mismatch``: an event row whose unit and number type are not
      its timeline's in a manifest holding it, once per distinct axis;
    - ``unknown_parse``: an event row's ``parse_id`` naming no row of the
      Parse table;
    - ``unknown_location``: an event row's ``location``, a relative
      reference, naming no table entry of the row's kind; a ``location``
      that is an absolute URI names a resource outside the package and is
      not checked;
    - ``missing_content``: an event row whose location's table holds no row
      of its ID;
    - ``unregistered_id``: a row of a pre-parsed table whose ID has no
      event row of the table's type;
    - ``stale_non_event_row``: a non-event row of the registry that no
      manifest element, MatchClaim or parse gives at its location (an
      extra row), or whose ``kind`` or ``timeline_id`` differs from what
      they give, in the registry's order; then each non-event row they give
      that the registry lacks, by location and ID (a missing row). A
      manifest or table that could not be read gives no row and has none
      compared;
    - ``claim_across_manifests``: a MatchClaim whose nodes lie on two
      timelines, both held by manifests of the package, but which belongs
      to none of them (:meth:`_Check._claim_manifests`). The rule covers
      claims on two timelines; claims on more are not yet assigned to
      manifests by the check, which reports neither this nor the table
      check's ``unknown_timeline`` for their nodes outside a manifest.

    These read the identifying columns of each table, column by column, and
    no other. Last, the table checks: of the registry
    (:func:`registry_problems`, given the timelines of every manifest as
    those a Projection's ``projection_of`` may name, so that one naming a
    timeline no manifest holds is ``unknown_timeline``; its
    ``axis_mismatch``, a matter of the manifests, is the package rule's),
    then the Parse table (:func:`parse_problems`), each once;
    then, manifest by manifest, of each MatchClaim table its resources name,
    in the order they first name it, over the rows of the timelines those
    resources list (:func:`match_claim_problems`): each row's manifests are
    found once and the rows ordered by manifest, so each manifest is checked
    on its own rows alone. Every table check reads its table's rows batch by
    batch in the columns its type declares, never a whole table at once,
    and a MatchClaim table once for every manifest checking it. Each problem
    is placed in its file and row; a problem a package rule already reports
    at the same file, row and column with the same code, or an
    ``unknown_timeline`` on a MatchClaim reaching another manifest, is not
    repeated.

    Raises:
        FileNotFoundError: If ``path`` is no file.
        ValueError: If ``package.yaml`` or a manifest is no readable text
            in a serialization of the format.
    """
    path = Path(path)
    root = path.parent
    problems = _Problems()
    value = loads(path.read_text(encoding="utf-8"))
    try:
        validate_package(value)
    except UnsupportedVersionError as error:
        problems.add(
            "version_mismatch", PACKAGE_FILE, None, ("timetoshare",), str(error)
        )
        return problems.found
    except SchemaValidationError as error:
        problems.add(error.code, PACKAGE_FILE, None, error.path, error.message)
        return problems.found
    _one_table_per_type(value, problems)
    version = value["timetoshare"]
    manifests, unread = _manifests(root, value, problems)
    entries = _entries(root, value, version, problems)
    listed = {
        (url, entry["type"])
        for entry in value["tables"]
        if (url := package_path(entry["url"], "")) is not None
    }
    _Check(listed, manifests, unread, entries, problems).run()
    return problems.found


def _is_external(url: str) -> bool:
    """Whether a URL of the package is an absolute URI, naming a resource
    outside the package that the check does not follow."""
    return bool(urlsplit(url).scheme)


def _one_table_per_type(value: Mapping[str, Any], problems: _Problems) -> None:
    """``missing_registry`` and ``duplicate_registry`` over every Registry
    entry; ``duplicate_table`` over the local entries of every other type."""
    by_type: dict[str, list[int]] = {}
    for index, entry in enumerate(value["tables"]):
        kind = entry["type"]
        if kind == "Registry" or (
            not _is_external(entry["url"])
            and package_path(entry["url"], "") is not None
        ):
            by_type.setdefault(kind, []).append(index)
    if "Registry" not in by_type:
        problems.add(
            "missing_registry",
            PACKAGE_FILE,
            None,
            ("tables",),
            "the package lists no table of the type Registry",
        )
    for kind, indices in by_type.items():
        registry = kind == "Registry"
        for later in indices[1:]:
            problems.add(
                "duplicate_registry" if registry else "duplicate_table",
                PACKAGE_FILE,
                None,
                ("tables", later, "type"),
                f"the package lists a second {'' if registry else 'local '}table "
                f"of the type {kind}, first at "
                f"{json_pointer(('tables', indices[0], 'type'))}",
            )


def _manifests(
    root: Path, value: Mapping[str, Any], problems: _Problems
) -> tuple[list[_Manifest], set[str]]:
    """The manifests ``package.yaml`` lists that are valid, in its order, and
    the paths of those listed that could not be read as one."""
    found = []
    unread: set[str] = set()
    for index, entry in enumerate(value["manifests"]):
        file = package_path(entry["url"], "")
        if file is None or not (root / file).is_file():
            problems.add(
                "missing_file",
                PACKAGE_FILE,
                None,
                ("manifests", index, "url"),
                f"no manifest lies at '{entry['url']}' in the package",
            )
            if file is not None:
                unread.add(file)
            continue
        manifest = loads((root / file).read_text(encoding="utf-8"))
        try:
            validate(manifest)
        except UnsupportedVersionError as error:
            problems.add(
                "version_mismatch",
                file,
                None,
                ("timetoshare",),
                f"the manifest declares the version {_version_text(error.version)}, "
                f"the package {value['timetoshare']!r}",
            )
            unread.add(file)
            continue
        except SchemaValidationError as error:
            problems.add(error.code, file, None, error.path, error.message)
            unread.add(file)
            continue
        found.append(_Manifest(file, manifest, with_bare_ids(manifest)))
    return found, unread


def _entries(
    root: Path, value: Mapping[str, Any], version: str, problems: _Problems
) -> list[_Entry]:
    """The table entries whose files could be read as one table; a file an
    earlier entry of its type reaches already is left to that entry, an
    entry holding a Git LFS pointer (``lfs_pointer``) and a table of events
    without an ``id`` column of strings (``foreign_table``) are reported and
    not read, an external entry of another type than ``Registry`` is not
    followed."""
    found = []
    reached: dict[tuple[str, str], int] = {}
    for index, entry in enumerate(value["tables"]):
        url = package_path(entry["url"], "")
        folder = entry["url"].endswith("/")
        if entry["type"] != "Registry" and _is_external(entry["url"]):
            continue
        target = None if url is None else root / url
        if target is None or not (target.is_dir() if folder else target.is_file()):
            problems.add(
                "missing_file",
                PACKAGE_FILE,
                None,
                ("tables", index, "url"),
                f"no {'folder' if folder else 'file'} lies at '{entry['url']}' in the "
                "package",
            )
            continue
        assert url is not None
        kind = entry["type"]
        files: list[Path] = []
        names: list[str] = []
        for file in table_files(target):
            name = f"{url}{file.name}" if folder else url
            earlier = reached.setdefault((kind, name), index)
            if earlier != index:
                problems.add(
                    "duplicate_url",
                    PACKAGE_FILE,
                    None,
                    ("tables", index, "url"),
                    f"the file '{name}' is read by the table "
                    f"'{value['tables'][earlier]['url']}' already",
                )
                continue
            files.append(file)
            names.append(name)
        pointers = [
            name
            for file, name in zip(files, names, strict=True)
            if _is_lfs_pointer(file)
        ]
        for name in pointers:
            problems.add(
                "lfs_pointer",
                PACKAGE_FILE,
                None,
                ("tables", index, "url"),
                _LFS_POINTER_MESSAGE.format(name=name),
            )
        if pointers or (not files and not folder):
            continue
        schemas = [pq.read_schema(file) for file in files]
        for name, schema in zip(names, schemas, strict=True):
            stated = _metadata(schema, TYPE_METADATA_KEY)
            if stated is not None and stated != kind:
                problems.add(
                    "table_type",
                    name,
                    None,
                    (),
                    f"the file holds the type {stated}, its table the type {kind}",
                )
            declared = _metadata(schema, VERSION_METADATA_KEY)
            if declared is not None and declared != version:
                problems.add(
                    "version_mismatch",
                    name,
                    None,
                    (),
                    f"the file declares the version {declared!r}, the package "
                    f"{version!r}",
                )
        try:
            _unified(files, schemas)
        except TableError as error:
            found_problem = error.problem
            problems.add(
                found_problem.code,
                url,
                None,
                found_problem.column,
                found_problem.message,
            )
            continue
        if kind not in _TABLE_KINDS and not all(
            _holds_ids(schema) for schema in schemas
        ):
            problems.add(
                "foreign_table",
                url,
                None,
                (),
                f"the table '{entry['url']}' of type '{kind}' has no 'id' column: a "
                "package's tables hold the registry, the Parse table, "
                "MatchClaim tables and pre-parsed tables of events keyed by 'id'",
            )
            continue
        found.append(_Entry(index, kind, url, files, names, schemas))
    return found


_LFS_VERSION = b"version https://git-lfs.github.com/spec/v1"
"""The first line of a Git LFS pointer file."""
_LFS_POINTER_SIZE = 1024
"""A Git LFS pointer file is smaller than this many bytes."""
_LFS_POINTER_MESSAGE = (
    "the file '{name}' is a Git LFS pointer: its content was not fetched; "
    "run git lfs pull"
)
"""The message of ``lfs_pointer``, ``name`` the file's path from the package
root."""


def _is_lfs_pointer(file: Path) -> bool:
    """Whether a file is a Git LFS pointer, held in place of a file whose
    content was not fetched: smaller than 1024 bytes, its first line
    ``version https://git-lfs.github.com/spec/v1``."""
    if file.stat().st_size >= _LFS_POINTER_SIZE:
        return False
    with file.open("rb") as handle:
        return handle.readline().rstrip(b"\r\n") == _LFS_VERSION


def _holds_ids(schema: pa.Schema) -> bool:
    """Whether a file's columns hold an ``id`` column of strings."""
    index = schema.get_field_index("id")
    return index >= 0 and pa.types.is_string(schema.field(index).type)


_REGISTRY_COLUMNS = (
    "id",
    "kind",
    "location",
    "timeline_id",
    "unit",
    "number_type",
    "parse_id",
)
_CLAIM_COLUMNS = ("id", "nodes")
_COMPARED = ("kind", "timeline_id")
"""The columns of a non-event row compared with what the manifests give."""

_KIND_OF = {
    "timelines": "Timeline",
    "children": "Timeline",
    "conversion_maps": "ConversionMap",
    "maps": "ConversionMap",
    "regions": "Region",
    "flow_control": "FlowControlElement",
    "groups": "Group",
    "measure_maps": "MeasureMap",
    "timestamps": "Timestamp",
    "elisions": "Elision",
    "matchstamps": "MatchStamp",
    "alignment_anchors": "AlignmentAnchor",
    "resources": "Resource",
    "flow_maps": "FlowMap",
    "virtual_timelines": "VirtualTimeline",
    "metric_maps": "MetricMap",
    "readings": "MetricReading",
    "oscillators": "MetricOscillator",
    "tempo_maps": "TempoMap",
}
"""The kind of a manifest element by the member holding it."""

_ELEMENTS = pa.array(ELEMENT_KINDS, pa.string())
_SEPARATOR = pa.scalar("\x00")
_EMPTY_TEXT = pa.scalar("")


def _any_of(*masks: pa.Array) -> pa.Array:
    result = masks[0]
    for mask in masks[1:]:
        result = pc.or_(result, mask)
    return result


_TABLE_KINDS = ("Registry", "Parse", "MatchClaim")
"""The types of the tables that hold no event's content."""


def _at_path(value: Any, path: Path_) -> Any:
    for step in path:
        value = value[step]
    return value


_NON_EVENT_ROW = pa.schema(
    [pa.field(name, pa.string()) for name in ("id", "kind", "location", "timeline_id")]
)
"""The columns of a non-event row its sources give, as
:func:`non_event_rows_of` builds them; every other column of a non-event row
is null."""


def non_event_rows_of(manifest: Mapping[str, Any], location: str) -> pa.Table:
    """The non-event rows a valid manifest (IDs bare) gives, at ``location``.

    One row per element holding an ID, in the order of
    :func:`~timetoshare.validation.diagnostics.manifest_ids`: ``id``,
    ``kind`` (the schema's name of the element's definition), ``location``,
    ``timeline_id`` (the timeline holding a region or a flow-control
    element, the ``timeline`` of a named timestamp or an elision, else
    null), all strings; the element's name is its manifest's alone."""
    rows = []
    for identifier, path in manifest_ids(manifest):
        element = _at_path(manifest, path[:-1])
        kind = "Manifest" if path == ("id",) else _KIND_OF[path[-3]]
        timeline = None
        if kind in ("Region", "FlowControlElement"):
            timeline = _at_path(manifest, path[:-3])["id"]
        elif kind in ("Timestamp", "Elision"):
            held = element.get("timeline")
            timeline = held if isinstance(held, str) else None
        rows.append(
            {
                "id": identifier,
                "kind": kind,
                "location": location,
                "timeline_id": timeline,
            }
        )
    return pa.Table.from_pylist(rows, schema=_NON_EVENT_ROW)


def table_non_event_rows(
    ids: pa.Array, kind: str, location: str | pa.Array
) -> pa.Table:
    """The non-event rows of the MatchClaims or the parses of a table:
    one per non-null ID of ``ids``, of ``kind`` (``MatchClaim`` or
    ``Parse``), at ``location``, the table entry's URL, one for all
    or one per ID; in the columns of :func:`non_event_rows_of`."""
    kept = pc.is_valid(ids)
    ids = ids.filter(kept)
    if isinstance(location, str):
        locations = pa.repeat(pa.scalar(location, pa.string()), len(ids))
    else:
        locations = location.filter(kept)
    return pa.table(
        {
            "id": ids.cast(pa.string()),
            "kind": pa.repeat(pa.scalar(kind, pa.string()), len(ids)),
            "location": locations.cast(pa.string()),
            "timeline_id": pa.nulls(len(ids), pa.string()),
        },
        schema=_NON_EVENT_ROW,
    )


def _resolved_locations(locations: pa.Array) -> pa.Array:
    """Each location's path from the package root (:func:`package_path`),
    resolved once per distinct location; null where it leads outside."""
    codes = _dense(locations)
    paths = [
        None if value is None else package_path(value)
        for value in locations.take(_firsts(codes)).to_pylist()
    ]
    return pa.array(paths, pa.string()).take(codes)


def stale_problems(
    held: pa.Table, expected: pa.Table, file: str, unread: Collection[str]
) -> list[PackageProblem]:
    """Where the non-event rows held disagree with the non-event rows expected
    (``stale_non_event_row``), one problem per row.

    ``held`` is the registry's non-event rows in its order, with their
    ``row`` in their file (int64) and the ``file`` holding each (its path
    from the package root) beside the columns of :func:`non_event_rows_of`;
    ``expected`` the non-event rows the sources give; ``file`` the
    registry's path from the package root, a file's or a folder's, where a
    missing row is reported; ``unread`` the
    paths from the root of the manifests and tables that could not be read,
    whose rows are not compared. Rows are matched by ``id`` and by
    ``location`` resolved against the package root, so that
    ``./bach.tts.yaml`` and ``bach.tts.yaml`` are one location;
    ``kind`` and ``timeline_id`` are compared. First the held
    rows in their order, an extra one (nothing expected there, or a
    location and ID held again; path ``["id"]``) or a differing one (path
    its first differing column), then each expected row the part lacks, by
    resolved location and ID (row ``None``, path ``["id"]``)."""
    stale = _StaleRows(held, file, unread)
    stale.feed(expected)
    return stale.problems()


class _StaleRows:
    """:func:`stale_problems` with the expected rows fed batch by batch, in
    their order.

    The held rows are held; of each batch of expected rows only the first
    row of each held key not met before is kept, and the keys no held row
    has, so that the expected rows are never held whole.
    """

    def __init__(self, held: pa.Table, file: str, unread: Collection[str]) -> None:
        held = held.append_column(
            "resolved", _resolved_locations(_array(held, "location"))
        )
        gone = pa.array(sorted(unread), pa.string())
        self._rows = held.filter(
            pc.invert(_held(pc.is_in(held["resolved"], value_set=gone)))
        )
        keys = _row_key(self._rows)
        self._keys = pc.drop_null(pc.unique(keys))
        self._codes = pc.index_in(keys, value_set=self._keys)
        self._file = file
        self._firsts: list[pa.Table] = []
        self._missing: list[pa.Table] = []

    def feed(self, expected: pa.Table) -> None:
        """Compare a batch of the expected rows, the next in their order."""
        ids = _array(expected, "id")
        resolved = _resolved_locations(_array(expected, "location"))
        codes = pc.index_in(
            _row_key(pa.table({"id": ids, "resolved": resolved})),
            value_set=self._keys,
        )
        matched = pc.is_valid(codes)
        missing = pa.table({"id": ids, "resolved": resolved}).filter(
            pc.and_(pc.invert(matched), pc.is_valid(ids))
        )
        if len(missing):
            self._missing.append(missing)
        found = pa.table(
            {
                "code": codes,
                **{f"expected_{name}": _array(expected, name) for name in _COMPARED},
            }
        ).filter(matched)
        if len(found):
            self._firsts.append(found.take(_firsts(_dense(_array(found, "code")))))

    def problems(self) -> list[PackageProblem]:
        """The problems, the held rows' in their order, then the missing rows'."""
        firsts = (
            pa.concat_tables(self._firsts)
            if self._firsts
            else pa.table(
                {
                    "code": pa.array([], pa.int32()),
                    **{
                        f"expected_{name}": pa.array([], pa.string())
                        for name in _COMPARED
                    },
                }
            )
        )
        firsts = firsts.take(_firsts(_dense(_array(firsts, "code"))))
        at = pc.index_in(self._codes, value_set=_array(firsts, "code"))
        joined = self._rows
        for name in _COMPARED:
            joined = joined.append_column(
                f"expected_{name}", _array(firsts, f"expected_{name}").take(at)
            )
        keys = _dense(
            pc.binary_join_element_wise(
                _array(joined, "id"),
                pc.coalesce(_array(joined, "resolved"), _EMPTY_TEXT),
                _SEPARATOR,
            )
        )
        again = pc.invert(pc.is_in(_arange(len(joined)), value_set=_firsts(keys)))
        extra = pc.or_(pc.is_null(at), again)
        differs = {
            name: pc.and_(
                pc.invert(extra),
                _differ(_array(joined, name), _array(joined, f"expected_{name}")),
            )
            for name in _COMPARED
        }
        flagged = joined.append_column("extra", extra)
        for name, mask in differs.items():
            flagged = flagged.append_column(f"differs_{name}", mask)
        # Only the rows found stale are read in Python, to word their problems.
        flagged = flagged.filter(_any_of(extra, *differs.values()))
        problems = []
        for row in flagged.to_pylist():
            if row["extra"]:
                problems.append(
                    PackageProblem(
                        "stale_non_event_row",
                        row["file"],
                        row["row"],
                        ("id",),
                        "the registry holds the non-event row of the ID "
                        f"'{row['id']}' at '{row['location']}', which no manifest "
                        "or table holds there",
                    )
                )
                continue
            column = next(name for name in _COMPARED if row[f"differs_{name}"])
            problems.append(
                PackageProblem(
                    "stale_non_event_row",
                    row["file"],
                    row["row"],
                    (column,),
                    f"the non-event row of the ID '{row['id']}' at "
                    f"'{row['location']}' has the {column} {row[column]!r}, not "
                    f"{row[f'expected_{column}']!r}",
                )
            )
        missing = (
            pa.concat_tables(self._missing)
            .group_by(["id", "resolved"], use_threads=False)
            .aggregate([])
            .sort_by([("resolved", "ascending"), ("id", "ascending")])
            if self._missing
            else pa.table({"id": [], "resolved": []})
        )
        for row in missing.select(["id", "resolved"]).to_pylist():
            problems.append(
                PackageProblem(
                    "stale_non_event_row",
                    self._file,
                    None,
                    ("id",),
                    f"the registry lacks the non-event row of the ID '{row['id']}' "
                    f"at '{row['resolved']}'",
                )
            )
        return problems


def _row_key(rows: pa.Table) -> pa.Array:
    """A key per row from its ``id`` and its ``resolved`` location; null
    where either is, so that it matches no other row's."""
    return pc.binary_join_element_wise(
        _array(rows, "id"), _array(rows, "resolved"), _SEPARATOR
    )


def _differ(old: pa.Array, new: pa.Array) -> pa.Array:
    """Where two string columns differ, a null equal to a null alone."""
    return pc.or_(
        pc.xor(pc.is_null(old), pc.is_null(new)), _held(pc.not_equal(old, new))
    )


class _Check:
    """The package rules over the rows of every table, and the table checks."""

    def __init__(
        self,
        listed: set[tuple[str, str]],
        manifests: list[_Manifest],
        unread: set[str],
        entries: list[_Entry],
        problems: _Problems,
    ) -> None:
        self.listed = listed
        self.manifests = manifests
        self.unread = set(unread)
        self.entries = entries
        self.problems = problems
        self.names = [name for entry in entries for name in entry.names]
        self.first_file = []
        count = 0
        for entry in entries:
            self.first_file.append(count)
            count += len(entry.files)
        read = {(entry.url, entry.kind) for entry in entries}
        self.unread |= {
            url
            for url, kind in listed
            if kind in ("MatchClaim", "Parse") and (url, kind) not in read
        }
        self.registry = next(
            (entry for entry in entries if entry.kind == "Registry"), None
        )
        self.parse = next((entry for entry in entries if entry.kind == "Parse"), None)
        self.parses_unread = any(
            kind == "Parse" and (url, kind) not in read for url, kind in listed
        )

    def run(self) -> None:
        self._timelines()
        self._resources()
        registry = self._registry_rows()
        events = registry.filter(pc.invert(is_non_event(registry["kind"])))
        contents = self._rows(_content=True)
        claims, nodes = self._claim_rows()
        parses = self._column_rows(self.parse, "id")
        self._registry_duplicates(registry)
        self._duplicates(contents, "event ID")
        self._duplicates(claims, "MatchClaim ID")
        self._unknown(events, ("timeline_id",))
        self._unlisted(events, ("timeline_id",))
        self._axes(events)
        if not self.parses_unread:
            self._parses(events, parses)
            self._node_parses(nodes, parses)
        located = self._locations(events)
        self._content(events, located, contents)
        self._stale(registry, claims, parses)
        self._unknown_nodes(nodes)
        self._unlisted_nodes(nodes)
        self._across(claims, nodes)
        self._table_checks()

    # The manifests.

    def _timelines(self) -> None:
        """Every timeline each manifest holds, with its axis there; a
        timeline ID may be held by several manifests, which share its event
        rows."""
        timelines: list[str] = []
        manifests: list[int] = []
        units: list[str | None] = []
        number_types: list[str | None] = []
        for index, manifest in enumerate(self.manifests):
            for identifier, timeline in axes_by_id(manifest.bare).items():
                unit, number_type = _axis(timeline)
                timelines.append(identifier)
                manifests.append(index)
                units.append(unit if isinstance(unit, str) else None)
                number_types.append(number_type)
        self.held = pa.table(
            {
                "timeline": pa.array(timelines, pa.string()),
                "manifest": pa.array(manifests, pa.int64()),
                "unit": pa.array(units, pa.string()),
                "number_type": pa.array(number_types, pa.string()),
            }
        )
        firsts = _first_rows(
            self.held["timeline"].combine_chunks(),
            self.held["timeline"].combine_chunks(),
        )
        kept = pc.equal(firsts, _arange(len(self.held)))
        first = self.held.filter(kept)
        self.timeline_ids = first["timeline"].combine_chunks()
        self.owner_of = first["manifest"].combine_chunks()

    def _resources(self) -> None:
        """Each table resource's table entry; ``unknown_table``; the
        listings. A resource naming no table is passed over."""
        by_url = {(entry.url, entry.kind): entry for entry in self.entries}
        self.resolved: dict[tuple[int, int], _Entry] = {}
        listing_entry: list[int] = []
        listing_timeline: list[str] = []
        listing_manifest: list[int] = []
        for number, manifest in enumerate(self.manifests):
            for index, resource in enumerate(entries_of(manifest.bare, "resources")):
                if not is_table_resource(resource):
                    continue
                url = package_path(resource["url"], manifest.file)
                named = None if url is None else (url, resource["type"])
                entry = None if named is None else by_url.get(named)
                if entry is None:
                    if named is None or named not in self.listed:
                        self.problems.add(
                            "unknown_table",
                            manifest.file,
                            None,
                            ("resources", index, "url"),
                            f"the resource '{resource['id']}' names "
                            f"'{resource['url']}', which is no table of the type "
                            f"{resource['type']} in the package",
                        )
                    continue
                self.resolved[(number, index)] = entry
                for timeline in resource["timelines"]:
                    listing_entry.append(entry.index)
                    listing_timeline.append(timeline)
                    listing_manifest.append(number)
        self.listings = pa.table(
            {
                "entry": pa.array(listing_entry, pa.int64()),
                "timeline": pa.array(listing_timeline, pa.string()),
                "manifest": pa.array(listing_manifest, pa.int64()),
            }
        )

    # The rows.

    def _framed(
        self,
        number: int,
        entry: _Entry,
        columns: Sequence[str],
        timelines: Sequence[str],
    ) -> pa.Table:
        """An entry's ``columns`` as strings, with whether its table holds
        each of ``timelines`` as strings, its entry, file and row."""
        read = _read(entry.files, entry.schemas, entry.kind, columns=columns)
        files, rows = _origins(self.first_file[number], read.lengths)
        return self._frame(entry, read.table, files, rows, columns, timelines)

    def _frame(
        self,
        entry: _Entry,
        table: pa.Table,
        files: pa.Array,
        rows: pa.Array,
        columns: Sequence[str],
        timelines: Sequence[str],
    ) -> pa.Table:
        """The ``columns`` of an entry's rows read as strings, with the
        :meth:`_framed` columns beside them."""
        return pa.table(
            {
                **{name: _strings(table, name) for name in columns},
                **{
                    _READ + name: pa.repeat(
                        pa.scalar(_is_strings(table, name)), len(table)
                    )
                    for name in timelines
                },
                "entry": pa.repeat(pa.scalar(entry.index, pa.int64()), len(table)),
                "kind_of_entry": pa.repeat(pa.scalar(entry.kind), len(table)),
                "file": files,
                "row": rows,
            }
        )

    def _empty(self, columns: Sequence[str], timelines: Sequence[str]) -> pa.Table:
        return pa.table(
            {
                **{name: pa.array([], pa.string()) for name in columns},
                **{_READ + name: pa.array([], pa.bool_()) for name in timelines},
                "entry": _arange(0),
                "kind_of_entry": pa.array([], pa.string()),
                "file": _arange(0),
                "row": _arange(0),
            }
        )

    def _rows(self, *, _content: bool) -> pa.Table:
        """The ``id`` of every row of the pre-parsed tables, with the table
        entry, the file (an index of :attr:`names`) and the row in the file
        of each."""
        parts = [
            self._framed(number, entry, ("id",), ())
            for number, entry in enumerate(self.entries)
            if entry.kind not in _TABLE_KINDS
        ]
        return pa.concat_tables(parts) if parts else self._empty(("id",), ())

    def _claim_rows(self) -> tuple[pa.Table, pa.Table]:
        """The MatchClaim tables' rows as :meth:`_rows` gives them, and their
        nodes (:func:`node_rows`), each with its table entry, file and row
        and the position of its MatchClaim among the rows (``claim``); one
        reading of each table, of its ``id`` and ``nodes``."""
        claims, nodes = [], []
        for number, entry in enumerate(self.entries):
            if entry.kind != "MatchClaim":
                continue
            read = _read(entry.files, entry.schemas, entry.kind, columns=_CLAIM_COLUMNS)
            files, rows = _origins(self.first_file[number], read.lengths)
            offset = sum(len(part) for part in claims)
            claims.append(self._frame(entry, read.table, files, rows, ("id",), ()))
            held = node_rows(read.table)
            at = held.column("row").combine_chunks()
            nodes.append(
                pa.table(
                    {
                        "node": held.column("node"),
                        "timeline_id": held.column("timeline_id"),
                        "parse_id": held.column("parse_id"),
                        "present": held.column("present"),
                        "entry": pa.repeat(pa.scalar(entry.index, pa.int64()), len(at)),
                        "file": files.take(at),
                        "row": rows.take(at),
                        "claim": pc.add(at, _int(offset)),
                    }
                )
            )
        if not claims:
            return self._empty(("id",), ()), _CLAIM_NODES.empty_table()
        return pa.concat_tables(claims), pa.concat_tables(
            [_CLAIM_NODES.empty_table(), *(part.cast(_CLAIM_NODES) for part in nodes)]
        )

    def _registry_rows(self) -> pa.Table:
        """The registry's identifying columns, none where its shape is broken,
        which its table check reports; only these columns are read. Its
        schema (:attr:`registry_schema`) is found once, ``None`` where its
        files' columns cannot be read as one table, the problem added."""
        columns = _REGISTRY_COLUMNS
        entry = self.registry
        self.registry_schema = None
        if entry is not None:
            try:
                self.registry_schema = _table_schema(
                    entry.files, entry.schemas, entry.kind
                )
            except TableError as error:
                self._add_table_error(entry, error)
        schema = self.registry_schema
        if entry is not None and schema is not None:
            if not _schema_problems(schema.empty_table(), REGISTRY_SCHEMA):
                number = self.entries.index(entry)
                return self._framed(number, entry, columns, EVENT_TIMELINES)
        return self._empty(columns, EVENT_TIMELINES)

    def _column_rows(self, entry: _Entry | None, column: str) -> pa.Table:
        if entry is None:
            return self._empty((column,), ())
        return self._framed(self.entries.index(entry), entry, (column,), ())

    def _add_rows(
        self,
        code: ProblemCode,
        rows: pa.Table,
        mask: pa.Array,
        column: str | Path_ | Callable[[Mapping[str, Any]], Path_],
        message: Any,
    ) -> None:
        """Add a problem at each row ``mask`` flags, worded by ``message``
        from the row read in Python; ``column`` may be a function of it."""
        flagged = rows.filter(_held(mask)).to_pylist()
        for row in flagged:
            path = column(row) if callable(column) else column
            path = (path,) if isinstance(path, str) else path
            self.problems.add(
                code, self.names[row["file"]], row["row"], path, message(row)
            )

    def _owners(self, timelines: pa.Array) -> pa.Array:
        """The first manifest holding each timeline, null where none does."""
        return self.owner_of.take(pc.index_in(timelines, value_set=self.timeline_ids))

    def _duplicates(
        self,
        rows: pa.Table,
        what: str,
        among: pa.Array | None = None,
        keys: pa.Array | None = None,
        where: bool = False,
    ) -> None:
        """An ID given again, at the later row; among the rows ``among``
        flags, by ``keys`` where given (else the IDs)."""
        if among is not None:
            rows = rows.filter(among)
            keys = None if keys is None else keys.filter(among)
        ids = _array(rows, "id")
        keys = ids if keys is None else keys
        first = _first_rows(keys, keys)
        again = _held(pc.not_equal(first, _arange(len(ids))))
        again = pc.and_(again, pc.is_valid(keys))
        located = rows.append_column("first", first)

        def message(row: Mapping[str, Any]) -> str:
            held = located.slice(row["first"], 1).to_pylist()[0]
            at = f" at '{row['location']}'" if where else ""
            return (
                f"the {what} '{row['id']}' is given twice{at}, first in "
                f"'{self.names[held['file']]}' at row {held['row']}"
            )

        self._add_rows("duplicate_id", located, again, "id", message)

    def _registry_duplicates(self, registry: pa.Table) -> None:
        """The registry's IDs: an event, MatchClaim or Parse ID once
        among these rows, a manifest element's once per location."""
        kinds = _array(registry, "kind")
        element = _held(pc.is_in(kinds, value_set=_ELEMENTS))
        stated = pc.is_valid(kinds)
        self._duplicates(registry, "ID", pc.and_(stated, pc.invert(element)))
        keys = pc.binary_join_element_wise(
            _array(registry, "location"), _array(registry, "id"), _SEPARATOR
        )
        self._duplicates(registry, "ID", element, keys, where=True)

    def _unknown(self, rows: pa.Table, columns: tuple[str, ...]) -> None:
        """A null timeline (``schema_violation``, as the table checks word
        it), then a timeline no manifest holds (``unknown_timeline``), column
        by column; a column a table lacks, or holds no strings in, is its
        table check's to report."""
        for column in columns:
            timelines = _array(rows, column)
            null = pc.and_(pc.is_null(timelines), _array(rows, _READ + column))
            self._add_rows(
                "schema_violation",
                rows,
                null,
                column,
                lambda row, column=column: f"'{column}' is null",
            )
            unknown = pc.and_(
                pc.is_valid(timelines), pc.is_null(self._owners(timelines))
            )
            self._add_rows(
                "unknown_timeline",
                rows,
                unknown,
                column,
                lambda row, column=column: (
                    f"no manifest of the package has the timeline '{row[column]}'"
                ),
            )

    def _unlisted(self, rows: pa.Table, columns: tuple[str, ...]) -> None:
        """A row's timeline that no resource naming its table lists, in any
        manifest; worded with the first manifest holding the timeline."""
        kinds = {entry.index: entry.kind for entry in self.entries}
        for column in columns:
            timelines = _array(rows, column)
            owners = self._owners(timelines)
            placed = rows.append_column("owner", owners).append_column(
                "order", _arange(len(rows))
            )
            held = placed.filter(pc.is_valid(owners))
            keys = held.select(["entry", column]).rename_columns(["entry", "timeline"])
            keys = keys.append_column("order", held.column("order"))
            missing = keys.join(
                self.listings.select(["entry", "timeline"]),
                keys=["entry", "timeline"],
                join_type="left anti",
            )
            mask = pc.is_in(_arange(len(rows)), value_set=missing.column("order"))

            def message(row: Mapping[str, Any], column: str = column) -> str:
                manifest = self.manifests[row["owner"]].file
                return (
                    f"the timeline '{row[column]}' of '{manifest}' is listed by no "
                    f"resource of the type {kinds[row['entry']]} naming this table"
                )

            self._add_rows("unlisted_timeline", placed, mask, column, message)

    def _unknown_nodes(self, nodes: pa.Table) -> None:
        """A null node or a node's null timeline (``schema_violation``, as
        the table checks word it: a claim reaching no manifest is fed to no
        table check), then a node naming a timeline no manifest holds
        (``unknown_timeline``)."""
        timelines = _array(nodes, "timeline_id")
        present = _array(nodes, "present")
        self._add_rows(
            "schema_violation",
            nodes,
            pc.invert(present),
            lambda row: ("nodes", row["node"]),
            lambda row: f"'nodes[{row['node']}]' is null",
        )
        self._add_rows(
            "schema_violation",
            nodes,
            pc.and_(present, pc.is_null(timelines)),
            _node_timeline,
            lambda row: f"'nodes[{row['node']}].timeline_id' is null",
        )
        unknown = pc.and_(pc.is_valid(timelines), pc.is_null(self._owners(timelines)))
        self._add_rows(
            "unknown_timeline",
            nodes,
            unknown,
            _node_timeline,
            lambda row: (
                f"no manifest of the package has the timeline '{row['timeline_id']}'"
            ),
        )

    def _unlisted_nodes(self, nodes: pa.Table) -> None:
        """A MatchClaim's node whose timeline no resource naming its table
        lists, in any manifest; worded with the first manifest holding it."""
        kinds = {entry.index: entry.kind for entry in self.entries}
        owners = self._owners(_array(nodes, "timeline_id"))
        placed = nodes.append_column("owner", owners).append_column(
            "order", _arange(len(nodes))
        )
        held = placed.filter(pc.is_valid(owners))
        keys = held.select(["entry", "timeline_id", "order"]).rename_columns(
            ["entry", "timeline", "order"]
        )
        missing = keys.join(
            self.listings.select(["entry", "timeline"]),
            keys=["entry", "timeline"],
            join_type="left anti",
        )
        mask = pc.is_in(_arange(len(nodes)), value_set=missing.column("order"))

        def message(row: Mapping[str, Any]) -> str:
            manifest = self.manifests[row["owner"]].file
            return (
                f"the timeline '{row['timeline_id']}' of '{manifest}' is listed by "
                f"no resource of the type {kinds[row['entry']]} naming this table"
            )

        self._add_rows("unlisted_timeline", placed, mask, _node_timeline, message)

    def _axes(self, events: pa.Table) -> None:
        """Each event row against its timeline's axis in every manifest
        holding it; one problem per distinct axis it is not on."""
        placed = events.append_column("order", _arange(len(events)))
        row_unit = _array(placed, "unit")
        row_type = _array(placed, "number_type")
        admitted = _axis_admitted(row_unit, row_type)
        candidates = placed.filter(
            pc.and_(admitted, pc.is_valid(_array(placed, "timeline_id")))
        )
        pairs = candidates.select(["order", "timeline_id", "unit", "number_type"]).join(
            self.held.rename_columns(
                ["timeline_id", "manifest", "expected_unit", "expected_number_type"]
            ),
            keys="timeline_id",
            join_type="inner",
        )
        unit_differs = _differ(_array(pairs, "unit"), _array(pairs, "expected_unit"))
        type_differs = _differ(
            _array(pairs, "number_type"), _array(pairs, "expected_number_type")
        )
        flagged = pairs.filter(pc.or_(unit_differs, type_differs)).append_column(
            "column",
            pc.if_else(
                unit_differs.filter(pc.or_(unit_differs, type_differs)),
                pa.scalar("unit"),
                pa.scalar("number_type"),
            ),
        )
        flagged = flagged.sort_by([("order", "ascending"), ("manifest", "ascending")])
        orders = flagged["order"].combine_chunks()
        rows = dict(
            zip(
                orders.to_pylist(),
                placed.take(orders).to_pylist(),
                strict=True,
            )
        )
        seen: set[tuple[int, str, str]] = set()
        for found in flagged.to_pylist():
            row = rows[found["order"]]
            message = (
                f"a coordinate in {row['unit']} ({row['number_type']}) on the "
                f"timeline '{row['timeline_id']}' in {found['expected_unit']} "
                f"({found['expected_number_type']})"
            )
            key = (found["order"], found["column"], message)
            if key in seen:
                continue
            seen.add(key)
            self.problems.add(
                "axis_mismatch",
                self.names[row["file"]],
                row["row"],
                (found["column"],),
                message,
            )

    def _parses(self, events: pa.Table, parses: pa.Table) -> None:
        """An event row's ``parse_id`` naming no parse; not checked while a
        Parse table listed is unread (``missing_file``, ``lfs_pointer``),
        whose problem is then reported alone."""
        values = _array(events, "parse_id")
        unknown = pc.and_(
            pc.is_valid(values),
            pc.invert(pc.is_in(values, value_set=_array(parses, "id"))),
        )
        self._add_rows(
            "unknown_parse",
            events,
            unknown,
            "parse_id",
            lambda row: f"no parse of the package has the ID '{row['parse_id']}'",
        )

    def _node_parses(self, nodes: pa.Table, parses: pa.Table) -> None:
        """A MatchClaim's node whose ``parse_id`` names no parse."""
        values = _array(nodes, "parse_id")
        unknown = pc.and_(
            pc.is_valid(values),
            pc.invert(pc.is_in(values, value_set=_array(parses, "id"))),
        )
        self._add_rows(
            "unknown_parse",
            nodes,
            unknown,
            lambda row: ("nodes", row["node"], "parse_id"),
            lambda row: f"no parse of the package has the ID '{row['parse_id']}'",
        )

    def _locations(self, events: pa.Table) -> pa.Table:
        """Each event row with a location, resolved against the package's
        root, and the entry it names (null where none of its kind does, and
        for an absolute URI, which names a resource outside the package and
        is not checked); ``unknown_location``."""
        locations = _array(events, "location")
        kinds = _array(events, "kind")
        codes = _dense(pc.binary_join_element_wise(locations, kinds, _SEPARATOR))
        firsts = _firsts(codes)
        by_url = {(entry.url, entry.kind): entry.index for entry in self.entries}
        entry_of: list[int | None] = []
        named: list[bool] = []
        for location, kind in zip(
            locations.take(firsts).to_pylist(),
            kinds.take(firsts).to_pylist(),
            strict=True,
        ):
            # An absolute URI names a resource outside the package, unchecked.
            outside = location is not None and _is_external(location)
            url = None if location is None or outside else package_path(location)
            entry_of.append(by_url.get((url, kind)) if url is not None else None)
            named.append(location is None or outside or (url, kind) in self.listed)
        placed = events.append_column(
            "entry_named", pa.array(entry_of, pa.int64()).take(codes)
        ).append_column("order", _arange(len(events)))
        self._add_rows(
            "unknown_location",
            placed,
            pc.invert(pa.array(named, pa.bool_()).take(codes)),
            "location",
            lambda row: (
                f"the location '{row['location']}' names no table of the type "
                f"{row['kind']} in the package"
            ),
        )
        return placed

    def _content(self, events: pa.Table, located: pa.Table, contents: pa.Table) -> None:
        """``missing_content``, then ``unregistered_id``."""
        named = located.filter(pc.is_valid(located["entry_named"]))
        keys = named.select(["entry_named", "id", "order"]).rename_columns(
            ["entry", "id", "order"]
        )
        missing = keys.join(
            contents.select(["entry", "id"]),
            keys=["entry", "id"],
            join_type="left anti",
        )
        mask = pc.is_in(
            _arange(len(located)), value_set=missing["order"].combine_chunks()
        )
        self._add_rows(
            "missing_content",
            located,
            mask,
            "location",
            lambda row: (
                f"the table '{row['location']}' holds no row of the ID '{row['id']}'"
            ),
        )
        if self.registry is None:
            return
        placed = contents.append_column("order", _arange(len(contents)))
        registered = events.select(["kind", "id"]).rename_columns(
            ["kind_of_entry", "id"]
        )
        unregistered = placed.select(["kind_of_entry", "id", "order"]).join(
            registered, keys=["kind_of_entry", "id"], join_type="left anti"
        )
        mask = pc.and_(
            pc.is_in(
                _arange(len(placed)), value_set=unregistered["order"].combine_chunks()
            ),
            pc.is_valid(_array(placed, "id")),
        )
        self._add_rows(
            "unregistered_id",
            placed,
            mask,
            "id",
            lambda row: (
                f"no event row of the type {row['kind_of_entry']} in the registry "
                f"has the ID '{row['id']}'"
            ),
        )

    def _expected_non_event_rows(
        self, claims: pa.Table, parses: pa.Table
    ) -> Iterator[pa.Table]:
        """The non-event rows the manifests, the MatchClaim tables and the
        Parse table give, each manifest's at its path from the root,
        each table's at its entry's URL: the manifests' at once, then the
        tables' batch by batch."""
        yield pa.concat_tables(
            [
                _NON_EVENT_ROW.empty_table(),
                *(
                    non_event_rows_of(manifest.bare, manifest.file)
                    for manifest in self.manifests
                ),
            ]
        )
        urls = pa.array([entry.url for entry in self.entries], pa.string())
        numbers = pa.array([entry.index for entry in self.entries], pa.int64())
        for table, kind in ((claims, "MatchClaim"), (parses, "Parse")):
            for start in range(0, len(table), _BATCH_ROWS):
                rows = table.slice(start, _BATCH_ROWS)
                locations = urls.take(
                    pc.index_in(_array(rows, "entry"), value_set=numbers)
                )
                yield table_non_event_rows(_array(rows, "id"), kind, locations)

    def _stale(self, registry: pa.Table, claims: pa.Table, parses: pa.Table) -> None:
        """The registry's non-event rows against the rows the sources give
        (:func:`stale_problems`); rows at a manifest or table that could not
        be read are not compared."""
        entry = self.registry
        if entry is None:
            return
        non_events = registry.filter(is_non_event(registry["kind"]))
        held = non_events.select([*_NON_EVENT_ROW.names, "row"]).append_column(
            "file", pa.array(self.names, pa.string()).take(non_events["file"])
        )
        stale = _StaleRows(held, entry.url, self.unread)
        for rows in self._expected_non_event_rows(claims, parses):
            stale.feed(rows)
        self.problems.found.extend(stale.problems())

    def _claim_manifests(self, nodes: pa.Table) -> pa.Table:
        """The manifests each MatchClaim belongs to, as pairs of its position
        among the claims (``claim``) and a manifest's index (``manifest``).

        The current rule, kept here alone so that it changes in one place: a
        MatchClaim belongs to each manifest holding every timeline its nodes
        name (for a claim of two nodes, both of its timelines); a node whose
        timeline is null names none. The rule covers MatchClaims whose nodes
        lie on two timelines (or one); a MatchClaim on three or more distinct
        timelines is not yet assigned by the check, which reports nothing of
        its membership (:meth:`_across`)."""
        named = nodes.filter(pc.is_valid(nodes.column("timeline_id")))
        pairs = named.group_by(["claim", "timeline_id"]).aggregate([])
        wanted = pairs.group_by("claim").aggregate([("timeline_id", "count")])
        held = self.held.select(["timeline", "manifest"]).rename_columns(
            ["timeline_id", "manifest"]
        )
        holding = (
            pairs.join(held, keys="timeline_id", join_type="inner")
            .group_by(["claim", "manifest"])
            .aggregate([("timeline_id", "count_distinct")])
            .join(wanted, keys="claim", join_type="inner")
        )
        whole = pc.equal(
            holding.column("timeline_id_count_distinct"),
            holding.column("timeline_id_count"),
        )
        return holding.filter(whole).select(["claim", "manifest"])

    def _across(self, claims: pa.Table, nodes: pa.Table) -> None:
        """A MatchClaim whose nodes lie on two timelines, both held by
        manifests of the package, but which belongs to none of them
        (:meth:`_claim_manifests`); one on three or more distinct timelines
        is not yet assigned, and none is reported."""
        timelines = _array(nodes, "timeline_id")
        unheld = pc.invert(pc.is_valid(self._owners(timelines)))
        claim = _array(nodes, "claim")
        loose = claim.filter(_held(pc.or_(unheld, pc.is_null(timelines))))
        counted = (
            nodes.filter(pc.is_valid(timelines))
            .group_by(["claim", "timeline_id"])
            .aggregate([])
            .group_by("claim")
            .aggregate([("timeline_id", "count")])
        )
        many = counted.filter(
            pc.greater_equal(counted["timeline_id_count"], _int(3))
        ).column("claim")
        order = _arange(len(claims))
        member = self._claim_manifests(nodes).column("claim").combine_chunks()
        across = _all(
            pc.is_in(order, value_set=claim),
            pc.invert(pc.is_in(order, value_set=loose)),
            pc.invert(pc.is_in(order, value_set=many.combine_chunks())),
            pc.invert(pc.is_in(order, value_set=member)),
        )
        flagged = nodes.filter(pc.is_in(claim, value_set=order.filter(across)))
        named: dict[int, list[str]] = {}
        for row in flagged.select(["claim", "timeline_id"]).to_pylist():
            if row["timeline_id"] not in named.setdefault(row["claim"], []):
                named[row["claim"]].append(row["timeline_id"])
        placed = claims.append_column("claim", order)

        def message(row: Mapping[str, Any]) -> str:
            spelled = ", ".join(f"'{timeline}'" for timeline in named[row["claim"]])
            return (
                "no manifest of the package holds every timeline of the "
                f"MatchClaim: {spelled}"
            )

        self._add_rows("claim_across_manifests", placed, across, "nodes", message)
        self.across = {
            (row["file"], row["row"]) for row in claims.filter(across).to_pylist()
        }

    # The table checks.

    def _table_checks(self) -> None:
        """The table checks, each over its table's rows read batch by batch in
        the columns its type declares: the registry's (its ``axis_mismatch``
        left to the package rule, which compares each manifest's axis; a
        Projection's projected timeline checked against the timelines of
        every manifest) and the Parse table's, each once and in the order of
        the entries; then each MatchClaim table's, once per manifest whose
        resources name it, over that manifest's rows alone: every check of a
        table is fed in one reading of it, each batch's rows given to the
        manifests whose resources list a timeline of the row."""
        self.package = {
            (problem.code, problem.file, problem.row, problem.path)
            for problem in self.problems.found
        }
        self.reported: set[PackageProblem] = set(self.problems.found)
        for entry in self.entries:
            if entry is self.registry:
                self._registry_check(entry)
            elif entry is self.parse:
                schema = self._schema(entry)
                if schema is not None:
                    check = _ParseCheck(schema)
                    self._feed(entry, schema, [check])
                    self._place(entry, self._located(entry), check.problems())
        checks: dict[tuple[int, int], tuple[_BatchedCheck, pa.Array]] = {}
        read: set[int] = set()
        for number, manifest in enumerate(self.manifests):
            checked_entries: set[int] = set()
            for index in range(len(entries_of(manifest.bare, "resources"))):
                entry = self.resolved.get((number, index))
                if (
                    entry is None
                    or entry.kind != "MatchClaim"
                    or entry.index in checked_entries
                ):
                    continue
                checked_entries.add(entry.index)
                if entry.index not in read:
                    read.add(entry.index)
                    checks.update(self._claim_checks(entry))
                found = checks.pop((number, entry.index), None)
                if found is None:
                    continue
                check, run = found
                self._place(entry, _in_run(self._located(entry), run), check.problems())

    def _claim_checks(
        self, entry: _Entry
    ) -> dict[tuple[int, int], tuple[_BatchedCheck, pa.Array]]:
        """The check of a MatchClaim table for each manifest whose resources
        name it, by manifest and entry, each with the rows of the table it
        was fed, all fed in one reading of the table (:meth:`_feed`); none
        where its files cannot be read as one table, the problem added."""
        schema = self._schema(entry)
        if schema is None:
            return {}
        numbers = sorted(
            {number for (number, _), named in self.resolved.items() if named is entry}
        )
        listed = self.listings.filter(
            pc.equal(self.listings.column("entry"), entry.index)
        )
        owners = pa.table(
            {
                "timeline": listed.column("timeline"),
                "check": pc.index_in(
                    listed.column("manifest"), value_set=pa.array(numbers, pa.int64())
                ),
            }
        ).filter(pc.is_valid(pc.field("check")))
        # Its IDs given twice are found from the columns held (``_duplicates``).
        checks = [
            _MatchClaimCheck(schema, self.manifests[number].value, duplicates=False)
            for number in numbers
        ]
        rows = self._feed(entry, schema, checks, owners)
        return {
            (number, entry.index): (check, fed)
            for number, check, fed in zip(numbers, checks, rows, strict=True)
        }

    def _registry_check(self, entry: _Entry) -> None:
        """The registry's table check (:func:`registry_problems`), its
        ``axis_mismatch`` left to the package rule, as is ``duplicate_id``,
        which :meth:`_registry_duplicates` finds from the registry's columns
        held, so that the check carries no ID; a Projection's projected
        timeline checked against the timelines of every manifest."""
        schema = self.registry_schema
        if schema is None:
            return
        check = _RegistryCheck(
            schema,
            projected_timelines=self.timeline_ids.to_pylist(),
            duplicates=False,
        )
        self._feed(entry, schema, [check])
        checked = [
            problem for problem in check.problems() if problem.code != "axis_mismatch"
        ]
        self._place(entry, self._located(entry), checked)

    def _schema(self, entry: _Entry) -> pa.Schema | None:
        """The schema an entry's files are read in, ``None`` where they cannot
        be read as one table, the problem added."""
        try:
            return _table_schema(entry.files, entry.schemas, entry.kind)
        except TableError as error:
            self._add_table_error(entry, error)
            return None

    @staticmethod
    def _feed(
        entry: _Entry,
        schema: pa.Schema,
        checks: Sequence[_BatchedCheck],
        owners: pa.Table | None = None,
    ) -> list[pa.Array]:
        """Read an entry's rows batch by batch, in the columns of the checks'
        type, and feed each check every row; with ``owners`` (a
        ``timeline`` and the index of a ``check``), feed each check only the
        rows of each batch whose timeline (a MatchClaim's either) one of its
        owners names, in the table's order. Nothing is read where the schema
        has problems, which the checks report, nor where ``owners`` is empty.

        Returns:
            Per check, the rows of the table it was fed, in order.
        """
        fed: list[list[pa.Array]] = [[] for _ in checks]
        if (
            not checks
            or checks[0].schema_problems
            or (owners is not None and not len(owners))
        ):
            return [_arange(0) for _ in checks]
        start = 0
        for batch in _batches(entry.files, schema, checks[0]._SCHEMA.names):
            table = pa.Table.from_batches([batch])
            if owners is None:
                for check in checks:
                    check.feed(table)
                start += len(table)
                continue
            found = (
                _row_timelines(entry.kind, table)
                .join(owners, keys="timeline", join_type="inner")
                .select(["check", "row"])
            )
            for number, check in enumerate(checks):
                rows = pc.unique(found.filter(pc.equal(found["check"], number))["row"])
                if len(rows):
                    rows = rows.take(pc.sort_indices(rows))
                    check.feed(table.take(rows))
                    fed[number].append(pc.add(rows, _int(start)))
            start += len(table)
        return [pa.concat_arrays(rows) if rows else _arange(0) for rows in fed]

    def _located(self, entry: _Entry) -> Callable[[int], tuple[int, int]]:
        """The file (an index of :attr:`names`) and the row in the file of each
        row of an entry's table, from the files' row counts."""
        first = self.first_file[self.entries.index(entry)]
        ends = list(accumulate(_file_rows(entry)))

        def located(row: int) -> tuple[int, int]:
            file = bisect_right(ends, row)
            return first + file, row - (ends[file - 1] if file else 0)

        return located

    def _place(
        self,
        entry: _Entry,
        located: Callable[[int], tuple[int, int]],
        checked: Iterable[TableProblem],
    ) -> None:
        """Put each problem of a table check in its file and row, ``located``
        giving the file (an index of :attr:`names`) and the row in the file of
        a row of the table checked, unless a package rule reports it already."""
        across = {(self.names[file], row) for file, row in self.across}
        for problem in checked:
            if problem.row is None:
                file, row = entry.url, None
            else:
                number, row = located(problem.row)
                file = self.names[number]
            if (problem.code, file, row, problem.column) in self.package:
                continue
            if problem.code == "unknown_timeline" and (file, row) in across:
                continue
            placed = PackageProblem(
                problem.code, file, row, problem.column, problem.message
            )
            if placed not in self.reported:
                self.reported.add(placed)
                self.problems.found.append(placed)

    def _add_table_error(self, entry: _Entry, error: TableError) -> None:
        """Add the problem of an entry's files that cannot be read as one
        table, at its file and row where it has a row, else at the entry."""
        problem = error.problem
        file, row = entry.url, problem.row
        if row is not None:
            for name, file_schema_rows in zip(
                entry.names, _file_rows(entry), strict=True
            ):
                if row < file_schema_rows:
                    file = name
                    break
                row -= file_schema_rows
        self.problems.add(problem.code, file, row, problem.column, problem.message)


_CLAIM_NODES = pa.schema(
    [
        pa.field("node", pa.int64()),
        pa.field("timeline_id", pa.string()),
        pa.field("parse_id", pa.string()),
        pa.field("present", pa.bool_()),
        pa.field("entry", pa.int64()),
        pa.field("file", pa.int64()),
        pa.field("row", pa.int64()),
        pa.field("claim", pa.int64()),
    ]
)
"""The columns of the nodes :meth:`_Check._claim_rows` gives."""


def _node_timeline(row: Mapping[str, Any]) -> Path_:
    """The path of a node's timeline in the ``nodes`` column."""
    return ("nodes", row["node"], "timeline_id")


_READ = "read:"
"""The prefix of the column telling whether a row's table holds the timeline
column after it as strings."""


def _is_strings(table: pa.Table, name: str) -> bool:
    return name in table.column_names and pa.types.is_string(
        table.schema.field(name).type
    )


def _strings(table: pa.Table, name: str) -> pa.Array:
    """A column of strings, as the package rules read it: null where the
    table lacks it or holds no strings in it, which its table check
    reports."""
    if _is_strings(table, name):
        return table.column(name).combine_chunks()
    return pa.nulls(len(table), pa.string())


def _in_run(
    located: Callable[[int], tuple[int, int]], run: pa.Array
) -> Callable[[int], tuple[int, int]]:
    """The file and the row in the file of each row of a run of a table's
    rows, by its place in the run, ``located`` placing a row of the table."""

    def placed(row: int) -> tuple[int, int]:
        return located(run[row].as_py())

    return placed


def _origins(first: int, lengths: Sequence[int]) -> tuple[pa.Array, pa.Array]:
    """Each row's file, numbered from ``first``, and its row in the file, for
    files of ``lengths`` rows read one after another."""
    files = [
        pa.repeat(pa.scalar(first + offset, pa.int64()), length)
        for offset, length in enumerate(lengths)
    ]
    rows = [_arange(length) for length in lengths]
    return (
        pa.concat_arrays(files) if files else _arange(0),
        pa.concat_arrays(rows) if rows else _arange(0),
    )


def _file_rows(entry: _Entry) -> list[int]:
    """The number of rows of each file of an entry, from the files' footers."""
    return [pq.ParquetFile(file).metadata.num_rows for file in entry.files]
