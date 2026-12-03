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
