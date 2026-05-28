"""
Tests for Stages 4 & 5 — Header Mapping & Transformation
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md
"""

from __future__ import annotations

import io
import boto3
import openpyxl
import pandas as pd
import pytest
from moto import mock_aws

from rxnorm_pipeline.transformer import (
    TransformationError,
    load_header_mapping,
    transform_rrf,
)


@pytest.fixture
def mock_workbook_bytes() -> bytes:
    """Create a mock RXNORM.xlsx workbook in memory and return its bytes."""
    wb = openpyxl.Workbook()
    # Remove default sheet
    wb.remove(wb.active)
    
    # Sheet 1: RXNCONSO
    ws1 = wb.create_sheet("RXNCONSO")
    ws1.append(["COLUMN_NAME", "POSITION"])
    ws1.append(["RXCUI", 1])
    ws1.append(["LAT", 2])
    ws1.append(["STR", 3])

    # Sheet 2: RXNSAB (unsorted order to test position sorting)
    ws2 = wb.create_sheet("RXNSAB")
    ws2.append(["COLUMN_NAME", "POSITION"])
    ws2.append(["VEND", 3])
    ws2.append(["RSAB", 1])
    ws2.append(["VSTART", 2])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_load_header_mapping_local(tmp_path, mock_workbook_bytes):
    """Test loading header mapping from a local excel workbook."""
    file_path = tmp_path / "RXNORM.xlsx"
    file_path.write_bytes(mock_workbook_bytes)

    mapping = load_header_mapping(str(file_path))

    assert "RXNCONSO" in mapping
    assert mapping["RXNCONSO"] == ["RXCUI", "LAT", "STR"]

    assert "RXNSAB" in mapping
    # Check that they were sorted by position
    assert mapping["RXNSAB"] == ["RSAB", "VSTART", "VEND"]


@mock_aws
def test_load_header_mapping_s3(mock_workbook_bytes):
    """Test loading header mapping from an S3 URI."""
    s3 = boto3.client("s3", region_name="us-east-1")
    bucket = "test-rxnorm-bucket"
    s3.create_bucket(Bucket=bucket)
    s3.put_object(Bucket=bucket, Key="mapping/RXNORM.xlsx", Body=mock_workbook_bytes)

    s3_uri = f"s3://{bucket}/mapping/RXNORM.xlsx"
    mapping = load_header_mapping(s3_uri, s3_client=s3)

    assert "RXNCONSO" in mapping
    assert mapping["RXNCONSO"] == ["RXCUI", "LAT", "STR"]
    assert mapping["RXNSAB"] == ["RSAB", "VSTART", "VEND"]


def test_load_header_mapping_failure():
    """Test load_header_mapping fails cleanly on non-existent file."""
    with pytest.raises(TransformationError, match="Failed to load header mapping workbook"):
        load_header_mapping("non_existent_file.xlsx")


def test_transform_rrf_happy_path():
    """Test normal RRF content transformation."""
    # Source rows have 3 columns and a trailing pipe
    content = (
        b"12345|ENG|Aspirin|\n"
        b"67890|ENG|Paracetamol|\n"
    )
    headers = ["RXCUI", "LAT", "STR"]
    release_version = "2025-01"

    df = transform_rrf("RXNCONSO.RRF", content, headers, release_version)

    assert len(df) == 2
    assert list(df.columns) == ["RXCUI", "LAT", "STR", "CODE_SET", "VERSION_MONTH"]
    assert df.loc[0, "RXCUI"] == "12345"
    assert df.loc[0, "LAT"] == "ENG"
    assert df.loc[0, "STR"] == "Aspirin"
    assert df.loc[0, "CODE_SET"] == "RxNorm"
    assert df.loc[0, "VERSION_MONTH"] == "2025-01"


def test_transform_rrf_date_normalization():
    """Test date-like columns are successfully normalized to YYYY-MM-DD."""
    content = (
        b"20230801|2023_08_02|2025-01-06 12:00:00|BAD_DATE|\n"
        b"||||\n"
    )
    headers = ["VSTART", "VEND", "ARCHIVE_TIMESTAMP", "LAST_RELEASED"]
    release_version = "2025-01"

    df = transform_rrf("RXNSAB.RRF", content, headers, release_version)

    assert len(df) == 2
    
    # Row 0
    assert df.loc[0, "VSTART"] == "2023-08-01"
    assert df.loc[0, "VEND"] == "2023-08-02"
    assert df.loc[0, "ARCHIVE_TIMESTAMP"] == "2025-01-06"
    assert df.loc[0, "LAST_RELEASED"] is None  # invalid date is coerced to None

    # Row 1 (all empty/blank)
    assert df.loc[1, "VSTART"] is None
    assert df.loc[1, "VEND"] is None
    assert df.loc[1, "ARCHIVE_TIMESTAMP"] is None
    assert df.loc[1, "LAST_RELEASED"] is None


def test_transform_rrf_preserves_special_strings():
    """Test that terminology strings like 'NA' or 'NULL' are NOT parsed as nulls."""
    content = (
        b"123|NA|NULL||\n"
    )
    headers = ["RXCUI", "LAT", "STR", "EMPTY"]
    release_version = "2025-01"

    df = transform_rrf("RXNCONSO.RRF", content, headers, release_version)

    assert len(df) == 1
    assert df.loc[0, "LAT"] == "NA"
    assert df.loc[0, "STR"] == "NULL"
    assert df.loc[0, "EMPTY"] is None  # completely empty is correctly parsed as None


def test_transform_rrf_empty_file():
    """Test empty RRF file content yields empty DataFrame with correct headers."""
    headers = ["RXCUI", "LAT", "STR"]
    df = transform_rrf("RXNCONSO.RRF", b"", headers, "2025-01")

    assert len(df) == 0
    assert list(df.columns) == ["RXCUI", "LAT", "STR", "CODE_SET", "VERSION_MONTH"]
