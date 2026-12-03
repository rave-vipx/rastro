"""Decide what a fixture may keep: only values the recipe extracts.

The plan is built from parser candidates, so it covers every field the recipe and
its fallbacks read, including candidates later rejected by validation. Extracted
values that look like credentials or personal data stop fixture generation.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from functools import cached_property

from rastro.domain.json import escape_token
from rastro.domain.models import EmbeddedJsonRecipe, Limits, Recipe
from rastro.domain.recipes import NestedMapping
from rastro.mocklab.detectors import contains_secret, secret_categories, selector_tokens
from rastro.mocklab.errors import MockLabError, SanitizationError
from rastro.ports.parser import Candidate, DocumentParser

_JSONLD_PREFIX = "jsonld["
_JSON_PREFIX = "json#"


@dataclass(frozen=True)
class EmbeddedNode:
    """Retained pointers and structural ``record_path`` inside one embedded JSON node."""

    pointers: frozenset[str] = frozenset()
    structure: frozenset[str] = frozenset()


@dataclass(frozen=True)
class RetentionPlan:
    """Values and positions that survive sanitization.

    ``texts`` are stripped strings extracted by CSS recipes. ``jsonld_pointers`` maps a
    JSON-LD block index to retained pointers, or is ``None`` when no recipe reads
    JSON-LD. ``json_pointers`` are retained pointers into a JSON response.
    ``json_structure`` are pointers whose keys must survive, such as ``record_path``.
    ``embedded`` maps the stripped text of each selected embedded-JSON node to its plan.
    ``selector_text`` is the recipe's own selectors; their identifier tokens are the
    only attribute tokens, URL path segments and JSON-LD types that may stay.
    """

    texts: frozenset[str] = frozenset()
    jsonld_pointers: dict[int, frozenset[str]] | None = None
    json_pointers: frozenset[str] = frozenset()
    json_structure: frozenset[str] = frozenset()
    embedded: dict[str, EmbeddedNode] = dataclass_field(default_factory=dict)
    selector_text: str = ""

    @cached_property
    def tokens(self) -> frozenset[str]:
        return selector_tokens(self.selector_text)


def recipe_variants(recipe: Recipe) -> tuple[Recipe, ...]:
    return (recipe, *recipe.fallbacks)


def build_plan(body: str, recipe: Recipe, parser: DocumentParser, limits: Limits) -> RetentionPlan:
    texts: set[str] = set()
    jsonld: dict[int, set[str]] = {}
    pointers: set[str] = set()
    structure: set[str] = set()
    embedded: dict[str, tuple[set[str], set[str]]] = {}
    selectors: list[str] = []
    variants = recipe_variants(recipe)
    for variant in variants:
        selectors.extend(_selectors(variant))
        record_path = getattr(variant, "record_path", None)
        if isinstance(record_path, str) and record_path:
            structure.add(record_path)
        for candidate in parser.parse(body, variant, limits).candidates:
            _check_values(candidate)
            for field, value in candidate.values.items():
                locator = candidate.locators.get(field, "")
                if variant.strategy == "css":
                    texts.add(str(value))
                elif variant.strategy == "json":
                    pointers.add(locator.removeprefix(_JSON_PREFIX))
                elif isinstance(variant, EmbeddedJsonRecipe):
                    node = _embedded_node(body, variant)
                    found, kept = embedded.setdefault(node, (set(), set()))
                    found.add(_embedded_pointer(locator, variant.source))
                    kept.add(variant.record_path)
                elif variant.strategy == "jsonld":
                    index, _, pointer = locator.removeprefix(_JSONLD_PREFIX).partition("]#")
                    jsonld.setdefault(int(index), set()).add(pointer)
                else:
                    raise MockLabError(f"Fixtures do not support the {variant.strategy!r} strategy")
    reads_jsonld = any(variant.strategy == "jsonld" for variant in variants)
    return RetentionPlan(
        texts=frozenset(texts),
        jsonld_pointers={index: frozenset(found) for index, found in jsonld.items()}
        if reads_jsonld
        else None,
        json_pointers=frozenset(pointers),
        json_structure=frozenset(structure),
        embedded={
            node: EmbeddedNode(frozenset(found), frozenset(kept))
            for node, (found, kept) in embedded.items()
        },
        selector_text="\n".join(selectors),
    )


def _embedded_pointer(locator: str, source: str) -> str:
    prefix = f"embedded_json[{escape_token(source)}]#"
    if not locator.startswith(prefix):
        raise MockLabError("Fixtures cannot read this embedded JSON locator")
    return locator.removeprefix(prefix)


def _embedded_node(body: str, recipe: EmbeddedJsonRecipe) -> str:
    """Stripped text of the one node ``recipe.source`` selects (a parse already succeeded)."""
    # Scrapling stays behind the parser boundary elsewhere; this reads one node's raw text.
    from scrapling.parser import Selector

    values = Selector(body).css(recipe.source).getall()
    if len(values) != 1:
        raise MockLabError("Fixtures need exactly one embedded JSON node")
    return str(values[0]).strip()


def _members(mapping: tuple[str, ...] | NestedMapping) -> Iterable[str]:
    if isinstance(mapping, tuple):
        return mapping
    return (mapping.each, *mapping.members.values(), *filter(None, (mapping.value,)))


def _selectors(recipe: Recipe) -> Iterable[str]:
    for mapping in recipe.fields.values():
        yield from (mapping,) if isinstance(mapping, str) else _members(mapping)
    for name in ("record_selector", "item_type", "record_path", "source"):
        value = getattr(recipe, name, None)
        if isinstance(value, str):
            yield value


def _check_values(candidate: Candidate) -> None:
    for field, value in candidate.values.items():
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if contains_secret(text, include_opaque=False):
            categories = secret_categories(text, include_opaque=False)
            raise SanitizationError(
                f"Extracted field {field!r} looks like sensitive data ({', '.join(categories)}); "
                "fixtures never retain it",
                field=field,
                category="+".join(categories),
            )
