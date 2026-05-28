"""
rxnorm_pipeline.release_discovery
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Stage 1 — Release Discovery
Spec reference: rxnorm_spec_pack/01_release_discovery_spec.md

Responsibilities:
  ✓ Fetch the NLM RxNorm release page HTML
  ✓ Parse the HTML to find the latest full release ZIP link
  ✓ Extract and normalize the release date from the filename
  ✓ Return a ReleaseManifest object

Non-responsibilities (spec-enforced):
  ✗ Downloading the ZIP (Stage 2 — downloader.py)
  ✗ Writing anything to storage
  ✗ Authentication / UMLS key handling

Acceptance criteria satisfied (from Spec 01):
  AC1 - Latest full release is identified without manual input.
  AC2 - Parsed version value is deterministic (regex → datetime.strptime).
  AC3 - Invalid patterns cause a clear error (ReleaseDiscoveryError).
  AC4 - Returns metadata that can be written directly to the download manifest.
  AC5 - Parsing is isolated from downloading (no binary I/O here).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from rxnorm_pipeline.models import ReleaseManifest

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

# Spec 01 §Filename Convention: RxNorm_full_MMDDYYYY.zip
_FILENAME_RE = re.compile(
    r"RxNorm_full_(?P<month>\d{2})(?P<day>\d{2})(?P<year>\d{4})\.zip",
    re.IGNORECASE,
)

_DEFAULT_RELEASE_PAGE_URL = (
    "https://www.nlm.nih.gov/research/umls/rxnorm/docs/rxnormfiles.html"
)

_DEFAULT_HTTP_TIMEOUT_SECONDS = 30


# ── Public exception ──────────────────────────────────────────────────────────


class ReleaseDiscoveryError(Exception):
    """
    Raised when the latest RxNorm release cannot be determined.

    Failure modes covered (Spec 01 §Failure Modes):
      - page not reachable
      - release link missing
      - filename does not match the expected pattern
      - parsing ambiguity (e.g. impossible date in filename)
    """


# ── Public API ────────────────────────────────────────────────────────────────


def discover_latest_release(
    release_page_url: str = _DEFAULT_RELEASE_PAGE_URL,
    *,
    http_client: httpx.Client | None = None,
) -> ReleaseManifest:
    """
    Fetch the RxNorm release page and return structured metadata about
    the latest full release ZIP.

    This is the only public entry point for Stage 1. It orchestrates the
    three private helpers below but does NOT download any binary content.

    Args:
        release_page_url:
            URL of the NLM RxNorm files page. Defaults to the live NLM URL.
            Override in tests by passing a mock URL.
        http_client:
            Optional pre-configured httpx.Client for dependency injection
            (e.g. during tests with respx or pytest-httpx). If None, a
            default client with a 30-second timeout is used.

    Returns:
        ReleaseManifest — immutable Pydantic model with all metadata
        needed by Stage 2 (downloader).

    Raises:
        ReleaseDiscoveryError: On any failure (network, parse, or pattern).
    """
    logger.info("Starting release discovery", extra={"release_page_url": release_page_url})

    html = _fetch_page(release_page_url, http_client=http_client)
    link = _find_full_release_link(html, base_url=release_page_url)
    manifest = _parse_link_to_manifest(link, release_page_url=release_page_url)

    logger.info(
        "Release discovered successfully",
        extra={
            "zip_filename": manifest.zip_filename,
            "release_version": manifest.release_version,
            "release_date": manifest.release_date,
            "download_url": manifest.download_url,
        },
    )
    return manifest


# ── Private helpers ───────────────────────────────────────────────────────────


def _fetch_page(url: str, *, http_client: httpx.Client | None) -> str:
    """
    Retrieve and return the HTML content of the release page.

    Raises:
        ReleaseDiscoveryError: on HTTP error or connection failure.
    """
    client = http_client or httpx.Client(
        follow_redirects=True,
        timeout=_DEFAULT_HTTP_TIMEOUT_SECONDS,
    )
    try:
        logger.debug("Fetching release page HTML", extra={"url": url})
        response = client.get(url)
        response.raise_for_status()
        return response.text
    except httpx.HTTPStatusError as exc:
        raise ReleaseDiscoveryError(
            f"Release page returned HTTP {exc.response.status_code}: {url}"
        ) from exc
    except httpx.RequestError as exc:
        raise ReleaseDiscoveryError(
            f"Failed to reach release page — {type(exc).__name__}: {exc}"
        ) from exc


def _find_full_release_link(html: str, base_url: str) -> dict[str, str]:
    """
    Parse the HTML and return the first anchor element whose href filename
    matches the full-release ZIP pattern (RxNorm_full_MMDDYYYY.zip).

    Returns:
        dict with keys: 'href' (absolute URL), 'text' (raw link text), 'filename'

    Raises:
        ReleaseDiscoveryError: if no matching link is found on the page.
    """
    soup = BeautifulSoup(html, "lxml")

    for tag in soup.find_all("a", href=True):
        href: str = tag["href"]
        # Extract the last path segment as a potential filename
        filename = href.rstrip("/").split("/")[-1]

        if _FILENAME_RE.match(filename):
            # Resolve relative URLs to absolute
            if not href.startswith(("http://", "https://")):
                href = urljoin(base_url, href)

            link_text = tag.get_text(strip=True)
            logger.debug(
                "Found full release link",
                extra={"zip_filename": filename, "href": href, "link_text": link_text},
            )
            return {"href": href, "text": link_text, "filename": filename}

    raise ReleaseDiscoveryError(
        f"No full release ZIP link found on the release page.\n"
        f"  Expected pattern : RxNorm_full_MMDDYYYY.zip\n"
        f"  Page URL         : {base_url}\n"
        f"  Hint: Verify the page is accessible and the link format has not changed."
    )


def _parse_link_to_manifest(link: dict[str, str], release_page_url: str) -> ReleaseManifest:
    """
    Parse the filename to extract the release date components and construct
    a ReleaseManifest.

    Spec 01 §Filename Convention requires: RxNorm_full_MMDDYYYY.zip
    Normalized outputs:
      - release_version : YYYY-MM
      - release_date    : YYYY-MM-DD

    Raises:
        ReleaseDiscoveryError: if the filename does not match or contains
            an impossible date (e.g. month=99).
    """
    match = _FILENAME_RE.match(link["filename"])
    if not match:
        # Should not happen if called after _find_full_release_link, but
        # guard anyway to avoid silent bad data.
        raise ReleaseDiscoveryError(
            f"Filename '{link['filename']}' does not match expected pattern "
            "RxNorm_full_MMDDYYYY.zip. Cannot extract release date."
        )

    month_str = match.group("month")
    day_str   = match.group("day")
    year_str  = match.group("year")

    try:
        release_dt = datetime(int(year_str), int(month_str), int(day_str))
    except ValueError as exc:
        raise ReleaseDiscoveryError(
            f"Filename '{link['filename']}' contains an invalid date "
            f"(month={month_str}, day={day_str}, year={year_str}): {exc}"
        ) from exc

    return ReleaseManifest(
        release_page_url=release_page_url,
        zip_filename=link["filename"],
        download_url=link["href"],
        release_version=release_dt.strftime("%Y-%m"),    # YYYY-MM  (Spec 01)
        release_date=release_dt.strftime("%Y-%m-%d"),    # YYYY-MM-DD (Spec 01)
        raw_link_text=link["text"],                      # preserved for debugging
        discovered_at_utc=datetime.now(tz=timezone.utc),
    )
