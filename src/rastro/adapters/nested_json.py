"""Nested list and object fields read from decoded JSON (JSON, JSON-LD, embedded JSON)."""

from __future__ import annotations

from rastro.domain.json import MISSING, expand_pointer, resolve_pointer
from rastro.domain.models import Issue, Limits
from rastro.domain.nested_reduce import filter_items, reduce_values
from rastro.domain.recipes import FieldMapping, NestedMapping

__all__ = ["extract_json_field"]


def extract_json_field(
    item: object,
    mapping: FieldMapping,
    *,
    field: str,
    limits: Limits,
    record_index: int,
) -> tuple[object, tuple[Issue, ...]]:
    """Read a ``NestedMapping`` from ``item``: the value (``MISSING`` when no item matched)
    and the issues raised on the way. Members that are absent become None."""
    if not isinstance(mapping, NestedMapping):
        raise TypeError("extract_json_field reads nested mappings only")
    elements = _elements(item, mapping.each, limits)
    if mapping.where:
        elements = filter_items(
            elements, mapping.where, lambda e, k: _read(e[0], k, e[1], limits, keep=True)
        )
    if not elements:
        return (0, ()) if mapping.reduce == "count" else (MISSING, ())
    issues: tuple[Issue, ...] = ()
    if len(elements) > limits.max_records:
        elements = elements[: limits.max_records]
        issues = (Issue(code="extraction_limit", record_index=record_index, field=field),)
    if mapping.reduce == "count":
        return len(elements), issues
    if mapping.value is not None:
        values = [_read(e, mapping.value, parents, limits) for e, parents in elements]
        if mapping.reduce is None:
            return values, issues
        result, valid = reduce_values(values, mapping.reduce)
        if not valid:
            issues += (Issue(code="invalid_value", record_index=record_index, field=field),)
        return result, issues
    return [
        {
            name: _read(e, expression, parents, limits)
            for name, expression in mapping.members.items()
        }
        for e, parents in elements
    ], issues


def _read(
    element: object,
    expression: str,
    parents: tuple[object, ...],
    limits: Limits,
    *,
    keep: bool = False,
) -> object:
    value = resolve_pointer(element, expression, parents=parents, max_records=limits.max_json_nodes)
    return value if keep or value is not MISSING else None


def _elements(item: object, each: str, limits: Limits) -> list[tuple[object, tuple[object, ...]]]:
    """The items ``each`` selects, each with the containers above it (root first)."""
    strict = each.count("*") == 1  # 1.0 rule: one absent branch empties the field
    found = expand_pointer(item, each, max_nodes=limits.max_json_nodes, strict=strict)
    if not found and each.endswith("/*") and each.count("*") == 1:
        # A single object where a list is usual (JSON-LD "offers") is a list of one.
        (container, chain), *_ = expand_pointer(item, each[:-2], max_nodes=1) or [(None, ())]
        if isinstance(container, dict):
            return [(container, (*chain, [container]))]
    return found
