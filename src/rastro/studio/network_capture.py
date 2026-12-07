"""What Studio tells people and the model about the JSON a page loads.

Responses come from the capture buffer (same allowed hosts, JSON media type only, no query,
no request or header kept). This module bounds them again for display and for the prompt:
at most ``MAX_ENDPOINTS`` responses of at most ``MAX_BODY_BYTES`` each, summarised as host,
path, status, size and top-level keys. Bodies never leave this module; keys are untrusted
text, clipped, and travel to a model only inside the proposal prompt's untrusted envelope.
"""

from __future__ import annotations

from dataclasses import dataclass

from rastro.domain.json import strict_json
from rastro.domain.page_outline import clip_untrusted
from rastro.ports.engine import CapturedResponse

__all__ = ["MAX_BODY_BYTES", "MAX_ENDPOINTS", "Endpoint", "endpoints"]

MAX_ENDPOINTS = 20
MAX_BODY_BYTES = 256 * 1024
MAX_KEYS = 20
MAX_KEY_CHARS = 60


@dataclass(frozen=True)
class Endpoint:
    """A same-site JSON response, without its body."""

    host: str
    path: str
    status: int
    size: int
    keys: tuple[str, ...]

    def as_data(self) -> dict[str, object]:
        return {
            "url": f"{self.host}{self.path}",
            "status": self.status,
            "size": self.size,
            "keys": list(self.keys),
        }


def _keys(payload: object) -> tuple[str, ...]:
    if not isinstance(payload, dict):
        return ()
    return tuple(clip_untrusted(str(key), MAX_KEY_CHARS) for key in list(payload)[:MAX_KEYS])


def endpoints(responses: tuple[CapturedResponse, ...]) -> tuple[Endpoint, ...]:
    """Summaries of the JSON responses, bounded in count and size; bad JSON is skipped."""
    found: list[Endpoint] = []
    for response in responses:
        if len(found) >= MAX_ENDPOINTS:
            break
        if len(response.body) > MAX_BODY_BYTES:
            continue
        try:
            payload = strict_json(response.body)
        except (ValueError, RecursionError):
            continue
        found.append(
            Endpoint(
                response.host, response.path, response.status, len(response.body), _keys(payload)
            )
        )
    return tuple(found)
