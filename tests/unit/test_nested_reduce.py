"""Nested mapping where/reduce, shared by JSON and CSS (N54)."""

import json

import pytest
from pydantic import ValidationError

from rastro.adapters.scrapling import ScraplingParser
from rastro.domain.models import Limits, Recipe

TICKETS = [
    {"price": "200.00", "visible": True},
    {"price": "150.00", "visible": True},
    {"price": "90.00", "visible": False},
]


def json_recipe(mapping: dict) -> Recipe:
    return Recipe.model_validate(
        {
            "strategy": "embedded_json",
            "source": "script#d::text",
            "record_path": "",
            "fields": {"t": {"each": "/tickets/*", **mapping}},
        }
    )


def parse_json(mapping: dict, tickets=TICKETS):
    page = f'<script id="d" type="application/json">{json.dumps({"tickets": tickets})}</script>'
    return ScraplingParser().parse(page, json_recipe(mapping), Limits()).candidates[0]


def test_reduce_min_price_where_visible() -> None:
    c = parse_json({"where": {"/visible": True}, "value": "/price", "reduce": "min"})
    assert c.values["t"] == "150.00"


def test_reduce_max_and_first() -> None:
    assert parse_json({"value": "/price", "reduce": "max"}).values["t"] == "200.00"
    assert parse_json({"value": "/price", "reduce": "first"}).values["t"] == "200.00"


def test_reduce_count() -> None:
    count = {"value": "/price", "reduce": "count"}
    assert parse_json({"where": {"/visible": True}, **count}).values["t"] == 2
    assert parse_json({"where": {"/visible": 1}, **count}).values["t"] == 0


def test_where_no_match_is_missing() -> None:
    c = parse_json({"where": {"/visible": "x"}, "value": "/price", "reduce": "min"})
    assert "t" not in c.values


def test_reduce_non_numeric_is_invalid_value() -> None:
    c = parse_json({"value": "/price", "reduce": "min"}, [{"price": "n/a"}, {"price": "1"}])
    assert "t" not in c.values
    assert [(i.code, i.field) for i in c.issues] == [("invalid_value", "t")]


def test_reduce_with_members_rejected() -> None:
    with pytest.raises(ValidationError):
        json_recipe({"members": {"p": "/price"}, "reduce": "min"})
    json_recipe({"members": {"p": "/price"}, "reduce": "count"})


def test_where_too_many_entries_rejected() -> None:
    where = {f"/k{i}": i for i in range(9)}
    with pytest.raises(ValidationError):
        json_recipe({"where": where, "value": "/price"})


def test_css_nested_reduce_same_as_json() -> None:
    html = "".join(
        f'<li class="t"><i>{str(t["visible"]).lower()}</i><b>{t["price"]}</b></li>' for t in TICKETS
    )
    recipe = Recipe.model_validate(
        {
            "strategy": "css",
            "record_selector": "ul",
            "fields": {
                "m": {
                    "each": "li.t",
                    "where": {"i::text": "true"},
                    "value": "b::text",
                    "reduce": "min",
                },
                "n": {
                    "each": "li.t",
                    "where": {"i::text": "true"},
                    "value": "b::text",
                    "reduce": "count",
                },
            },
        }
    )
    c = ScraplingParser().parse(f"<ul>{html}</ul>", recipe, Limits()).candidates[0]
    assert c.values["m"] == "150.00"
    assert c.values["n"] == 2


def test_mapping_without_new_keys_unchanged() -> None:
    c = parse_json({"value": "/price"})
    assert c.values["t"] == ["200.00", "150.00", "90.00"]
