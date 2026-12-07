"""Offline parsing through Scrapling. No fetchers, rendering, or adaptive storage."""

from __future__ import annotations

import re

from cssselect import SelectorError, parse
from lxml.etree import LxmlError  # type: ignore[import-untyped]
from scrapling.parser import Selector

from rastro.adapters.css_nested import extract_css_field
from rastro.adapters.embedded_json import parse_embedded_json
from rastro.adapters.jsonld_objects import jsonld_objects
from rastro.adapters.nested_json import extract_json_field
from rastro.domain.json import MISSING, resolve_pointer
from rastro.domain.models import (
    ConfigurationError,
    CssRecipe,
    EmbeddedJsonRecipe,
    Issue,
    JsonLdRecipe,
    Limits,
    Recipe,
    ResourceLimitError,
)
from rastro.domain.recipes import (
    DOCUMENT_PREFIX,
    EXPAND_PREFIX,
    NestedMapping,
    pointer_list,
    scalar_expression,
)
from rastro.domain.tolerant_json import tolerant_json
from rastro.ports.parser import Candidate, ParsedDocument


def _parse_html(html: str) -> Selector:
    try:
        page = Selector(html, adaptive=False, huge_tree=False)
    except (ValueError, LxmlError):
        raise ConfigurationError("Invalid HTML document") from None
    root = page._root
    if root is None or (
        len(root) == 0 and not (root.text or "").strip() and "<html" not in html.lower()
    ):
        # scrapling >= 0.5.2 synthesizes an empty <html> for comment-only input.
        raise ConfigurationError("Invalid HTML document")
    return page


def field_scope(expression: str, page: Selector, node: Selector) -> tuple[Selector, str]:
    """Return the element a CSS field expression is evaluated against, and its selector."""
    expression = expression.removeprefix(EXPAND_PREFIX)
    if expression.startswith(DOCUMENT_PREFIX):
        return page, expression.removeprefix(DOCUMENT_PREFIX)
    return node, expression


_TEXT_INDEX = re.compile(r"::text\((\d+)\)$")


def element_count(scope: Selector, selector: str) -> int:
    """Elements a selector list matches; pseudo-elements select values of their element."""
    selector = _TEXT_INDEX.sub("::text", selector)
    count = 0
    seen: set[object] = set()
    for tree in parse(selector):
        if tree.canonical().startswith("::"):
            count += 1
            continue
        tree.pseudo_element = None
        # A selector list ("a, b") matching the same element twice is one match. lxml returns
        # the same proxy for a node while it is referenced, so identity dedupes in linear
        # time (an XPath per match was quadratic in sibling count, audit H2).
        seen.update(element._root for element in scope.css(tree.canonical()))
    return count + len(seen)


def _matches(scope: Selector, selector: str) -> tuple[int, list[str]]:
    """Element count and values. Blank text around nested markup is not evidence only
    when one element matched; an element holding only blank text yields "", and empty
    attributes stay ""."""
    indexed = _TEXT_INDEX.search(selector)
    if indexed:
        selector = _TEXT_INDEX.sub("::text", selector)
    elements = element_count(scope, selector)
    values = [str(value) for value in scope.css(selector).getall()]
    if indexed:
        if elements != 1:
            return elements, values  # ambiguous either way
        nodes = [value.strip() for value in values if value.strip()]
        position = int(indexed.group(1)) - 1
        return elements, nodes[position : position + 1]
    if elements == 1 and "::text" in selector:
        values = [value for value in values if value.strip()] or values[:1]
    return elements, values


def _jsonld_payload(text: str, issues: list[Issue]) -> object:
    payload, repaired = tolerant_json(text)
    if repaired:
        issues.append(Issue(code="repaired_json"))
    return payload


def _node_candidates(
    page: Selector, node: Selector, index: int, recipe: CssRecipe, limits: Limits
) -> list[Candidate]:
    """One candidate per record node, or one per value of its single ``expand:`` field."""
    values: dict[str, object] = {}
    locators: dict[str, str] = {}
    issues: list[Issue] = []
    expanded: tuple[str, str, list[str]] | None = None
    base = f"{recipe.record_selector} [match {index}] >> "
    for field, mapping in recipe.fields.items():
        if isinstance(mapping, NestedMapping):
            nested, notes = extract_css_field(
                page, node, mapping, _matches, field=field, limits=limits, record_index=index
            )
            issues.extend(notes)
            if nested is not None:
                values[field] = nested
                locators[field] = f"{base}{mapping.each} [each]"
            continue
        selector = scalar_expression(mapping)
        scope, css = field_scope(selector, page, node)
        if selector.startswith(EXPAND_PREFIX):
            found = [str(v) for v in scope.css(css).getall()]
            if "::text" in css:
                found = [v for v in found if v.strip()]
            if len(found) > limits.max_records:
                raise ResourceLimitError("Record count exceeds max_records")
            expanded = (field, selector, found)
            continue
        elements, matches = _matches(scope, css)
        if elements > 1 or len(matches) > 1:
            issues.append(Issue(code="ambiguous_match", record_index=index, field=field))
        elif matches:
            values[field] = str(matches[0]).strip()
            locators[field] = f"{base}{selector}"
    if expanded is None or not expanded[2]:
        return [Candidate(values, locators, tuple(issues))]
    field, selector, found = expanded
    return [
        Candidate(
            {**values, field: value.strip()},
            {**locators, field: f"{base}{selector} [value {i}]"},
            tuple(issues),
        )
        for i, value in enumerate(found)
    ]


class ScraplingParser:
    """Translate parser output into bounded, declarative candidates."""

    def parse(self, html: str, recipe: Recipe, limits: Limits) -> ParsedDocument:
        if not isinstance(recipe, CssRecipe | JsonLdRecipe | EmbeddedJsonRecipe):
            raise ConfigurationError("HTML documents require a css, jsonld or embedded_json recipe")
        if not html.strip():
            return ParsedDocument(())
        page = _parse_html(html)
        try:
            if isinstance(recipe, CssRecipe):
                return self._css(page, recipe, limits)
            if isinstance(recipe, EmbeddedJsonRecipe):
                count = element_count(page, recipe.source)
                return parse_embedded_json(page, recipe, limits, count)
            return self._jsonld(page, recipe, limits)
        except SelectorError:
            raise ConfigurationError("Recipe contains an invalid CSS selector") from None

    def _css(self, page: Selector, recipe: CssRecipe, limits: Limits) -> ParsedDocument:
        nodes = page.css(recipe.record_selector)
        if len(nodes) > limits.max_records:
            raise ResourceLimitError("Record count exceeds max_records")
        candidates: list[Candidate] = []
        for index, node in enumerate(nodes):
            for candidate in _node_candidates(page, node, index, recipe, limits):
                # Issues point at the record position, which expand: shifts past the card.
                position = len(candidates)
                issues = tuple(
                    issue.model_copy(update={"record_index": position})
                    for issue in candidate.issues
                )
                candidates.append(Candidate(candidate.values, candidate.locators, issues))
            if len(candidates) > limits.max_records:
                raise ResourceLimitError("Record count exceeds max_records")
        return ParsedDocument(tuple(candidates))

    def _jsonld(self, page: Selector, recipe: JsonLdRecipe, limits: Limits) -> ParsedDocument:
        blocks = page.css('script[type="application/ld+json"]::text').getall()
        if len(blocks) > limits.max_jsonld_blocks:
            raise ResourceLimitError("JSON-LD block count exceeds max_jsonld_blocks")
        candidates: list[Candidate] = []
        issues: list[Issue] = []
        examined = 0
        wanted = recipe.item_types
        for block_index, block in enumerate(blocks):
            try:
                payload = _jsonld_payload(str(block), issues)
            except (ValueError, RecursionError):
                issues.append(Issue(code="invalid_jsonld"))
                continue
            for item, path in jsonld_objects(payload):
                examined += 1
                if examined > limits.max_records:
                    raise ResourceLimitError("JSON-LD object count exceeds max_records")
                item_types = item.get("@type", [])
                if isinstance(item_types, str):
                    item_types = [item_types]
                if wanted and not (
                    isinstance(item_types, list)
                    and any(isinstance(t, str) and t in wanted for t in item_types)
                ):
                    continue
                values: dict[str, object] = {}
                locators: dict[str, str] = {}
                issues_here: list[Issue] = []
                for field, mapping in recipe.fields.items():
                    if isinstance(mapping, NestedMapping):
                        nested, notes = extract_json_field(
                            item,
                            mapping,
                            field=field,
                            limits=limits,
                            record_index=len(candidates),
                        )
                        issues_here.extend(notes)
                        if nested is not MISSING:
                            values[field] = nested
                            locators[field] = f"jsonld[{block_index}]#{path}{mapping.each}"
                        continue
                    pointers = pointer_list(mapping)
                    for position, pointer in enumerate(pointers, 1):
                        value = resolve_pointer(item, pointer)
                        # A JSON null falls through to the next pointer; the last one decides.
                        if value is not MISSING and (
                            value is not None or position == len(pointers)
                        ):
                            values[field] = value
                            locators[field] = f"jsonld[{block_index}]#{path}{pointer}"
                            break
                candidates.append(Candidate(values, locators, tuple(issues_here)))
        return ParsedDocument(tuple(candidates), tuple(issues))
