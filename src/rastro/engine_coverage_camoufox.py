"""Camoufox rows of the engine capability map (N61): the optional stealth Firefox engine."""

from __future__ import annotations

from rastro.domain.engine_map import EngineFeature

__all__ = ["CAMOUFOX_FEATURES"]

_DOCS = "docs/browser.md#camoufox"
_PORT = "Used internally behind Rastro ports."


def _row(name: str, surface: str, where: str = "", reason: str = "") -> EngineFeature:
    return EngineFeature.model_validate(
        {
            "engine": "camoufox",
            "area": "stealth",
            "name": f"AsyncCamoufox.{name}",
            "surface": surface,
            "where": where,
            "docs": _DOCS if where else "",
            "reason": reason,
        }
    )


CAMOUFOX_FEATURES: tuple[EngineFeature, ...] = (
    _row("engine", "job_key", "[acquisition.browser] engine"),
    _row("headless", "job_key", "[acquisition.browser] display"),
    _row("proxy", "job_key", "[acquisition.egress_profiles.<name>] proxy_url"),
    _row("geoip", "internal", reason=_PORT),
    _row("block_webrtc", "internal", reason=_PORT),
)
