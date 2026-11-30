"""The checks of the registry, the Parse table and the MatchClaim table.

Each ``*_problems`` function lists every problem it finds, the table's own
first, then row by row; each ``check_*`` function raises the first as a
``TableError``. A table may hold columns its type does not declare; they are
kept and never checked.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache
from typing import Any, ClassVar, Literal

import pyarrow as pa
import pyarrow.compute as pc
from jsonschema import Draft202012Validator

from ..ids import SENTINELS, with_bare_ids
from ..manifest import UNITS
from ..statements import calendar_date, expand_iri
from ..validate import PROVENANCE_DEFINITION, load_schema, select, worded
from ..validation.diagnostics import axes_by_id, json_pointer, number_type_of
from .columns import (
    BELIEF_KEYS,
    COORDINATE_KEYS,
    ELEMENT_KINDS,
    LOCATOR_TYPE,
    MATCH_CLAIM_REQUIRED,
    MATCH_CLAIM_SCHEMA,
    NON_EVENT_KINDS,
    NUMBER_KEYS,
    NUMBER_MEMBERS,
    PARSE_OPTIONAL,
    PARSE_REQUIRED,
    PARSE_SCHEMA,
    PROVENANCE_KEYS,
    REGISTRY_EVENT_REQUIRED,
    REGISTRY_REQUIRED,
    REGISTRY_SCHEMA,
    coordinate_value,
)
from .columns import CHUNK_SENTINEL as CHUNK
from .columns import NOMATCH_SENTINEL as NOMATCH

__all__ = [
    "TableCode",
    "TableError",
    "TableProblem",
    "check_parses",
    "check_match_claims",
    "check_registry",
    "check_succession",
    "locator_keys",
    "locator_text",
    "parse_problems",
    "match_claim_problems",
    "registry_problems",
    "row_provenance",
    "succession_problems",
]

TableCode = Literal[
    "schema_violation",
    "invalid_id",
    "duplicate_id",
    "invalid_coordinate",
    "claim_events",
    "claim_nodes",
    "claim_anchors",
    "invalid_certainty",
    "invalid_provenance",
    "axis_mismatch",
    "unknown_timeline",
    "invalid_projection_of",
    "invalid_duration",
    "duplicate_locator",
    "succession_missing",
    "succession_changed",
    "table_type",
    "column_type_mismatch",
]

Column = tuple[str | int, ...]


@dataclass(frozen=True)
class TableProblem:
    """One problem of a table: its code, its row (``None`` for the whole
    table), the path of its column and its message."""

    code: TableCode
    row: int | None
    column: Column
    message: str


class TableError(ValueError):
    """A table breaks a rule; ``problem`` is the first problem found."""

    def __init__(self, problem: TableProblem) -> None:
        super().__init__(problem.message)
        self.problem = problem


_CONTROL = re.compile(r"[\x00-\x1f]")
"""A control character, in the syntax of Python's ``re`` and of RE2 (``pyarrow``)."""


def _shape(data_type: pa.DataType) -> Any:
    """A type's shape, blind to nullability and to the name of list items."""
    if pa.types.is_struct(data_type):
        return ("struct", tuple((f.name, _shape(f.type)) for f in data_type))
    if pa.types.is_list(data_type):
        return ("list", _shape(data_type.value_type))
    return str(data_type)


def _schema_problems(
    table: pa.Table, schema: pa.Schema, optional: Collection[str] = ()
) -> list[TableProblem]:
    """The columns of ``schema`` the table lacks, but those ``optional``
    names, and those it holds in another type."""
    problems = []
    for field in schema:
        if field.name not in table.column_names:
            if field.name in optional:
                continue
            problems.append(
                TableProblem(
                    "schema_violation",
                    None,
                    (field.name,),
                    f"the table has no column '{field.name}'",
                )
            )
        elif _shape(table.schema.field(field.name).type) != _shape(field.type):
            problems.append(
                TableProblem(
                    "schema_violation",
                    None,
                    (field.name,),
                    f"the column '{field.name}' is "
                    f"{table.schema.field(field.name).type}, not {field.type}",
                )
            )
    return problems


def _id_problem(value: Any, what: str) -> str | None:
    """Why a string is no ID, or ``None``: empty, holding a control
    character, or one of the reserved strings of the sentinels."""
    if value == "":
        return f"{what} is empty"
    if _CONTROL.search(value):
        return f"{what} {value!r} holds a control character"
    if value in SENTINELS:
        return f"'{value}' is reserved for a sentinel"
    return None


def _axis_problem(unit: str, number_type: str) -> str | None:
    """Why a unit and a number type, both stated, are no axis, or ``None``.

    The unit is one of :data:`~timetoshare.UNITS`, the number type one of the
    three, and one the unit admits."""
    if unit not in UNITS:
        return f"'{unit}' is no unit"
    if number_type not in NUMBER_MEMBERS:
        return f"'{number_type}' is no number type"
    if number_type not in UNITS[unit].number_types:
        return f"'{unit}' admits no number type '{number_type}'"
    return None


def _number_problem(
    number: Mapping[str, Any], number_type: str, what: str
) -> str | None:
    """Why a non-null number is no number of ``number_type``, or ``None``.

    A number fills the members of its number type and leaves the others
    null (:data:`~timetoshare.tables.NUMBER_MEMBERS`); a float is finite, a
    fraction's denominator at least 1.
    """
    held = NUMBER_MEMBERS[number_type]
    kind = f"{'an' if number_type == 'int' else 'a'} {number_type} {what}"
    for key in held:
        if number[key] is None:
            return f"{kind} has no {key}"
    for key in NUMBER_KEYS:
        if key not in held and number[key] is not None:
            return f"{kind} holds its {' and '.join(held)} alone, not a {key}"
    if number_type == "float" and not math.isfinite(number["value"]):
        return f"the {what}'s value {number['value']} is not finite"
    if number_type == "fraction" and number["denominator"] < 1:
        return f"the {what}'s denominator {number['denominator']} is below 1"
    return None


@cache
def _provenance_validator() -> Draft202012Validator:
    """The validator of one provenance entry: the provenance schema's root."""
    definitions = load_schema()["$defs"]
    return Draft202012Validator(
        {"$defs": definitions, "$ref": f"#/$defs/{PROVENANCE_DEFINITION}"}
    )


def _present(cell: Mapping[str, Any]) -> dict[str, Any]:
    """A row's provenance cell as the entry it holds: a null member is absent."""
    entry = {key: value for key, value in cell.items() if value is not None}
    if "beliefs" in entry:
        entry["beliefs"] = [
            {key: value for key, value in belief.items() if value is not None}
            if isinstance(belief, Mapping)
            else belief
            for belief in entry["beliefs"]
        ]
    return entry


def _provenance_problem(
    entry: Any, what: str, context: Mapping[str, Any] | None
) -> str | None:
    """Why a provenance entry is no entry of the provenance schema, or ``None``.

    The schema first, its problem chosen by the validators' one path rule;
    then a key the schema does not declare, of the entry or of a belief;
    then a date that is no day of the Gregorian calendar; then an actor
    holding a second belief, actors compared as the IRIs they stand for
    under ``context`` (the manifest's ``@context``), else as written.
    ``what`` names the entry in the message, and the member at fault follows
    as a JSON pointer into it.
    """
    error = select(_provenance_validator().iter_errors(entry))
    if error is not None:
        return f"{what} {json_pointer(error.absolute_path)}: {worded(error)}"
    beliefs = entry.get("beliefs", [])
    for keys, known, path, kind in (
        (entry, PROVENANCE_KEYS, (), "a provenance entry"),
        *(
            (belief, BELIEF_KEYS, ("beliefs", index), "a belief")
            for index, belief in enumerate(beliefs)
        ),
    ):
        unknown = sorted(set(keys) - set(known))
        if unknown:
            return f"{what} {json_pointer(path)}: '{unknown[0]}' is no key of {kind}"
    dates = [(("date",), entry["date"])] if "date" in entry else []
    dates.extend(
        (("beliefs", index, "date"), belief["date"])
        for index, belief in enumerate(beliefs)
    )
    for path, date in dates:
        try:
            calendar_date(date)
        except ValueError as problem:
            return f"{what} {json_pointer(path)}: {problem}"
    held: dict[str, int] = {}
    for index, belief in enumerate(beliefs):
        actor = expand_iri(context, belief["actor"]) or belief["actor"]
        if actor in held:
            return (
                f"{what} {json_pointer(('beliefs', index, 'actor'))}: "
                f"'{belief['actor']}' already holds belief {held[actor]} of this "
                "entry; an actor holds one belief"
            )
        held[actor] = index
    return None


def row_provenance(table: pa.Table) -> list[dict[str, Any] | None]:
    """The provenance of every row of a checked MatchClaim table, its
    ``provenance`` cell; ``None`` where the row states none."""
    return table.column("provenance").to_pylist()


# The rules are computed over whole columns. Python reads only the cells a
# rule flags, to word their problems, and one cell per distinct provenance
# cell, to check it against the provenance schema; every problem is then put
# where a reading row by row lists it (``_Found``). A Python value handed to
# pyarrow.compute is converted on every call, which costs more than the call
# on a small table, so the constants below are converted once.

_FALSE = pa.scalar(False)
_ZERO = pa.scalar(0, pa.int64())
_ONE = pa.scalar(1, pa.int64())
_ZERO32 = pa.scalar(0, pa.int32())
_ZERO_FLOAT = pa.scalar(0.0, pa.float64())
_EMPTY = pa.scalar("")
_SENTINELS = pa.array(SENTINELS, pa.string())
_COMMA = pa.scalar(",")
_NO_ROW = pa.scalar(None, pa.int64())
_ENCODE = pc.DictionaryEncodeOptions(null_encoding="encode")
_KINDS = {kind: pa.scalar(kind) for kind in NUMBER_MEMBERS}
_ADMITTING = {
    kind: pa.array(
        [name for name, entry in UNITS.items() if kind in entry.number_types],
        pa.string(),
    )
    for kind in NUMBER_MEMBERS
}
"""The units admitting each number type."""


def _array(table: pa.Table, name: str) -> pa.Array:
    """A column as one array, however many chunks the table holds it in."""
    return table.column(name).combine_chunks()


def _utf8(values: pa.Array) -> bool:
    """Whether every string the values hold where they are stated is UTF-8:
    a member under a null struct, an item of a null list and a null string
    are not read."""
    kind = values.type
    if pa.types.is_struct(kind):
        return all(_utf8(member) for member in values.flatten())
    if pa.types.is_list(kind):
        return _utf8(values.flatten())
    if pa.types.is_string(kind):
        try:
            values.validate(full=True)
        except pa.ArrowInvalid:
            return False
    return True


def _readable(table: pa.Table, names: list[str]) -> None:
    """Raise, as reading the columns in Python raises, where a string they
    state is no UTF-8: the first such string in the order of the columns,
    then of their rows, is read, which raises ``UnicodeDecodeError``."""
    for name in names:
        column = table.column(name)
        if not all(_utf8(chunk) for chunk in column.chunks):
            column.to_pylist()


def _held(mask: pa.Array) -> pa.Array:
    """A mask with every null read as false."""
    return pc.coalesce(mask, _FALSE)


def _all(*masks: pa.Array) -> pa.Array:
    """Where every mask (none of them null) holds."""
    result = masks[0]
    for mask in masks[1:]:
        result = pc.and_(result, mask)
    return result


def _any(*masks: pa.Array) -> pa.Array:
    """Where some mask (none of them null) holds."""
    result = masks[0]
    for mask in masks[1:]:
        result = pc.or_(result, mask)
    return result


def _not(mask: pa.Array) -> pa.Array:
    return pc.invert(mask)


def _int(value: int) -> pa.Scalar:
    """An integer as an Arrow scalar, without converting a Python scalar."""
    return pa.array([value], pa.int64())[0]


def _member(values: pa.Array, name: str) -> pa.Array:
    """A member of a struct array, null where the struct is."""
    return values.flatten()[values.type.get_field_index(name)]


def _indices(mask: pa.Array) -> pa.Array:
    """The rows where a mask holds, in order."""
    return pc.indices_nonzero(_held(mask)).cast(pa.int64())


def _rows(mask: pa.Array) -> list[int]:
    return pc.indices_nonzero(_held(mask)).to_pylist()


def _at(values: pa.Array, rows: list[int]) -> list[Any]:
    """The values at some rows, as Python values."""
    if not rows:
        return []
    return values.take(pa.array(rows, pa.int64())).to_pylist()


def _dense(values: pa.Array) -> pa.Array:
    """The values numbered from 0 in the order they first occur, null one of them."""
    return pc.dictionary_encode(values, options=_ENCODE).indices.cast(pa.int64())


def _firsts(codes: pa.Array) -> pa.Array:
    """For each code of :func:`_dense`, the row it first occurs in: codes are
    numbered in that order, so the ``k``-th row where a code exceeds every
    code before it is where code ``k`` first occurs."""
    if len(codes) == 0:
        return codes
    before = pa.concat_arrays(
        [pa.array([-1], pa.int64()), pc.cumulative_max(codes)[:-1]]
    )
    return _indices(pc.greater(codes, before))


def _first_rows(keys: pa.Array, lookup: pa.Array) -> pa.Array:
    """For each value of ``lookup``, the first row of ``keys`` holding it
    (null matching null), else null."""
    codes = _dense(pa.concat_arrays([keys, lookup]))
    rows = _firsts(codes).take(codes[len(keys) :])
    return pc.if_else(pc.less(rows, _int(len(keys))), rows, _NO_ROW)


class _Found:
    """The problems found, listed as a reading row by row lists them.

    Each problem is added with the row it is read at and the place of its
    rule in the reading of a row; the list is ordered by row, then place,
    then the order of adding. A table read in batches sets ``offset`` to the
    row its batch starts at, and its rules add the rows of the batch.
    """

    def __init__(self) -> None:
        self._found: list[tuple[int, int, int, TableProblem]] = []
        self.offset = 0

    def add(self, row: int, place: int, problem: TableProblem) -> None:
        """Add a problem read at ``row`` (of the batch) by the rule at ``place``.

        Raises:
            AssertionError: If the problem has no message.
        """
        if problem.message is None:
            # A rule's mask flagged a cell its message helper finds sound.
            raise AssertionError(f"no message for '{problem.code}' at row {row}")
        if self.offset:
            row += self.offset
            problem = replace(problem, row=row)
        self._found.append((row, place, len(self._found), problem))

    def __bool__(self) -> bool:
        return bool(self._found)

    def problems(self) -> list[TableProblem]:
        """The problems added, by row, then place, then the order of adding."""
        return [found[3] for found in sorted(self._found, key=lambda f: f[:3])]


def _add_nulls(found: _Found, table: pa.Table, required: tuple[str, ...]) -> None:
    """A null in a column that holds none, at the place of the column."""
    for place, key in enumerate(required):
        for row in _rows(pc.is_null(_array(table, key))):
            found.add(
                row,
                place,
                TableProblem("schema_violation", row, (key,), f"'{key}' is null"),
            )


def _malformed(values: pa.Array, *, reserved: bool = True) -> pa.Array:
    """Where a string is an ID :func:`_id_problem` refuses: empty, holding
    a control character or, where ``reserved``, a sentinel's string."""
    mask = pc.or_(
        pc.equal(values, _EMPTY),
        pc.match_substring_regex(values, _CONTROL.pattern),
    )
    if reserved:
        mask = pc.or_(mask, pc.is_in(values, value_set=_SENTINELS))
    return _held(mask)


def _int_range(length: int) -> pa.Array:
    return pa.array(range(length), pa.int64())


class _BatchedCheck:
    """The check of a table read in batches: the batches are fed in the
    order of the rows, and :meth:`problems` lists what the check of the
    whole table lists.

    The table's own problems, its columns, are found from its schema; where
    there are any, no batch is read. Then, as the check of the whole table
    finds them in turn: a string that is no UTF-8, the nulls
    (:meth:`_null_problems`) and the rules of the rows (:meth:`_check`),
    each batch read by a stage only where the stages before found nothing.
    What a rule needs of the rows before is carried, never a batch: the IDs
    of the rows, kept with their rows and compared by :meth:`problems`
    (``duplicate_id``), and what a check adds to them.

    Args:
        schema: The table's schema, the columns every batch holds.
        duplicates: Whether IDs given twice are checked (``duplicate_id``),
            their IDs carried; the package check, which finds them from the
            columns of the table it holds, checks them there instead.

    """

    _SCHEMA: ClassVar[pa.Schema]
    """The columns of the table's type."""

    _REQUIRED: ClassVar[tuple[str, ...]] = ()
    """The columns of the table's type that no row leaves null."""

    _OPTIONAL: ClassVar[tuple[str, ...]] = ()
    """The columns of the table's type a table may lack."""

    @classmethod
    def problems_of(
        cls, table: pa.Table, *args: Any, **kwargs: Any
    ) -> list[TableProblem]:
        """Every problem of a whole table: one check, made with ``args`` and
        ``kwargs`` beside the table's schema, fed the table at once."""
        check = cls(table.schema, *args, **kwargs)
        check.feed(table)
        return check.problems()

    def __init__(self, schema: pa.Schema, *, duplicates: bool = True) -> None:
        self.schema_problems = _schema_problems(
            schema.empty_table(), self._SCHEMA, self._OPTIONAL
        )
        """The problems of the schema; where there are any, no batch is read."""
        self.columns = tuple(
            name for name in self._SCHEMA.names if name in schema.names
        )
        """The columns of the table's type the table holds, in the type's
        order: every one but an optional column the table lacks."""
        self._rows = 0
        self._unreadable: dict[str, pa.ChunkedArray] = {}
        self._nulls = _Found()
        self._found = _Found()
        self._ids: list[tuple[pa.Array, pa.Array]] = []
        self._keep_ids = duplicates

    def feed(self, batch: pa.Table | pa.RecordBatch) -> None:
        """Check the next rows of the table, in the columns of its schema."""
        table = batch
        if isinstance(batch, pa.RecordBatch):
            table = pa.Table.from_batches([batch])
        offset, self._rows = self._rows, self._rows + len(table)
        if self.schema_problems:
            return
        for name in self.columns:
            column = table.column(name)
            if name not in self._unreadable and not all(
                _utf8(chunk) for chunk in column.chunks
            ):
                self._unreadable[name] = column
        if self._unreadable:
            return
        self._nulls.offset = offset
        self._null_problems(table)
        if self._nulls:
            return
        self._found.offset = offset
        self._check(table, offset)

    def problems(self) -> list[TableProblem]:
        """Every problem of the rows fed, as the check of the whole table
        lists them.

        Raises:
            UnicodeDecodeError: Where a string the rows state is no UTF-8:
                the first in the order of the columns, then of the rows.
        """
        if self.schema_problems:
            return self.schema_problems
        for name in self.columns:
            if name in self._unreadable:
                self._unreadable[name].to_pylist()
        if self._nulls:
            return self._nulls.problems()
        self._found.offset = 0
        self._duplicates()
        return self._found.problems()

    def _null_problems(self, table: pa.Table) -> None:
        """Add the nulls of a batch's rows in the columns of ``_REQUIRED``
        to ``_nulls``."""
        _add_nulls(self._nulls, table, self._REQUIRED)

    def _check(self, table: pa.Table, offset: int) -> None:
        """Add the problems of a batch's rows, starting at row ``offset``,
        to ``_found``, and keep what the rules of later rows compare."""
        raise NotImplementedError

    def _check_ids(
        self, ids: pa.Array, start: pa.Scalar, among: pa.Array | None = None
    ) -> pa.Array:
        """Each ID of a batch valid (``invalid_id``, at the place 0 of its
        row); the valid IDs of the rows ``among`` flags (of every row where
        not given) kept with their rows, the batch starting at ``start``.
        Returns where an ID is valid."""
        malformed = _malformed(ids)
        rows = _rows(malformed)
        for row, value in zip(rows, _at(ids, rows), strict=True):
            self._found.add(
                row,
                0,
                TableProblem("invalid_id", row, ("id",), _id_problem(value, "the ID")),
            )
        sound = _not(malformed)
        if self._keep_ids:
            kept = _indices(sound if among is None else _all(sound, among))
            self._ids.append((pc.add(kept, start), ids.take(kept)))
        return sound

    def _duplicates(self) -> None:
        """An ID kept again, at its later row."""
        rows, ids = self._joined(self._ids, 2)
        later = self._again(ids)
        for row, value in zip(_at(rows, later), _at(ids, later), strict=True):
            self._found.add(
                row,
                0,
                TableProblem(
                    "duplicate_id", row, ("id",), f"the ID '{value}' is given twice"
                ),
            )

    @staticmethod
    def _joined(parts: list[tuple[pa.Array, ...]], width: int) -> tuple[pa.Array, ...]:
        """The arrays kept of every batch, one array per member, the rows first."""
        if not parts:
            return (_int_range(0), *(pa.array([], pa.string()),) * (width - 1))
        return tuple(
            pa.concat_arrays([part[member] for part in parts])
            for member in range(width)
        )

    @staticmethod
    def _again(keys: pa.Array) -> list[int]:
        """The positions whose key a position before holds."""
        first = _first_rows(keys, keys)
        return _rows(pc.not_equal(first, _int_range(len(keys))))


class _Manifest:
    """A manifest's timelines and virtual timelines by ID. A timeline's axis
    is read only where a sound cell or an admitted row lies on it, so a
    timeline no checked cell names is never read."""

    def __init__(self, manifest: Mapping[str, Any]) -> None:
        self.timelines = axes_by_id(with_bare_ids(manifest))
        self.ids = pa.array(
            [key for key in self.timelines if isinstance(key, str)], pa.string()
        )

    def axis(self, timeline_id: str) -> tuple[Any, Any] | None:
        """The unit and number type of a timeline as the manifest states
        them, whatever their type, or ``None`` where it has no such timeline.
        A timeline whose unit is missing or unknown and which states no
        number type has no axis: its number type is ``None``."""
        timeline = self.timelines.get(timeline_id)
        if timeline is None:
            return None
        unit = timeline.get("unit")
        try:
            return (unit, number_type_of(timeline))
        except (KeyError, TypeError):
            return (unit, None)


EVENT_TIMELINES = ("timeline_id",)
"""The column naming the timeline a registry's event row lies on."""


_NO_TIMELINE = "the manifest has no timeline '{}'"
_NO_PACKAGE_TIMELINE = "no manifest of the package has the timeline '{}'"


def _unknown_problems(
    found: _Found,
    known: pa.Array,
    timelines: pa.Array,
    place: int,
    column: Column,
    mask: pa.Array | None = None,
    message: str = _NO_TIMELINE,
) -> None:
    """A timeline ID that is none of ``known`` (``unknown_timeline``), at
    ``place`` of its row, among the rows ``mask`` flags where given, worded
    by ``message`` with the ID in its place."""
    unknown = _not(pc.is_in(timelines, value_set=known))
    rows = _rows(unknown if mask is None else _all(mask, unknown))
    for row, value in zip(rows, _at(timelines, rows), strict=True):
        found.add(
            row,
            place,
            TableProblem(
                "unknown_timeline",
                row,
                column,
                message.format(value),
            ),
        )


def _axis_admitted(unit: pa.Array, number_type: pa.Array) -> pa.Array:
    """Where a unit and a number type make an axis (:func:`_axis_problem`)."""
    return _any(
        *(
            _all(
                _held(pc.equal(number_type, _KINDS[kind])),
                pc.is_in(unit, value_set=_ADMITTING[kind]),
            )
            for kind in NUMBER_MEMBERS
        )
    )


def _number_held(number: pa.Array, number_type: pa.Array) -> pa.Array:
    """Where a non-null number is a number of its number type
    (:func:`_number_problem`): the members of the type filled, the others
    null, a float finite, a fraction's denominator at least 1."""
    filled = {key: pc.is_valid(_member(number, key)) for key in NUMBER_KEYS}
    bounded = {
        "float": _held(pc.is_finite(_member(number, "value"))),
        "fraction": _held(pc.greater_equal(_member(number, "denominator"), _ONE)),
    }
    return _any(
        *(
            _all(
                _held(pc.equal(number_type, _KINDS[kind])),
                *(
                    filled[key] if key in held else _not(filled[key])
                    for key in NUMBER_KEYS
                ),
                *([bounded[kind]] if kind in bounded else []),
            )
            for kind, held in NUMBER_MEMBERS.items()
        )
    )


def _mismatched(
    cells: pa.Table,
    manifest: _Manifest | None,
    seen: dict[Any, tuple[Any, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The cells whose axis is not the axis of their timeline's cells.

    ``cells`` holds one row per cell stating an axis: its ``order`` of
    reading, its ``timeline``, ``unit`` and ``number_type`` (both strings,
    the cell being sound), and whatever its caller words a problem with. A
    timeline's cells have the axis of the manifest's timeline where a
    manifest is given (a timeline it lacks checks none), else the axis of
    the first cell read on the timeline: in ``seen``, where given, the axis
    of each timeline read in an earlier batch, to which this batch adds the
    timelines it reads first. Each mismatched cell is returned with that
    axis added, as ``expected_unit`` and ``expected_number_type``.

    The manifest's axes are read in Python, one per timeline in the order
    the timelines are first read, as a reading row by row reads them: a
    unit or number type that is no string (null included) matches no cell.
    """
    cells = cells.sort_by("order")
    timelines = _array(cells, "timeline")
    codes = _dense(timelines)
    firsts = _firsts(codes)
    keys = timelines.take(firsts).to_pylist()
    if manifest is not None:
        axes = [manifest.axis(key) for key in keys]
    else:
        axes = list(
            zip(
                _array(cells, "unit").take(firsts).to_pylist(),
                _array(cells, "number_type").take(firsts).to_pylist(),
                strict=True,
            )
        )
        if seen is not None:
            axes = [
                seen.setdefault(key, axis) for key, axis in zip(keys, axes, strict=True)
            ]
    plain = [
        axis is not None and all(isinstance(part, str) for part in axis)
        for axis in axes
    ]
    checked = pa.array([axis is not None for axis in axes], pa.bool_()).take(codes)
    strange = pa.array(
        [axis is not None and not ok for axis, ok in zip(axes, plain, strict=True)],
        pa.bool_(),
    ).take(codes)
    unit, number_type = (
        pa.array(
            [axis[part] if ok else None for axis, ok in zip(axes, plain, strict=True)],
            pa.string(),
        ).take(codes)
        for part in (0, 1)
    )
    differs = _all(
        checked,
        _any(
            strange,
            _held(pc.not_equal(_array(cells, "unit"), unit)),
            _held(pc.not_equal(_array(cells, "number_type"), number_type)),
        ),
    )
    mismatched = cells.append_column("code", codes).filter(differs).to_pylist()
    for cell in mismatched:
        cell["expected_unit"], cell["expected_number_type"] = axes[cell.pop("code")]
    return mismatched


def _mismatch(cell: Mapping[str, Any], manifest: bool) -> str:
    axis = f"{cell['unit']} ({cell['number_type']})"
    expected = f"{cell['expected_unit']} ({cell['expected_number_type']})"
    if manifest and cell["expected_number_type"] is None:
        unit = cell["expected_unit"]
        return f"a coordinate in {axis} on the timeline '{cell['timeline']}', " + (
            "which has no unit" if unit is None else f"whose unit {unit!r} is unknown"
        )
    if manifest:
        return (
            f"a coordinate in {axis} on the timeline '{cell['timeline']}' in {expected}"
        )
    return (
        f"the timeline '{cell['timeline']}' has coordinates in {expected} and in {axis}"
    )


def _cell_problem(cell: Mapping[str, Any] | None) -> str | None:
    """Why a node's coordinate cell, which states its own axis, is no
    coordinate."""
    if cell is None:
        return "the coordinate is null"
    for key in ("unit", "number_type"):
        if cell[key] is None:
            return f"the coordinate has no {key}"
    return _axis_problem(cell["unit"], cell["number_type"]) or _number_problem(
        cell, cell["number_type"], "coordinate"
    )


_NODE_RULES = 11
"""The places a node's rules take in the reading of a row."""

_CLAIM_RULES = 2**40
"""The place of the first rule of a whole MatchClaim read after its nodes."""

_NODE_NULLS = 3
"""The places a node's nulls take: the node, its timeline, its event."""


def _node_place(index: int, rule: int) -> int:
    """The place of a node's rule in the reading of a row: after the
    MatchClaim's ID and its count of nodes, node by node."""
    return 2 + index * _NODE_RULES + rule


def node_column(index: int, *member: str) -> Column:
    """The path of a node, or of one of its members, in the ``nodes`` column."""
    return ("nodes", index, *member)


@dataclass(frozen=True)
class _Nodes:
    """The nodes of a batch's MatchClaims, one entry per node in the order
    of the rows and of their nodes: its ``row`` and its ``index`` in the
    row, its members, and its claim's ``synchronous`` flag."""

    row: pa.Array
    index: pa.Array
    count: pa.Array
    first: pa.Array
    timeline: pa.Array
    event: pa.Array
    name: pa.Array
    start: pa.Array
    end: pa.Array
    synchronous: pa.Array

    @classmethod
    def of(cls, table: pa.Table) -> _Nodes:
        nodes = _array(table, "nodes")
        count = pc.coalesce(pc.list_value_length(nodes), _ZERO32).cast(pa.int64())
        first = pc.subtract(pc.cumulative_sum(count), count)
        row = pc.list_parent_indices(nodes).cast(pa.int64())
        flat = pc.list_flatten(nodes)
        index = pc.subtract(_int_range(len(flat)), first.take(row))
        return cls(
            row,
            index,
            count,
            first,
            _member(flat, "timeline_id"),
            _member(flat, "event_id"),
            _member(flat, "event_name"),
            _member(flat, "start"),
            _member(flat, "end"),
            _array(table, "is_synchronous").take(row),
        )

    def add(
        self,
        found: _Found,
        mask: pa.Array,
        rule: int,
        code: TableCode,
        member: str | pa.Array | None,
        message: Any,
        values: pa.Array | None = None,
    ) -> None:
        """Add a problem at each node ``mask`` flags, at the node's ``rule``,
        its column the node's ``member`` (one per node where an array),
        worded by ``message`` (a string, or a function of the node's index
        and of its entry of ``values``)."""
        flagged = _rows(mask)
        rows = _at(self.row, flagged)
        indices = _at(self.index, flagged)
        held = _at(values, flagged) if values is not None else [None] * len(flagged)
        members = (
            _at(member, flagged)
            if isinstance(member, pa.Array)
            else [member] * len(flagged)
        )
        for row, index, value, name in zip(rows, indices, held, members, strict=True):
            column = node_column(index) if name is None else node_column(index, name)
            text = message if isinstance(message, str) else message(index, value)
            found.add(
                row,
                _node_place(index, rule),
                TableProblem(code, row, column, text),
            )


def _node_null_problems(found: _Found, table: pa.Table, place: int) -> None:
    """A null node, or a node whose timeline or event is null, in the order
    of the nodes, from ``place`` on: an event's ID or a sentinel's reserved
    string, never a null."""
    nodes = _Nodes.of(table)
    flat = pc.list_flatten(_array(table, "nodes"))
    missing = pc.is_null(flat)
    checks = [
        (missing, None),
        (_all(_not(missing), pc.is_null(nodes.timeline)), "timeline_id"),
        (_all(_not(missing), pc.is_null(nodes.event)), "event_id"),
    ]
    for rule, (mask, member) in enumerate(checks):
        flagged = _rows(mask)
        for row, index in zip(
            _at(nodes.row, flagged), _at(nodes.index, flagged), strict=True
        ):
            column = (
                node_column(index) if member is None else node_column(index, member)
            )
            spelled = f"nodes[{index}]" + ("" if member is None else f".{member}")
            found.add(
                row,
                place + index * _NODE_NULLS + rule,
                TableProblem("schema_violation", row, column, f"'{spelled}' is null"),
            )


def _claim_problems(
    found: _Found,
    table: pa.Table,
    manifest: _Manifest | None,
    seen: dict[Any, tuple[Any, Any]],
) -> None:
    """The rules of a MatchClaim's nodes, node by node, then of the whole
    MatchClaim and its certainty; ``seen`` as :func:`_mismatched`'s.

    A row holds at least two nodes. Each node, in turn: its timeline is one
    of the manifest's, where one is given and the MatchClaim does not belong
    to it (:func:`_belonging`); its event ID is an ID or a
    sentinel's string; ``NOMATCH_SENTINEL`` stands only on a MatchClaim that
    is not synchronous, at most once per timeline, without a name and
    without coordinates; a CHUNK node, on any MatchClaim, and every node of
    a synchronous MatchClaim have a start; an end needs a start; each
    coordinate is one, on its timeline's axis; no node repeats an earlier
    one (same timeline, event, start and end, a coordinate by its unit,
    number type and exact value). Then the whole MatchClaim: a
    synchronous one's nodes have an end all or none; one that is not
    synchronous holds some node that is no NOMATCH."""
    nodes = _Nodes.of(table)
    few = _rows(pc.less(nodes.count, _int(2)))
    for row, count in zip(few, _at(nodes.count, few), strict=True):
        found.add(
            row,
            1,
            TableProblem(
                "claim_nodes",
                row,
                ("nodes",),
                f"a MatchClaim has at least two nodes, this one {count}",
            ),
        )
    synchronous = nodes.synchronous
    not_synchronous = _not(synchronous)
    nomatch = _held(pc.equal(nodes.event, NOMATCH))
    start = pc.is_valid(nodes.start)
    end = pc.is_valid(nodes.end)
    if manifest is not None:
        unknown = _all(
            _not(pc.is_in(nodes.timeline, value_set=manifest.ids)),
            _not(_belonging(nodes, manifest)),
        )
        nodes.add(
            found,
            unknown,
            0,
            "unknown_timeline",
            "timeline_id",
            lambda index, value: _NO_TIMELINE.format(value),
            nodes.timeline,
        )
    nodes.add(
        found,
        _malformed(nodes.event, reserved=False),
        1,
        "invalid_id",
        "event_id",
        lambda index, value: _id_problem(value, "the event ID"),
        nodes.event,
    )
    nodes.add(
        found,
        _all(synchronous, nomatch),
        2,
        "claim_events",
        "event_id",
        "NOMATCH_SENTINEL stands only on a MatchClaim that is not synchronous",
    )
    nodes.add(
        found,
        _all(nomatch, pc.is_valid(nodes.name)),
        3,
        "claim_events",
        "event_name",
        "a NOMATCH node has no name",
    )
    absent = _all(not_synchronous, nomatch)
    keys = _combined([nodes.row, _dense(nodes.timeline)])
    candidates = _indices(absent)
    again = candidates.take(
        pa.array(_BatchedCheck._again(keys.take(candidates)), pa.int64())
    )
    nodes.add(
        found,
        pc.is_in(_int_range(len(keys)), value_set=again),
        4,
        "claim_events",
        "event_id",
        lambda index, value: f"a second NOMATCH node on the timeline '{value}'",
        nodes.timeline,
    )
    nodes.add(
        found,
        _all(absent, _any(start, end)),
        5,
        "claim_anchors",
        pc.if_else(start, pa.scalar("start"), pa.scalar("end")),
        "a NOMATCH node has no coordinates",
    )
    chunk = _held(pc.equal(nodes.event, CHUNK))
    nodes.add(
        found,
        _all(chunk, _not(start)),
        6,
        "claim_anchors",
        "start",
        lambda index, value: f"the CHUNK node nodes[{index}] has no start",
    )
    nodes.add(
        found,
        _all(synchronous, _not(chunk), _not(start)),
        6,
        "claim_anchors",
        "start",
        "a node of a synchronous MatchClaim has a start",
    )
    nodes.add(
        found,
        _all(end, _not(start)),
        7,
        "claim_anchors",
        "end",
        "an end needs a start",
    )
    _cell_problems(found, nodes, manifest, seen)
    place = _combined([nodes.row, _dense(nodes.timeline), _dense(nodes.event)])
    counted = pc.value_counts(place)
    shared = counted.field("values").filter(
        pc.greater(counted.field("counts"), _int(1))
    )
    alike = pc.is_in(place, value_set=shared)
    identity = _combined(
        [
            place,
            _node_cell_codes(nodes.start, alike),
            _node_cell_codes(nodes.end, alike),
        ]
    )
    earlier = _first_rows(identity, identity)
    repeated = pc.not_equal(earlier, _int_range(len(identity)))
    nodes.add(
        found,
        repeated,
        10,
        "claim_nodes",
        None,
        lambda index, value: f"the node repeats nodes[{value}]",
        nodes.index.take(earlier),
    )
    _whole_claim_problems(found, table, nodes, nomatch, end)
    certainty = _array(table, "certainty")
    inside = _all(
        _held(pc.greater_equal(certainty, _ZERO)),
        _held(pc.less_equal(certainty, _ONE)),
    )
    rows = _rows(_all(pc.is_valid(certainty), _not(inside)))
    for row, value in zip(rows, _at(certainty, rows), strict=True):
        found.add(
            row,
            _CLAIM_RULES + 2,
            TableProblem(
                "invalid_certainty",
                row,
                ("certainty",),
                f"the certainty {value} lies outside [0, 1]",
            ),
        )


def _belonging(nodes: _Nodes, manifest: _Manifest) -> pa.Array:
    """Where a node's MatchClaim belongs to the manifest
    (:func:`_member_rows`). The other nodes of such a MatchClaim may lie on
    timelines other manifests of a package hold."""
    rows = _member_rows(nodes.row, nodes.timeline, manifest.ids)
    return pc.is_in(nodes.row, value_set=rows)


def _member_rows(rows: pa.Array, timelines: pa.Array, listed: pa.Array) -> pa.Array:
    """The rows whose MatchClaim belongs to a manifest holding the ``listed``
    timelines, given each node's ``row`` and ``timeline``: the manifest
    holds at least two of its distinct timelines, or the one timeline all
    its nodes lie on; a null timeline names none."""
    named = pa.table(
        {
            "row": rows,
            "timeline": timelines,
            "held": pc.is_in(timelines, value_set=listed).cast(pa.int64()),
        }
    ).filter(pc.is_valid(timelines))
    distinct = named.group_by(["row", "timeline", "held"]).aggregate([])
    counted = distinct.group_by("row").aggregate(
        [("timeline", "count"), ("held", "sum")]
    )
    held = pc.coalesce(counted["held_sum"], _int(0))
    member = _any(
        pc.greater_equal(held, _int(2)),
        _all(pc.equal(counted["timeline_count"], _int(1)), pc.equal(held, _int(1))),
    )
    return counted.column("row").filter(member).combine_chunks()


def _node_cell_codes(cells: pa.Array, alike: pa.Array) -> pa.Array:
    """A code per coordinate cell of the nodes, two codes equal where the
    cells are (:func:`_codes`) and, among the nodes ``alike`` flags (those
    sharing their row, timeline and event with another node), where two
    numbers of their number type have the same unit, number type and exact
    value, as the succession rule compares them (:func:`_exact_codes`):
    ``2/4`` and ``1/2`` one code, the integer 1 and the fraction ``1/1`` two.
    Only the flagged cells are read in Python, each distinct one once."""
    raw = _codes(cells)
    exact = _all(
        alike, pc.is_valid(cells), _number_held(cells, _member(cells, "number_type"))
    )
    rows = _indices(exact)
    if not len(rows):
        return raw
    width = (pc.max(raw).as_py() or 0) + 1
    read = pc.add(_exact_codes(cells.take(rows)), _int(width))
    return _dense(pc.replace_with_mask(raw, exact, read))


def _per_row(nodes: _Nodes, mask: pa.Array) -> pa.Array:
    """How many of each row's nodes ``mask`` flags."""
    total = pa.concat_arrays(
        [
            pa.array([0], pa.int64()),
            pc.cumulative_sum(pc.cast(_held(mask), pa.int64())),
        ]
    )
    return pc.subtract(
        total.take(pc.add(nodes.first, nodes.count)), total.take(nodes.first)
    )


def _whole_claim_problems(
    found: _Found,
    table: pa.Table,
    nodes: _Nodes,
    nomatch: pa.Array,
    end: pa.Array,
) -> None:
    """The rules of a whole MatchClaim, read after its nodes: a synchronous
    one's nodes have an end all or none (at its first node without one); one
    that is not synchronous and holds nodes holds some node that is no
    NOMATCH."""
    synchronous = _array(table, "is_synchronous")
    ends = _per_row(nodes, end)
    partly = _all(synchronous, pc.greater(ends, _ZERO), pc.less(ends, nodes.count))
    lacking = _all(partly.take(nodes.row), _not(end))
    candidates = _indices(lacking)
    firsts = candidates.take(_firsts(_dense(nodes.row.take(candidates))))
    for row, index in zip(
        _at(nodes.row, firsts.to_pylist()),
        _at(nodes.index, firsts.to_pylist()),
        strict=True,
    ):
        found.add(
            row,
            _CLAIM_RULES,
            TableProblem(
                "claim_anchors",
                row,
                node_column(index, "end"),
                "the nodes of a synchronous MatchClaim have an end all or none",
            ),
        )
    nomatches = _per_row(nodes, nomatch)
    only = _all(
        _not(synchronous),
        pc.greater(nodes.count, _ZERO),
        pc.equal(nomatches, nodes.count),
    )
    for row in _rows(only):
        found.add(
            row,
            _CLAIM_RULES + 1,
            TableProblem(
                "claim_events",
                row,
                ("nodes",),
                "a NOMATCH MatchClaim names an event on one of its nodes",
            ),
        )


def _cell_problems(
    found: _Found,
    nodes: _Nodes,
    manifest: _Manifest | None,
    seen: dict[Any, tuple[Any, Any]],
) -> None:
    """The coordinate cells of the nodes, each node's start then end: a cell
    that is no coordinate, else one off its timeline's axis; ``seen`` as
    :func:`_mismatched`'s."""
    axes = []
    places = (("start", nodes.start), ("end", nodes.end))
    for place, (name, cell) in enumerate(places):
        unit = _member(cell, "unit")
        number_type = _member(cell, "number_type")
        present = pc.is_valid(cell)
        sound = _all(
            _axis_admitted(unit, number_type),
            _number_held(cell, number_type),
        )
        nodes.add(
            found,
            _all(present, _not(sound)),
            8 + place,
            "invalid_coordinate",
            name,
            lambda index, value: _cell_problem(value),
            cell,
        )
        held = _indices(_all(present, sound))
        axes.append(
            pa.table(
                {
                    "order": pc.add(pc.multiply(held, _int(2)), _int(place)),
                    "timeline": nodes.timeline.take(held),
                    "unit": unit.take(held),
                    "number_type": number_type.take(held),
                }
            )
        )
    mismatched = _mismatched(pa.concat_tables(axes), manifest, seen)
    for cell in mismatched:
        node, place = divmod(cell["order"], 2)
        row = nodes.row[node].as_py()
        index = nodes.index[node].as_py()
        found.add(
            row,
            _node_place(index, 8 + place),
            TableProblem(
                "axis_mismatch",
                row,
                node_column(index, places[place][0]),
                _mismatch(cell, manifest is not None),
            ),
        )


def _codes(values: pa.Array) -> pa.Array:
    """A code per value, two codes equal exactly where the two values read
    in Python (``to_pylist``) are equal; for strings, booleans, integers and
    finite floats and the lists and structs of them."""
    kind = values.type
    if pa.types.is_struct(kind):
        return _combined(
            [
                pc.cast(pc.is_valid(values), pa.int64()),
                *(_codes(member) for member in values.flatten()),
            ]
        )
    if pa.types.is_list(kind):
        lengths = pc.coalesce(pc.list_value_length(values), _ZERO32)
        offsets = pa.concat_arrays(
            [pa.array([0], pa.int32()), pc.cumulative_sum(lengths).cast(pa.int32())]
        )
        items = pc.cast(_codes(pc.list_flatten(values)), pa.string())
        joined = pc.binary_join(pa.ListArray.from_arrays(offsets, items), _COMMA)
        return _combined([pc.cast(pc.is_valid(values), pa.int64()), _dense(joined)])
    if (
        pa.types.is_string(kind)
        or pa.types.is_boolean(kind)
        or pa.types.is_integer(kind)
    ):
        return _dense(values)
    if pa.types.is_float64(kind):
        # Equal floats, zero's two signs included, are one bit pattern.
        return _dense(pc.add(values, _ZERO_FLOAT).view(pa.int64()))
    raise TypeError(f"no codes for values of the type {kind}")


def _combined(parts: list[pa.Array]) -> pa.Array:
    """One code per row for the tuple of the rows' codes, numbered from 0."""
    code = parts[0]
    for part in parts[1:]:
        width = (pc.max(part).as_py() or 0) + 1
        code = _dense(pc.add_checked(pc.multiply_checked(code, _int(width)), part))
    return code


def _row_provenance_problems(
    found: _Found,
    cells: pa.Array,
    context: Mapping[str, Any] | None,
) -> None:
    """The provenance of each row that states one, read last in its row: a
    provenance entry; each distinct cell is checked once, a null cell not at
    all."""
    present = pc.is_valid(cells)
    codes = _codes(cells)
    stated = _indices(present)
    first = _firsts(_dense(codes.take(stated)))
    distinct = stated.take(first).to_pylist()
    failing = {}
    for code, cell in zip(_at(codes, distinct), _at(cells, distinct), strict=True):
        problem = _provenance_problem(_present(cell), "the provenance", context)
        if problem:
            failing[code] = problem
    if not failing:
        return
    rows = _rows(
        _all(present, pc.is_in(codes, value_set=pa.array(list(failing), pa.int64())))
    )
    for row, code in zip(rows, _at(codes, rows), strict=True):
        found.add(
            row,
            _CLAIM_RULES + 3,
            TableProblem("invalid_provenance", row, ("provenance",), failing[code]),
        )


def match_claim_problems(
    table: pa.Table, manifest: Mapping[str, Any] | None = None
) -> list[TableProblem]:
    """Every problem of a MatchClaim table, checked against a manifest (as
    read from its file, IDs written ``#``) where one is given.

    A MatchClaim's ID is unique in the table. Given a manifest, a
    MatchClaim belongs to it where the manifest holds at least two of its
    distinct timelines, or the one timeline all its nodes lie on; the other
    nodes of such a MatchClaim may lie on timelines another manifest of the
    package holds (the package check refuses a timeline no manifest holds).
    Each node of a MatchClaim that does not belong to the manifest names one
    of its timelines, else ``unknown_timeline``. A file the manifests of a
    package share is read for one manifest by filtering first
    (:func:`timetoshare.tables.read_table` with the timelines its resource
    lists), which keeps a MatchClaim any of whose nodes' timelines is
    listed, so that one reaching another manifest without belonging to this
    one is refused.
    An actor holds one belief in a row; against a manifest, actors are
    compared as the IRIs they stand for under its ``@context``, so a compact
    and an absolute IRI of one actor are one actor, else as written."""
    return _MatchClaimCheck.problems_of(table, manifest)


class _MatchClaimCheck(_BatchedCheck):
    """The check of :func:`match_claim_problems` over a MatchClaim table
    read in batches (:class:`_BatchedCheck`). Carried besides the IDs:
    without a manifest, the axis of each timeline's first coordinate cell.
    The provenance cells are checked once per distinct cell of a batch.

    Args:
        schema: The table's schema, the columns every batch holds.
        manifest: As :func:`match_claim_problems`'s.
        duplicates: As :class:`_BatchedCheck`'s.

    """

    _SCHEMA = MATCH_CLAIM_SCHEMA
    _REQUIRED = MATCH_CLAIM_REQUIRED

    def __init__(
        self,
        schema: pa.Schema,
        manifest: Mapping[str, Any] | None = None,
        *,
        duplicates: bool = True,
    ) -> None:
        super().__init__(schema, duplicates=duplicates)
        self._value = manifest
        self._manifest: _Manifest | None = None
        self._axes: dict[Any, tuple[Any, Any]] = {}

    def _null_problems(self, table: pa.Table) -> None:
        """The nulls of the required columns, then of each row's nodes."""
        super()._null_problems(table)
        _node_null_problems(self._nulls, table, len(self._REQUIRED))

    def _check(self, table: pa.Table, offset: int) -> None:
        if self._value is not None and self._manifest is None:
            self._manifest = _Manifest(self._value)
        context = None if self._value is None else self._value.get("@context")
        self._check_ids(_array(table, "id"), _int(offset))
        _claim_problems(self._found, table, self._manifest, self._axes)
        _row_provenance_problems(self._found, _array(table, "provenance"), context)


_PROJECTION = pa.scalar("Projection")


def _projection_problems(
    found: _Found,
    table: pa.Table,
    kinds: pa.Array,
    timelines: pa.Array,
    projected: pa.Array | None,
    message: str,
) -> None:
    """A registry row's ``projection_of``: set on a row of the kind
    ``Projection`` alone (place 6); on a Projection row, both members given
    (7 and 8), the event no sentinel (8), on another timeline than the
    Projection's own (9) and, where ``projected`` is given, on one of those
    timelines (10, worded by ``message``). A null ``projection_of`` is a
    position a source states without an event of its own."""
    source = _array(table, "projection_of")
    present = pc.is_valid(source)
    projection = _held(pc.equal(kinds, _PROJECTION))
    rows = _rows(_all(present, _not(projection)))
    for row, kind in zip(rows, _at(kinds, rows), strict=True):
        found.add(
            row,
            6,
            TableProblem(
                "invalid_projection_of",
                row,
                ("projection_of",),
                f"'projection_of' is set on a row of the kind '{kind}'",
            ),
        )
    present = _all(present, projection)
    members = {key: _member(source, key) for key in ("timeline_id", "event_id")}
    for place, (key, member) in enumerate(members.items(), 7):
        missing = _any(pc.is_null(member), _held(pc.equal(member, _EMPTY)))
        for row in _rows(_all(present, missing)):
            found.add(
                row,
                place,
                TableProblem(
                    "invalid_projection_of",
                    row,
                    ("projection_of", key),
                    f"the projected event has no {key}",
                ),
            )
    # A Projection stands for an event, never for a sentinel.
    events = members["event_id"]
    reserved = _all(present, _held(pc.is_in(events, value_set=_SENTINELS)))
    rows = _rows(reserved)
    for row, value in zip(rows, _at(events, rows), strict=True):
        found.add(
            row,
            8,
            TableProblem(
                "invalid_projection_of",
                row,
                ("projection_of", "event_id"),
                f"'{value}' is reserved for a sentinel",
            ),
        )
    source_timeline = members["timeline_id"]
    own = _all(present, _held(pc.equal(source_timeline, timelines)))
    rows = _rows(own)
    for row, value in zip(rows, _at(timelines, rows), strict=True):
        found.add(
            row,
            9,
            TableProblem(
                "invalid_projection_of",
                row,
                ("projection_of", "timeline_id"),
                f"a Projection stands for an event of another timeline than '{value}'",
            ),
        )
    if projected is not None:
        named = _all(present, _held(pc.not_equal(source_timeline, _EMPTY)))
        _unknown_problems(
            found,
            projected,
            source_timeline,
            10,
            ("projection_of", "timeline_id"),
            named,
            message,
        )


_NON_EVENT_KINDS = pa.array(NON_EVENT_KINDS, pa.string())
_ELEMENT_KINDS = pa.array(ELEMENT_KINDS, pa.string())
_NON_EVENT_EMPTY = tuple(
    name
    for name in REGISTRY_SCHEMA.names
    if name not in (*REGISTRY_REQUIRED, "location", "timeline_id", "projection_of")
)
"""The columns a non-event row leaves null: its positions and its parse; a
``projection_of`` on a row of another kind than ``Projection`` is the
``invalid_projection_of`` rule's."""
_KEY_SEPARATOR = pa.scalar("\x00")


def is_non_event(kinds: pa.Array | pa.ChunkedArray) -> pa.Array:
    """Where a registry row is a non-event row, its ``kind`` one of
    :data:`~timetoshare.tables.NON_EVENT_KINDS`; a null kind is no non-event
    row."""
    return _held(pc.is_in(kinds, value_set=_NON_EVENT_KINDS))


def _registry_null_problems(found: _Found, table: pa.Table) -> None:
    """A null where no row holds one (``id``, ``kind``); in an event row, a
    null where an event row holds none; in a non-event row, a ``location``
    that is null or a column stated that a non-event row leaves null."""
    kinds = _array(table, "kind")
    non_event = is_non_event(kinds)
    event = _all(pc.is_valid(kinds), _not(non_event))
    for place, key in enumerate(REGISTRY_SCHEMA.names):
        values = _array(table, key)
        if key in REGISTRY_REQUIRED:
            missing = pc.is_null(values)
        elif key in REGISTRY_EVENT_REQUIRED:
            missing = _all(event, pc.is_null(values))
        elif key == "location":
            missing = _all(non_event, pc.is_null(values))
        else:
            missing = None
        for row in _rows(missing) if missing is not None else ():
            found.add(
                row,
                place,
                TableProblem("schema_violation", row, (key,), f"'{key}' is null"),
            )
        if key in _NON_EVENT_EMPTY:
            for row in _rows(_all(non_event, pc.is_valid(values))):
                found.add(
                    row,
                    place,
                    TableProblem(
                        "schema_violation",
                        row,
                        (key,),
                        f"a non-event row has no '{key}'",
                    ),
                )


def registry_problems(
    table: pa.Table,
    manifest: Mapping[str, Any] | None = None,
    *,
    projected_timelines: Collection[str] | None = None,
) -> list[TableProblem]:
    """Every problem of a registry, checked against a manifest (as read from
    its file, IDs written ``#``) where one is given.

    A row is a non-event row when its ``kind`` is one of
    :data:`~timetoshare.tables.NON_EVENT_KINDS`, else an event row. Each ID is
    valid; an event, MatchClaim or Parse ID is held once among all of
    these rows, an element's once per ``location`` (``duplicate_id``). An
    event row states its timeline, its axis, its ``start`` and its
    parse; its axis is one the unit admits, its numbers numbers of its
    number type (``invalid_coordinate``), its duration not negative
    (``invalid_duration``), and one timeline's rows are on one axis, the
    manifest's timeline's where a manifest is given (``axis_mismatch``); a
    locator, a list of named steps, is held once within its parse, two
    locators one where their steps are, name and value, in order
    (``duplicate_locator``). A
    non-event row states its ``location`` and no position nor parse.
    ``projection_of`` is set on a Projection row alone; where set, it names
    its event by both members, never a sentinel, on another timeline than
    the Projection's own (``invalid_projection_of``).
    Given a manifest, every event row's timeline is one of it, else
    ``unknown_timeline``: a registry the manifests of a package share is
    read for one manifest by filtering first
    (:func:`timetoshare.tables.read_table` with the timelines its Registry
    resource lists). The timeline of a Projection's ``projection_of`` is one
    of ``projected_timelines``, the timelines of every manifest of the
    package, else ``unknown_timeline`` (``no manifest of the package has the
    timeline '<id>'``); where they are not given, one of the manifest's
    (``the manifest has no timeline '<id>'``), and unchecked without a
    manifest. A Projection on a timeline the manifests of a package share may
    stand for an event of another manifest than the one it is read for, so
    a package's reader gives them. Non-event rows are checked against the
    manifests by the package check."""
    return _RegistryCheck.problems_of(
        table, manifest, projected_timelines=projected_timelines
    )


class _RegistryCheck(_BatchedCheck):
    """The check of :func:`registry_problems` over a registry read in
    batches (:class:`_BatchedCheck`). Carried besides the IDs: the axis of
    each timeline's first event row, an element's ID with its
    ``location``, and the key of each locator, with their rows, which
    :meth:`problems` compares. No batch is held.

    Args:
        schema: The registry's schema, the columns every batch holds.
        manifest: As :func:`registry_problems`'s.
        projected_timelines: As :func:`registry_problems`'s.
        duplicates: As :class:`_BatchedCheck`'s; without, an element's ID
            is not carried either.

    """

    _SCHEMA = REGISTRY_SCHEMA

    def __init__(
        self,
        schema: pa.Schema,
        manifest: Mapping[str, Any] | None = None,
        *,
        projected_timelines: Collection[str] | None = None,
        duplicates: bool = True,
    ) -> None:
        super().__init__(schema, duplicates=duplicates)
        self._manifest = None if manifest is None else _Manifest(manifest)
        if projected_timelines is not None:
            self._projected = pa.array(list(projected_timelines), pa.string())
            self._message = _NO_PACKAGE_TIMELINE
        else:
            self._projected = None if self._manifest is None else self._manifest.ids
            self._message = _NO_TIMELINE
        self._axes: dict[Any, tuple[Any, Any]] = {}
        self._elements: list[tuple[pa.Array, pa.Array, pa.Array]] = []
        self._locators: list[tuple[pa.Array, pa.Array]] = []
        self._parses: dict[str, int] = {}

    def _null_problems(self, table: pa.Table) -> None:
        _registry_null_problems(self._nulls, table)

    def _check(self, table: pa.Table, offset: int) -> None:
        """The rules of a batch's rows; what the rules of IDs and locators
        given twice compare is kept."""
        found = self._found
        ids = _array(table, "id")
        kinds = _array(table, "kind")
        non_event = is_non_event(kinds)
        event = _not(non_event)
        element = _held(pc.is_in(kinds, value_set=_ELEMENT_KINDS))
        start = _int(offset)
        sound = self._check_ids(ids, start, _not(element))
        if self._keep_ids:
            rows = _indices(_all(sound, element))
            self._elements.append(
                (
                    pc.add(rows, start),
                    ids.take(rows),
                    _array(table, "location").take(rows),
                )
            )
        timelines = _array(table, "timeline_id")
        if self._manifest is not None:
            _unknown_problems(
                found, self._manifest.ids, timelines, 1, ("timeline_id",), event
            )
        _event_numbers(found, table, timelines, self._manifest, event, self._axes)
        self._keep_locators(table, event, start)
        _projection_problems(
            found, table, kinds, timelines, self._projected, self._message
        )

    def _keep_locators(
        self, table: pa.Table, event: pa.Array, start: pa.Scalar
    ) -> None:
        """The key of each event row's locator within its parse, with its row:
        the parse numbered in the order the parses are first read, its number
        and the locator's key (:func:`locator_keys`) joined."""
        locators = _array(table, "locator")
        rows = _indices(_all(event, pc.is_valid(locators)))
        if not len(rows):
            return
        parses = _array(table, "parse_id").take(rows)
        for parse in pc.unique(parses).to_pylist():
            self._parses.setdefault(parse, len(self._parses))
        known = pa.array(list(self._parses), pa.string())
        numbers = pc.index_in(parses, value_set=known)
        keys = pc.binary_join_element_wise(
            pc.cast(numbers, pa.string()),
            locator_keys(locators.take(rows)),
            _KEY_SEPARATOR,
        )
        self._locators.append((pc.add(rows, start), keys))

    def _duplicates(self) -> None:
        """An ID given again: an event, MatchClaim or Parse ID among all of
        these rows, an element's at its ``location``; a locator given again
        in its parse. Each at its later row."""
        super()._duplicates()
        rows, ids, locations = self._joined(self._elements, 3)
        later = self._again(pc.binary_join_element_wise(locations, ids, _KEY_SEPARATOR))
        for row, value, location in zip(
            _at(rows, later), _at(ids, later), _at(locations, later), strict=True
        ):
            self._found.add(
                row,
                0,
                TableProblem(
                    "duplicate_id",
                    row,
                    ("id",),
                    f"the ID '{value}' is given twice at '{location}'",
                ),
            )
        rows, keys = self._joined(self._locators, 2)
        parses = list(self._parses)
        later = self._again(keys)
        for row, key in zip(_at(rows, later), _at(keys, later), strict=True):
            number, locator = key.split("\x00", 1)
            self._found.add(
                row,
                5,
                TableProblem(
                    "duplicate_locator",
                    row,
                    ("locator",),
                    f"the locator '{locator_text(_locator_of_key(locator))}' is given "
                    f"twice in the parse '{parses[int(number)]}'",
                ),
            )


def _locator_of_key(key: str) -> list[dict[str, str | None] | None]:
    """The steps of a locator from its key (:func:`locator_keys`)."""
    steps: list[dict[str, str | None] | None] = []
    at = 0

    def spelled() -> str | None:
        nonlocal at
        if key[at] == "-":
            at += 1
            return None
        colon = key.index(":", at)
        length = int(key[at:colon])
        at = colon + 1 + length
        return key[colon + 1 : at]

    while at < len(key):
        if key[at] == "~":
            steps.append(None)
            at += 1
            continue
        name = spelled()
        steps.append({"name": name, "value": spelled()})
    return steps


_COLON = pa.scalar(":")
_NULL_STRING = pa.scalar("-")
_NULL_STEP = pa.scalar("~")


def _spelled(values: pa.Array) -> pa.Array:
    """Each string with its length before it (``5:track``), a null ``-``, so
    that spellings written one after another are told apart."""
    lengths = pc.cast(pc.utf8_length(values), pa.string())
    return pc.coalesce(
        pc.binary_join_element_wise(lengths, values, _COLON), _NULL_STRING
    )


def locator_keys(locators: pa.Array | pa.ChunkedArray) -> pa.Array:
    """One string per locator, equal for two locators exactly when their
    steps are, name and value, in order; null for a null locator.

    Each step is its name and its value, each spelled with its length
    before it, so that no two lists of steps share a key (an empty list's
    key is the empty string); a null step, name or value has a spelling of
    its own. Column-wise: the steps are spelled once and joined per list,
    never a scan per row.

    Args:
        locators: Locators of the registry's ``locator`` column
            (:data:`~timetoshare.tables.LOCATOR_TYPE`), chunked or not; a
            column of nulls alone may be of the null type.

    Returns:
        A string array, one key per locator.

    Raises:
        TypeError: If *locators* is no list of ``{name, value}`` steps.

    Examples:
        >>> import pyarrow as pa
        >>> from timetoshare.tables import LOCATOR_TYPE
        >>> keys = locator_keys(
        ...     pa.array([[{"name": "row", "value": "3"}], [], None], LOCATOR_TYPE)
        ... )
        >>> keys.to_pylist()
        ['3:row1:3', '', None]
    """
    if isinstance(locators, pa.ChunkedArray):
        locators = locators.combine_chunks()
    if pa.types.is_null(locators.type):
        return pa.nulls(len(locators), pa.string())
    try:
        lists = locators.cast(LOCATOR_TYPE)
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as error:
        raise TypeError(
            f"a locator is a list of steps, each a {{name, value}} struct of "
            f"strings ({LOCATOR_TYPE}), not {locators.type}"
        ) from error
    offsets = lists.offsets
    first = offsets[0].as_py()
    steps = lists.values.slice(first, offsets[-1].as_py() - first)
    spelled = pc.if_else(
        pc.is_valid(steps),
        pc.binary_join_element_wise(
            _spelled(pc.struct_field(steps, "name")),
            _spelled(pc.struct_field(steps, "value")),
            _EMPTY,
        ),
        _NULL_STEP,
    )
    per_list = pa.ListArray.from_arrays(pc.subtract(offsets, offsets[0]), spelled)
    return pc.if_else(
        pc.is_valid(lists),
        pc.binary_join(per_list, _EMPTY),
        pa.scalar(None, pa.string()),
    )


def locator_text(locator: Sequence[Mapping[str, Any] | None] | None) -> str:
    """A locator as a message writes it: each step ``name=value``, the steps
    joined by ``, `` (``track=1, message=4``); a null locator or step ``-``.

    Examples:
        >>> row, key = {"name": "row", "value": "3"}, {"name": "key", "value": "n12"}
        >>> locator_text([row, key])
        'row=3, key=n12'
        >>> locator_text(None)
        '-'
    """
    if locator is None:
        return "-"
    return ", ".join(
        "-" if step is None else f"{step['name']}={step['value']}" for step in locator
    )


def _event_numbers(
    found: _Found,
    table: pa.Table,
    timelines: pa.Array,
    manifest: _Manifest | None,
    event: pa.Array,
    seen: dict[Any, tuple[Any, Any]] | None = None,
) -> None:
    """The problems of an event row's axis (place 2), ``start`` (3) and
    ``duration`` (4): its row states the unit and the number type of both,
    never null here; a row without an axis has no numbers checked. ``seen``
    carries the axis of each timeline's first row across batches
    (:func:`_mismatched`)."""
    unit, number_type = _array(table, "unit"), _array(table, "number_type")
    admitted = _axis_admitted(unit, number_type)
    rows = _rows(_all(event, _not(admitted)))
    for row, row_unit, row_type in zip(
        rows, _at(unit, rows), _at(number_type, rows), strict=True
    ):
        column = "unit" if row_unit not in UNITS else "number_type"
        found.add(
            row,
            2,
            TableProblem(
                "invalid_coordinate",
                row,
                (column,),
                _axis_problem(row_unit, row_type),
            ),
        )
    admitted = _all(event, admitted)
    stated = _indices(admitted)
    axes = pa.table(
        {
            "order": stated,
            "row": stated,
            "timeline": timelines.take(stated),
            "unit": unit.take(stated),
            "number_type": number_type.take(stated),
        }
    )
    for cell in _mismatched(axes, manifest, seen):
        column = "unit" if cell["expected_unit"] != cell["unit"] else "number_type"
        found.add(
            cell["row"],
            2,
            TableProblem(
                "axis_mismatch",
                cell["row"],
                (column,),
                _mismatch(cell, manifest is not None),
            ),
        )
    for place, key, what in ((3, "start", "coordinate"), (4, "duration", "duration")):
        number = _array(table, key)
        checked = _all(admitted, pc.is_valid(number))
        held = _number_held(number, number_type)
        rows = _rows(_all(checked, _not(held)))
        for row, value, row_type in zip(
            rows, _at(number, rows), _at(number_type, rows), strict=True
        ):
            found.add(
                row,
                place,
                TableProblem(
                    "invalid_coordinate",
                    row,
                    (key,),
                    _number_problem(value, row_type, what),
                ),
            )
        if key == "duration":
            # A number holds its numerator or its value, never both.
            negative = _any(
                _held(pc.less(_member(number, "numerator"), _ZERO)),
                _held(pc.less(_member(number, "value"), _ZERO)),
            )
            for row in _rows(_all(checked, held, negative)):
                found.add(
                    row,
                    place,
                    TableProblem(
                        "invalid_duration", row, (key,), "the duration is negative"
                    ),
                )


def parse_problems(table: pa.Table) -> list[TableProblem]:
    """Every problem of a Parse table.

    The table's shape: its columns (``schema_violation``) and its nulls
    (``'<column>' is null``); each ID is valid and given once
    (``invalid_id``, ``duplicate_id``); a row naming a ``source`` states
    its ``source_integrity``, with both its ``algorithm`` and its ``digest``
    (``schema_violation``). The columns ``log`` and ``log_url`` may be
    missing, each by itself; where held, they are strings. Neither
    ``source`` nor ``log_url`` is checked to name a file. The values a
    writer writes in a canonical spelling (``parameters`` in RFC 8785 JSON,
    ``date`` in UTC with ``Z``) and the algorithm and digest of an integrity
    are read as given and not checked."""
    return _ParseCheck.problems_of(table)


class _ParseCheck(_BatchedCheck):
    """The check of :func:`parse_problems` over a Parse table read in
    batches (:class:`_BatchedCheck`); nothing is carried but the IDs."""

    _SCHEMA = PARSE_SCHEMA
    _REQUIRED = PARSE_REQUIRED
    _OPTIONAL = PARSE_OPTIONAL

    def _check(self, table: pa.Table, offset: int) -> None:
        found = self._found
        self._check_ids(_array(table, "id"), _int(offset))
        integrity = _array(table, "source_integrity")
        rows = _rows(_all(pc.is_valid(_array(table, "source")), pc.is_null(integrity)))
        for row in rows:
            found.add(
                row,
                1,
                TableProblem(
                    "schema_violation",
                    row,
                    ("source_integrity",),
                    "'source_integrity' is null where 'source' is given",
                ),
            )
        stated = pc.is_valid(integrity)
        for key in ("algorithm", "digest"):
            for row in _rows(_all(stated, pc.is_null(_member(integrity, key)))):
                found.add(
                    row,
                    1,
                    TableProblem(
                        "schema_violation",
                        row,
                        ("source_integrity", key),
                        f"'source_integrity' has no {key}",
                    ),
                )


def _differs(old: pa.Array, new: pa.Array) -> pa.Array:
    """Where two columns of one type hold different values, compared as the
    succession rule compares them: a coordinate cell by its unit, its number
    type and its exact value, a struct member by member, null equal to null
    alone."""
    nulls = pc.xor(pc.is_null(old), pc.is_null(new))
    kind = old.type
    if pa.types.is_struct(kind):
        both = _all(pc.is_valid(old), pc.is_valid(new))
        if {field.name for field in kind} == set(COORDINATE_KEYS):
            inner = _coordinates_differ(old, new)
        else:
            inner = _any(
                _not(both),
                *(
                    _differs(before, after)
                    for before, after in zip(old.flatten(), new.flatten(), strict=True)
                ),
            )
        return _any(nulls, _all(both, inner))
    if pa.types.is_list(kind):
        return _any(nulls, _lists_differ(old, new))
    if pa.types.is_nested(kind):
        raise TypeError(f"no comparison of values of the type {kind}")
    return _any(nulls, _held(pc.not_equal(old, new)))


def _lists_differ(old: pa.Array, new: pa.Array) -> pa.Array:
    """Where two lists, both stated, differ as lists whose order carries no
    meaning: an item of one is not matched by an equal item of the other,
    items compared as :func:`_differs` compares values (a MatchClaim's nodes
    in any order are the same nodes)."""
    new = new.cast(old.type)
    both = _all(pc.is_valid(old), pc.is_valid(new))
    lengths = pc.list_value_length(old)
    aligned = _indices(_all(both, _held(pc.equal(lengths, pc.list_value_length(new)))))
    # In stored order first; only the lists that differ there are compared
    # without regard to order, which reads their coordinate cells in Python.
    items = _differs(
        pc.list_flatten(old.take(aligned)), pc.list_flatten(new.take(aligned))
    )
    parents = pc.list_parent_indices(old.take(aligned)).cast(pa.int64())
    reordered = aligned.take(pc.unique(parents.filter(items)))
    candidates = _indices(
        _any(
            _all(both, _not(pc.is_in(_int_range(len(old)), value_set=aligned))),
            pc.is_in(_int_range(len(old)), value_set=reordered),
        )
    )
    codes = _succession_codes(
        pa.concat_arrays([old.take(candidates), new.take(candidates)])
    )
    unequal = pc.not_equal(codes[: len(candidates)], codes[len(candidates) :])
    return pc.is_in(_int_range(len(old)), value_set=candidates.filter(unequal))


def _succession_codes(values: pa.Array) -> pa.Array:
    """A code per value, two codes equal exactly where the succession rule
    reads the two values as the same: a coordinate cell by its unit, number
    type and exact value, a struct member by member, a list as its items in
    any order, null equal to null alone."""
    kind = values.type
    if pa.types.is_struct(kind):
        if {field.name for field in kind} == set(COORDINATE_KEYS):
            return _exact_codes(values)
        valid = pc.is_valid(values)
        return _combined(
            [
                pc.cast(valid, pa.int64()),
                *(
                    pc.if_else(valid, _succession_codes(member), _ZERO)
                    for member in values.flatten()
                ),
            ]
        )
    if pa.types.is_list(kind):
        lengths = pc.coalesce(pc.list_value_length(values), _ZERO32)
        offsets = pa.concat_arrays(
            [pa.array([0], pa.int32()), pc.cumulative_sum(lengths).cast(pa.int32())]
        )
        items = _succession_codes(pc.list_flatten(values))
        parents = pc.list_parent_indices(values).cast(pa.int64())
        order = pa.table({"list": parents, "code": items}).sort_by(
            [("list", "ascending"), ("code", "ascending")]
        )
        sorted_items = pc.cast(order.column("code").combine_chunks(), pa.string())
        joined = pc.binary_join(pa.ListArray.from_arrays(offsets, sorted_items), _COMMA)
        return _combined([pc.cast(pc.is_valid(values), pa.int64()), _dense(joined)])
    return _codes(values)


def _exact_codes(cells: pa.Array) -> pa.Array:
    """A code per coordinate cell, two codes equal exactly where the two
    cells have the same unit, number type and exact value (``2/4`` and
    ``1/2`` one code), a null cell one code of its own; each distinct cell
    is read in Python once."""
    raw = _codes(cells)
    firsts = _firsts(raw)
    numbered: dict[Any, int] = {}
    exact = []
    for cell in cells.take(firsts).to_pylist():
        key = (
            None
            if cell is None
            else (cell["unit"], cell["number_type"], coordinate_value(cell))
        )
        exact.append(numbered.setdefault(key, len(numbered)))
    return pa.array(exact, pa.int64()).take(raw)


def _coordinates_differ(old: pa.Array, new: pa.Array) -> pa.Array:
    """Where two coordinate cells, both stated, differ in unit, number type
    or exact value; a fraction whose members differ is compared exactly."""

    def member(cells: pa.Array, key: str) -> pa.Array:
        """A member of the coordinate cells, null where the cell is."""
        return _member(cells, key)

    unit = _differs(member(old, "unit"), member(new, "unit"))
    number_type = _differs(member(old, "number_type"), member(new, "number_type"))
    raw = {key: _differs(member(old, key), member(new, key)) for key in NUMBER_KEYS}
    kind = member(old, "number_type")
    is_int = _held(pc.equal(kind, _KINDS["int"]))
    is_float = _held(pc.equal(kind, _KINDS["float"]))
    axis = _any(unit, number_type)
    respelled = _all(
        pc.is_valid(old),
        pc.is_valid(new),
        _not(axis),
        _not(is_int),
        _not(is_float),
        _any(raw["numerator"], raw["denominator"]),
    )
    rows = _rows(respelled)
    unequal = [
        row
        for row, before, after in zip(rows, _at(old, rows), _at(new, rows), strict=True)
        if coordinate_value(before) != coordinate_value(after)
    ]
    exact = pc.is_in(
        pa.array(range(len(old)), pa.int64()),
        value_set=pa.array(unequal, pa.int64()),
    )
    return _any(
        axis,
        _all(is_int, raw["numerator"]),
        _all(is_float, raw["value"]),
        exact,
    )


def succession_problems(old: pa.Table, new: pa.Table) -> list[TableProblem]:
    """Every breach of the succession rule by ``new`` written over ``old``.

    Both are checked MatchClaim tables. A MatchClaim is its ID alone; a column
    the type does not declare takes no part. Every MatchClaim of ``old`` is
    in ``new``, and its row has the same value in every column but
    ``provenance``; a coordinate is the same when its unit, number type and
    exact value are, so ``2/4`` and ``1/2`` are one coordinate; the order of
    a MatchClaim's nodes carries no meaning, so its nodes written in another
    order are the same nodes. The rows of ``new`` are reported by their
    index in ``new``.
    """
    _readable(new, MATCH_CLAIM_SCHEMA.names)
    _readable(old, MATCH_CLAIM_SCHEMA.names)
    columns = [name for name in MATCH_CLAIM_SCHEMA.names if name != "provenance"]
    old_ids = _array(old, "id")
    successors = _first_rows(_array(new, "id"), old_ids)
    found = _Found()
    rows = _rows(pc.is_null(successors))
    for row, value in zip(rows, _at(old_ids, rows), strict=True):
        found.add(
            row,
            0,
            TableProblem(
                "succession_missing",
                None,
                ("id",),
                f"the MatchClaim '{value}' is missing",
            ),
        )
    kept = _indices(pc.is_valid(successors))
    later = successors.take(kept)
    for place, column in enumerate(columns, 1):
        differs = _indices(
            _differs(_array(old, column).take(kept), _array(new, column).take(later))
        )
        for row, successor, value in zip(
            kept.take(differs).to_pylist(),
            later.take(differs).to_pylist(),
            old_ids.take(kept.take(differs)).to_pylist(),
            strict=True,
        ):
            found.add(
                row,
                place,
                TableProblem(
                    "succession_changed",
                    successor,
                    (column,),
                    f"the MatchClaim '{value}' changed its '{column}'",
                ),
            )
    return found.problems()


def _first(problems: list[TableProblem]) -> None:
    if problems:
        raise TableError(problems[0])


def check_match_claims(
    table: pa.Table, manifest: Mapping[str, Any] | None = None
) -> None:
    """Raise ``TableError`` for the first problem of a MatchClaim table."""
    _first(match_claim_problems(table, manifest))


def check_registry(
    table: pa.Table,
    manifest: Mapping[str, Any] | None = None,
    *,
    projected_timelines: Collection[str] | None = None,
) -> None:
    """Raise ``TableError`` for the first problem of a registry
    (:func:`registry_problems`)."""
    _first(registry_problems(table, manifest, projected_timelines=projected_timelines))


def check_parses(table: pa.Table) -> None:
    """Raise ``TableError`` for the first problem of a Parse table."""
    _first(parse_problems(table))


def check_succession(old: pa.Table, new: pa.Table) -> None:
    """Raise ``TableError`` for the first breach of the succession rule."""
    _first(succession_problems(old, new))
