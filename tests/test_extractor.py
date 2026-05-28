"""
Tests for Stage 3 — ZIP Extraction
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md

Covers all acceptance criteria from Spec 03 (extraction section):
  AC1 - Only .RRF files from the rrf/ subdirectory are returned.
  AC2 - Documentation files, licence files and unrelated entries are skipped.
  AC3 - No .RRF files → raises ExtractionError with informative message.
  AC4 - Corrupt/bad ZIP bytes → raises ExtractionError.
  AC5 - S3 missing key → raises ExtractionError.
  AC6 - Multiple .RRF files are all returned (order preserved).
  AC7 - Extraction is isolated from transformation (returns raw bytes).
"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.extractor import (
    ExtractionError,
    ExtractionResult,
    _filter_rrf_members,
    extract_rrf_files,
)
from rxnorm_pipeline.models import DownloadRecord

# ── Constants ─────────────────────────────────────────────────────────────────

BUCKET = "test-rxnorm-bucket"
RELEASE_VERSION = "2025-01"
ZIP_FILENAME = "RxNorm_full_01062025.zip"
S3_RAW_KEY = "raw/202501/RxNorm_full_01062025.zip"


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def mock_env_settings(monkeypatch):
    """Isolate settings to avoid reading the real .env during tests."""
    monkeypatch.setattr(settings, "s3_bucket", BUCKET)
    monkeypatch.setattr(settings, "aws_region", "us-east-1")


def _make_zip(members: dict[str, bytes]) -> bytes:
    """
    Build an in-memory ZIP archive.

    Args:
        members: Mapping of {zip_internal_path: file_content_bytes}.
    Returns:
        Raw ZIP bytes.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, content in members.items():
            zf.writestr(path, content)
    return buf.getvalue()


# ── _filter_rrf_members (unit tests, no S3) ───────────────────────────────────


def test_filter_keeps_rrf_files_in_rrf_subdir():
    members = [
        "rrf/RXNCONSO.RRF",
        "rrf/RXNREL.RRF",
        "rrf/RXNSAT.RRF",
        "README.txt",
        "prescribe/RXNCONSO.RRF",   # wrong subdir — must be skipped
        "rrf/",                     # bare directory entry — must be skipped
    ]
    result = _filter_rrf_members(members)
    assert result == ["rrf/RXNCONSO.RRF", "rrf/RXNREL.RRF", "rrf/RXNSAT.RRF"]


def test_filter_is_case_insensitive():
    """NLM occasionally ships mixed-case paths."""
    members = ["RRF/RXNCONSO.rrf", "RRF/RXNREL.RRF"]
    result = _filter_rrf_members(members)
    assert len(result) == 2


def test_filter_skips_non_rrf_files_in_rrf_subdir():
    members = ["rrf/RXNCONSO.RRF", "rrf/README.txt", "rrf/some.doc"]
    result = _filter_rrf_members(members)
    assert result == ["rrf/RXNCONSO.RRF"]


def test_filter_returns_empty_for_no_rrf_members():
    members = ["README.txt", "doc/overview.pdf", "prescribe/RXNCONSO.RRF"]
    result = _filter_rrf_members(members)
    assert result == []


# ── extract_rrf_files (integration tests, mocked S3) ─────────────────────────


@mock_aws
def test_extract_returns_all_rrf_files():
    """AC1, AC6: All .RRF files from rrf/ are extracted and returned."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    conso_bytes = b"RXCUI|LAT|TS\n12345|ENG|P\n"
    rel_bytes   = b"RXCUI1|RXCUI2|REL\n11111|22222|RO\n"
    sat_bytes   = b"RXCUI|RXAUI|ATN\n99999|A12|UMLSCUI\n"

    zip_bytes = _make_zip({
        "rrf/RXNCONSO.RRF": conso_bytes,
        "rrf/RXNREL.RRF":   rel_bytes,
        "rrf/RXNSAT.RRF":   sat_bytes,
        "README.txt":       b"docs",
        "prescribe/RXNCONSO.RRF": b"wrong dir",
    })
    s3.put_object(Bucket=BUCKET, Key=S3_RAW_KEY, Body=zip_bytes)

    results = extract_rrf_files(RELEASE_VERSION, ZIP_FILENAME, s3_client=s3)

    assert len(results) == 3
    rrf_names = {r.rrf_filename for r in results}
    assert rrf_names == {"RXNCONSO.RRF", "RXNREL.RRF", "RXNSAT.RRF"}


@mock_aws
def test_extract_result_contains_correct_bytes():
    """AC7: Returned content is the raw bytes of each file, unchanged."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    conso_bytes = b"RXCUI|LAT|TS\n99999|ENG|P\n"
    zip_bytes = _make_zip({"rrf/RXNCONSO.RRF": conso_bytes})
    s3.put_object(Bucket=BUCKET, Key=S3_RAW_KEY, Body=zip_bytes)

    results = extract_rrf_files(RELEASE_VERSION, ZIP_FILENAME, s3_client=s3)

    assert len(results) == 1
    result = results[0]
    assert isinstance(result, ExtractionResult)
    assert result.rrf_filename == "RXNCONSO.RRF"
    assert result.zip_member == "rrf/RXNCONSO.RRF"
    assert result.content == conso_bytes


@mock_aws
def test_extract_skips_docs_and_non_rrf_files():
    """AC2: Documentation and non-.RRF files are silently skipped."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    zip_bytes = _make_zip({
        "rrf/RXNCONSO.RRF": b"data",
        "rrf/README.txt":   b"docs",
        "doc/overview.pdf": b"pdf",
        "LICENSE":          b"license",
    })
    s3.put_object(Bucket=BUCKET, Key=S3_RAW_KEY, Body=zip_bytes)

    results = extract_rrf_files(RELEASE_VERSION, ZIP_FILENAME, s3_client=s3)

    assert len(results) == 1
    assert results[0].rrf_filename == "RXNCONSO.RRF"


@mock_aws
def test_extract_raises_when_no_rrf_files_in_zip():
    """AC3: ExtractionError raised when ZIP has no .RRF files."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    zip_bytes = _make_zip({
        "README.txt": b"docs only",
        "doc/overview.pdf": b"pdf content",
    })
    s3.put_object(Bucket=BUCKET, Key=S3_RAW_KEY, Body=zip_bytes)

    with pytest.raises(ExtractionError, match="No .RRF files found"):
        extract_rrf_files(RELEASE_VERSION, ZIP_FILENAME, s3_client=s3)


@mock_aws
def test_extract_raises_on_bad_zip():
    """AC4: ExtractionError raised if S3 object is not a valid ZIP."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    # Not a ZIP — just random bytes
    s3.put_object(Bucket=BUCKET, Key=S3_RAW_KEY, Body=b"not a zip file at all")

    with pytest.raises(ExtractionError, match="not a valid ZIP archive"):
        extract_rrf_files(RELEASE_VERSION, ZIP_FILENAME, s3_client=s3)


@mock_aws
def test_extract_raises_when_s3_key_missing():
    """AC5: ExtractionError raised if the S3 key does not exist."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)
    # Intentionally do NOT put any object — key does not exist

    with pytest.raises(ExtractionError, match="Failed to fetch ZIP from S3"):
        extract_rrf_files(RELEASE_VERSION, ZIP_FILENAME, s3_client=s3)


@mock_aws
def test_extract_s3_key_path_is_deterministic():
    """AC1: S3 key is always derived from release_version + zip_filename."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    expected_key = "raw/202501/RxNorm_full_01062025.zip"
    zip_bytes = _make_zip({"rrf/RXNCONSO.RRF": b"data"})
    s3.put_object(Bucket=BUCKET, Key=expected_key, Body=zip_bytes)

    # Call without putting anything at an alternate path — proves the key is correct
    results = extract_rrf_files("2025-01", "RxNorm_full_01062025.zip", s3_client=s3)
    assert len(results) == 1
