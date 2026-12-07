# Engineering decisions

Architecture decision records (ADRs) explain the tradeoffs behind Rastro's design. Each record
states the context, the options considered, the decision and its consequences. Records are
numbered in the order they were accepted; numbers 0027 to 0029 were never used. A later record
that changes an earlier one says so in its status line, and the earlier record is kept as written
so the history stays readable.

The newest records come first in the navigation.

Recent records:

| Record | Decision |
| --- | --- |
| [0047](0047-human-login-checkpoint.md) | A human login checkpoint fills the persistent browser profile by hand, for the operator only. |
| [0046](0046-turnstile-handling.md) | Turnstile at the challenge level is waited out, then clicked at most three times. |
| [0045](0045-camoufox-engine.md) | Camoufox is an optional stealth engine behind the stealth grant and the ladder cap. |
| [0044](0044-run-trace.md) | Each load keeps a five-stage run trace beside the dataset. |
| [0043](0043-raw-page-archive.md) | An opt-in, bounded page archive and `rastro job reextract` replay a recipe offline. |
| [0042](0042-extraction-language-1-1.md) | R1.1 keeps bounded text indexes, key globs and nested filtering/reduction in the extraction language. |
| [0041](0041-job-ladder-cap.md) | A job can cap the acquisition ladder with `max_level`. |
| [0040](0040-crawl-checkpoint.md) | Unbounded crawls keep a JSON checkpoint in Rastro's own frontier. |
| [0039](0039-acquisition-ladder.md) | A blocked source climbs an acquisition ladder, ending in operator solver plugins. |
| [0038](0038-http-transport.md) | Keep Rastro's pinned HTTP transport and add impersonation and HTTP/3 to it. |
| [0037](0037-input-origin-and-capabilities.md) | Input origin decides which capabilities a job may use. |
| [0036](0036-scrapling-access-and-unbounded-crawl.md) | Capability first: use everything the acquisition engine can do. |
