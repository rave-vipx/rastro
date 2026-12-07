"""`rastro job login`: sign in by hand once so later runs reuse the saved browser profile."""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from rastro import load_job
from rastro.adapters.headed_login import TerminalInteraction
from rastro.application.human_checkpoint import run_login
from rastro.domain.job_results import JobExitCode
from rastro.domain.jobs import UrlJobSource
from rastro.domain.models import ConfigurationError


def add_login_command(jobs: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    login = jobs.add_parser(
        "login", help="Open a browser to log in by hand and save the session for this job"
    )
    login.add_argument("file", type=Path, help="Job file (.toml or .json)")
    login.add_argument("--source", help="Source URL to open (default: the checkpoint URL)")
    login.add_argument(
        "--allow-absolute-paths", action="store_true", help="Allow absolute paths in the job file"
    )


async def _login(args: argparse.Namespace) -> str:
    job = load_job(args.file, allow_absolute_paths=args.allow_absolute_paths)
    policy = job.acquisition
    if policy is None or policy.browser.checkpoint is None:
        raise ConfigurationError(
            "This job has no checkpoint",
            hint='Set [acquisition.browser] checkpoint = "login" and session_profile.',
        )
    first = next((s.url for s in job.sources if isinstance(s, UrlJobSource)), "")
    interaction = TerminalInteraction()
    if not interaction.interactive:
        raise ConfigurationError(
            "A login needs an interactive terminal",
            hint="Run this command yourself in a terminal, outside CI.",
        )
    return await run_login(interaction, policy, args.source or first, now=datetime.now(UTC))


def login_command(args: argparse.Namespace) -> int:
    name = asyncio.run(_login(args))
    print(json.dumps({"schema_version": 1, "profile": name, "saved": True}, indent=2))
    return int(JobExitCode.SUCCESS)
