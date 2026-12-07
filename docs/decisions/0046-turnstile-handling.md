# ADR 0046: Turnstile at the challenge level is waited out, then clicked a few times

Status: proposed, 2026-12-07. Builds on ADR 0039 and ADR 0045. Need N62.

## Context

The challenge level of the ladder only flagged `challenge_solved` when a page happened to
pass. Cloudflare Turnstile usually passes by itself in a real browser, and sometimes needs
one click on its checkbox. No third-party solver is acceptable.

## Decision

1. At the challenge level, Playwright and Camoufox pages look for a Turnstile iframe
   (`challenges.cloudflare.com`, shadow roots included, since Playwright lists them).
2. They wait up to five seconds, then click the checkbox at most three times. The
   `cf-turnstile-response` value only stops the waiting early: the page controls it, so it is
   never proof.
3. It runs only when `solve_challenges` is set (the capability gate has already checked the
   grant for the job's origin), `challenges.cloudflare.com` is on the job's allowlist, and
   `max_level` is at or above `challenge`.
4. After a short settle, the page is judged by the unchanged challenge detector, and the
   Turnstile iframe must be gone. The DOM is page-controlled, so that is not enough:
   `challenge_solved` also needs a signal from the server, either an HttpOnly `cf_clearance`
   cookie for the page host that appeared during the attempt (read from the browser context,
   value never logged), or a new main-frame document response seen in the browser's network
   events whose body has no challenge marker. Otherwise the run ends `challenge_unsolved`
   (access restriction), never an empty success.

## Consequences

Deflare is an idea only, not a dependency. Clicks are bounded, so a source cannot be
hammered. Operators must allowlist the Turnstile host to opt in.

A site may still serve real content by its own choice. Whatever is returned goes through the
usual extraction and validation gates, so a wrong page cannot become a successful record.
