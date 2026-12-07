"""Watch policies: what `[schedule] overlap` and `missed` mean for the foreground loop."""

from __future__ import annotations

from datetime import datetime

from rastro.domain.dataset import SourceStatus
from rastro.domain.jobs import Job
from rastro.domain.schedule import source_every

BUSY_RETRY_SECONDS = 30.0  # queue: retry a tick whose dataset another run holds


def busy_wait(job: Job, wait: float) -> float:
    """Seconds to wait after a tick found the dataset held by another run.

    `queue` keeps the one pending run and retries soon; `skip` drops it and waits for the
    next regular slot (the shortest source interval).
    """
    assert job.schedule is not None
    if job.schedule.overlap_policy == "queue":
        return max(wait, BUSY_RETRY_SECONDS)
    return max(wait, min(source_every(job, s) for s in job.sources).total_seconds())


def missed_slot_skipped(
    job: Job, attempted: dict[str, SourceStatus], planned: datetime | None, now: datetime
) -> bool:
    """True when the loop woke a whole interval late and `missed = "skip"` drops that run.

    The skipped slot is recorded as an attempt (without touching `last_success`), so the next
    run happens at the following regular slot. `catch_up_once` just runs the due sources once.
    """
    assert job.schedule is not None
    if (
        planned is None
        or job.schedule.missed_policy != "skip"
        or now - planned < job.schedule.every_delta
    ):
        return False
    from rastro.domain.schedule import source_evidence_url

    for src in job.sources:
        url = source_evidence_url(job, src)
        prior = attempted.get(url)
        attempted[url] = (
            prior.model_copy(update={"last_attempt": now})
            if prior is not None
            else SourceStatus(source_url=url, last_success=None, last_attempt=now, stale=False)
        )
    return True
