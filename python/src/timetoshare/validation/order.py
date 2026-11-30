"""Graphical display-order and band-order rules."""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Any

from .diagnostics import InstancePath, SchemaValidationError, ValidationCode, entries_of

_DEFAULT_BAND_ORDER = (
    "children",
    "conversion_maps",
    "line",
    "markers",
    "regions",
    "flow_control",
)


def _listing_problems(
    code: ValidationCode,
    owner: str,
    order: list[str],
    expected: Sequence[str],
    path: InstancePath,
    messages: tuple[str, str],
    required: Collection[str] | None = None,
) -> Iterator[SchemaValidationError]:
    """Yield each entry of ``order`` that ``expected`` lacks, then each entry
    of ``required`` (all of ``expected`` where it is ``None``) that ``order``
    lacks, in the order of ``expected``."""
    stranger, missing = messages
    allowed = set(expected)
    listed = set(order)
    needed = allowed if required is None else set(required)
    for index, entry in enumerate(order):
        if entry not in allowed:
            yield SchemaValidationError(
                code,
                (*path, index),
                stranger.format(entry=f"'{entry}'", owner=f"'{owner}'"),
            )
    for entry in expected:
        if entry in needed and entry not in listed:
            yield SchemaValidationError(
                code,
                path,
                missing.format(entry=f"'{entry}'", owner=f"'{owner}'"),
            )


def bundle_items(
    manifest: Mapping[str, Any],
    parents: Mapping[str, str | None],
    virtual: Collection[str],
) -> set[str]:
    """The items of the manifest's block: its groups, its ungrouped roots (a
    root no group names as a member and that contains no member) and the
    virtual timelines no group names.

    ``parents`` maps every timeline ID to its parent's ID (``None`` for a
    root) and ``virtual`` holds every virtual timeline ID.
    """
    groups = entries_of(manifest, "groups")
    named = {member for group in groups for member in group["members"]}
    grouped: set[str] = set()
    for member in named:
        if member not in parents:
            continue
        root = member
        while parents.get(root) is not None:
            root = parents[root]
        grouped.add(root)
    items = {group["id"] for group in groups}
    items.update(
        root["id"]
        for root in entries_of(manifest, "timelines")
        if root["id"] not in grouped
    )
    items.update(entry for entry in virtual if entry not in named)
    return items


def order_problems(
    manifest: Mapping[str, Any],
    timelines: Mapping[str, str | None],
    virtual: Collection[str],
    first_group: Mapping[str, int],
) -> Iterator[SchemaValidationError]:
    """Yield unknown order keys, invalid display, band and item orders, and
    then the problems of the stacks (``stack_problems``).

    A display order is a permutation of its group's members. The item order,
    the entry keyed by the manifest's own ID, lists items of the manifest's
    block (``bundle_items``), each once, any subset of them. A band order
    lists ``line`` and any of the five facets, each once; a facet it leaves
    out takes its place from the order the timeline follows without an entry.

    ``timelines`` maps every timeline ID to its parent's ID (``None`` for a
    root), ``virtual`` holds every virtual timeline ID and ``first_group``
    the index of the first group of each group ID, as the identity rules
    collected them. A virtual timeline's entry is a band order.
    """
    groups = entries_of(manifest, "groups")
    orders = (manifest.get("graphical") or {}).get("order") or {}
    for key in sorted(orders):
        path = ("graphical", "order", key)
        if key in first_group:
            group = groups[first_group[key]]
            yield from _listing_problems(
                "display_order",
                key,
                orders[key],
                group["members"],
                path,
                (
                    "{entry} is not a member of group {owner}",
                    "member {entry} of group {owner} is missing",
                ),
            )
        elif key in timelines or key in virtual:
            yield from _listing_problems(
                "band_order",
                key,
                orders[key],
                _DEFAULT_BAND_ORDER,
                path,
                (
                    "{entry} is not 'line' or a facet, in the band order of {owner}",
                    "{entry} is missing from the band order of {owner}",
                ),
                ("line",),
            )
        elif key == manifest.get("id"):
            items = bundle_items(manifest, timelines, virtual)
            for index, entry in enumerate(orders[key]):
                if entry not in items:
                    yield SchemaValidationError(
                        "item_order",
                        (*path, index),
                        f"'{entry}' is not an item of the bundle '{key}'",
                    )
        else:
            yield SchemaValidationError(
                "order_key",
                path,
                f"'{key}' names no group, timeline or virtual timeline of this "
                "manifest",
            )
    yield from stack_problems(manifest, timelines, virtual)


def stack_problems(
    manifest: Mapping[str, Any],
    timelines: Mapping[str, str | None],
    virtual: Collection[str],
) -> Iterator[SchemaValidationError]:
    """Yield each entry of ``graphical.stacks`` that is no item of the
    manifest's block (``bundle_items``), then, in the same pass, each item
    met a second time, within a stack or across stacks, at that occurrence.
    """
    stacks = (manifest.get("graphical") or {}).get("stacks") or []
    if not stacks:
        return
    items = bundle_items(manifest, timelines, virtual)
    seen: set[str] = set()
    for index, stack in enumerate(stacks):
        for position, entry in enumerate(stack):
            path = ("graphical", "stacks", index, position)
            if entry not in items:
                yield SchemaValidationError(
                    "stack_item",
                    path,
                    f"'{entry}' is not an item of the manifest's block",
                )
            elif entry in seen:
                yield SchemaValidationError(
                    "stack_item", path, f"'{entry}' is in more than one stack"
                )
            seen.add(entry)
