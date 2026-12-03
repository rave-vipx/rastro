"""Nested wildcards and key globs in a JSON ``each`` pointer (N53)."""

import json

import pytest
from pydantic import ValidationError

from rastro.adapters.scrapling import ScraplingParser
from rastro.adapters.structured import JsonParser
from rastro.domain.models import Limits, Recipe

DOC = {
    "W0010vINFEEVENT": {"Evt": {"id": "1"}},
    "W0021vTIMES": [
        {
            "Tickets": [
                {"caption": "x", "price": "200.00"},
                {"caption": "y", "price": "150.00"},
            ]
        }
    ],
}


def recipe(each: str, members: dict[str, str] | None = None) -> Recipe:
    return Recipe.model_validate(
        {
            "strategy": "embedded_json",
            "source": "script#d::text",
            "record_path": "",
            "fields": {"t": {"each": each, "members": members or {"c": "/caption"}}},
        }
    )


def parse(document: object, each: str, members=None, limits: Limits | None = None):
    page = f'<script id="d" type="application/json">{json.dumps(document)}</script>'
    return ScraplingParser().parse(page, recipe(each, members), limits or Limits()).candidates[0]


def test_each_glob_and_nested_wildcards() -> None:
    candidate = parse(DOC, "/W00*vTIMES/*/Tickets/*", {"caption": "/caption", "price": "/price"})
    assert candidate.values["t"] == [
        {"caption": "x", "price": "200.00"},
        {"caption": "y", "price": "150.00"},
    ]


def test_glob_several_keys_document_order() -> None:
    doc = {"W2": [{"a": 1}], "other": [{"a": 9}], "W1": [{"a": 2}], "W3": [{"a": 3}]}
    assert [m["a"] for m in parse(doc, "/W*/*", {"a": "/a"}).values["t"]] == [1, 2, 3]
    assert [m["a"] for m in parse(doc, "/W*2/*", {"a": "/a"}).values["t"]] == [1]


def test_glob_is_anchored_and_literal() -> None:
    doc = {"aXb": [{"a": 1}], "xaXb": [{"a": 2}], "aXbx": [{"a": 3}], "a.b": [{"a": 4}]}
    assert [m["a"] for m in parse(doc, "/a*b/*", {"a": "/a"}).values["t"]] == [1, 4]
    assert [m["a"] for m in parse(doc, "/a.b*/*", {"a": "/a"}).values["t"]] == [4]


def test_four_wildcards_rejected() -> None:
    with pytest.raises(ValidationError):
        recipe("/*/*/*/*")
    recipe("/*/*/*")


def test_glob_without_literal_rejected() -> None:
    with pytest.raises(ValidationError):
        recipe("/**/*")


def test_relative_member_climbs_per_element() -> None:
    doc = {
        "days": [
            {"day": "mon", "slots": [{"t": 1}, {"t": 2}]},
            {"day": "tue", "slots": [{"t": 3}]},
        ]
    }
    candidate = parse(doc, "/days/*/slots/*", {"t": "/t", "day": "2/day"})
    assert candidate.values["t"] == [
        {"t": 1, "day": "mon"},
        {"t": 2, "day": "mon"},
        {"t": 3, "day": "tue"},
    ]


def test_one_wildcard_each_unchanged() -> None:
    doc = {"currency": "EUR", "offers": [{"p": 1}, {"p": 2}], "solo": {"p": 5}}
    candidate = parse(doc, "/offers/*", {"p": "/p", "cur": "1/p", "root": "2/currency"})
    assert candidate.values["t"] == [
        {"p": 1, "cur": None, "root": "EUR"},
        {"p": 2, "cur": None, "root": "EUR"},
    ]
    # a single object where a list is usual is a list of one
    assert parse({"offer": {"p": 5}}, "/offer/*", {"p": "/p"}).values["t"] == [{"p": 5}]


def test_glob_respects_max_records() -> None:
    doc = {"W1": [{"a": 1}, {"a": 2}], "W2": [{"a": 3}]}
    candidate = parse(doc, "/W*/*", {"a": "/a"}, Limits(max_records=2))
    assert [m["a"] for m in candidate.values["t"]] == [1, 2]
    assert "extraction_limit" in {i.code for i in candidate.issues}


def test_json_strategy_glob() -> None:
    json_recipe = Recipe.model_validate(
        {
            "strategy": "json",
            "record_path": "",
            "fields": {"t": {"each": "/W*/*", "value": "/a"}},
        }
    )
    document = json.dumps({"W1": [{"a": 1}], "W2": [{"a": 2}]})
    result = JsonParser().parse(document, json_recipe, Limits())
    assert result.candidates[0].values["t"] == [1, 2]


def test_one_wildcard_partial_gap_unchanged() -> None:
    doc = {"a": [{"b": 1}, {"c": 2}]}
    assert "t" not in parse(doc, "/a/*/b", {"v": "/v"}).values
    doc2 = {"a": [{"b": [{"v": 1}]}, {"c": 2}]}
    assert [m["v"] for m in parse(doc2, "/a/*/b/*", {"v": "/v"}).values["t"]] == [1]
