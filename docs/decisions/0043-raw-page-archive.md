# ADR 0043: raw page archive and offline reextract

Status: proposed, 2026-12-06. Builds on ADR 0017, ADR 0019 and ADR 0031. Need N56.

## Context

A recipe change, a repair or a new field cannot be checked against yesterday's pages: only
the extracted records survive a run, and the page is gone. Fetching again costs requests,
may hit a site that has since changed, and may be refused. Operators want to keep what was
fetched, bounded, and replay a recipe over it offline.

## Decision

An opt-in, per-job archive of fetched bodies, content-addressed on disk and indexed in a
self-versioned side table set inside the job's SQLite dataset file. This is the pattern of
`adapters/sqlite_relocation.py`: the dataset `SCHEMA_VERSION` and `MIGRATIONS` do not change.

- **Config.** `[archive] enabled = false, max_mb = 200, max_days = 30, max_pages = 5000`.
  Positive integers with upper bounds (10 240 MB, 3 650 days, 1 000 000 pages). An absent
  table means off. The model forbids unknown keys.
- **Store.** Files at `<dataset dir>/<dataset stem>.archive/<sha256[:2]>/<sha256>`, written
  owner-only (file 0600, folders 0700), atomically (temporary file then rename), once per
  digest. The index is `archive_schema(id = 1, version = 1)` and `archive_pages(dataset,
  source, url, fetched_at, digest, content_type, status, bytes, run_id)` keyed by
  `(dataset, source, url, fetched_at)`. The side tables are created on the first archive
  write and verified on every read: foreign or newer tables raise `DatasetStorageError`. A
  body is read back with a size bound and its digest re-checked.
- **What is kept.** URL (the provenance form, without query or fragment), status,
  content type and the body. Never request or response headers, so no `Set-Cookie` and no
  `Authorization` value can reach the archive.
- **Credentials.** A page is not archived when its fetch used an `[[acquisition.auth]]`
  header for its host, a cookie session (`acquisition.session`) or a persistent browser
  profile, unless the operator grants `archive_sessions`. The capability is grant-only
  (`GRANT_ONLY`): untrusted origins never get it. Skipped pages are counted in the run
  report notes ("archive skipped N authenticated pages"), never silently.
- **Eviction.** After each run's archive writes, in one transaction: drop index rows older
  than `max_days`, then the oldest first until the distinct bodies fit `max_mb` and the rows
  fit `max_pages`; then unlink files whose digest no longer has a row. A failure to archive
  or evict never fails the run: it becomes a run report note ("archive failed: pages were
  not kept"). The archive is evidence, not output.
- **Seam.** `ports/archive.py: PageArchive` with `put`, `pages`, `body` and `evict`; the
  SQLite adapter implements it. The write hook is a scoped collector fed by
  `extract_document`, where the run already holds the body; the application layer archives
  after the load, so the domain never sees the adapter.
- **Reextract.** `rastro job reextract JOB [--since ISO8601]` loads the job's current recipes
  (job file or `recipe_memory`), takes the latest archived page of each URL source at or
  after `--since`, runs parse and validate offline, and applies a normal dataset snapshot.
  No acquisition port is built. The run metrics row uses `strategy = "reextract"` and the
  run report carries `origin: reextract`. A source with no archived page is reported with the
  new issue code `missing_archive` and leaves the dataset untouched; it is never an empty
  success. An archive that is off or empty is a `ConfigurationError` with a hint to enable
  `[archive]`.
- **Postgres.** Refused in 1.2 with a `ConfigurationError` ("archive needs a SQLite dataset").

## Consequences

- Additive: no dataset migration, no new core dependency, off by default.
- Only the first page of a source is replayed: pages reached by pagination or spider are
  archived under their own URL but are not tied to their source, so reextract does not walk
  them. Local file sources are not archived (they are already on disk) and reextract skips
  them with a report note.
- `rastro job run` has no dataset, so the archive is written by `rastro job load` (and the
  Python `load_job_file`), the entry points that own a dataset file.
- The `[archive]` limits are per dataset, and the digest store is shared by every dataset
  in the file, so a body is deleted only when no dataset still references it.
- Archived bodies are untrusted page content kept on the operator's disk; deleting the
  `<stem>.archive` folder and the `archive_*` tables removes them.
