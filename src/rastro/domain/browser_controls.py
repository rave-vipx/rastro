"""Job-file acquisition settings: browser controls, HTTP options and per-host limits.

Each setting that needs a capability says so through ``requested_capabilities()``; the
capability gate decides whether the job's origin may use it. Settings never hold secrets:
a remote browser endpoint is named by an environment variable, and a persistent profile
by a short name the operator maps to a directory.
"""

from __future__ import annotations

from typing import Literal

from pydantic import (
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from rastro.domain.acquisition_base import ENVIRONMENT_NAME, exact_host
from rastro.domain.capability_grants import Capability
from rastro.domain.job_contract import RedactedContract
from rastro.domain.linear_regex import check_linear_pattern
from rastro.domain.page_steps import WaitState
from rastro.domain.source_notes import BrowserFamily, HttpVersion

__all__ = ["BrowserControls", "HostLimits", "HttpOptions"]

_PROFILE_NAME = r"^[a-z][a-z0-9_-]{0,63}$"


class BrowserControls(RedactedContract):
    """How a browser source loads and observes its page."""

    wait_selector: StrictStr | None = Field(
        default=None,
        min_length=1,
        max_length=1024,
        description="CSS selector to wait for before the page is read, instead of network quiet.",
    )
    wait_state: WaitState = Field(
        default="attached", description="State the wait_selector element must reach."
    )
    network_idle: StrictBool = Field(
        default=False,
        description="Also wait for network quiet when a wait_selector is set.",
    )
    disable_resources: StrictBool = Field(
        default=True, description="Skip images, media and fonts; false loads them."
    )
    block_ads: StrictBool = Field(
        default=False, description="Refuse requests to a built-in list of ad-serving domains."
    )
    blocked_domains: tuple[str, ...] = Field(
        default=(),
        max_length=64,
        description="Hosts (and their subdomains) the page may not request.",
    )
    pierce_shadow: StrictBool = Field(
        default=False, description="Let selectors reach into closed shadow roots (stealth only)."
    )
    screenshot: StrictBool = Field(
        default=False,
        description="Keep one PNG of the rendered page as evidence; needs the screenshots grant.",
    )
    capture_network: tuple[StrictStr, ...] = Field(
        default=(),
        max_length=8,
        description="Path regular expressions; matching responses are captured.",
    )
    session_profile: StrictStr | None = Field(
        default=None,
        pattern=_PROFILE_NAME,
        description="Name of a persistent browser profile under RASTRO_PROFILE_DIR; grant-only.",
    )
    checkpoint: Literal["login"] | None = Field(
        default=None,
        description="Pause for a human login in a headed browser; needs session_profile.",
    )
    checkpoint_url: StrictStr | None = Field(
        default=None,
        max_length=2048,
        description="https URL of an allowed host the login opens; the source URL when unset.",
    )
    checkpoint_max_age_days: StrictInt = Field(
        default=30, ge=1, le=365, description="Days a saved login stays valid before a new one."
    )
    real_chrome: StrictBool = Field(
        default=False,
        description="Drive the installed Chrome instead of bundled Chromium; grant-only.",
    )
    cdp_url_env: StrictStr | None = Field(
        default=None,
        pattern=ENVIRONMENT_NAME,
        description="Environment variable holding a remote browser DevTools URL; grant-only.",
    )

    engine: Literal["chromium", "camoufox"] = Field(
        default="chromium",
        description="Browser engine; camoufox renders at the stealth level and needs that grant.",
    )
    display: Literal["headless", "virtual"] = Field(
        default="headless",
        description="Camoufox only: virtual runs headful on a virtual display (Linux).",
    )

    @field_validator("blocked_domains")
    @classmethod
    def _exact_hosts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(exact_host(host) for host in value)

    @field_validator("capture_network")
    @classmethod
    def _compiled(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for pattern in value:
            if not 1 <= len(pattern) <= 256:
                raise ValueError("capture patterns must be 1 to 256 characters")
            check_linear_pattern(pattern)
        return value

    @model_validator(mode="after")
    def _checkpoint_uses_the_local_profile(self) -> BrowserControls:
        if self.checkpoint is not None and (self.cdp_url_env or self.real_chrome):
            raise ValueError(
                "checkpoint opens Rastro's own pinned Chromium profile: "
                "it cannot be combined with cdp_url_env or real_chrome"
            )
        return self

    def requested_capabilities(self) -> frozenset[Capability]:
        """The capabilities these controls need."""
        wanted: dict[Capability, bool] = {
            "screenshots": self.screenshot,
            "network_capture": bool(self.capture_network),
            "persistent_session": self.session_profile is not None,
            "real_chrome": self.real_chrome,
            "cdp": self.cdp_url_env is not None,
            "stealth": self.engine == "camoufox",
        }
        return frozenset(name for name, on in wanted.items() if on)


class HttpOptions(RedactedContract):
    """How the HTTP transport presents itself: browser impersonation and protocol version."""

    impersonate: Literal["off"] | BrowserFamily = Field(
        default="off",
        description="Browser whose TLS and header fingerprint the HTTP client copies.",
    )
    http_version: HttpVersion = Field(
        default="1.1", description="HTTP protocol version the transport asks for."
    )

    def requested_capabilities(self) -> frozenset[Capability]:
        """The capabilities these options need."""
        wanted: dict[Capability, bool] = {
            "impersonation": self.impersonate != "off",
            "http3": self.http_version == "3",
        }
        return frozenset(name for name, on in wanted.items() if on)


class HostLimits(RedactedContract):
    """Politeness for one host: spacing, concurrency and adaptive throttling."""

    min_interval_seconds: StrictFloat | StrictInt | None = Field(
        default=None,
        ge=0,
        le=60,
        description="Seconds between requests to this host; unset keeps the job-wide value.",
    )
    max_concurrency: StrictInt | None = Field(
        default=None,
        ge=1,
        le=32,
        description="Transfers in flight to this host at once; unset keeps the job-wide value.",
    )
    autothrottle: StrictBool = Field(
        default=False,
        description="Widen the spacing when the host slows down or answers 429.",
    )
