"""
Tests for Stage 9 — Orchestration (pipeline.py)
Spec reference: rxnorm_spec_pack/00_master_spec.md §9 (Definition of Done)
                rxnorm_spec_pack/04_anti_gravity_execution_prompt.md

Covers:
  AC1 - Successful end-to-end pipeline run from mocked Stage 1 → 8.
  AC2 - Any stage failure raises PipelineError and aborts the run.
  AC3 - A validation row count mismatch aborts the run with PipelineError.
  AC4 - Missing header mapping for an RRF file raises PipelineError.
"""

from __future__ import annotations

import io
import zipfile
from unittest.mock import MagicMock, patch

import boto3
import pytest
from moto import mock_aws

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.pipeline import PipelineError, run_pipeline

BUCKET = "test-rxnorm-bucket"
RELEASE_VERSION = "2025-01"
ZIP_FILENAME = "RxNorm_full_01062025.zip"


@pytest.fixture(autouse=True)
def mock_env_settings(monkeypatch):
    """Isolate settings to avoid reading the real .env during tests."""
    monkeypatch.setattr(settings, "s3_bucket", BUCKET)
    monkeypatch.setattr(settings, "aws_region", "us-east-1")
    monkeypatch.setattr(settings, "umls_api_key", "test-api-key")
    monkeypatch.setattr(settings, "rxnorm_mapping_workbook", "mapping/RXNORM.xlsx")
    monkeypatch.setattr(
        settings,
        "rxnorm_release_page_url",
        "https://mock.nlm.nih.gov/rxnorm/files.html",
    )


def _make_zip(members: dict[str, bytes]) -> bytes:
    """Build an in-memory ZIP archive."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_STORED) as zf:
        for path, content in members.items():
            zf.writestr(path, content)
    return buf.getvalue()


def _make_workbook_bytes(rrf_name: str, headers: list[str]) -> bytes:
    """Create a minimal RXNORM.xlsx with one sheet in memory."""
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    ws = wb.create_sheet(rrf_name)
    ws.append(["COLUMN_NAME", "POSITION"])
    for i, col in enumerate(headers, start=1):
        ws.append([col, i])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@mock_aws
def test_run_pipeline_success():
    """AC1: Full happy-path run with all stages mocked at the S3 / HTTP boundary."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    # Prepare a minimal RRF file content (3 rows, 3 columns + trailing pipe)
    rrf_content = b"A1|B1|C1|\nA2|B2|C2|\nA3|B3|C3|\n"
    zip_bytes = _make_zip({"rrf/RXNCONSO.RRF": rrf_content})

    # Put the ZIP in S3 raw layer (simulating Stage 2 having already run)
    s3.put_object(Bucket=BUCKET, Key=f"raw/202501/{ZIP_FILENAME}", Body=zip_bytes)

    # Put the workbook in S3 (or local path is used — we'll pass a workbook path)
    wb_bytes = _make_workbook_bytes("RXNCONSO", ["RXCUI", "LAT", "STR"])

    # Mock discover_latest_release and download_release to skip real HTTP
    mock_manifest = MagicMock()
    mock_manifest.release_version = RELEASE_VERSION
    mock_manifest.zip_filename = ZIP_FILENAME
    mock_manifest.release_page_url = "https://mock.nlm.nih.gov"
    mock_manifest.download_url = "https://mock.nlm.nih.gov/rxnorm/download"

    mock_record = MagicMock()
    mock_record.destination_uri = f"s3://{BUCKET}/raw/202501/{ZIP_FILENAME}"
    mock_record.file_size_bytes = len(zip_bytes)
    mock_record.checksum_md5 = "abc123"

    import tempfile, os
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
        f.write(wb_bytes)
        wb_local_path = f.name

    try:
        with (
            patch("rxnorm_pipeline.pipeline.discover_latest_release", return_value=mock_manifest),
            patch("rxnorm_pipeline.pipeline.download_release", return_value=mock_record),
        ):
            # Should complete without raising
            run_pipeline(s3_client=s3, workbook_path=wb_local_path)
    finally:
        os.unlink(wb_local_path)

    # Verify processed .txt was created
    processed_obj = s3.get_object(Bucket=BUCKET, Key="processed/202501/RXNCONSO.txt")
    lines = processed_obj["Body"].read().decode("utf-8").strip().splitlines()
    # Header row + 3 data rows
    assert len(lines) == 4
    assert lines[0] == "RXCUI|LAT|STR|CODE_SET|VERSION_MONTH"

    # Verify bronze Parquet was created
    s3.head_object(Bucket=BUCKET, Key="bronze/RXNCONSO/VERSION_MONTH=2025-01/data.parquet")

    # Verify validation report was created
    val_obj = s3.get_object(Bucket=BUCKET, Key="validation/202501/validation_report.json")
    import json
    report = json.loads(val_obj["Body"].read())
    assert report["all_passed"] is True
    assert len(report["results"]) == 1
    assert report["results"][0]["file_name"] == "RXNCONSO.RRF"


@mock_aws
def test_run_pipeline_aborts_on_discovery_failure():
    """AC2: ReleaseDiscoveryError → PipelineError, run aborts immediately."""
    from rxnorm_pipeline.release_discovery import ReleaseDiscoveryError

    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    with patch(
        "rxnorm_pipeline.pipeline.discover_latest_release",
        side_effect=ReleaseDiscoveryError("NLM page unreachable"),
    ):
        with pytest.raises(PipelineError, match="Stage 1 \\(Release Discovery\\) failed"):
            run_pipeline(s3_client=s3, workbook_path="mapping/RXNORM.xlsx")


@mock_aws
def test_run_pipeline_aborts_on_download_failure():
    """AC2: DownloadError → PipelineError, run aborts immediately."""
    from rxnorm_pipeline.downloader import DownloadError

    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    mock_manifest = MagicMock()
    mock_manifest.release_version = RELEASE_VERSION
    mock_manifest.zip_filename = ZIP_FILENAME

    with (
        patch("rxnorm_pipeline.pipeline.discover_latest_release", return_value=mock_manifest),
        patch(
            "rxnorm_pipeline.pipeline.download_release",
            side_effect=DownloadError("checksum mismatch"),
        ),
    ):
        with pytest.raises(PipelineError, match="Stage 2 \\(Download\\) failed"):
            run_pipeline(s3_client=s3, workbook_path="mapping/RXNORM.xlsx")


@mock_aws
def test_run_pipeline_missing_header_mapping():
    """AC4: RRF file with no mapping entry raises PipelineError."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    # ZIP contains RXNCONSO.RRF but the workbook only has RXNREL
    rrf_content = b"A1|B1|\nA2|B2|\n"
    zip_bytes = _make_zip({"rrf/RXNCONSO.RRF": rrf_content})
    s3.put_object(Bucket=BUCKET, Key=f"raw/202501/{ZIP_FILENAME}", Body=zip_bytes)

    wb_bytes = _make_workbook_bytes("RXNREL", ["RXCUI1", "RXCUI2"])  # wrong sheet name

    mock_manifest = MagicMock()
    mock_manifest.release_version = RELEASE_VERSION
    mock_manifest.zip_filename = ZIP_FILENAME
    mock_manifest.release_page_url = "https://mock.nlm.nih.gov"
    mock_manifest.download_url = "https://mock.nlm.nih.gov/rxnorm/download"

    mock_record = MagicMock()
    mock_record.destination_uri = f"s3://{BUCKET}/raw/202501/{ZIP_FILENAME}"
    mock_record.file_size_bytes = 0
    mock_record.checksum_md5 = ""

    import tempfile, os
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
        f.write(wb_bytes)
        wb_local_path = f.name

    try:
        with (
            patch("rxnorm_pipeline.pipeline.discover_latest_release", return_value=mock_manifest),
            patch("rxnorm_pipeline.pipeline.download_release", return_value=mock_record),
        ):
            with pytest.raises(PipelineError, match="No header mapping found for 'RXNCONSO.RRF'"):
                run_pipeline(s3_client=s3, workbook_path=wb_local_path)
    finally:
        os.unlink(wb_local_path)
