# ADR 0045: Camoufox as an optional stealth engine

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

Firefox cannot run the Chromium DevTools guard or host-resolver pinning, so two layers
replace them:

- A route guard checks each request URL (allowlist, blocked domains, request budget, no
  websockets). It alone counts the budget.
- Without an operator egress proxy, every render goes through `adapters/camoufox_pin_proxy.py`:
  a loopback-only forward proxy on a random port that lives for one browser session. It
  handles `CONNECT` and plain HTTP, resolves the host itself through `pin_destination` (the
  path Chromium uses: allowlist, port rules, public-address check unless the operator
  granted private networks), refuses a mixed public/private answer, and connects only to the
  address it just validated, with no second lookup. Tunnels and idle time are bounded.
  Firefox is launched with this proxy for HTTP and HTTPS, an empty no-proxy list, DNS over
  HTTPS off and WebRTC blocked, so nothing resolves or connects outside it.
- With an operator egress proxy configured, that proxy is used instead and the pin proxy is
  not started: the operator's proxy resolves names, with the same trust as Chromium behind a
  proxy (the target was still pinned and checked before launch).

## Consequences

A rebinding allowlisted host cannot reach a private or metadata address without an operator
grant: the render fails closed with `host`/destination refusal. Camoufox traffic costs one
extra loopback hop. Behind an operator proxy the rebinding defence is the proxy's own.
