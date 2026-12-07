# ADR 0043: Camoufox as an optional stealth engine

Status: proposed, 2026-12-06. Builds on ADR 0037 and ADR 0041. Need N61.

## Context

`render = "stealth"` uses Scrapling's Chromium stealth browser. Some sites fingerprint
Chromium builds; Camoufox, a hardened Firefox, returns a Playwright browser and is a
common alternative.

## Decision

`[acquisition.browser] engine = "camoufox"` selects it. It is a stealth feature, not a new
trust level: it requests the `stealth` capability (so an untrusted origin needs the grant),
its floor on the ladder is `stealth` (so a `max_level` below it is a `ConfigurationError`),
and it reuses the Playwright session, page steps and result path. Its extra is optional;
a missing extra is a `ConfigurationError` naming `rastro-engine[camoufox]`. Proxy and GeoIP
come only from egress profiles. `display = "virtual"` needs Linux.

Firefox cannot run the Chromium DevTools guard or host-resolver pinning, so a route guard
checks each request (allowlist, blocked domains, request budget, no websockets).

## Consequences

The destination is not DNS-pinned for Camoufox renders: an allowlisted host that rebinds to
a private address is not blocked by the browser. The pinned target is still checked before
launch, and the operator limits this by keeping `allowed_hosts` tight.
