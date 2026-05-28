"""
Tests for Stage 6 — Writing Transformed Files to S3
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md
"""

from __future__ import annotations

import boto3
import pandas as pd
import pytest
from moto import mock_aws

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.writer import WriterError, write_to_s3

BUCKET = "test-rxnorm-bucket"


@pytest.fixture(autouse=True)
def mock_env_settings(monkeypatch):
    """Isolate settings to avoid reading the real .env during tests."""
    monkeypatch.setattr(settings, "s3_bucket", BUCKET)
    monkeypatch.setattr(settings, "aws_region", "us-east-1")


@mock_aws
def test_write_to_s3_happy_path():
    """Test write_to_s3 successfully writes pipe-delimited text to S3."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    df = pd.DataFrame([
        {"RXCUI": "123", "LAT": "ENG", "STR": "Aspirin", "VSTART": "2023-01-01", "CODE_SET": "RxNorm", "VERSION_MONTH": "2025-01"},
        {"RXCUI": "456", "LAT": "ENG", "STR": "Paracetamol", "VSTART": None, "CODE_SET": "RxNorm", "VERSION_MONTH": "2025-01"},
    ])

    s3_uri = write_to_s3(df, "RXNCONSO.RRF", "2025-01", s3_client=s3)

    assert s3_uri == f"s3://{BUCKET}/processed/202501/RXNCONSO.txt"

    # Verify S3 object content
    response = s3.get_object(Bucket=BUCKET, Key="processed/202501/RXNCONSO.txt")
    content = response["Body"].read().decode("utf-8")

    # Content must:
    # 1. Be pipe-separated
    # 2. Contain column names in the first row
    # 3. Contain row values
    # 4. Contain no index numbers (like 0 or 1 at the start of rows)
    # 5. Represent None/null as completely blank (no "NaN" or "None" strings)
    expected_lines = [
        "RXCUI|LAT|STR|VSTART|CODE_SET|VERSION_MONTH",
        "123|ENG|Aspirin|2023-01-01|RxNorm|2025-01",
        "456|ENG|Paracetamol||RxNorm|2025-01",  # VSTART is blank
    ]
    assert content.strip().splitlines() == expected_lines


@mock_aws
def test_write_to_s3_error_raised():
    """Test that S3 upload error triggers a WriterError exception."""
    s3 = boto3.client("s3", region_name="us-east-1")
    # We do NOT create the bucket in S3 → this causes a ClientError (NoSuchBucket)
    
    df = pd.DataFrame([{"RXCUI": "123"}])

    with pytest.raises(WriterError, match="Failed to upload processed file"):
        write_to_s3(df, "RXNCONSO.RRF", "2025-01", s3_client=s3)
