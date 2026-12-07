"""A job's acquisition.max_level only ever lowers the ladder (N50, ADR 0041)."""

from __future__ import annotations

import pytest

from rastro.application.acquisition_ladder import climb, gate
from rastro.application.ladder_levels import floor_level, ladder_rungs, start_plan
from rastro.application.operator_trust import set_process_trust
from rastro.domain.acquisition import AcquisitionPolicy
from rastro.domain.model_trust import OperatorTrust
from rastro.domain.models import ConfigurationError

HOSTS = ["cap.example"]


def policy(**extra: object) -> AcquisitionPolicy:
    return AcquisitionPolicy.model_validate({"allowed_hosts": HOSTS, **extra})


def levels(pol: AcquisitionPolicy) -> list[str]:
    return [r.level for r in ladder_rungs(pol, html=True, rotate=True)]


def test_max_level_drops_higher_rungs() -> None:
    assert levels(policy(max_level="impersonation")) == ["http", "impersonation"]
    pinned = policy(max_level="impersonation", http={"impersonate": "chrome"})
    assert levels(pinned) == ["impersonation"]


def test_remembered_level_above_cap_is_clamped() -> None:
    pol = policy(max_level="impersonation")
    start, probe = start_plan(floor_level(pol), "stealth", 0, pol.max_level)
    assert (start, probe) == ("impersonation", False)
    tried: list[str] = []

    def attempt(rung):
        tried.append(rung.level)
        return rung.level, "blocked"

    climb(ladder_rungs(pol, html=True, rotate=True), start, attempt, lambda rung: True)
    assert tried == ["impersonation"]


def test_max_level_below_floor_is_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="max_level"):
        policy(render="browser", max_level="impersonation")
    # a per-source render can lift the floor later; the ladder refuses it too
    lifted = policy(max_level="impersonation").model_copy(update={"render": "browser"})
    with pytest.raises(ConfigurationError, match="max_level"):
        ladder_rungs(lifted, html=True, rotate=False)


def test_grant_cannot_exceed_job_cap() -> None:
    pol = policy(max_level="browser")
    previous = set_process_trust(
        OperatorTrust(operator_grants=frozenset({"stealth", "solver_plugins"}))
    )
    try:
        rungs = ladder_rungs(pol, html=True, rotate=True)
        assert [r.level for r in rungs] == ["http", "impersonation", "browser"]
        assert all(gate(r) for r in rungs)
    finally:
        set_process_trust(previous)


def test_job_without_max_level_unchanged() -> None:
    pol = policy()
    assert pol.max_level is None and "max_level" not in pol.model_dump()
    assert levels(pol) == [
        "http",
        "impersonation",
        "browser",
        "stealth",
        "challenge",
        "solver_plugin",
    ]
    assert start_plan("http", "stealth", 0) == ("stealth", False)


def test_live_page_respects_http_cap_without_fetching(monkeypatch: pytest.MonkeyPatch) -> None:
    from rastro.application import live_page
    from rastro.domain.job_fields import StringField
    from rastro.domain.jobs import Job, UrlJobSource

    source = UrlJobSource(url="https://cap.example/")
    job = Job(
        format_version=1,
        sources=(source,),
        fields=(StringField(name="name"),),
        acquisition=policy(max_level="http"),
        discover_recipes=True,
    )
    monkeypatch.setattr(live_page, "require_capabilities", lambda _: None)
    monkeypatch.setattr(live_page, "require", lambda _: None)

    def no_engine(mode: object, engine: object = "chromium") -> object:
        raise AssertionError("a browser must not be built above the cap")

    monkeypatch.setattr(live_page, "engine_parts", no_engine)
    with pytest.raises(ConfigurationError, match="max_level"):
        live_page._acquirer(job, source, screenshot=False, network=False)


def test_explicit_rotation_below_cap_is_configuration_error() -> None:
    extra = {
        "egress_profiles": {"p1": {"proxy_url": "http://proxy.example:8080"}},
        "rotate_egress": ["p1"],
    }
    with pytest.raises(ConfigurationError, match="rotate_egress"):
        policy(max_level="http", **extra)
    assert policy(max_level="proxy_rotation", **extra).rotate_egress == ("p1",)
