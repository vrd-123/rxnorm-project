"""
Tests for Stage 1 — Release Discovery
Spec reference: rxnorm_spec_pack/01_release_discovery_spec.md

Covers ALL acceptance criteria from Spec 01:
  AC1 - Latest full release identified without manual input.
  AC2 - Parsed version value is deterministic.
  AC3 - Invalid patterns cause a clear error.
  AC4 - Returns metadata writable to the download manifest.
  AC5 - Parsing is isolated from downloading.

And ALL failure modes from Spec 01:
  FM1 - Page not reachable.
  FM2 - Release link missing.
  FM3 - Filename does not match the expected pattern.
  FM4 - Parsing ambiguity (impossible date).
"""

import httpx
import pytest
import respx

from rxnorm_pipeline.models import ReleaseManifest
from rxnorm_pipeline.release_discovery import (
    ReleaseDiscoveryError,
    _fetch_page,
    _find_full_release_link,
    _parse_link_to_manifest,
    discover_latest_release,
)

# ── HTML fixtures ─────────────────────────────────────────────────────────────

RELEASE_PAGE_URL = "https://mock-nlm.example.com/rxnorm/releases"

# Realistic page: contains both the target full release link and an unrelated link
VALID_HTML_SINGLE = """
<html><body>
  <h2>RxNorm Full Monthly Release</h2>
  <a href="/rxnorm/RxNorm_full_01062025.zip">RxNorm Full Release 01/06/2025</a>
  <a href="/rxnorm/RxNorm_weekly_01082025.zip">Weekly Update</a>
  <a href="/some-doc.pdf">Documentation</a>
</body></html>
"""

# Multiple full-release links — the FIRST one should win (latest listed first on NLM page)
VALID_HTML_MULTIPLE = """
<html><body>
  <a href="/rxnorm/RxNorm_full_03172025.zip">March 2025 Full Release</a>
  <a href="/rxnorm/RxNorm_full_02032025.zip">February 2025 Full Release</a>
</body></html>
"""

# Relative href that must be resolved to an absolute URL
RELATIVE_HREF_HTML = """
<html><body>
  <a href="files/RxNorm_full_06162025.zip">June 2025 Full Release</a>
</body></html>
"""

# No matching link at all
NO_RELEASE_HTML = """
<html><body>
  <a href="/rxnorm/SomeOtherFile.zip">Not a release</a>
  <a href="/docs/readme.html">Readme</a>
</body></html>
"""

# ── AC1 / AC2: Happy path — deterministic version extraction ──────────────────


def test_find_full_release_link_returns_correct_filename():
    """AC1: Latest full release identified from the page."""
    result = _find_full_release_link(VALID_HTML_SINGLE, base_url=RELEASE_PAGE_URL)
    assert result["filename"] == "RxNorm_full_01062025.zip"


def test_find_full_release_link_returns_first_match_when_multiple():
    """AC1: First match on the page is returned (NLM lists latest first)."""
    result = _find_full_release_link(VALID_HTML_MULTIPLE, base_url=RELEASE_PAGE_URL)
    assert result["filename"] == "RxNorm_full_03172025.zip"


def test_parse_link_to_manifest_version_is_deterministic():
    """AC2: Parsed version is always YYYY-MM regardless of call order/time."""
    link = {
        "href": "https://mock-nlm.example.com/RxNorm_full_01062025.zip",
        "text": "Full Release",
        "filename": "RxNorm_full_01062025.zip",
    }
    m1 = _parse_link_to_manifest(link, release_page_url=RELEASE_PAGE_URL)
    m2 = _parse_link_to_manifest(link, release_page_url=RELEASE_PAGE_URL)
    assert m1.release_version == m2.release_version == "2025-01"
    assert m1.release_date == m2.release_date == "2025-01-06"


def test_parse_link_to_manifest_returns_release_manifest():
    """AC4: Return type is ReleaseManifest with all required fields."""
    link = {
        "href": "https://mock-nlm.example.com/RxNorm_full_01062025.zip",
        "text": "Full Release Jan 2025",
        "filename": "RxNorm_full_01062025.zip",
    }
    manifest = _parse_link_to_manifest(link, release_page_url=RELEASE_PAGE_URL)

    assert isinstance(manifest, ReleaseManifest)
    assert manifest.zip_filename == "RxNorm_full_01062025.zip"
    assert manifest.release_version == "2025-01"
    assert manifest.release_date == "2025-01-06"
    assert manifest.download_url == link["href"]
    assert manifest.raw_link_text == "Full Release Jan 2025"
    assert manifest.release_page_url == RELEASE_PAGE_URL
    assert manifest.discovered_at_utc is not None


def test_relative_href_is_resolved_to_absolute():
    """AC4: download_url must be a usable absolute URL for Stage 2."""
    result = _find_full_release_link(
        RELATIVE_HREF_HTML,
        base_url="https://mock-nlm.example.com/rxnorm/",
    )
    assert result["href"].startswith("https://"), (
        f"Expected absolute URL, got: {result['href']}"
    )
    assert "RxNorm_full_06162025.zip" in result["href"]


def test_raw_link_text_is_preserved():
    """Spec 01 §Notes: raw link text stored for debugging."""
    result = _find_full_release_link(VALID_HTML_SINGLE, base_url=RELEASE_PAGE_URL)
    assert result["text"] == "RxNorm Full Release 01/06/2025"


# ── AC5: Isolation — discover_latest_release uses mocked HTTP ─────────────────


@respx.mock
def test_discover_latest_release_end_to_end():
    """AC1 + AC4: Full end-to-end with mocked HTTP client."""
    respx.get(RELEASE_PAGE_URL).mock(
        return_value=httpx.Response(200, text=VALID_HTML_SINGLE)
    )
    manifest = discover_latest_release(release_page_url=RELEASE_PAGE_URL)

    assert manifest.release_version == "2025-01"
    assert "RxNorm_full_01062025.zip" in manifest.download_url
    assert manifest.zip_filename == "RxNorm_full_01062025.zip"


# ── FM1: Page not reachable ───────────────────────────────────────────────────


@respx.mock
def test_raises_release_discovery_error_on_http_500():
    """FM1: HTTP 5xx from NLM server → clear error."""
    respx.get(RELEASE_PAGE_URL).mock(return_value=httpx.Response(503))
    with pytest.raises(ReleaseDiscoveryError, match="HTTP 503"):
        discover_latest_release(release_page_url=RELEASE_PAGE_URL)


@respx.mock
def test_raises_release_discovery_error_on_network_failure():
    """FM1: Network-level error → clear error."""
    respx.get(RELEASE_PAGE_URL).mock(side_effect=httpx.ConnectError("timeout"))
    with pytest.raises(ReleaseDiscoveryError, match="ConnectError"):
        discover_latest_release(release_page_url=RELEASE_PAGE_URL)


# ── FM2: Release link missing ─────────────────────────────────────────────────


def test_raises_when_no_full_release_link_on_page():
    """FM2: Page has no matching link → ReleaseDiscoveryError with helpful message."""
    with pytest.raises(ReleaseDiscoveryError, match="No full release ZIP link"):
        _find_full_release_link(NO_RELEASE_HTML, base_url=RELEASE_PAGE_URL)


# ── FM3: Filename pattern mismatch ────────────────────────────────────────────


def test_raises_on_non_matching_filename():
    """FM3: Filename found but does not match MMDDYYYY pattern."""
    link = {
        "href": "https://example.com/RxNorm_full_BADDATE.zip",
        "text": "Bad",
        "filename": "RxNorm_full_BADDATE.zip",
    }
    with pytest.raises(ReleaseDiscoveryError, match="does not match expected pattern"):
        _parse_link_to_manifest(link, release_page_url=RELEASE_PAGE_URL)


# ── FM4: Parsing ambiguity / impossible date ──────────────────────────────────


def test_raises_on_impossible_date_in_filename():
    """FM4: Month=99 is structurally valid regex match but invalid date."""
    link = {
        "href": "https://example.com/RxNorm_full_99012025.zip",
        "text": "Bad date",
        "filename": "RxNorm_full_99012025.zip",
    }
    with pytest.raises(ReleaseDiscoveryError, match="invalid date"):
        _parse_link_to_manifest(link, release_page_url=RELEASE_PAGE_URL)


def test_raises_on_impossible_day_in_filename():
    """FM4: Day=32 is a non-existent calendar day."""
    link = {
        "href": "https://example.com/RxNorm_full_01322025.zip",
        "text": "Bad day",
        "filename": "RxNorm_full_01322025.zip",
    }
    with pytest.raises(ReleaseDiscoveryError, match="invalid date"):
        _parse_link_to_manifest(link, release_page_url=RELEASE_PAGE_URL)
