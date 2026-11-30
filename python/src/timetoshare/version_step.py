"""The version step a change to a repository of manifests requires.

A dataset's manifests and tables carry no version of their data: the
release tags of the repository that holds them version them together. A
release compares the tree of the last tag with the new one, every manifest
and every table of the repository, by value in the complete form and
canonical order, elements matched by their IDs:

- removing anything with an ID, a group member, a statement pair, a prefix
  of ``@context``, a row of a table or a manifest file is a **major** step;
  changing an ID is a removal and an addition;
- adding any of these, and editing what an element states (corrections
  included), is a **minor** step;
- a belief, a ``name``, ``meta``, anything in ``graphical`` other than named
  timestamps, named MatchStamps and their alignment anchors (an elision
  included), and a resource's ``url`` changed for the same bytes are a
  **patch**;
- another form or serialization of the same value, comments included, is
  no step at all: numbers compare by exact value wherever the format reads
  a number (``2``, ``2.0``, ``[2, 1]`` and ``[4, 2]`` are one value), while
  ``meta`` and the literals of statements and provenance compare as written;
- giving an ID to an element of another type, or again after its element
  was removed, is **refused**. Two states show the first; ``git_step`` with
  ``history=True`` reads the tags of the repository for the second.

A file that is a manifest in one state and cannot be read in the other is
**undetermined**, as is a changed table that cannot be compared by rows.

In each state a manifest file is a file named ``<name>.tts.yaml``,
``.tts.yml`` or ``.tts.json``, or a ``.yaml``, ``.yml`` or ``.json`` file
other than ``package.yaml`` whose top-level mapping holds ``timetoshare``,
as manifests were named before ``.tts.<ext>``, so that a state holding
manifests of either naming is compared whole. Manifests are matched by their
path without ``.tts.<ext>``, or without ``.yaml``, ``.yml`` or ``.json``
(``bach/bwv1007/manifest.yaml`` is ``bach/bwv1007/manifest``). Renaming
a manifest file is a removal and an addition where that path changes:
``bach/bwv1007/manifest.yaml`` renamed ``bach/bwv1007.tts.yaml`` is both,
renamed ``bach/bwv1007/manifest.tts.yaml`` it is one manifest compared.

``manifest_step`` compares two manifests, ``tree_step`` two directories and
``git_step`` two git references (or a reference and the staged changes). Each
change is a :class:`Finding`; a :class:`StepReport` holds them with the step
they require together. ``touches_data`` tells from the staged paths alone,
before any comparison, whether the staged change touches a file
``git_step`` reads: a manifest file, a ``package.yaml``, or a file one of
them names.
"""

from __future__ import annotations

import copy
import json
import math
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ._urls import PACKAGE_FILE, is_manifest_name, manifest_key, package_path
from .defaults import DEFAULTS, complete
from .ids import CONTAINERS, ID_POSITIONS, definitions_of, with_bare_ids
from .manifest import canonical_order, fraction_pair
from .serialization import loads
from .validate import SCHEMA_VERSION, load_schema

__all__ = [
    "STEPS",
    "Finding",
    "StepReport",
    "git_step",
    "manifest_step",
    "touches_data",
    "tree_step",
]

STEPS = ("none", "patch", "minor", "major")
"""The version steps, from the smallest to the largest."""

REFUSED = "refused"
"""The step of a change no release may make: an ID given to another element
type, or again after its element was removed."""

UNDETERMINED = "undetermined"
"""The step of a change this package cannot judge: a table it cannot read, a
manifest of another format version, a manifest that no longer reads."""

TABLE_TYPES = ("MatchClaim", "Registry")
"""The table types whose rows are compared by their ``id``: a manifest's
MatchClaim tables and a package's registry (its event rows)."""

_RANK = {step: rank for rank, step in enumerate(STEPS)}

_ELEMENT_POSITIONS = frozenset(
    definition
    for definition, member, shape in ID_POSITIONS
    if member == "id" and shape == "id"
)
"""The definitions whose ``id`` member holds their own ID; a member ``id``
that names another element (an address's) has the shape ``ref``."""

_HELD: dict[str, dict[str, tuple[str, str]]] = {}
for _definition, _member, _holding, _child in CONTAINERS:
    _HELD.setdefault(_definition, {})[_member] = (_holding, _child)

_DISPLAYED = ("Timestamp", "AlignmentAnchor")
"""The elements of ``graphical`` whose ``display`` is styling."""


@dataclass(frozen=True)
class Finding:
    """One change between two states of a repository of manifests.

    Attributes:
        kind: What changed, for example ``removed``, ``added``, ``edited``,
            ``belief`` or ``removed_row``.
        step: The step it requires, one of ``STEPS``, or ``"refused"`` or
            ``"undetermined"``.
        path: The manifest file's path relative to the tree, POSIX, or the
            path given to ``manifest_step``.
        id: The bare ID of the element it concerns; ``None`` for the
            manifest itself or a manifest file.
        detail: The change in words, one line.
    """

    kind: str
    step: str
    path: str
    id: str | None
    detail: str


@dataclass(frozen=True)
class StepReport:
    """The step a change requires, and the findings it rests on.

    Attributes:
        step: The highest step of all findings, one of ``STEPS``;
            ``"none"`` without findings.
        findings: Every finding, sorted by path, kind and ID.
        refused: Whether a finding is refused.
        undetermined: Whether a finding could not be judged.
        scope: Where every finding lies: the file's name without
            ``.tts.<ext>`` when all lie in one manifest file (``op106`` for
            ``bpsd/op106.tts.yaml``; the folder's name for a
            ``manifest.yaml``, ``.yml`` or ``.json`` in one, as manifests
            were named before ``.tts.<ext>``: ``bwv1007`` for
            ``bach/bwv1007/manifest.yaml``; the stem of any other file), else the
            first path component when all lie under one top folder
            (``bpsd``), else ``None``.
    """

    step: str
    findings: tuple[Finding, ...]
    refused: bool
    undetermined: bool
    scope: str | None

    @classmethod
    def of(cls, findings: list[Finding] | tuple[Finding, ...]) -> StepReport:
        """The report of a set of findings."""
        ordered = tuple(sorted(findings, key=_finding_key))
        ranks = [_RANK[f.step] for f in ordered if f.step in _RANK]
        return cls(
            step=STEPS[max(ranks, default=0)],
            findings=ordered,
            refused=any(f.step == REFUSED for f in ordered),
            undetermined=any(f.step == UNDETERMINED for f in ordered),
            scope=_scope(ordered),
        )

    def to_dict(self) -> dict[str, Any]:
        """The report as a JSON value."""
        return {
            "step": self.step,
            "scope": self.scope,
            "refused": self.refused,
            "undetermined": self.undetermined,
            "findings": [
                {
                    "kind": f.kind,
                    "step": f.step,
                    "path": f.path,
                    "id": f.id,
                    "detail": f.detail,
                }
                for f in self.findings
            ],
        }


def _finding_key(finding: Finding) -> tuple[str, str, str, str]:
    return (finding.path, finding.kind, finding.id or "", finding.detail)


def _scope(findings: tuple[Finding, ...]) -> str | None:
    paths = {PurePosixPath(f.path) for f in findings if f.path}
    if not paths or len(paths) != len({f.path for f in findings}):
        return None
    if len(paths) == 1:
        (path,) = paths
        if is_manifest_name(path.name):
            return manifest_key(path.name) or None
        if (
            path.stem == "manifest"
            and path.suffix in _PLAIN_SUFFIXES
            and len(path.parts) > 1
        ):
            # A folder's manifest.<ext>, the naming before .tts.<ext>.
            return path.parent.name
        return path.stem or None
    tops = {path.parts[0] for path in paths if len(path.parts) > 1}
    if len(tops) == 1 and all(len(path.parts) > 1 for path in paths):
        return next(iter(tops))
    return None


def _exact(value: Fraction) -> list[Any]:
    return ["\u0000", value.numerator, value.denominator]


def _text(value: Any) -> str:
    """A key equal for two values exactly when they are equal.

    Object keys are sorted. A number the format reads by value stands as a
    ``Fraction`` (:func:`_by_value`), equal to another of equal value
    whatever its spelling; every other integer, float and boolean is
    compared as written.
    """
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=_exact)


# Numbers by value -----------------------------------------------------------

_NUMBERS = ("integer", "number")

_AS_WRITTEN = frozenset({"@context", "meta", "statements", "provenance"})
"""Members whose values are compared as written: their literals are data."""


@cache
def _definitions() -> dict[str, Any]:
    return load_schema()["$defs"]


def _resolved(node: Any) -> Mapping[str, Any] | None:
    """A schema node with its ``$ref`` followed; ``None`` outside the manifest's."""
    seen = 0
    while isinstance(node, Mapping) and "$ref" in node and seen < 16:
        reference = node["$ref"]
        if not isinstance(reference, str) or not reference.startswith("#/$defs/"):
            return None
        node = _definitions().get(reference.removeprefix("#/$defs/"))
        seen += 1
    return node if isinstance(node, Mapping) else None


def _branches(node: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    found = []
    for key in ("allOf", "oneOf", "anyOf"):
        for branch in node.get(key, ()):
            resolved = _resolved(branch)
            if resolved is not None:
                found.append(resolved)
    return found


def _admits(node: Mapping[str, Any], value: Any) -> bool:
    """Whether a node admits ``value`` as a number: a JSON number or a pair."""
    kinds = node.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if isinstance(value, list):
        if "array" in kinds and "prefixItems" in node:
            prefix = [_resolved(item) or {} for item in node["prefixItems"]]
            return len(prefix) == 2 and all(i.get("type") == "integer" for i in prefix)
    elif any(kind in _NUMBERS for kind in kinds):
        return True
    return any(_admits(branch, value) for branch in _branches(node))


def _number_of(node: Mapping[str, Any], value: Any) -> Fraction | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, list):
        pair = fraction_pair(value)
        return pair if pair is not None and _admits(node, value) else None
    if isinstance(value, int) or (isinstance(value, float) and math.isfinite(value)):
        return Fraction(value) if _admits(node, value) else None
    return None


def _member_schemas(
    node: Mapping[str, Any], value: Mapping[str, Any]
) -> tuple[dict[str, Any], Any]:
    """The schemas of an object's members, and of any further member."""
    members: dict[str, Any] = {}
    further: Any = None
    pending = [node]
    while pending:
        current = pending.pop(0)
        members = {**current.get("properties", {}), **members}
        extra = current.get("additionalProperties")
        if further is None and isinstance(extra, Mapping):
            further = extra
        for branch in _branches(current):
            const = branch.get("properties", {}).get("type", {}).get("const")
            if const is None or const == value.get("type"):
                pending.append(branch)
    return members, further


def _items(node: Mapping[str, Any]) -> Any:
    if isinstance(node.get("items"), Mapping):
        return node["items"]
    for branch in _branches(node):
        if isinstance(branch.get("items"), Mapping):
            return branch["items"]
    return None


def _by_value(schema: Any, value: Any) -> Any:
    """A value with every number the format reads by value as a ``Fraction``.

    Guided by the schema: where a node admits a number, an integer, a float
    and a Fraction pair of equal value become one ``Fraction`` (``2``,
    ``2.0``, ``[2, 1]`` and ``[4, 2]`` alike); a list of two integers where
    the schema admits no pair stays a list. ``meta``, ``statements``,
    ``provenance`` and ``@context`` keep every literal as written.
    """
    node = _resolved(schema)
    if node is None:
        return value
    number = _number_of(node, value)
    if number is not None:
        return number
    if isinstance(value, Mapping):
        members, further = _member_schemas(node, value)
        return {
            key: item
            if key in _AS_WRITTEN
            else _by_value(members.get(key, further), item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        items = _items(node)
        return [_by_value(items, item) for item in value]
    return value


# Elements -------------------------------------------------------------------


@dataclass(frozen=True)
class _Element:
    """An element with an ID, its nested elements cut out of its content."""

    definition: str
    content: dict[str, Any]
    owner: str | None
    place: tuple[str, ...]
    graphical: bool


_CUT = object()
"""Stands for an element cut out of the content of the one that holds it."""


class _Elements:
    """Every element with an ID of one manifest, and the manifest's own content."""

    def __init__(self, manifest: Mapping[str, Any]) -> None:
        self.found: dict[str, _Element] = {}
        root = {key: value for key, value in manifest.items() if key != "id"}
        self.root: dict[str, Any] = self._cut(root, "Manifest", None, (), False, True)

    def _cut(
        self,
        value: Any,
        definition: str,
        owner: str | None,
        place: tuple[str, ...],
        graphical: bool,
        root: bool = False,
    ) -> Any:
        if not isinstance(value, Mapping):
            return value
        definitions = definitions_of(definition, value)
        own = value.get("id")
        is_element = (
            not root
            and isinstance(own, str)
            and any(name in _ELEMENT_POSITIONS for name in definitions)
        )
        holder, at = (own, ()) if is_element else (owner, place)
        holds: dict[str, tuple[str, str]] = {}
        for name in definitions:
            holds.update(_HELD.get(name, {}))
        content: dict[str, Any] = {}
        for key, member in value.items():
            if key not in holds:
                content[key] = member
                continue
            holding, child = holds[key]
            inside = graphical or child == "Graphical"
            kept = self._holding(member, holding, child, holder, (*at, key), inside)
            # A list or object left empty once its elements are cut out says
            # nothing an absent one does not: its elements are compared alone.
            if kept is not _CUT and (holding == "one" or kept):
                content[key] = kept
        if not is_element:
            return content
        self.found[own] = _Element(definition, content, owner, place, graphical)
        return _CUT

    def _holding(
        self,
        value: Any,
        holding: str,
        child: str,
        owner: str | None,
        place: tuple[str, ...],
        graphical: bool,
    ) -> Any:
        if holding == "one":
            return self._cut(value, child, owner, place, graphical)
        if holding == "list" and isinstance(value, list):
            cut = (self._cut(item, child, owner, place, graphical) for item in value)
            return [item for item in cut if item is not _CUT]
        if holding == "values" and isinstance(value, Mapping):
            return {
                key: kept
                for key, item in value.items()
                if (kept := self._cut(item, child, owner, place, graphical)) is not _CUT
            }
        return value


def _prepared(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """A manifest with bare IDs, in the complete form and in canonical order,
    its numbers by value."""
    prepared = canonical_order(complete(with_bare_ids(manifest)))
    if not isinstance(prepared.get("graphical"), Mapping):
        prepared["graphical"] = {}
    for key, value in DEFAULTS["graphical"].items():
        prepared["graphical"].setdefault(key, json.loads(json.dumps(value)))
    return _by_value({"$ref": "#/$defs/Manifest"}, prepared)


def _named(element: _Element | None, id: str | None) -> str:
    if element is None or id is None:
        return "the manifest"
    return f"{element.definition} #{id}"


class _Comparison:
    """The findings between two manifests of one path."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.findings: list[Finding] = []

    def add(self, kind: str, step: str, id: str | None, detail: str) -> None:
        self.findings.append(Finding(kind, step, self.path, id, detail))

    def manifests(self, old: Mapping[str, Any], new: Mapping[str, Any]) -> None:
        old, new = _prepared(old), _prepared(new)
        before, after = _Elements(old), _Elements(new)
        old_id, new_id = old.get("id"), new.get("id")
        if old_id != new_id:
            if old_id is not None:
                self.add("removed", "major", old_id, f"the manifest's ID #{old_id}")
            if new_id is not None:
                self.add("added", "minor", new_id, f"the manifest's ID #{new_id}")
        self._root(before.root, after.root)
        for id in sorted(before.found.keys() | after.found.keys()):
            self._element(id, before.found.get(id), after.found.get(id))

    def _root(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        old, new = dict(old), dict(new)
        for key in ("timetoshare", "$schema"):
            old.pop(key, None)
            new.pop(key, None)
        self._context(old.pop("@context", None), new.pop("@context", None))
        old_graphical, new_graphical = old.pop("graphical"), new.pop("graphical")
        changed = _changed_keys(old_graphical, new_graphical)
        if changed:
            self.add("graphic", "patch", None, "graphical: " + ", ".join(changed))
        self._content(None, None, old, new)

    def _context(self, old: Any, new: Any) -> None:
        old = old if isinstance(old, Mapping) else {}
        new = new if isinstance(new, Mapping) else {}
        for prefix in sorted(old.keys() | new.keys()):
            if prefix not in new:
                self.add("removed_prefix", "major", None, f"the prefix {prefix}")
            elif prefix not in old:
                self.add("added_prefix", "minor", None, f"the prefix {prefix}")
            elif _text(old[prefix]) != _text(new[prefix]):
                self.add("edited", "minor", None, f"the IRI of the prefix {prefix}")

    def _element(self, id: str, old: _Element | None, new: _Element | None) -> None:
        if old is not None and new is not None and old.definition != new.definition:
            self.add(
                "reused_id",
                REFUSED,
                id,
                f"#{id} was a {old.definition} and is now a {new.definition}",
            )
            return
        either = old or new
        assert either is not None
        if either.definition == "Elision" and (old is None or new is None):
            done = "removed" if new is None else "added"
            self.add("graphic", "patch", id, f"{_named(either, id)} {done}")
            return
        if new is None:
            self.add("removed", "major", id, f"{_named(old, id)} removed")
            return
        if old is None:
            self.add("added", "minor", id, f"{_named(new, id)} added")
            return
        if (old.owner, old.place) != (new.owner, new.place):
            where = f"#{new.owner}" if new.owner else "the manifest"
            self.add("edited", "minor", id, f"{_named(new, id)} now held by {where}")
        self._content(id, new, old.content, new.content)

    def _content(
        self,
        id: str | None,
        element: _Element | None,
        old: dict[str, Any],
        new: dict[str, Any],
    ) -> None:
        """Compare an element's own content, nested elements cut out."""
        name = _named(element, id)
        old, new = dict(old), dict(new)
        if element is not None and element.definition == "Elision":
            changed = _changed_keys(old, new)
            if changed:
                self.add("graphic", "patch", id, f"{name}: " + ", ".join(changed))
            return
        if element is not None and element.definition in _DISPLAYED:
            if _text(old.pop("display", None)) != _text(new.pop("display", None)):
                self.add("graphic", "patch", id, f"the display of {name}")
        if element is not None and element.definition == "Resource":
            if self._moved(id, old, new):
                return
        if _text(old.pop("name", None)) != _text(new.pop("name", None)):
            self.add("label", "patch", id, f"the name of {name}")
        if _text(old.pop("meta", None)) != _text(new.pop("meta", None)):
            self.add("meta", "patch", id, f"the meta of {name}")
        if element is not None and element.definition == "Group":
            self._members(id, name, old.pop("members", None), new.pop("members", None))
        self._statements(
            id, name, old.pop("statements", None), new.pop("statements", None)
        )
        self._provenance(
            id, name, old.pop("provenance", None), new.pop("provenance", None)
        )
        changed = _changed_keys(old, new)
        if changed:
            self.add("edited", "minor", id, f"{name}: " + ", ".join(changed))

    def _moved(self, id: str | None, old: dict[str, Any], new: dict[str, Any]) -> bool:
        """Whether a resource's one change is its ``url``, for the same bytes."""
        integrity = old.get("integrity")
        rest_old = {key: value for key, value in old.items() if key != "url"}
        rest_new = {key: value for key, value in new.items() if key != "url"}
        if (
            integrity is None
            or _text(old.get("url")) == _text(new.get("url"))
            or _text(rest_old) != _text(rest_new)
        ):
            return False
        self.add(
            "moved",
            "patch",
            id,
            f"Resource #{id} moved from {old.get('url')} to {new.get('url')}",
        )
        return True

    def _members(self, id: str | None, name: str, old: Any, new: Any) -> None:
        old_members = (
            Counter(_text(m) for m in old) if isinstance(old, list) else Counter()
        )
        new_members = (
            Counter(_text(m) for m in new) if isinstance(new, list) else Counter()
        )
        for member in sorted((old_members - new_members).elements()):
            self.add(
                "removed_member", "major", id, f"member #{json.loads(member)} of {name}"
            )
        for member in sorted((new_members - old_members).elements()):
            self.add(
                "added_member", "minor", id, f"member #{json.loads(member)} of {name}"
            )

    def _statements(self, id: str | None, name: str, old: Any, new: Any) -> None:
        old = old if isinstance(old, Mapping) else {}
        new = new if isinstance(new, Mapping) else {}
        for prop in sorted(old.keys() | new.keys()):
            before = Counter(_value_key(v) for v in _listed(old.get(prop)))
            after = Counter(_value_key(v) for v in _listed(new.get(prop)))
            gone, came = before - after, after - before
            if gone and came:
                self.add("edited_pair", "minor", id, f"pair {prop} of {name}")
                continue
            for _ in gone.elements():
                self.add("removed_pair", "major", id, f"pair {prop} of {name}")
            for _ in came.elements():
                self.add("added_pair", "minor", id, f"pair {prop} of {name}")
        before_nodes = dict(_node_provenance(old, ()))
        after_nodes = dict(_node_provenance(new, ()))
        for at in sorted(before_nodes.keys() & after_nodes.keys()):
            self._provenance(id, name, before_nodes[at], after_nodes[at])

    def _provenance(self, id: str | None, name: str, old: Any, new: Any) -> None:
        before, after = _entries(old), _entries(new)
        if before.keys() != after.keys():
            self.add("edited", "minor", id, f"the provenance of {name}")
        for key in sorted(before.keys() & after.keys()):
            old_beliefs, new_beliefs = before[key], after[key]
            for actor in sorted(old_beliefs.keys() | new_beliefs.keys()):
                if actor not in new_beliefs:
                    done = "removed"
                elif actor not in old_beliefs:
                    done = "added"
                elif old_beliefs[actor] != new_beliefs[actor]:
                    done = "changed"
                else:
                    continue
                self.add("belief", "patch", id, f"a belief of {actor} {done} on {name}")


def _listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _without_provenance(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _without_provenance(item)
            for key, item in value.items()
            if key != "provenance"
        }
    if isinstance(value, list):
        return [_without_provenance(item) for item in value]
    return value


def _value_key(value: Any) -> str:
    """A statement's value as compared: a value node without its provenance."""
    return _text(_without_provenance(value))


def _node_provenance(
    value: Any, at: tuple[str, ...]
) -> Iterator[tuple[tuple[str, ...], Any]]:
    """The provenance of every value node, by the path of properties and values."""
    if isinstance(value, Mapping):
        if "provenance" in value and at:
            yield at, value["provenance"]
        for key, item in value.items():
            if key != "provenance":
                yield from _node_provenance(item, (*at, key))
    elif isinstance(value, list):
        for item in value:
            yield from _node_provenance(item, (*at, _value_key(item)))


def _entries(value: Any) -> dict[str, dict[str, str]]:
    """Provenance entries by their content without beliefs, each actor's belief."""
    found: dict[str, dict[str, str]] = {}
    for entry in _listed(value):
        if not isinstance(entry, Mapping):
            found[_text(entry)] = {}
            continue
        rest = {key: item for key, item in entry.items() if key != "beliefs"}
        beliefs: dict[str, str] = {}
        for belief in _listed(entry.get("beliefs")):
            if isinstance(belief, Mapping):
                actor = belief.get("actor")
                beliefs[actor if isinstance(actor, str) else _text(actor)] = _text(
                    belief
                )
        found[_text(rest)] = beliefs
    return found


def _changed_keys(old: Any, new: Any) -> list[str]:
    old = old if isinstance(old, Mapping) else {}
    new = new if isinstance(new, Mapping) else {}
    return [
        key
        for key in sorted(old.keys() | new.keys())
        if key not in old or key not in new or _text(old[key]) != _text(new[key])
    ]


def manifest_step(
    old: Mapping[str, Any], new: Mapping[str, Any], path: str = ""
) -> tuple[Finding, ...]:
    """Compare two states of one manifest.

    Both are read with bare IDs, in the complete form and in canonical order,
    so the minimal and the complete form of one manifest, or two
    serializations of it, give no finding. Elements are matched by ID at any
    depth, each compared without the elements it holds, which are compared
    on their own. ``timetoshare`` and ``$schema`` take no part; a manifest
    declaring a format version this package does not read gives one finding
    ``unsupported_version``, undetermined.

    Args:
        old: The earlier manifest, as ``loads`` reads it.
        new: The later manifest.
        path: The manifest file's path, written into every finding.

    Returns:
        The findings, sorted by path, kind and ID.

    Raises:
        FileIdError: If an ID of either manifest is not written as one.
        ValueError: If either manifest cannot be put in canonical order.
    """
    for manifest in (old, new):
        version = manifest.get("timetoshare")
        if version != SCHEMA_VERSION:
            return (
                Finding(
                    "unsupported_version",
                    UNDETERMINED,
                    path,
                    None,
                    f"a manifest declares the version {version!r}; this package "
                    f"reads {SCHEMA_VERSION}",
                ),
            )
    comparison = _Comparison(path)
    comparison.manifests(old, new)
    return tuple(sorted(comparison.findings, key=_finding_key))


def _unchanged(manifest: Mapping[str, Any], path: str) -> tuple[Finding, ...]:
    """``manifest_step(manifest, manifest, path)`` without the comparison,
    which finds nothing in a manifest compared with itself: the finding of
    another format version, or the error preparing the manifest raises.

    Raises:
        FileIdError: If an ID of the manifest is not written as one.
        ValueError: If the manifest cannot be put in canonical order.
    """
    if manifest.get("timetoshare") != SCHEMA_VERSION:
        return manifest_step(manifest, manifest, path)
    _Elements(_prepared(manifest))
    return ()


# Trees ----------------------------------------------------------------------


def _manifest_of(text: bytes) -> dict[str, Any] | None:
    """The manifest a file's bytes hold; ``None`` for a file that is none.

    Raises:
        ValueError: If the bytes cannot be read as JSON or YAML text.
    """
    try:
        value = loads(text.decode("utf-8"))
    except TypeError as error:
        raise ValueError(str(error)) from error
    if not isinstance(value, dict) or "timetoshare" not in value:
        return None
    return value


_PLAIN_SUFFIXES = (".yaml", ".yml", ".json")
"""The endings of a file that is a manifest by its content alone, the names
manifests had before ``.tts.<ext>``."""

_MARKER = b"timetoshare"

_KEY_LINE = re.compile(r"""^["']?timetoshare["']?[ \t]*:""", re.MULTILINE)
"""A line starting with the key ``timetoshare``, plain or quoted, as a
top-level mapping in block style writes it."""


def _plainly_named(path: str) -> bool:
    """Whether a file is a manifest only if its content says so: a ``.yaml``,
    ``.yml`` or ``.json`` file not named ``.tts.<ext>`` and no
    ``package.yaml``."""
    return (
        path.endswith(_PLAIN_SUFFIXES)
        and not is_manifest_name(path)
        and PurePosixPath(path).name != PACKAGE_FILE
    )


def _declares_format(text: bytes) -> bool:
    """Whether a text's top-level mapping holds the key ``timetoshare``.

    A text without the word is none, unread. Any other is walked over the
    events of libyaml's parser (a JSON text is YAML to it) and never built;
    the walk ends at the key, so a fault after it leaves the text a
    manifest (one that cannot be read). A JSON text the YAML parser refuses
    is read by :func:`json.loads`. A text that neither reads, with a fault
    before the key (a canonical manifest writes ``@context`` and the
    timelines first) or conflict markers, is a manifest that cannot be read
    where a line starts with the key (:data:`_KEY_LINE`), else none.
    """
    if _MARKER not in text:
        return False
    try:
        decoded = text.decode("utf-8").removeprefix("﻿")
    except UnicodeDecodeError:
        return False
    # The open collections, the outermost first: [is a mapping, a key is awaited].
    frames: list[list[bool]] = []
    # Whether the top-level node is no mapping: the walk then reads on only
    # for a fault (conflict markers above a manifest read as a scalar).
    other = False
    try:
        for event in yaml.parse(decoded, Loader=_YAML_PARSER):
            if other:
                continue
            if isinstance(event, yaml.MappingEndEvent | yaml.SequenceEndEvent):
                frames.pop()
                if not frames:
                    return False
                continue
            if not isinstance(event, yaml.NodeEvent):
                continue
            if not frames:
                if not isinstance(event, yaml.MappingStartEvent):
                    other = True
                    continue
                frames.append([True, True])
                continue
            parent = frames[-1]
            if parent[0]:
                if (
                    len(frames) == 1
                    and parent[1]
                    and isinstance(event, yaml.ScalarEvent)
                    and event.value == "timetoshare"
                ):
                    return True
                parent[1] = not parent[1]
            if isinstance(event, yaml.CollectionStartEvent):
                frames.append([isinstance(event, yaml.MappingStartEvent), True])
    except (yaml.YAMLError, RecursionError):
        if decoded.lstrip(" \t\n\r")[:1] == "{":
            try:
                value = json.loads(decoded)
            except (ValueError, RecursionError):
                pass
            else:
                return isinstance(value, dict) and "timetoshare" in value
        return _KEY_LINE.search(decoded) is not None
    return False


def _state_key(path: str) -> str:
    """The key a manifest file is matched by across two states: its path
    without ``.tts.<ext>``, or for a file a manifest by its content alone,
    without ``.yaml``, ``.yml`` or ``.json``."""
    if is_manifest_name(path):
        return manifest_key(path)
    return PurePosixPath(path).with_suffix("").as_posix()


def _named_first(path: str) -> tuple[bool, str]:
    """The order in which a state's manifest files claim their keys: those
    named ``.tts.<ext>`` first, so that one beside a file of its key that is
    a manifest by content alone is the one compared where it can be read;
    of two files of one key, the first that can be read is compared, and
    one that cannot is reported only where none can."""
    return (not is_manifest_name(path), path)


_Read = dict[bytes, dict[str, Any] | None | str]
"""The documents of a comparison by their bytes: the value read, or the
reason they cannot be read; one text is read once, whichever tree holds it."""


def _read_once(text: bytes, read: _Read) -> dict[str, Any] | None:
    """:func:`_manifest_of`, each text read once.

    Raises:
        ValueError: If the bytes cannot be read as JSON or YAML text.
    """
    if text not in read:
        try:
            read[text] = _manifest_of(text)
        except ValueError as error:
            read[text] = str(error)
    value = read[text]
    if isinstance(value, str):
        raise ValueError(value)
    return value


def _manifests(
    root: Path, read: _Read
) -> tuple[dict[str, tuple[str, dict[str, Any]]], dict[str, tuple[str, str]]]:
    """The manifests under a directory, by :func:`_state_key`, and the
    manifest files that cannot be read, with the reason.

    A manifest file is a file outside ``.git`` named ``<name>.tts.yaml``,
    ``.tts.yml`` or ``.tts.json``, or a ``.yaml``, ``.yml`` or ``.json`` file
    other than ``package.yaml`` whose top-level mapping holds
    ``timetoshare`` (:func:`_declares_format`), as manifests were named
    before ``.tts.<ext>``."""
    found: dict[str, tuple[str, dict[str, Any]]] = {}
    unreadable: dict[str, tuple[str, str]] = {}
    if not root.is_dir():
        return found, unreadable
    files = (
        (file, file.relative_to(root).as_posix())
        for file in root.rglob("*")
        if ".git" not in file.relative_to(root).parts
        and (is_manifest_name(file.name) or _plainly_named(file.name))
        and file.is_file()
    )
    for file, relative in sorted(files, key=lambda item: _named_first(item[1])):
        key = _state_key(relative)
        if key in found:
            continue
        text = file.read_bytes()
        if not is_manifest_name(relative) and not _declares_format(text):
            continue
        try:
            value = _read_once(text, read)
        except ValueError as error:
            unreadable.setdefault(key, (relative, str(error)))
            continue
        if value is not None:
            found[key] = (relative, value)
    return found, unreadable


def _resources(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    found: dict[str, Mapping[str, Any]] = {}
    for resource in _listed(manifest.get("resources")):
        if isinstance(resource, Mapping) and isinstance(resource.get("id"), str):
            found[resource["id"]] = resource
    return found


def _table_file(root: Path, path: str, url: Any) -> Path | None:
    """The file a resource's ``url`` names inside a tree; ``None`` outside it."""
    if not isinstance(url, str) or "://" in url or url.startswith("/"):
        return None
    return root / PurePosixPath(path).parent / url


def _table_findings(
    old_root: Path,
    new_root: Path,
    old_path: str,
    new_path: str,
    old: Mapping[str, Any],
    new: Mapping[str, Any],
    handled: frozenset[str] = frozenset(),
    compared: _Compared | None = None,
) -> list[Finding]:
    """The findings of the table files a manifest's resources name in both
    states, a registry and the tables in ``handled`` (compared once for the
    package) left out; ``compared`` keeps the rows of each pair of tables
    compared, so a table several manifests name is read once."""
    findings: list[Finding] = []
    before, after = _resources(old), _resources(new)
    for id in sorted(before.keys() & after.keys()):
        if after[id].get("type") == "Registry":
            continue
        named = _tree_path(new_path, after[id].get("url"))
        if named is not None and named in handled:
            continue
        old_file = _table_file(old_root, old_path, before[id].get("url"))
        new_file = _table_file(new_root, new_path, after[id].get("url"))
        if old_file is None or new_file is None:
            continue
        old_held, new_held = old_file.is_file(), new_file.is_file()
        if not old_held and not new_held:
            continue
        bare = id[1:] if id.startswith("#") else id
        url = after[id].get("url")
        if old_held != new_held:
            side = "earlier" if not old_held else "later"
            findings.append(
                Finding(
                    "changed_table",
                    UNDETERMINED,
                    new_path,
                    bare,
                    f"{url} is missing from the {side} tree",
                )
            )
            continue
        if _same_bytes(old_file, new_file):
            continue
        kind = after[id].get("type")
        findings.extend(
            _rows(old_file, new_file, kind, new_path, bare, str(url), compared)
        )
    return findings


def _rows(
    old_file: Path,
    new_file: Path,
    kind: Any,
    path: str,
    id: str,
    url: str,
    compared: _Compared | None = None,
) -> list[Finding]:
    """The findings between two versions of one table; ``compared`` holds
    the rows of a pair already compared."""
    if kind not in TABLE_TYPES:
        return [
            Finding(
                "changed_table",
                UNDETERMINED,
                path,
                id,
                f"{url} changed; tables of the type {kind} are not compared",
            )
        ]
    missing = _without_pyarrow()
    if missing is not None:
        return [
            Finding(
                "changed_table", UNDETERMINED, path, id, f"{url} changed; {missing}"
            )
        ]
    import pyarrow as pa

    compared = {} if compared is None else compared
    key = (old_file, new_file, str(kind))
    if key not in compared:
        try:
            compared[key] = _claim_changes(old_file, new_file, kind)
        except (OSError, ValueError, KeyError, pa.ArrowException) as error:
            compared[key] = str(error)
    outcome = compared[key]
    if isinstance(outcome, str):
        return [
            Finding(
                "changed_table",
                UNDETERMINED,
                path,
                id,
                f"{url} changed and cannot be read by rows: {outcome}",
            )
        ]
    findings: list[Finding] = []
    for change in outcome:
        if change.kind == "belief":
            detail = f"the beliefs of row {change.id} of {url}"
        else:
            detail = f"row {change.id} of {url}"
        findings.append(Finding(change.kind, change.step, path, change.id, detail))
    return findings


_Compared = dict[tuple[Path, Path, str], "list[_RowChange] | str"]
"""The row changes of each pair of tables compared, or why they cannot be
read by rows."""


def _id_keys(ids: Any) -> Any:
    """Each row's key, its ``id`` as a string as Python's ``str`` spells it
    (``"None"`` for a null)."""
    import pyarrow as pa
    import pyarrow.compute as pc

    if pa.types.is_string(ids.type) or pa.types.is_large_string(ids.type):
        return pc.fill_null(ids, "None").cast(pa.string())
    return pa.array([str(value) for value in ids.to_pylist()], pa.string())


def _claim_changes(old_file: Path, new_file: Path, kind: str) -> list[_RowChange]:
    """The rows of two states of a table paired by ``id``, a later row of an
    ``id`` replacing an earlier one: removed, added, edited, or changed in
    their provenance's beliefs alone, sorted by ``id``. Each file is read
    under the type its metadata states, ``kind`` where it states none: the
    rows are compared whatever type the file names.

    The tables are read column by column: Python reads the IDs of the rows
    reported and the provenance cells of the edited rows whose other cells
    are equal, nothing else.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    from .tables import row_provenance

    old_table = _Columns(old_file, kind, as_stated=True)
    new_table = _Columns(new_file, kind, as_stated=True)
    pairs = _Pairs.of(old_table, new_table, lambda t: _id_keys(t.column("id")), "max")
    changes = [
        _RowChange("removed_row", "major", row, ())
        for row in pairs.removed.column("id").to_pylist()
    ]
    changes += [
        _RowChange("added_row", "minor", row, ())
        for row in pairs.added.column("id").to_pylist()
    ]
    old_names, new_names = old_table.names, new_table.names
    rest = [n for n in old_names if n != "provenance"]
    everywhere = pa.repeat(pa.scalar(True), len(pairs.ids))
    nowhere = pa.repeat(pa.scalar(False), len(pairs.ids))
    # A row is a set of named cells: two rows naming other cells differ.
    if set(rest) != {n for n in new_names if n != "provenance"}:
        rest_changed = everywhere
    else:
        rest_changed = pairs.differing(old_table, new_table, rest, as_written=True)
    stated = ("provenance" in old_names, "provenance" in new_names)
    old_provenance = new_provenance = None
    if all(stated):
        old_provenance = old_table.column("provenance", pairs.old)
        new_provenance = new_table.column("provenance", pairs.new)
        provenance_changed = _differs(old_provenance, new_provenance, as_written=True)
    else:
        provenance_changed = everywhere if any(stated) else nowhere
    edited = pc.or_(rest_changed, provenance_changed)
    ids = pairs.ids
    for index in pc.indices_nonzero(pc.and_(edited, rest_changed)).to_pylist():
        changes.append(_RowChange("edited_row", "minor", ids[index].as_py(), ()))
    # Rows whose other cells are equal: a change of the beliefs alone is a patch.
    same_rest = pc.indices_nonzero(pc.and_(edited, pc.invert(rest_changed)))
    cells = []
    for provenance in (old_provenance, new_provenance):
        if provenance is None:
            cells.append([None] * len(same_rest))
        else:
            cells.append(
                row_provenance(pa.table({"provenance": provenance.take(same_rest)}))
            )
    for index, old, new in zip(same_rest.to_pylist(), *cells, strict=True):
        if _beliefs_only(old, new):
            changes.append(_RowChange("belief", "patch", ids[index].as_py(), ()))
        else:
            changes.append(_RowChange("edited_row", "minor", ids[index].as_py(), ()))
    return sorted(changes, key=lambda change: change.id)


def _beliefs_only(old: Any, new: Any) -> bool:
    """Whether two provenance cells, ``None`` where a row states none, are
    equal but for their beliefs."""
    old_entry, new_entry = old or {}, new or {}
    return _text({k: v for k, v in old_entry.items() if k != "beliefs"}) == _text(
        {k: v for k, v in new_entry.items() if k != "beliefs"}
    )


# Registries ---------------------------------------------------------------


def _tree_path(document: str, url: Any) -> str | None:
    """The path inside the tree of what a document's ``url`` names, a
    folder's ending in ``/``, read as a package reads its URLs
    (:func:`~timetoshare._urls.package_path`); ``None`` for no URL or one
    leaving the tree."""
    if not isinstance(url, str) or not url:
        return None
    return package_path(url, document)


def _unhashed(id: Any) -> Any:
    return id[1:] if isinstance(id, str) and id.startswith("#") and id[1:] else id


@dataclass(frozen=True)
class _Namer:
    """A document naming a registry: a manifest's Registry resource or a
    ``package.yaml``'s Registry entry."""

    path: str
    id: str | None
    url: str
    timelines: frozenset[str] | None


@dataclass
class _Registry:
    """A registry of a tree: its package root and the documents naming it."""

    root: str
    namers: list[_Namer]
    _listing: dict[Any, list[_Namer]] | None = field(default=None, repr=False)

    def owners(self, timeline: Any) -> list[_Namer]:
        """The manifests whose Registry resource lists ``timeline``, else the
        ``package.yaml``, else the first document naming the registry."""
        if self._listing is None:
            # Built once the namers are complete, at the first question.
            self._listing = {}
            for namer in self.namers:
                for listed_timeline in namer.timelines or ():
                    self._listing.setdefault(listed_timeline, []).append(namer)
        listed = self._listing.get(timeline, [])
        if listed:
            return listed
        packages = [namer for namer in self.namers if namer.timelines is None]
        return packages[:1] or sorted(self.namers, key=lambda namer: namer.path)[:1]


def _is_package(path: str, value: Mapping[str, Any]) -> bool:
    return PurePosixPath(path).name == PACKAGE_FILE and isinstance(
        value.get("tables"), list
    )


def _package_root(path: str, packages: set[str]) -> str:
    """The folder of the nearest ``package.yaml`` above a document, else the
    document's own folder; ``""`` for the tree's root."""
    folder = PurePosixPath(path).parent
    for candidate in (folder, *folder.parents):
        text = "" if str(candidate) == "." else candidate.as_posix()
        if text in packages:
            return text
    return "" if str(folder) == "." else folder.as_posix()


def _packages(root: Path, read: _Read) -> dict[str, dict[str, Any]]:
    """The ``package.yaml`` files under a directory outside ``.git`` that list
    tables, by their path in the tree; a file that cannot be read lists none."""
    found: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return found
    for file in sorted(root.rglob(PACKAGE_FILE)):
        relative = file.relative_to(root)
        if ".git" in relative.parts or not file.is_file():
            continue
        try:
            value = _read_once(file.read_bytes(), read)
        except ValueError:
            continue
        if value is not None and _is_package(relative.as_posix(), value):
            found[relative.as_posix()] = value
    return found


def _registries(
    manifests: Mapping[str, tuple[str, dict[str, Any]]],
    package_files: Mapping[str, dict[str, Any]],
) -> dict[str, _Registry]:
    """The registries a tree's manifests and ``package.yaml`` files name, by
    their path in the tree."""
    packages = {
        _package_root(path, set()): (path, value)
        for path, value in package_files.items()
    }
    found: dict[str, _Registry] = {}

    def add(path: str, root: str, namer: _Namer) -> None:
        registry = found.setdefault(path, _Registry(root, []))
        registry.namers.append(namer)

    for root, (path, value) in sorted(packages.items()):
        for entry in _listed(value.get("tables")):
            if not isinstance(entry, Mapping):
                continue
            named = _tree_path(path, entry.get("url"))
            if named is None or entry.get("type") != "Registry":
                continue
            add(named, root, _Namer(path, None, entry["url"], None))
    for path, value in sorted(manifests.values()):
        root = _package_root(path, set(packages))
        for resource in _listed(value.get("resources")):
            if not isinstance(resource, Mapping) or resource.get("type") != "Registry":
                continue
            named = _tree_path(path, resource.get("url"))
            if named is None:
                continue
            timelines = frozenset(
                _unhashed(t) for t in _listed(resource.get("timelines"))
            )
            add(
                named,
                root,
                _Namer(path, _unhashed(resource.get("id")), resource["url"], timelines),
            )
    return found


def _held(root: Path, path: str) -> bool:
    target = root / path
    return target.is_dir() if path.endswith("/") else target.is_file()


def _same_bytes(old: Path, new: Path) -> bool:
    """Whether two files, or the files directly inside two folders, hold the
    same bytes; compared in blocks, never read whole."""
    if old.is_file() and new.is_file():
        return _same_file(old, new)
    if not (old.is_dir() and new.is_dir()):
        return False
    old_files = {p.name: p for p in old.iterdir() if p.is_file()}
    new_files = {p.name: p for p in new.iterdir() if p.is_file()}
    return old_files.keys() == new_files.keys() and all(
        _same_file(old_files[name], new_files[name]) for name in old_files
    )


class _Columns:
    """A table, a file or a folder of parts, read one column at a time (as
    :func:`~timetoshare.tables.read_table` reads it), its rows ``rows`` (all
    where ``None``): the table never stands whole in memory. ``as_stated``
    reads it under the one type its files state, ``kind`` where they state
    none.

    Raises:
        FileNotFoundError: If ``path`` is neither a file nor a folder.
    """

    def __init__(
        self, path: Path, kind: str, rows: Any = None, *, as_stated: bool = False
    ) -> None:
        import pyarrow.parquet as pq

        from .tables.package import (
            TYPE_METADATA_KEY,
            _metadata,
            _table_schema,
            _table_type,
            table_files,
        )

        files = table_files(path)
        schemas = [pq.read_schema(f) for f in files]
        if as_stated:
            # Read under the one type the files state, ``kind`` where none.
            stated = {_metadata(schema, TYPE_METADATA_KEY) for schema in schemas}
            stated.discard(None)
            if len(stated) == 1:
                kind = stated.pop()
        # The type first, the columns' types after, as the table reader checks.
        kind = _table_type(files, schemas, kind)
        self.path, self.kind, self.rows = path, kind, rows
        self.schema = _table_schema(files, schemas, kind)
        self.names: list[str] = self.schema.names
        self._length = sum(pq.read_metadata(f).num_rows for f in files)

    def __len__(self) -> int:
        return self._length if self.rows is None else len(self.rows)

    def column(self, name: str, rows: Any = None) -> Any:
        """A column as one array, of the given ``rows`` of this table's rows
        where given."""
        from .tables import read_table

        values = read_table(self.path, columns=[name], type=self.kind)
        values = values.column(name).combine_chunks()
        index = self.rows
        if rows is not None:
            index = rows if index is None else index.take(rows)
        return values if index is None else values.take(index)

    def strings(self, name: str) -> Any:
        """A column of strings, null where the table lacks it or holds no
        strings in it, as the package rules read it."""
        import pyarrow as pa

        if name in self.names and pa.types.is_string(self.schema.field(name).type):
            return self.column(name)
        return pa.nulls(len(self), pa.string())

    def where(self, mask: Any) -> _Columns:
        """The rows where ``mask`` holds."""
        import pyarrow.compute as pc

        kept = copy.copy(self)
        rows = pc.indices_nonzero(mask)
        kept.rows = rows if self.rows is None else self.rows.take(rows)
        return kept

    def read(self) -> _Columns:
        """This table, every column read once, so that a table that cannot be
        read raises here."""
        for name in self.names:
            self.column(name)
        return self


def _same_file(old: Path, new: Path) -> bool:
    if old.stat().st_size != new.stat().st_size:
        return False
    with old.open("rb") as before, new.open("rb") as after:
        while True:
            block = before.read(1 << 20)
            if block != after.read(1 << 20):
                return False
            if not block:
                return True


def _registry_table(root: Path, path: str) -> _Columns:
    return _Columns(root / path, "Registry").read()


def _event_rows(registry: _Columns) -> _Columns:
    """A registry's event rows: every row whose ``kind`` names no non-event row."""
    import pyarrow.compute as pc

    from .tables.checks import is_non_event

    return registry.where(pc.invert(is_non_event(registry.strings("kind"))))


def _differs(old: Any, new: Any, *, as_written: bool) -> Any:
    """Whether each pair of cells differs, a null equal to a null only; a
    struct compared member by member, a list (a locator's steps) item by
    item, in order.

    ``as_written`` (a MatchClaim table's cells) compares as :func:`_text`
    reads the cells: floats as written (NaN equals NaN, -0.0 differs from
    0.0), two cells of two Arrow types by their Python values. Otherwise (a
    registry's cells) Arrow compares them: NaN differs from NaN, -0.0
    equals 0.0, two types compare by value where Arrow casts one to the
    other, and by their Python values only where Arrow cannot compare them.
    """
    import pyarrow as pa
    import pyarrow.compute as pc

    validity = pc.xor(pc.is_valid(old), pc.is_valid(new))
    same_type = old.type == new.type
    if as_written and not same_type:
        return pc.or_(validity, _differs_as_text(old, new))
    if same_type and pa.types.is_struct(old.type):
        differs = validity
        for index in range(old.type.num_fields):
            differs = pc.or_(
                differs,
                _differs(
                    pc.struct_field(old, [index]),
                    pc.struct_field(new, [index]),
                    as_written=as_written,
                ),
            )
        return differs
    if same_type and pa.types.is_list(old.type):
        lengths = pc.not_equal(pc.list_value_length(old), pc.list_value_length(new))
        differs = pc.or_(validity, pc.fill_null(lengths, False))
        alike = pc.indices_nonzero(pc.invert(differs))
        old_alike, new_alike = old.take(alike), new.take(alike)
        items = _differs(
            pc.list_flatten(old_alike),
            pc.list_flatten(new_alike),
            as_written=as_written,
        )
        owners = pc.list_parent_indices(old_alike).filter(items)
        return pc.or_(
            differs,
            pc.is_in(
                pa.array(range(len(old)), pa.int64()),
                value_set=alike.take(owners).cast(pa.int64()),
            ),
        )
    try:
        if as_written and pa.types.is_floating(old.type):
            # As written: NaN equals NaN, -0.0 differs from 0.0 (1/x tells them).
            same = pc.or_(
                pc.and_(
                    pc.equal(old, new),
                    pc.equal(pc.divide(_ONE_FLOAT, old), pc.divide(_ONE_FLOAT, new)),
                ),
                pc.and_(pc.is_nan(old), pc.is_nan(new)),
            )
            unequal = pc.fill_null(pc.invert(same), False)
        else:
            unequal = pc.fill_null(pc.not_equal(old, new), False)
    except (pa.ArrowNotImplementedError, pa.ArrowInvalid, pa.ArrowTypeError):
        unequal = _differs_as_text(old, new)
    return pc.or_(validity, unequal)


def _differs_as_text(old: Any, new: Any) -> Any:
    """Whether each pair of cells differs as :func:`_text` reads their Python
    values: for types Arrow cannot compare, or two types. Python holds the
    values of :data:`_TEXT_ROWS` pairs at a time, never a whole column."""
    import pyarrow as pa

    parts = [
        pa.array(
            [
                _text(a) != _text(b)
                for a, b in zip(
                    old.slice(start, _TEXT_ROWS).to_pylist(),
                    new.slice(start, _TEXT_ROWS).to_pylist(),
                    strict=True,
                )
            ],
            pa.bool_(),
        )
        for start in range(0, len(old), _TEXT_ROWS)
    ]
    return pa.concat_arrays(parts) if parts else pa.array([], pa.bool_())


_TEXT_ROWS = 65_536
"""The most pairs of cells :func:`_differs_as_text` reads into Python at once."""


_ONE_FLOAT = 1.0


@dataclass(frozen=True)
class _Pairs:
    """The rows of two states of a table paired by their keys: ``removed``
    (``id`` and ``o``, the earlier row) and ``added`` (``id`` and ``n``, the
    later row), the keys one state lacks; ``ids``, the keys both hold, and
    ``old`` and ``new``, their rows in each state."""

    removed: Any
    added: Any
    ids: Any
    old: Any
    new: Any

    @classmethod
    def of(
        cls, old: _Columns, new: _Columns, keys: Callable[[_Columns], Any], pick: str
    ) -> _Pairs:
        """Two tables' rows paired by ``keys`` of each, the first
        (``pick="min"``) or the last (``"max"``) row of a key; a row of a
        null key is in no pair.

        Raises:
            KeyError: If a table has no column ``id``.
        """
        import pyarrow as pa
        import pyarrow.compute as pc

        for table in (old, new):
            if "id" not in table.names:
                raise KeyError("the table has no column id")

        def indexed(ids: Any, name: str) -> Any:
            keyed = pa.table({"id": ids, name: pa.array(range(len(ids)), pa.int64())})
            keyed = keyed.filter(pc.is_valid(ids))
            grouped = keyed.group_by("id", use_threads=False).aggregate([(name, pick)])
            return pa.table(
                {"id": grouped.column("id"), name: grouped.column(f"{name}_{pick}")}
            )

        pairs = indexed(keys(old), "o").join(
            indexed(keys(new), "n"), "id", join_type="full outer"
        )
        o, n = pairs.column("o"), pairs.column("n")
        both = pairs.filter(pc.and_(pc.is_valid(o), pc.is_valid(n)))
        return cls(
            pairs.filter(pc.is_null(n)).select(["id", "o"]),
            pairs.filter(pc.is_null(o)).select(["id", "n"]),
            both.column("id").combine_chunks(),
            both.column("o").combine_chunks(),
            both.column("n").combine_chunks(),
        )

    def differing(
        self, old: _Columns, new: _Columns, names: Iterable[str], *, as_written: bool
    ) -> Any:
        """Whether each pair of rows differs in any of the columns ``names``
        (:func:`_differs`), one column read at a time; a column a state lacks
        is null in it."""
        import pyarrow as pa
        import pyarrow.compute as pc

        length = len(self.ids)
        changed = pa.repeat(pa.scalar(False), length)
        for name in names:
            kind = (old if name in old.names else new).schema.field(name).type
            cells = [
                table.column(name, rows)
                if name in table.names
                else pa.nulls(length, kind)
                for table, rows in ((old, self.old), (new, self.new))
            ]
            changed = pc.or_(changed, _differs(*cells, as_written=as_written))
        return changed


@dataclass(frozen=True)
class _RowChange:
    kind: str
    step: str
    id: str
    timelines: tuple[Any, ...]


def _row_changes(old: _Columns, new: _Columns) -> list[_RowChange]:
    """The rows of two states of a table paired by ``id``: removed, added,
    or edited, each with its timelines (each row's ``timeline_id``); a
    column a state lacks is null in it."""
    import pyarrow.compute as pc

    pairs = _Pairs.of(old, new, lambda t: t.strings("id"), "min")
    changes: list[_RowChange] = []
    old_timelines = old.strings("timeline_id")
    new_timelines = new.strings("timeline_id")
    for row in pairs.removed.to_pylist():
        timeline = old_timelines[row["o"]].as_py()
        changes.append(_RowChange("removed_row", "major", row["id"], (timeline,)))
    for row in pairs.added.to_pylist():
        timeline = new_timelines[row["n"]].as_py()
        changes.append(_RowChange("added_row", "minor", row["id"], (timeline,)))
    names = [n for n in old.names if n != "id"]
    names += [n for n in new.names if n != "id" and n not in names]
    changed = pairs.differing(old, new, names, as_written=False)
    olds = old_timelines.take(pairs.old)
    news = new_timelines.take(pairs.new)
    ids = pairs.ids
    for index in pc.indices_nonzero(changed).to_pylist():
        timelines = tuple(dict.fromkeys((news[index].as_py(), olds[index].as_py())))
        changes.append(_RowChange("edited_row", "minor", ids[index].as_py(), timelines))
    return changes


def _undetermined(namer: _Namer, detail: str) -> Finding:
    return Finding("changed_table", UNDETERMINED, namer.path, namer.id, detail)


def _without_pyarrow() -> str | None:
    try:
        import pyarrow.parquet  # noqa: F401

        from .tables import registry  # noqa: F401
    except ImportError:
        return 'comparing its rows needs pyarrow: pip install "timetoshare[tables]"'
    return None


def _package_findings(
    old_root: Path,
    new_root: Path,
    before: Mapping[str, tuple[str, dict[str, Any]]],
    after: Mapping[str, tuple[str, dict[str, Any]]],
    read: _Read,
) -> tuple[list[Finding], frozenset[str]]:
    """The findings of the registries both trees name, and their paths; a
    registry of the same bytes in both is read once."""
    old_registries = _registries(before, _packages(old_root, read))
    new_registries = _registries(after, _packages(new_root, read))
    findings: list[Finding] = []
    handled: set[str] = set()
    for path in sorted(old_registries.keys() & new_registries.keys()):
        old, new = old_registries[path], new_registries[path]
        handled.add(path)
        fallback = new.owners(None)[0]
        old_held, new_held = _held(old_root, path), _held(new_root, path)
        if not old_held and not new_held:
            continue
        if old_held != new_held:
            side = "earlier" if not old_held else "later"
            findings.append(
                _undetermined(
                    fallback, f"{fallback.url} is missing from the {side} tree"
                )
            )
            continue
        registry_changed = not _same_bytes(old_root / path, new_root / path)
        missing = _without_pyarrow()
        if missing is not None:
            if registry_changed:
                findings.append(
                    _undetermined(fallback, f"{fallback.url} changed; {missing}")
                )
            continue
        import pyarrow as pa

        try:
            old_rows = _registry_table(old_root, path)
            if registry_changed:
                new_rows = _registry_table(new_root, path)
        except (OSError, ValueError, KeyError, pa.ArrowException) as error:
            findings.append(
                _undetermined(
                    fallback, f"{fallback.url} cannot be read by rows: {error}"
                )
            )
            continue
        if not registry_changed:
            continue
        old_events, new_events = _event_rows(old_rows), _event_rows(new_rows)
        try:
            changes = _row_changes(old_events, new_events)
        except (KeyError, pa.ArrowException) as error:
            findings.append(
                _undetermined(
                    fallback,
                    f"{fallback.url} changed and cannot be read by rows: {error}",
                )
            )
            changes = []
        for change in changes:
            registry = old if change.kind == "removed_row" else new
            findings.extend(_placed(registry, change))
    return findings, frozenset(handled)


def _placed(registry: _Registry, change: _RowChange) -> list[Finding]:
    """A row's change at each manifest holding the row, worded with the URL
    that names the table there."""
    namers: dict[str, _Namer] = {}
    for timeline in change.timelines:
        for namer in registry.owners(timeline):
            namers.setdefault(namer.path, namer)
    found = []
    for namer in namers.values():
        detail = f"row {change.id} of {namer.url}"
        found.append(Finding(change.kind, change.step, namer.path, change.id, detail))
    return found


def tree_step(old_root: Path, new_root: Path) -> StepReport:
    """Compare two trees of manifests and the tables they name.

    A manifest is every file outside ``.git`` named ``<name>.tts.yaml``,
    ``<name>.tts.yml`` or ``<name>.tts.json`` that ``loads`` reads as an
    object holding ``timetoshare``, and every other ``.yaml``, ``.yml`` or
    ``.json`` file whose top-level mapping holds that key (the naming before
    ``.tts.<ext>``), ``package.yaml`` excepted; any other file is none.
    Manifests are matched by their path without ``.tts.<ext>`` (without the
    extension for the other naming), so a manifest rewritten in another
    serialization is the same manifest. A file that is a manifest in
    one tree and cannot be read in the other gives ``unreadable_manifest``,
    undetermined, never a removal or an addition. For a resource of the type
    ``MatchClaim`` in both states whose file's bytes
    differ, the rows are compared by their ``id``, which needs pyarrow,
    whatever table type the file's metadata states; their cells compare as
    written (a float by its value and sign, NaN equal to NaN, cells of two
    Arrow types by their values). Without pyarrow, or for a table of any
    other type, the change is undetermined.

    A registry, the table of the type ``Registry`` that a ``package.yaml``
    lists or a manifest's resource names (a file or a folder of parts), is
    compared once by its event rows, a Projection's among them: a row
    removed is major (an event a parse of an update no longer finds is
    removed from the registry), one added minor, a cell changed minor
    (``edited_row``: a Projection moved, or its ``projection_of`` changed,
    is a changed cell). Non-event rows are not compared: the manifests and
    tables they are derived from are. A finding lies at each manifest whose
    Registry resource lists the row's timeline, else at the
    ``package.yaml`` listing the registry. Rows are paired by their first
    occurrence of an ``id``; a row without one is not compared. A
    registry's cells compare as Arrow compares them: NaN differs from NaN,
    -0.0 equals 0.0, and cells of two Arrow types compare by value where
    Arrow casts one type to the other.

    Args:
        old_root: The directory of the earlier state; a missing directory is
            an empty tree.
        new_root: The directory of the later state.
    """
    old_root, new_root = Path(old_root), Path(new_root)
    read: _Read = {}
    (before, old_unreadable), (after, new_unreadable) = (
        _manifests(old_root, read),
        _manifests(new_root, read),
    )
    findings, handled = _package_findings(old_root, new_root, before, after, read)
    compared: _Compared = {}
    for key in sorted(before.keys() | after.keys()):
        for side, held, unreadable in (
            ("later", after, new_unreadable),
            ("earlier", before, old_unreadable),
        ):
            if key not in held and key in unreadable:
                path, reason = unreadable[key]
                findings.append(
                    Finding(
                        "unreadable_manifest",
                        UNDETERMINED,
                        path,
                        None,
                        f"the manifest cannot be read in the {side} tree: {reason}",
                    )
                )
        if key in new_unreadable and key not in after:
            continue
        if key in old_unreadable and key not in before:
            continue
        if key not in after:
            path = before[key][0]
            findings.append(
                Finding("removed_manifest", "major", path, None, f"the manifest {path}")
            )
            continue
        if key not in before:
            path = after[key][0]
            findings.append(
                Finding("added_manifest", "minor", path, None, f"the manifest {path}")
            )
            continue
        (old_path, old), (new_path, new) = before[key], after[key]
        try:
            # One text in both trees is one value read once: compared with
            # itself it differs nowhere, and only what can refuse it is run.
            if old is new:
                found = _unchanged(old, new_path)
            else:
                found = manifest_step(old, new, new_path)
        except ValueError as error:
            found = (
                Finding(
                    "unreadable_manifest",
                    UNDETERMINED,
                    new_path,
                    None,
                    f"the manifest cannot be compared: {error}",
                ),
            )
        findings.extend(found)
        if not any(f.step == UNDETERMINED for f in found):
            findings.extend(
                _table_findings(
                    old_root, new_root, old_path, new_path, old, new, handled, compared
                )
            )
    return StepReport.of(findings)


# Git ------------------------------------------------------------------------


def _git(
    repo: Path, *args: str, input: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, input=input
    )


def _failed(done: subprocess.CompletedProcess[bytes]) -> ValueError:
    return ValueError(done.stderr.decode(errors="replace").strip())


def _files(repo: Path, ref: str | None) -> dict[str, str] | None:
    """The regular files of a reference's tree, or of the index for ``None``,
    as path and blob name; ``None`` for ``HEAD`` without commits.

    Raises:
        ValueError: If the reference names no tree, or git fails.
    """
    if ref is None:
        done = _git(repo, "ls-files", "--stage", "-z")
    else:
        tree = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}")
        if tree.returncode:
            if ref == "HEAD":
                return None
            raise ValueError(f"'{ref}' names no commit of {repo}")
        name = tree.stdout.decode().strip()
        done = _git(repo, "ls-tree", "-r", "--full-tree", "-z", name)
    if done.returncode:
        raise _failed(done)
    files: dict[str, str] = {}
    for entry in done.stdout.decode("utf-8", errors="surrogateescape").split("\0"):
        if not entry:
            continue
        info, path = entry.split("\t", 1)
        fields = info.split()
        mode, blob = fields[0], fields[1] if ref is None else fields[2]
        if mode in ("100644", "100755") and (ref is not None or fields[2] == "0"):
            files[path] = blob
    return files


def _blobs(repo: Path, names: set[str]) -> dict[str, bytes]:
    """The contents of blobs, read by one ``git cat-file --batch``."""
    if not names:
        return {}
    ordered = sorted(names)
    done = _git(
        repo, "cat-file", "--batch", input="".join(f"{n}\n" for n in ordered).encode()
    )
    if done.returncode:
        raise _failed(done)
    found: dict[str, bytes] = {}
    out, at = done.stdout, 0
    for name in ordered:
        end = out.index(b"\n", at)
        header = out[at:end].split()
        at = end + 1
        if len(header) < 3:
            raise ValueError(f"git holds no object {name}")
        size = int(header[2])
        found[name] = out[at : at + size]
        at += size + 1
    return found


def _filtered(repo: Path, path: str, blob: str) -> bytes:
    """A table file's contents as a checkout writes them: through the filters
    the repository's attributes name for its path, so that a table kept by
    Git LFS is read as the table, not as the pointer git holds."""
    done = _git(repo, "cat-file", "--filters", f"--path={path}", blob)
    if done.returncode:
        raise _failed(done)
    return done.stdout


def _manifest_files(
    files: Mapping[str, str], *, packages: bool = False
) -> dict[str, str]:
    """The files of a tree named like manifest files, and with ``packages``
    its ``package.yaml`` files too, each with its blob."""
    return {
        path: blob
        for path, blob in files.items()
        if is_manifest_name(path)
        or (packages and PurePosixPath(path).name == PACKAGE_FILE)
    }


_CANDIDATES = (
    *(f":(glob)**/*{suffix}" for suffix in _PLAIN_SUFFIXES),
    *(f":(glob,exclude)**/*.tts{suffix}" for suffix in _PLAIN_SUFFIXES),
)
"""The pathspecs of the files ``git grep`` searches for the word: every
``.yaml``, ``.yml`` and ``.json`` file at any depth but those named
``.tts.<ext>``, as glob pathspecs, so that they match alike whatever
``GIT_GLOB_PATHSPECS`` or ``GIT_NOGLOB_PATHSPECS`` says."""


def _marked(repo: Path, ref: str | None, files: Mapping[str, str]) -> dict[str, str]:
    """The files of a reference's tree, or of the index for ``None``, that
    may be manifests by their content alone (:func:`_plainly_named`) and
    whose bytes hold the word ``timetoshare``, each with its blob; git
    searches the blobs (``git grep``) of the candidate endings alone, those
    named ``.tts.<ext>`` excluded (:data:`_CANDIDATES`), so no other file
    is read here.

    Raises:
        ValueError: If git fails.
    """
    if ref is None:
        state = ["--cached"]
    else:
        tree = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}")
        if tree.returncode:
            raise _failed(tree)
        state = [tree.stdout.decode().strip()]
    done = _git(
        repo,
        "grep",
        "--no-recurse-submodules",
        "--no-color",
        "--full-name",
        "-l",
        "-z",
        "-F",
        "-e",
        _MARKER.decode(),
        *state,
        "--",
        *_CANDIDATES,
    )
    if done.returncode not in (0, 1):
        raise _failed(done)
    prefix = "" if ref is None else f"{state[0]}:"
    found: dict[str, str] = {}
    for entry in done.stdout.decode("utf-8", errors="surrogateescape").split("\0"):
        path = entry.removeprefix(prefix)
        if entry and path in files and _plainly_named(path):
            found[path] = files[path]
    return found


def _manifest_texts(
    repo: Path, ref: str | None, files: Mapping[str, str], *, packages: bool = False
) -> dict[str, bytes]:
    """The manifest files of a reference's tree, or of the index for
    ``None``, with their bytes: those named ``.tts.<ext>`` and those that
    are manifests by their content alone (:func:`_declares_format`); with
    ``packages`` the ``package.yaml`` files too."""
    named = _manifest_files(files, packages=packages)
    marked = _marked(repo, ref, files)
    texts = _blobs(repo, {*named.values(), *marked.values()})
    written = {path: texts[blob] for path, blob in named.items()}
    for path, blob in marked.items():
        if _declares_format(texts[blob]):
            written[path] = texts[blob]
    return written


_LISTS = ("resources", "tables")
"""The members of a document whose entries name files by their ``url``."""

_YAML_PARSER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
"""The parser a document is scanned with for the files it names: libyaml's
where PyYAML has it."""

_SEQUENCE = object()
"""A scan's mark of an open sequence, where a mapping's frame holds a key: no
key a text writes can equal it."""

_UNNAMED = object()
"""A scan's mark of a key that is no scalar, and so names nothing."""


def _scanned(text: str) -> dict[str, Any]:
    """The members of a document that name files, scanned from its text.

    A JSON text is read by :func:`json.loads`; a YAML text is walked over
    the events of libyaml's parser (PyYAML's own where PyYAML is built
    without libyaml) and never built, keeping whether it holds
    ``timetoshare`` and the ``url`` of every entry of ``resources`` and
    ``tables`` (each scalar as written, whatever it would resolve to).
    ``loads`` reads YAML with PyYAML's pure-Python loader, and the format
    is its reading: both readings here accept more (a tag, an anchor, a
    repeated key, a second document, a number ``loads`` refuses), so a scan
    names every file ``loads`` would have named, and at most a file more.
    A text either reading here refuses goes to ``loads``
    (:func:`_named_tables`).

    Raises:
        ValueError: If neither reading can read the text.
    """
    text = text.removeprefix("\ufeff")
    if text.lstrip(" \t\n\r")[:1] in ("{", "["):
        try:
            value = json.loads(text)
        except RecursionError as error:
            raise ValueError("the JSON text nests too deeply") from error
        return value if isinstance(value, dict) else {}
    found: dict[str, Any] = {}
    # The open collections of the current document, the outermost first:
    # [the key of a mapping's pending value, _UNNAMED for a key that is no
    # scalar, None while a key is awaited; _SEQUENCE for a sequence], each
    # with whether it is itself a key.
    frames: list[list[Any]] = []
    try:
        for event in yaml.parse(text, Loader=_YAML_PARSER):
            if isinstance(event, yaml.MappingEndEvent | yaml.SequenceEndEvent):
                _, was_key = frames.pop()
                if frames and not was_key and frames[-1][0] is not _SEQUENCE:
                    frames[-1][0] = None
                continue
            if not isinstance(event, yaml.NodeEvent):
                continue
            parent = frames[-1] if frames else None
            is_key = parent is not None and parent[0] is None
            if is_key:
                scalar = isinstance(event, yaml.ScalarEvent)
                parent[0] = event.value if scalar else _UNNAMED
                if len(frames) == 1 and parent[0] == "timetoshare":
                    found["timetoshare"] = True
            else:
                keys = [frame[0] for frame in frames]
                if isinstance(event, yaml.ScalarEvent):
                    entries = found.get(keys[0]) if len(keys) == 3 else None
                    if isinstance(entries, list) and keys[1:] == [_SEQUENCE, "url"]:
                        entries.append({"url": event.value})
                elif isinstance(event, yaml.SequenceStartEvent):
                    if len(keys) == 1 and keys[0] in _LISTS:
                        found.setdefault(keys[0], [])
            if isinstance(event, yaml.CollectionStartEvent):
                sequence = isinstance(event, yaml.SequenceStartEvent)
                frames.append([_SEQUENCE if sequence else None, is_key])
            elif not is_key and parent is not None and parent[0] is not _SEQUENCE:
                parent[0] = None
    except (yaml.YAMLError, RecursionError) as error:
        raise ValueError(str(error)) from None
    return found


def _named_tables(path: str, text: bytes) -> list[str] | None:
    """The paths, inside the tree, of the files and folders (ending in ``/``)
    a manifest's resources name, or a ``package.yaml``'s tables; ``None``
    for a text that cannot be read or a URL that cannot be parsed, since
    such a document may name any file.

    The text is scanned (:func:`_scanned`), and read by ``loads`` where the
    scan refuses it or fails in any other way; no exception escapes.
    """
    try:
        value: Mapping[str, Any] = _scanned(text.decode("utf-8"))
    except Exception:
        try:
            value = _manifest_of(text) or {}
        except Exception:
            return None
    if "timetoshare" not in value:
        return []
    entries = value.get("tables") if _is_package(path, value) else None
    named = []
    for entry in _listed(entries if entries is not None else value.get("resources")):
        url = entry.get("url") if isinstance(entry, Mapping) else None
        try:
            found = _tree_path(path, url)
        except ValueError:
            return None
        if found is not None:
            named.append(found)
    return named


def _held_files(files: Mapping[str, str], named: str) -> Iterator[str]:
    """The files a path names in a tree: the file, or a folder's files
    directly inside it."""
    if not named.endswith("/"):
        if named in files:
            yield named
        return
    for path in files:
        if path.startswith(named) and "/" not in path[len(named) :]:
            yield path


def _documents(
    repo: Path, ref: str | None, files: Mapping[str, str]
) -> tuple[dict[str, bytes], set[str]]:
    """A tree's manifest files (:func:`_manifest_texts`) and ``package.yaml``
    files with their bytes, and the files the resources of the manifests
    among them name (a folder's files directly inside it) and the tables a
    ``package.yaml`` lists."""
    written = _manifest_texts(repo, ref, files, packages=True)
    named = {
        held
        for path, text in written.items()
        for table in _named_tables(path, text) or ()
        for held in _held_files(files, table)
        if held not in written
    }
    return written, named


_CONVERTING = ("filter", "ident", "working-tree-encoding")
"""The attributes by which a checkout writes a file other than its blob."""


def _unconverted(repo: Path, paths: list[str]) -> set[str]:
    """The paths a checkout writes as their blobs' bytes: no filter, no
    ``ident``, no working-tree encoding, and no conversion of line endings
    (``-text``, or ``text`` and ``eol`` unspecified while ``core.autocrlf``
    is not true)."""
    if not paths:
        return set()
    done = _git(
        repo,
        "check-attr",
        "-z",
        "--stdin",
        *_CONVERTING,
        "text",
        "eol",
        input="".join(f"{path}\0" for path in paths).encode(
            "utf-8", errors="surrogateescape"
        ),
    )
    if done.returncode:
        raise _failed(done)
    fields = done.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    attributes: dict[str, dict[str, str]] = {}
    for at in range(0, len(fields) - 2, 3):
        path, name, value = fields[at : at + 3]
        attributes.setdefault(path, {})[name] = value
    autocrlf = _git(repo, "config", "--type=bool", "core.autocrlf")
    converts = autocrlf.stdout.decode().strip() == "true"
    plain = []
    for path in paths:
        found = attributes.get(path, {})
        if any(found.get(name) not in ("unspecified", "unset") for name in _CONVERTING):
            continue
        text, eol = found.get("text"), found.get("eol")
        if text == "unset" or (text == "unspecified" and eol == "unspecified"):
            if text == "unset" or not converts:
                plain.append(path)
    return set(plain)


def _checked_out(
    repo: Path,
    files: Mapping[str, str],
    paths: set[str],
    read: dict[tuple[str, str], bytes],
) -> dict[str, bytes]:
    """The contents of table files as a checkout writes them, through the
    filters the repository's attributes name for their paths, so that a
    table kept by Git LFS is read as the table, not as the pointer git
    holds. A file read before (``read``, by path and blob) is not read
    again; files written as their blobs are read by one ``git cat-file
    --batch``, every other file by its own ``git cat-file --filters``."""
    unread = sorted(path for path in paths if (path, files[path]) not in read)
    plain = _unconverted(repo, unread)
    blobs = _blobs(repo, {files[path] for path in plain})
    for path in unread:
        blob = files[path]
        read[path, blob] = blobs[blob] if path in plain else _filtered(repo, path, blob)
    return {path: read[path, files[path]] for path in paths}


def _materialise(
    repo: Path,
    ref: str | None,
    target: Path,
    read: dict[tuple[str, str], bytes] | None = None,
) -> None:
    """Write the manifests of a reference's tree, or of the index for ``None``,
    and the table files their resources name, into ``target``.

    Only the manifest files (those named ``<name>.tts.yaml``, ``.tts.yml``
    or ``.tts.json``, and the ``.yaml``, ``.yml`` and ``.json`` files whose
    top-level mapping holds ``timetoshare``, found by ``git grep`` for the
    word) and the ``package.yaml`` files, the files the resources of the manifests
    among them name (a folder's files directly inside it) and the tables a
    ``package.yaml`` lists are read from git, whatever the repository's
    ``export-ignore`` attributes say; a table file of the same path and blob
    as one in ``read`` is taken from there.
    """
    target.mkdir(parents=True, exist_ok=True)
    files = _files(repo, ref)
    if files is None:
        return
    written, named = _documents(repo, ref, files)
    data = {**written, **_checked_out(repo, files, named, {} if read is None else read)}
    for path, content in data.items():
        file = target / PurePosixPath(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)


def _changed_paths(repo: Path, old_ref: str) -> set[str]:
    """The paths the staged change touches against ``old_ref``, both of a
    renamed or copied file; ``HEAD`` in a repository without commits is the
    empty tree.

    Raises:
        ValueError: If ``old_ref`` names no commit or tree, or git fails.
    """
    tree = _git(repo, "rev-parse", "--verify", "--quiet", f"{old_ref}^{{tree}}")
    if tree.returncode and old_ref != "HEAD":
        raise ValueError(f"'{old_ref}' names no commit of {repo}")
    against = [] if tree.returncode else [tree.stdout.decode().strip()]
    done = _git(
        repo, "diff", "--cached", "--name-status", "-M", "-z", "--no-ext-diff", *against
    )
    if done.returncode:
        raise _failed(done)
    fields = done.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    paths: set[str] = set()
    at = 0
    while at < len(fields) and fields[at]:
        count = 2 if fields[at][:1] in ("R", "C") else 1
        paths.update(fields[at + 1 : at + 1 + count])
        at += 1 + count
    return paths


def _names(named: str, path: str) -> bool:
    """Whether a path a document names (a folder's ending in ``/``) holds a
    file, as :func:`_held_files` reads it."""
    if not named.endswith("/"):
        return named == path
    return path.startswith(named) and "/" not in path[len(named) :]


def _declared_on_either_side(repo: Path, old_ref: str, paths: list[str]) -> bool:
    """Whether one of the paths is, in ``old_ref``'s tree or in the index, a
    file whose top-level mapping holds ``timetoshare``. Both sides are read
    by one ``git cat-file --batch``, which names objects line by line; where
    a path holds a line feed, the two listings are read instead."""
    if not paths:
        return False
    if any("\n" in path for path in paths):
        blobs: set[str] = set()
        for ref in (None, old_ref):
            files = _files(repo, ref) or {}
            blobs.update(files[path] for path in paths if path in files)
        return any(_declares_format(text) for text in _blobs(repo, blobs).values())
    tree = _git(repo, "rev-parse", "--verify", "--quiet", f"{old_ref}^{{tree}}")
    sides = [":0:"] + ([] if tree.returncode else [tree.stdout.decode().strip() + ":"])
    names = [side + path for side in sides for path in paths]
    done = _git(
        repo,
        "cat-file",
        "--batch",
        input="".join(f"{name}\n" for name in names).encode(
            "utf-8", errors="surrogateescape"
        ),
    )
    if done.returncode:
        raise _failed(done)
    out, at = done.stdout, 0
    for _ in names:
        end = out.index(b"\n", at)
        # "<object> <type> <size>", or "<name> missing" for a path a side
        # does not hold (a name may hold spaces).
        header = out[at:end].rsplit(b" ", 2)
        at = end + 1
        if len(header) < 3 or not header[2].isdigit():
            continue
        size = int(header[2])
        if header[1] == b"blob" and _declares_format(out[at : at + size]):
            return True
        at += size + 1
    return False


def touches_data(repo: Path, old_ref: str = "HEAD") -> bool:
    """Whether the change staged against ``old_ref`` touches the data that
    :func:`git_step` compares.

    The staged paths are read first (``git diff --cached --name-status
    -M``, which honours ``GIT_INDEX_FILE``). A path is data where it is, in
    ``old_ref``'s tree or in the index, a file named ``<name>.tts.yaml``,
    ``.tts.yml`` or ``.tts.json``, a ``package.yaml``, a ``.yaml``, ``.yml``
    or ``.json`` file whose top-level mapping holds ``timetoshare`` (the
    staged paths are read for this on both sides), or a file that a
    manifest's resources or a ``package.yaml``'s tables name (a folder's
    files directly inside it): every file ``git_step`` reads. Which files
    are named is read from the index's manifest files of either naming
    (those of the earlier naming found by ``git grep`` for the word) and
    its ``package.yaml`` files alone, never from a table; a manifest file
    or ``package.yaml`` that can be read neither by the scan nor by
    ``loads``, or names a URL that cannot be parsed, may name any file, so
    where the index holds one, every staged change is data. Where no staged
    path is data, both states hold the same files ``git_step`` reads, which
    then has nothing to compare: the commit
    hooks check such a commit's message as for a change of no data (its
    header alone: an empty subject is refused, and a warning names a type
    that is no dataset type, a data type or ``!`` declaring a step,
    ``remove`` without ``!`` and a ``BREAKING CHANGE`` footer), and no
    warning about a manifest or registry the commit does not touch, such as
    one that ``loads`` cannot read, appears.

    Args:
        repo: A directory inside the repository.
        old_ref: The earlier state, ``HEAD`` by default; ``HEAD`` in a
            repository without commits is the empty tree.

    Raises:
        ValueError: If ``old_ref`` names no commit or tree, or git fails.
    """
    top = _git(Path(repo), "rev-parse", "--show-toplevel")
    if top.returncode:
        raise _failed(top)
    root = Path(top.stdout.decode().strip())
    paths = _changed_paths(root, old_ref)
    if any(
        is_manifest_name(path) or PurePosixPath(path).name == PACKAGE_FILE
        for path in paths
    ):
        return True
    if not paths:
        return False
    if _declared_on_either_side(root, old_ref, sorted(filter(_plainly_named, paths))):
        return True
    # No manifest file and no package.yaml is staged, so both states hold
    # the same ones: the index's name what either state names.
    files = _files(root, None) or {}
    for document, text in _manifest_texts(root, None, files, packages=True).items():
        named = _named_tables(document, text)
        if named is None or any(_names(n, path) for n in named for path in paths):
            return True
    return False


def _held_ids(repo: Path, ref: str) -> dict[str, dict[str, str]]:
    """The element type of every ID each manifest of a reference's tree holds,
    by :func:`_state_key`; unreadable manifests held none."""
    files = _files(repo, ref)
    manifests = {} if files is None else _manifest_texts(repo, ref, files)
    held: dict[str, dict[str, str]] = {}
    for path in sorted(manifests, key=_named_first):
        try:
            manifest = _manifest_of(manifests[path])
            if manifest is None or manifest.get("timetoshare") != SCHEMA_VERSION:
                continue
            found = _Elements(_prepared(manifest)).found
        except ValueError:
            continue
        key = _state_key(path)
        held.setdefault(key, {id: e.definition for id, e in found.items()})
    return held


def _lines(done: subprocess.CompletedProcess[bytes]) -> list[str]:
    if done.returncode:
        raise _failed(done)
    return [line for line in done.stdout.decode().splitlines() if line]


def _history(
    repo: Path, old_ref: str, new_ref: str | None, new_root: Path, found: list[Finding]
) -> list[Finding]:
    """``reused_id`` for every ID of the later state that an earlier tagged
    state held for an element that is gone since or of another type."""
    tip = new_ref or "HEAD"
    tips = [
        ref
        for ref in (tip, old_ref)
        if _git(
            repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"
        ).returncode
        == 0
    ]
    if not tips:
        return []
    tags: set[str] = set()
    for ref in tips:
        tags.update(_lines(_git(repo, "tag", "--merged", ref)))
    states = [(tag, f"refs/tags/{tag}") for tag in sorted(tags)]
    if old_ref in tips:
        states.append((old_ref, old_ref))
    commits = {
        label: _lines(_git(repo, "rev-parse", f"{ref}^{{commit}}"))[0]
        for label, ref in states
    }
    order = {
        commit: index
        for index, commit in enumerate(
            _lines(_git(repo, "rev-list", "--topo-order", "--reverse", *tips))
        )
    }
    states.sort(key=lambda state: (order.get(commits[state[0]], -1), state[0]))
    held = {label: _held_ids(repo, ref) for label, ref in states}
    seen = {(f.path, f.id) for f in found if f.kind == "reused_id"}
    findings: list[Finding] = []
    now, _ = _manifests(new_root, {})
    for key, (path, manifest) in sorted(now.items()):
        try:
            elements = _Elements(_prepared(manifest)).found
        except ValueError:
            continue
        for id, element in sorted(elements.items()):
            if (path, id) in seen:
                continue
            detail = _reuse(id, element.definition, key, states, commits, order, held)
            if detail is not None:
                findings.append(Finding("reused_id", REFUSED, path, id, detail))
    return findings


def _reuse(
    id: str,
    definition: str,
    key: str,
    states: list[tuple[str, str]],
    commits: Mapping[str, str],
    order: Mapping[str, int],
    held: Mapping[str, Mapping[str, Mapping[str, str]]],
) -> str | None:
    """How the tagged states show an ID given again; ``None`` where they do not."""
    for index, (label, _) in enumerate(states):
        earlier = held[label].get(key, {}).get(id)
        if earlier is None:
            continue
        if earlier != definition:
            return f"#{id} was a {earlier} in {label} and is now a {definition}"
        at = order.get(commits[label], -1)
        for later, _ in states[index + 1 :]:
            if order.get(commits[later], -1) > at and id not in held[later].get(
                key, {}
            ):
                return (
                    f"#{id} was a {earlier} in {label}, is gone in {later} and is "
                    f"now a {definition} again"
                )
    return None


def git_step(
    old_ref: str, new_ref: str | None, repo: Path, history: bool = False
) -> StepReport:
    """Compare the trees of two git references of a repository.

    Only the manifests and the table files their resources name are read
    from git (``git ls-tree``, ``git ls-files --stage`` and ``git cat-file
    --batch``), so the rest of the tree, audio included, is never written
    out. A table file is read through the filters the work tree's attributes
    name for its path (``git cat-file --filters``), so a table kept by Git
    LFS is read as the table where git-lfs is installed; a file those
    attributes leave as it is (``-text``, no filter) is read with the
    others in one ``git cat-file --batch``, and a file of the same path and
    blob in both states is read once.

    Args:
        old_ref: The earlier reference, such as a release tag. ``HEAD`` in a
            repository without commits is an empty tree.
        new_ref: The later reference; ``None`` for the index, the changes
            staged for the next commit.
        repo: A directory inside the repository; its whole tree is compared.
        history: Also check every tag reachable from ``new_ref`` (``HEAD``
            for the index) or from ``old_ref``, and ``old_ref`` itself: an ID
            of the later state that one of these held for an element of
            another type, or for an element that a later one of them no
            longer holds, gives ``reused_id``, refused. The states are
            ordered as ``git rev-list --topo-order`` lists their commits.

    Raises:
        ValueError: If a reference names no commit, or git fails.
    """
    top = _git(Path(repo), "rev-parse", "--show-toplevel")
    if top.returncode:
        raise _failed(top)
    root = Path(top.stdout.decode().strip())
    with tempfile.TemporaryDirectory() as scratch:
        old_dir, new_dir = Path(scratch, "old"), Path(scratch, "new")
        read: dict[tuple[str, str], bytes] = {}
        _materialise(root, old_ref, old_dir, read)
        _materialise(root, new_ref, new_dir, read)
        # The table files are written out; their bytes are not held twice.
        read.clear()
        report = tree_step(old_dir, new_dir)
        if not history:
            return report
        found = list(report.findings)
        return StepReport.of(found + _history(root, old_ref, new_ref, new_dir, found))
