"""
Tests for Stage 7 — Bronze Loading
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md
"""

from __future__ import annotations

import io
import boto3
import pandas as pd
import pytest
from moto import mock_aws

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.bronze_loader import BronzeLoaderError, load_to_bronze

BUCKET = "test-rxnorm-bucket"


@pytest.fixture(autouse=True)
def mock_env_settings(monkeypatch):
    """Isolate settings to avoid reading the real .env during tests."""
    monkeypatch.setattr(settings, "s3_bucket", BUCKET)
    monkeypatch.setattr(settings, "aws_region", "us-east-1")


@mock_aws
def test_load_to_bronze_happy_path():
    """Test load_to_bronze successfully serializes DataFrame to Parquet and uploads to S3."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)

    df = pd.DataFrame([
        {"RXCUI": "123", "LAT": "ENG", "STR": "Aspirin", "CODE_SET": "RxNorm", "VERSION_MONTH": "2025-01"},
        {"RXCUI": "456", "LAT": "ENG", "STR": "Paracetamol", "CODE_SET": "RxNorm", "VERSION_MONTH": "2025-01"},
    ])

    s3_uri = load_to_bronze(df, "RXNCONSO.RRF", "2025-01", s3_client=s3)

    assert s3_uri == f"s3://{BUCKET}/bronze/RXNCONSO/VERSION_MONTH=2025-01/data.parquet"

    # Verify S3 object content by reading it back into a DataFrame
    response = s3.get_object(Bucket=BUCKET, Key="bronze/RXNCONSO/VERSION_MONTH=2025-01/data.parquet")
    parquet_bytes = response["Body"].read()

    loaded_df = pd.read_parquet(io.BytesIO(parquet_bytes))

    assert len(loaded_df) == 2
    assert list(loaded_df.columns) == ["RXCUI", "LAT", "STR", "CODE_SET", "VERSION_MONTH"]
    assert loaded_df.loc[0, "RXCUI"] == "123"
    assert loaded_df.loc[1, "STR"] == "Paracetamol"


@mock_aws
def test_load_to_bronze_error_raised():
    """Test that S3 upload error triggers a BronzeLoaderError exception."""
    s3 = boto3.client("s3", region_name="us-east-1")
    # We do NOT create the bucket in S3 → this causes a ClientError (NoSuchBucket)
    
    df = pd.DataFrame([{"RXCUI": "123"}])

    with pytest.raises(BronzeLoaderError, match="Failed to upload bronze Parquet"):
        load_to_bronze(df, "RXNCONSO.RRF", "2025-01", s3_client=s3)
