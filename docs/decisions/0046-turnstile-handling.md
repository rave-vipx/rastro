# ADR 0046: Turnstile at the challenge level is waited out, then clicked a few times

Status: proposed, 2026-12-07. Builds on ADR 0039 and ADR 0045. Need N62.

## Context

The challenge level of the ladder only flagged `challenge_solved` when a page happened to
pass. Cloudflare Turnstile usually passes by itself in a real browser, and sometimes needs
one click on its checkbox. No third-party solver is acceptable.

## Decision

1. At the challenge level, Playwright and Camoufox pages look for a Turnstile iframe
   (`challenges.cloudflare.com`, shadow roots included, since Playwright lists them).
2. They wait up to five seconds for the response token, then click the checkbox at most
   three times, checking for the token after each click.
3. It runs only when `solve_challenges` is set (the capability gate has already checked the
   grant for the job's origin), `challenges.cloudflare.com` is on the job's allowlist, and
   `max_level` is at or above `challenge`.
4. A widget that never passes leaves the page marked, so the guard returns
   `challenge_unsolved` (access restriction), never an empty success. A passed widget sets
   `challenge_solved`.

## Consequences

Deflare is an idea only, not a dependency. Clicks are bounded, so a source cannot be
hammered. Operators must allowlist the Turnstile host to opt in.
