"""Tables built from rows the way a writer writes them."""

from __future__ import annotations

from typing import Any

import pyarrow as pa

from timetoshare.tables import PARSE_OPTIONAL, PARSE_SCHEMA


def table_of(rows: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
    """The table of ``rows`` in ``schema``, without an optional column no row
    fills: a Parse table whose runs keep no log holds neither ``log`` nor
    ``log_url``, as a writer leaves out a column it has nothing for."""
    table = pa.Table.from_pylist(rows, schema=schema)
    optional = PARSE_OPTIONAL if schema.equals(PARSE_SCHEMA) else ()
    return table.drop_columns(
        [name for name in optional if table.column(name).null_count == len(table)]
    )
