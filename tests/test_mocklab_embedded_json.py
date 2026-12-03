from typing import ClassVar

import pytest
from pydantic import BaseModel

from rastro import Rastro, Recipe, Source
from rastro.adapters.scrapling import ScraplingParser
from rastro.domain.models import Limits
from rastro.mocklab import MockLabError, SanitizationError, build_fixture
from rastro.mocklab.retention import build_plan
from rastro.ports.parser import Candidate, ParsedDocument

PAGE = (
    '<html><body><p>keep out</p><script id="state" type="application/json">'
    '{"events":[{"title":"Show Uno","when":"2099-03-01T22:00:00-03:00","secret":"x-hidden-7"}]}'
    "</script></body></html>"
)
SOURCE = Source(url="https://venue.example/agenda")


class Event(BaseModel):
    title: str
    starts_at: str


def _recipe(source="script#state::text"):
    return Recipe(
        strategy="embedded_json",
        source=source,
        record_path="/events",
        fields={"title": "/title", "starts_at": "/when"},
    )


def _build(page=PAGE, recipe=None, seed=0):
    recipe = recipe or _recipe()
    result = Rastro().extract_html(page, source=SOURCE, schema=Event, recipe=recipe)
    return build_fixture(page, source=SOURCE, schema=Event, recipe=recipe, result=result, seed=seed)


def test_build_fixture_embedded_json():
    bundle = _build()
    assert "x-hidden-7" not in bundle.body
    assert "keep out" not in bundle.body
    assert bundle.expected.records[0].data["title"] == "Show Uno"


def test_build_fixture_embedded_json_attribute():
    page = (
        '<div id="d" data-s=\'{"events":[{"title":"A","when":"w","secret":"zz-hidden"}]}\'></div>'
    )
    bundle = _build(page, _recipe("#d::attr(data-s)"))
    assert "zz-hidden" not in bundle.body


def test_build_fixture_embedded_json_deterministic():
    assert _build(seed=3).body == _build(seed=3).body


class _Weird:
    strategy = "weird"
    fallbacks = ()
    fields: ClassVar[dict[str, str]] = {}


class _StubParser:
    def parse(self, body, recipe, limits):
        return ParsedDocument((Candidate({"a": "b"}, {"a": "weird#x"}, ()),), ())


def test_unknown_locator_is_mocklab_error():
    with pytest.raises(MockLabError):
        build_plan(PAGE, _Weird(), _StubParser(), Limits())  # type: ignore[arg-type]


def test_embedded_plan_reads_the_selected_node():
    plan = build_plan(PAGE, _recipe(), ScraplingParser(), Limits())
    (node,) = plan.embedded.values()
    assert node.pointers == {"/events/0/title", "/events/0/when"}


def test_secret_in_embedded_json_is_refused():
    page = PAGE.replace("Show Uno", "sk_live_PLANTEDapikey0000000000")
    with pytest.raises(SanitizationError):
        _build(page)
