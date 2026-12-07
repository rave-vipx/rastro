# ADR 0043: a per-stage run trace beside the dataset

Status: proposed, 2026-12-06. Builds on the run report (ADR 0033 era) and ADR 0019. Need N58.

## Context

The run report says how a source ended, not where. A person with a failed source could not
tell fetch, ladder, extraction, validation or storage apart, nor which recipe version ran.

## Decision

- Every load derives one trace per source from its content-free run report: the fixed stages
  `fetch`, `ladder`, `extract`, `validate`, `store`, each `ok`, `failed` or `skipped`, with
  seconds, a count and a Rastro code. A failed stage leaves every later stage `skipped`; a
  ladder that escalated and failed also marks `fetch` failed (the first attempt failed).
- The trace freezes the recipe hash (`recipe_digest`) and version at write time. Memory-served
  recipes keep the version and no hash, because the recipe body is not part of the run result.
- Storage is additive: `trace_schema` and `trace_runs` tables in the SQLite dataset file,
  self-versioned like the relocation tables. The dataset `SCHEMA_VERSION` is not bumped and
  an older Rastro ignores the tables. Only the newest 20 runs per dataset are kept, the same
  bound as Studio's run history.
- A trace never holds bodies, queries or values, and a failure to write it never fails a load.
- Studio shows the latest trace as a stage list in the Alerts view (`POST /api/trace`).
  `screenshot_ref` is reserved (a file name) and stays empty until a capture slice fills it.

## Consequences

PostgreSQL datasets keep no trace. The stage a source failed at is inferred from the report,
not measured per stage, so it can be coarse for partial results.
