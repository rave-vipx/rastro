# ADR 0042: bounded additions to the extraction language

Status: proposed, 2026-12-03. Follows the 1.1 Rave gap slice.

## Context

Some extraction jobs need the second non-blank text node of an element, nested JSON arrays
with key variation, and filtering or reduction inside a repeated mapping. These are useful
without adding general-purpose expression code or changing existing recipes.

## Decision

R1.1 adds four bounded forms:

- CSS fields accept `::text(N)` for N from 1 through 32; it is a scalar suffix and selects
  the Nth non-blank text node of one matched element.
- JSON `each` remains an absolute pointer, now allowing one to three whole `*` segments and
  one key-glob segment with at most two stars, for example `W00*vTIMES`. Other wildcard
  and glob forms stay refused.
- Nested mappings retain their existing depth and item bounds. `where` filters child values
  by a bounded predicate, and `reduce` accepts only `min`, `max`, `first` or `count`.
- `where` and `reduce` stay type-strict: reduction does not coerce or compare unlike types,
  and a field with no valid reduced value reports `invalid_value` instead of silently
  inventing a result.

## Consequences

The forms are deterministic, measurable and small enough to validate in recipes. They cover
Rave listing tiers and text-node layouts without permitting arbitrary expressions, dynamic
code or unbounded graph traversal. Existing CSS and JSON recipes remain compatible.
