# ADR 0047: Human login checkpoint

Status: proposed, 2026-12-07. Builds on ADR 0037. Need N63.

## Context

Some pages sit behind a login that only a person can complete (two-factor, a captcha, a
single sign-on page). Rastro already reuses a persistent browser profile through
`[acquisition.browser] session_profile` (grant-only `persistent_session`), but nothing helps
the operator fill that profile, and a run with an empty profile fails in confusing ways.

## Decision

The "session store" is that profile directory, `RASTRO_PROFILE_DIR/NAME`. The checkpoint adds
no secret store and no new place for cookies; it only lets the operator fill the profile by
hand.

- Settings: `[acquisition.browser] checkpoint = "login"` (the only value; absent by default),
  `checkpoint_url` (an https URL of an allowed host; the source URL when unset) and
  `checkpoint_max_age_days` (default 30, 1 to 365). `checkpoint` without `session_profile` is a
  `ConfigurationError` whose hint names `session_profile` and `--allow-capability
  persistent_session`.
- Operator only. A checkpoint opens a window on the operator's machine, so jobs from the mcp,
  bundle, registry and model origins are refused with `capability_refused`, even when
  `persistent_session` is granted to that origin.
- `rastro job login JOB [--source URL]` needs a terminal (stdin and stdout are ttys, no `CI`
  variable). It opens a headed Chromium persistent context on the profile at the checkpoint
  URL, checks every navigation request against the job's allowlist, waits for Enter (or for the
  window to close), closes the context so the browser flushes the profile, then sets
  directories to 0700 and files to 0600 and writes `.rastro-checkpoint` holding only an ISO
  timestamp. Cookie values, storage contents and the profile path are never logged or
  reported; the profile appears by NAME only.
- During `rastro job run`, a source with a checkpoint renders only when the profile holds a
  stamp younger than `checkpoint_max_age_days`. Otherwise, at a terminal, the run prints one
  line and runs the same login, then resumes. Without one (no tty, `CI` set, or `job watch`,
  the scheduler, MCP and Studio) the source fails with the new issue code `needs_human`
  (cause `access`, outcome `access_restriction`) and the next step "run rastro job login
  JOB". It is never an empty success.
- Fail closed by default: the terminal check sits behind a small `Interaction` port held in a
  context variable that defaults to "not interactive". Only the `job run` and `job login`
  commands install the real terminal, so every other entry point refuses by construction.
  Tests use a fake interaction and a fake browser.

## Consequences

- Headed mode exists only in `adapters/headed_login.py`.
- The headed window uses the headless path: `open_context(headed=True)` with the same
  host-resolver pinning (`pin_destination`: allowlist, public addresses unless the job's
  network grants allow private ones; a mixed answer is refused before any window opens), no
  proxy discovery, and the same `NetworkGuard` request check. Popups and other pages are
  blocked. The guard also skips images, media and fonts, so a login page may look plain.
- A stamp is trusted only as a plain, timezone-aware ISO timestamp no later than now plus five
  minutes; a future, naive or unparsable stamp means "login needed".
- A checkpoint cannot be combined with `cdp_url_env` or `real_chrome` (a validation error;
  `open_context(headed=True)` refuses them too): a remote or installed browser would bypass the
  local profile and the address pinning.
- Chromium only. Camoufox profiles are not opened by the checkpoint; with `engine =
  "camoufox"` the login still uses Chromium and a Firefox profile is not filled.
- Cookie expiry stays the browser's; the stamp only bounds how long Rastro trusts a login
  before asking again.
