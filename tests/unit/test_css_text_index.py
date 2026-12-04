"""`::text(N)` picks the Nth non-blank text node of one element (N52)."""

import pytest
from pydantic import ValidationError

from rastro import CssRecipe, Limits
from rastro.adapters.scrapling import ScraplingParser

CARD = (
    '<div class="card"><p class="card-text">01/01/2099 20:00<br> Montevideo '
    '<a href="/x">.</a></p></div>'
)


def _parse(fields: dict, html: str = CARD):
    recipe = CssRecipe(record_selector="div.card", fields=fields)
    return ScraplingParser().parse(html, recipe, Limits()).candidates[0]


def test_text_index_picks_nodes():
    one = _parse({"when": "p.card-text::text(1)", "place": "p.card-text::text(2)"})
    assert one.values == {"when": "01/01/2099 20:00", "place": "Montevideo"}
    assert not one.issues


def test_text_index_out_of_range_is_missing():
    candidate = _parse({"x": "p.card-text::text(4)"})
    assert "x" not in candidate.values


@pytest.mark.parametrize("n", [0, 33])
def test_text_index_zero_and_33_rejected(n):
    with pytest.raises(ValidationError):
        CssRecipe(record_selector="div", fields={"x": f"p::text({n})"})


def test_text_index_with_expand_rejected():
    with pytest.raises(ValidationError):
        CssRecipe(record_selector="div", fields={"x": "expand:p::text(1)"})


def test_plain_text_still_ambiguous():
    candidate = _parse({"x": "p.card-text::text"})
    assert [i.code for i in candidate.issues] == ["ambiguous_match"]


def test_text_index_several_elements_ambiguous():
    html = '<div class="card"><p>a</p><p>b</p></div>'
    candidate = _parse({"x": "p::text(1)"}, html)
    assert [i.code for i in candidate.issues] == ["ambiguous_match"]


def test_text_index_in_nested_members():
    recipe = CssRecipe(
        record_selector="div.card",
        fields={"rows": {"each": "li", "members": {"when": "p.card-text::text(1)"}}},
    )
    html = "<div class='card'><ul><li>" + CARD + "</li></ul></div>"
    candidate = ScraplingParser().parse(html, recipe, Limits()).candidates[0]
    assert candidate.values["rows"] == [{"when": "01/01/2099 20:00"}]
