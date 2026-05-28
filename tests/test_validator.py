"""
Tests for Stage 8 — End-to-End Validation
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md
"""

from __future__ import annotations

import json
import boto3
import pytest
from datetime import datetime, timezone
from moto import mock_aws

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.models import FileValidationResult, ValidationReport
from rxnorm_pipeline.validator import (
    ValidationError,
    validate_row_counts,
    create_validation_report,
    write_validation_report_to_s3,
)

BUCKET = "test-rxnorm-bucket"


@pytest.fixture(autouse=True)
def mock_env_settings(monkeypatch):
    """Isolate settings to avoid reading the real .env during tests."""
    monkeypatch.setattr(settings, "s3_bucket", BUCKET)
    monkeypatch.setattr(settings, "aws_region", "us-east-1")


def test_validate_row_counts_matching():
    """Test validator successfully reports match."""
    result = validate_row_counts(150, 150, "RXNCONSO.RRF")
    assert isinstance(result, FileValidationResult)
    assert result.file_name == "RXNCONSO.RRF"
    assert result.source_row_count == 150
    assert result.output_row_count == 150
    assert result.passed is True


def test_validate_row_counts_mismatching():
    """Test validator successfully reports mismatch."""
    result = validate_row_counts(150, 149, "RXNCONSO.RRF")
    assert isinstance(result, FileValidationResult)
    assert result.file_name == "RXNCONSO.RRF"
    assert result.source_row_count == 150
    assert result.output_row_count == 149
    assert result.passed is False


def test_create_validation_report_all_passed():
    """Test create_validation_report correctly aggregates passing results."""
    res1 = FileValidationResult(file_name="RXNCONSO.RRF", source_row_count=10, output_row_count=10, passed=True, checked_at_utc=datetime.now(timezone.utc))
    res2 = FileValidationResult(file_name="RXNREL.RRF", source_row_count=20, output_row_count=20, passed=True, checked_at_utc=datetime.now(timezone.utc))

    report = create_validation_report("2025-01", [res1, res2])
    assert isinstance(report, ValidationReport)
    assert report.release_version == "2025-01"
    assert report.all_passed is True
    assert len(report.results) == 2


def test_create_validation_report_some_failed():
    """Test create_validation_report correctly aggregates failing results."""
    res1 = FileValidationResult(file_name="RXNCONSO.RRF", source_row_count=10, output_row_count=10, passed=True, checked_at_utc=datetime.now(timezone.utc))
    res2 = FileValidationResult(file_name="RXNREL.RRF", source_row_count=20, output_row_count=18, passed=False, checked_at_utc=datetime.now(timezone.utc))

    report = create_validation_report("2025-01", [res1, res2])
    assert isinstance(report, ValidationReport)
    assert report.release_version == "2025-01"
    assert report.all_passed is False
    assert len(report.results) == 2


@mock_aws
def test_write_validation_report_to_s3_happy_path():
    """Test writing validation report successfully to S3."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    res = FileValidationResult(
        file_name="RXNCONSO.RRF",
        source_row_count=100,
        output_row_count=100,
        passed=True,
        checked_at_utc=datetime.now(timezone.utc),
    )
    report = create_validation_report("2025-01", [res])

    s3_uri = write_validation_report_to_s3(report, s3_client=s3)

    assert s3_uri == f"s3://{BUCKET}/validation/202501/validation_report.json"

    # Read back and parse
    response = s3.get_object(Bucket=BUCKET, Key="validation/202501/validation_report.json")
    content = json.loads(response["Body"].read().decode("utf-8"))

    assert content["release_version"] == "2025-01"
    assert content["all_passed"] is True
    assert len(content["results"]) == 1
    assert content["results"][0]["file_name"] == "RXNCONSO.RRF"


@mock_aws
def test_write_validation_report_to_s3_error():
    """Test that S3 upload error triggers a ValidationError exception."""
    s3 = boto3.client("s3", region_name="us-east-1")
    # We do NOT create the bucket in S3 → this causes a ClientError (NoSuchBucket)

    report = create_validation_report("2025-01", [])

    with pytest.raises(ValidationError, match="Failed to upload validation report"):
        write_validation_report_to_s3(report, s3_client=s3)
