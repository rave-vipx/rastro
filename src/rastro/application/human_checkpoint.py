"""Human login checkpoint: an operator fills a persistent browser profile by hand (ADR 0047).

``[acquisition.browser] checkpoint = "login"`` needs ``session_profile``. A run whose profile
holds no fresh ``.rastro-checkpoint`` stamp opens a headed browser for the operator when it
is attached to a terminal, and otherwise fails the source with ``needs_human``. Nothing here
reads or logs cookies, storage or the profile's contents; the profile is named by NAME only.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from rastro.application.browser_policy import profile_directory
from rastro.application.capability_gate import require
from rastro.application.destinations import permitted_url
from rastro.application.operator_trust import current_origin
from rastro.domain.acquisition import AcquisitionError, AcquisitionPolicy
from rastro.domain.models import ConfigurationError, Outcome

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = [
    "INTERACTION",
    "MARKER",
    "CheckpointRefused",
    "Interaction",
    "NonInteractive",
    "ensure_checkpoint",
    "interactive_session",
    "run_login",
    "validate_checkpoint",
]

MARKER = ".rastro-checkpoint"


class Interaction(Protocol):
    """The operator's terminal and a headed browser; the CLI provides the real one."""

    @property
    def interactive(self) -> bool: ...

    async def login(self, directory: Path, url: str, policy: AcquisitionPolicy) -> None:
        """Open a headed context on ``directory`` at ``url``; return once it is closed."""
        ...


class NonInteractive:
    """No terminal: watch, scheduler, MCP, Studio and CI never open a window."""

    interactive = False

    async def login(self, directory: Path, url: str, policy: AcquisitionPolicy) -> None:
        raise AcquisitionError("needs_human", Outcome.ACCESS_RESTRICTION)


INTERACTION: ContextVar[Interaction | None] = ContextVar("interaction", default=None)


@contextmanager
def interactive_session(interaction: Interaction) -> Iterator[None]:
    """Let the runs inside this block use ``interaction``; the CLI wraps ``job run`` in it."""
    token = INTERACTION.set(interaction)
    try:
        yield
    finally:
        INTERACTION.reset(token)


class CheckpointRefused(ConfigurationError):
    """Only the operator's own jobs may open a window on the operator's machine."""

    error_code = "capability_refused"


def validate_checkpoint(policy: AcquisitionPolicy) -> None:
    """Refuse a checkpoint with no profile, or one that came from an untrusted origin."""
    controls = policy.browser
    if controls.checkpoint is None:
        return
    if controls.session_profile is None:
        raise ConfigurationError(
            "A checkpoint needs a persistent browser profile",
            location="acquisition.browser.checkpoint",
            hint="Set session_profile and pass --allow-capability persistent_session.",
        )
    if current_origin() != "operator":
        raise CheckpointRefused(
            f"A human checkpoint is not available to {current_origin()} input",
            location="acquisition.browser.checkpoint",
            hint="It opens a browser on the operator's machine: run the job as your own.",
        )


_SKEW = timedelta(minutes=5)


def _stamped_at(directory: Path) -> datetime | None:
    """The stamp's time; ``None`` for anything but a plain, timezone-aware ISO timestamp."""
    try:
        text = (directory / MARKER).read_text(encoding="utf-8")
        if len(text) > 64 or text != text.strip():
            return None
        stamped = datetime.fromisoformat(text)
    except (OSError, ValueError):
        return None
    return stamped if stamped.tzinfo is not None else None


def _fresh(directory: Path, max_age_days: int, now: datetime) -> bool:
    """A stamp from the future (beyond clock skew) is tampering, never a longer login."""
    stamped = _stamped_at(directory)
    return stamped is not None and -_SKEW <= now - stamped <= timedelta(days=max_age_days)


def _lock_down(directory: Path) -> None:
    """Directories 0700, files 0600, so no other local user reads the saved session."""
    directory.chmod(0o700)
    for root, dirs, files in os.walk(directory):
        for name in dirs:
            Path(root, name).chmod(0o700)
        for name in files:
            Path(root, name).chmod(0o600)


async def run_login(
    interaction: Interaction, policy: AcquisitionPolicy, source_url: str, *, now: datetime
) -> str:
    """Open the headed login, lock the profile down and stamp it; return the profile NAME."""
    validate_checkpoint(policy)
    require(frozenset({"persistent_session"}))  # the profile is a grant-only capability
    controls = policy.browser
    name = controls.session_profile or ""
    url = permitted_url(controls.checkpoint_url or source_url, policy)[0]
    directory = profile_directory(name)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    await interaction.login(directory, url, policy)
    marker = directory / MARKER
    marker.write_text(now.isoformat())
    _lock_down(directory)
    return name


async def ensure_checkpoint(policy: AcquisitionPolicy, source_url: str) -> None:
    """Before a render: a fresh login, an interactive one, or ``needs_human``."""
    controls = policy.browser
    if controls.checkpoint is None:
        return
    validate_checkpoint(policy)
    directory = profile_directory(controls.session_profile or "")
    now = datetime.now(UTC)
    if _fresh(directory, controls.checkpoint_max_age_days, now):
        return
    interaction = INTERACTION.get() or NonInteractive()
    if not interaction.interactive:
        raise AcquisitionError("needs_human", Outcome.ACCESS_RESTRICTION)
    await run_login(interaction, policy, source_url, now=now)
