"""The table types of a TimeToShare package: the registry, the Parse
table, the pre-parsed tables and the MatchClaim tables.

A package's registry holds one row per resolvable ID: an event row for each
event (its timeline, its position on the root's axis, its parse, the
pre-parsed table holding its content and, for a Projection, the event it
stands for), a non-event row for each element of the manifests, each
MatchClaim and each parse. The Parse table records each parse, a run of a
parser over a source file or of a tool without one; a pre-parsed table holds
the content of events of one type by their IDs, and a kind whose events hold
nothing but their IDs has none; a manifest names its MatchClaims in a
MatchClaim table. This module declares their columns, read from the
schema's ``tables.json``, reads a table, a file or a folder of files,
keeping the rows of some timelines or IDs (``read_table``), checks a table
(alone, or against a manifest, rows of its other timelines passed over: a
shared file is read filtered first), checks a package whole
(``package_problems``), finds the root of a manifest (``package_root_of``),
keys and writes a locator (``locator_keys``, ``locator_text``), resolves an
ID (``resolve``), writes a registry file in the order its rows are
given (``RegistryWriter``, ``write_registry``) and builds, rewrites and
checks its non-event rows
(``non_event_rows``, ``write_non_event_rows``, ``stale_non_event_rows``),
checks the succession rule
between a table and the one written over it, and derives the
AlignmentAnchors and potential MatchStamps of a MatchClaim table under the
belief filter.

It needs pyarrow: install the extra, ``pip install "timetoshare[tables]"``.
"""

from __future__ import annotations

try:
    import pyarrow  # noqa: F401
except ImportError as error:  # pragma: no cover - depends on the environment
    raise ImportError(
        'timetoshare.tables needs pyarrow: pip install "timetoshare[tables]"'
    ) from error

from .anchors import (
    AlignmentAnchor,
    PotentialMatchStamp,
    TimelineCoordinate,
    alignment_anchors,
    believed_rows,
    potential_matchstamps,
)
from .checks import (
    TableCode,
    TableError,
    TableProblem,
    check_match_claims,
    check_parses,
    check_registry,
    check_succession,
    locator_keys,
    locator_text,
    match_claim_problems,
    parse_problems,
    registry_problems,
    row_provenance,
    succession_problems,
)
from .columns import (
    BELIEF_KEYS,
    BELIEF_TYPE,
    CHUNK_SENTINEL,
    COORDINATE_KEYS,
    COORDINATE_TYPE,
    ELEMENT_KINDS,
    INTEGRITY_TYPE,
    LOCATOR_TYPE,
    MATCH_CLAIM_COLUMNS,
    MATCH_CLAIM_REQUIRED,
    MATCH_CLAIM_SCHEMA,
    NODE_KEYS,
    NODE_TYPE,
    NOMATCH_SENTINEL,
    NON_EVENT_KINDS,
    NUMBER_KEYS,
    NUMBER_MEMBERS,
    NUMBER_TYPE,
    PARSE_COLUMNS,
    PARSE_OPTIONAL,
    PARSE_REQUIRED,
    PARSE_SCHEMA,
    PROJECTION_OF_TYPE,
    PROVENANCE_KEYS,
    PROVENANCE_TYPE,
    REGISTRY_COLUMNS,
    REGISTRY_EVENT_REQUIRED,
    REGISTRY_REQUIRED,
    REGISTRY_SCHEMA,
    TABLES_DOCUMENT,
    coordinate_value,
    fixture_path,
    number_cell,
    tables_path,
)
from .package import (
    PACKAGE_FILE,
    TYPE_METADATA_KEY,
    VERSION_METADATA_KEY,
    PackageCode,
    PackageProblem,
    is_table_resource,
    package_fixture_path,
    package_problems,
    read_table,
    table_files,
)
from .registry import (
    RegistryWriter,
    Resolution,
    non_event_rows,
    package_root_of,
    resolve,
    stale_non_event_rows,
    write_non_event_rows,
    write_registry,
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
    "read_table",
    "table_files",
    "BELIEF_KEYS",
    "BELIEF_TYPE",
    "CHUNK_SENTINEL",
    "COORDINATE_KEYS",
    "COORDINATE_TYPE",
    "ELEMENT_KINDS",
    "PARSE_COLUMNS",
    "PARSE_OPTIONAL",
    "PARSE_REQUIRED",
    "PARSE_SCHEMA",
    "NODE_KEYS",
    "NODE_TYPE",
    "NON_EVENT_KINDS",
    "INTEGRITY_TYPE",
    "LOCATOR_TYPE",
    "MATCH_CLAIM_COLUMNS",
    "MATCH_CLAIM_REQUIRED",
    "MATCH_CLAIM_SCHEMA",
    "NOMATCH_SENTINEL",
    "NUMBER_KEYS",
    "NUMBER_MEMBERS",
    "NUMBER_TYPE",
    "PROJECTION_OF_TYPE",
    "PROVENANCE_KEYS",
    "PROVENANCE_TYPE",
    "REGISTRY_COLUMNS",
    "REGISTRY_EVENT_REQUIRED",
    "REGISTRY_REQUIRED",
    "REGISTRY_SCHEMA",
    "TABLES_DOCUMENT",
    "AlignmentAnchor",
    "PotentialMatchStamp",
    "RegistryWriter",
    "Resolution",
    "TableCode",
    "TableError",
    "TableProblem",
    "TimelineCoordinate",
    "alignment_anchors",
    "believed_rows",
    "check_parses",
    "check_match_claims",
    "check_registry",
    "check_succession",
    "coordinate_value",
    "parse_problems",
    "fixture_path",
    "locator_keys",
    "locator_text",
    "non_event_rows",
    "package_root_of",
    "match_claim_problems",
    "number_cell",
    "potential_matchstamps",
    "registry_problems",
    "resolve",
    "row_provenance",
    "stale_non_event_rows",
    "succession_problems",
    "tables_path",
    "write_non_event_rows",
    "write_registry",
]
