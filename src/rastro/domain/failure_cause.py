"""Why a source failed, in five plain causes, and the one next step for each (N57).

A pure mapping from Rastro's own issue codes (never page content) to a cause. Every code in
``ISSUE_CODES`` is listed explicitly, so a new code cannot ship without a decision; a code
this table has never seen is a ``recipe`` problem, never a success.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Literal

__all__ = ["CAUSE_BY_CODE", "NEXT_STEPS", "Cause", "classify"]

type Cause = Literal["environment", "access", "page_change", "recipe", "data"]

_CODES: dict[Cause, str] = {
    "environment": """network_failure dns_failure request_timeout operation_timeout
        http_transient_failure tls_verification_failed proxy_failure proxy_rotated
        invalid_proxy_route browser_navigation_failed browser_guard_failed
        impersonation_unavailable http3_unavailable egress_credentials_unavailable
        unsupported_egress model_budget_exhausted model_context_limit model_response_limit
        model_timeout model_unavailable invalid_model_candidate invalid_model_response
        storage_error drift_storage_error evidence_retention_failed notification_failed
        relocation_retention_skipped request_limit""",
    "access": """access_restricted blocked challenge_unsolved host_access_restricted
        rate_limited robots_denied robots_limit robots_redirect_limit invalid_robots
        unsupported_robots_rule retry_after_pending auth_requires_https auth_unavailable
        capability_refused destination_denied destination_mismatch host_not_allowed
        port_not_allowed https_required https_downgrade pagination_https_downgrade
        link_group_refused pagination_off_host invalid_redirect redirect_limit
        ladder_exhausted needs_human""",
    "page_change": """step_selector_missing record_path_not_found missing_fields
        serving_recipe_extracts_no_records serving_recipe_fails_gates empty_document
        capture_empty embedded_json_not_found http_permanent_failure""",
    "data": """invalid_encoding invalid_json invalid_jsonld invalid_locale invalid_record
        invalid_record_path invalid_text invalid_value validation_error field_nulled
        member_nulled list_item_dropped null_placeholder naive_datetime_localized
        repaired_json instruction_like_content unsupported_content_type body_too_large
        response_too_large extraction_limit missing_evidence invalid_url
        invalid_acquisition_result missing_archive""",
    "recipe": """ambiguous_match crawl_checkpoint_discarded crawl_resumed crawl_time_budget
        hub_candidate no_valid_recipe not_modified pagination_budget pagination_invalid_next
        pagination_max_pages pagination_page_failed pagination_page_failure
        pagination_record_limit scroll_budget scroll_ignored_http scroll_max_steps
        scroll_navigated scroll_record_limit scroll_records_rejected scroll_step_failed
        scroll_unsupported scroll_unsupported_stealth scroll_without_page sitemap_empty
        sitemap_invalid sitemap_nested_index sitemap_too_large sitemap_unsupported
        spider_budget spider_depth_limit spider_links_failed spider_needs_recipe
        spider_page_failed spider_page_limit step_failed""",
}
CAUSE_BY_CODE: dict[str, Cause] = {
    code: cause for cause, names in _CODES.items() for code in names.split()
}
# A selector or record-path miss means the page moved only if the recipe worked here before.
_MISS = frozenset(
    {
        "step_selector_missing",
        "record_path_not_found",
        "missing_fields",
        "serving_recipe_extracts_no_records",
        "serving_recipe_fails_gates",
        "empty_document",
        "capture_empty",
        "embedded_json_not_found",
        "missing_data",
    }
)
_STATUS_CAUSE: dict[str, Cause] = {
    "http_401": "access",
    "http_403": "access",
    "http_429": "access",
    "http_451": "access",
    "http_404": "page_change",
    "http_410": "page_change",
    "timeout": "environment",
}
_REASON_CAUSE: dict[str, Cause] = {
    "robots_denied": "access",
    "blocked": "access",
    "invalid_data": "data",
}
NEXT_STEPS: dict[Cause, str] = {
    "environment": "Check your network, proxy and storage, then run again.",
    "access": "The site refused access: respect its rules, slow down or add a permitted route.",
    "page_change": "The page changed: run repair or re-pick the data on the page.",
    "recipe": "The recipe does not fit this page: edit it in Studio or build a new one.",
    "data": "The page returned data Rastro rejected: review the rejected records and the schema.",
}
_CODE_STEPS = {
    "needs_human": "A person must log in first: run rastro job login JOB.",
    "robots_denied": "The site asks programs not to read this page; Rastro will not.",
    "rate_limited": "Too many visits: lower the request rate and run again later.",
}


def classify(
    detail: str | None,
    reason: str | None = None,
    *,
    codes: Collection[str] = (),
    has_baseline: bool = False,
) -> tuple[Cause, str]:
    """The cause and next step for a failed or partial source.

    ``detail`` is its failure code (an issue code, ``http_<status>`` or ``timeout``), ``reason``
    its report reason, ``codes`` any further issue codes, and ``has_baseline`` says the recipe
    worked on this page before. Unknown input is a ``recipe`` cause.
    """
    for code in (detail, reason, *codes):
        cause = _of(code, has_baseline)
        if cause is not None:
            return cause, _CODE_STEPS.get(code or "", NEXT_STEPS[cause])
    return "recipe", NEXT_STEPS["recipe"]


def _of(code: str | None, has_baseline: bool) -> Cause | None:
    if not code:
        return None
    if code in _MISS:
        return "page_change" if has_baseline else "recipe"
    cause = _STATUS_CAUSE.get(code) or CAUSE_BY_CODE.get(code) or _REASON_CAUSE.get(code)
    if cause is None and re.fullmatch(r"http_5\d\d", code):
        return "environment"
    return cause
