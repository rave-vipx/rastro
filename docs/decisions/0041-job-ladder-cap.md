# ADR 0041: a job can cap the acquisition ladder

Status: proposed, 2026-12-03. Builds on ADR 0039. Need N50.

## Context

ADR 0039 lets a refused source climb from plain HTTP up to stealth, challenge solving, proxy
rotation and solver plugins, limited only by the operator's grants. A job owner who knows a
site must never see a browser, or must never be fetched through a stealth engine, had no way
to say so: the only brake was the operator withholding a grant for every job.

## Decision

`[acquisition] max_level` names the highest `LadderLevel` the job may use. It is a ceiling,
so it can only lower what the ladder does:

- `ladder_rungs` drops every rung above it.
- A remembered start level above it is clamped to it; the higher level never runs and the
  clamped run remembers the level that worked, never a level above the cap.
- A `max_level` below the job's own floor (for example `render = "browser"` with
  `max_level = "impersonation"`) is a `ConfigurationError` with a hint at load time, and again
  when a per-source `render` lifts the floor. It is never a silent downgrade.
- The cap is part of the job's policy, so every rung inherits it. A recipe bundle, a Studio
  per-site choice or an operator grant cannot raise or remove it: grants are checked per
  rung, and a rung above the cap does not exist to be granted. The cap also covers the live page (MCP
  browser tools, `rastro shell`), which refuses a render above it, and a job's explicit
  `rotate_egress` with a cap below `proxy_rotation` is a `ConfigurationError` at validation.

## Consequences

Unset keeps the 1.0 behavior and is not serialised. The field is a normal job key, so it is
listed in the configuration reference. Operators who want a global ceiling still withhold
grants; this record only adds the per-job one.
