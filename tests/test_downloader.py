"""
Tests for Stage 2 — Download and Manifest Logging
Spec reference: rxnorm_spec_pack/02_download_and_manifest_spec.md

Updated to mock the CAS TGT + Service Ticket flow introduced in the NLM
auth refactor (replaced ?apiKey= query parameter approach).
"""

import hashlib
import json
import os
from datetime import datetime, timezone
import pytest
import boto3
import httpx
import respx
from moto import mock_aws

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.downloader import DownloadError, download_release, _get_tgt, _get_service_ticket
from rxnorm_pipeline.models import ReleaseManifest

# CAS endpoints used in production code
_CAS_TGT_ENDPOINT = "https://utslogin.nlm.nih.gov/cas/v1/api-key"
_MOCK_TGT_URL = "https://utslogin.nlm.nih.gov/cas/v1/api-key/TGT-MOCK-123"
_MOCK_TICKET = "ST-MOCK-SERVICE-TICKET-456"
_DOWNLOAD_BASE = "https://download.nlm.nih.gov/umls/kss/rxnorm/RxNorm_full_01062025.zip"


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def mock_env_settings(monkeypatch):
    """Automatically mock settings to ensure isolated, reproducible test runs."""
    monkeypatch.setattr(settings, "s3_bucket", "test-rxnorm-bucket")
    monkeypatch.setattr(settings, "umls_api_key", "mock-umls-key-abc123")
    monkeypatch.setattr(settings, "aws_region", "us-east-1")
    monkeypatch.setattr(settings, "aws_access_key_id", "mock-key")
    monkeypatch.setattr(settings, "aws_secret_access_key", "mock-secret")


@pytest.fixture
def sample_manifest() -> ReleaseManifest:
    """Provides a valid ReleaseManifest from Stage 1."""
    return ReleaseManifest(
        release_page_url="https://example.com/releases",
        zip_filename="RxNorm_full_01062025.zip",
        download_url=_DOWNLOAD_BASE,
        release_version="2025-01",
        release_date="2025-01-06",
        raw_link_text="RxNorm Full Release 01/06/2025",
        discovered_at_utc=datetime.now(timezone.utc),
    )


def _mock_cas(respx_mock):
    """
    Register CAS TGT and service ticket mocks.
    The TGT POST returns 201 with Location header.
    Service ticket POSTs return the mock ticket text (called once per download URL).
    """
    # TGT endpoint — returns 201 with Location: <tgt_url>
    respx_mock.post(_CAS_TGT_ENDPOINT).mock(
        return_value=httpx.Response(
            201,
            headers={"location": _MOCK_TGT_URL},
            text="",
        )
    )
    # Service ticket endpoint — one call per download URL (MD5 + ZIP = 2 calls max).
    # respx will serve the same response for each POST to the TGT URL.
    respx_mock.post(_MOCK_TGT_URL).mock(
        return_value=httpx.Response(200, text=_MOCK_TICKET)
    )


# ── Happy Path Tests ──────────────────────────────────────────────────────────

@mock_aws
@respx.mock
def test_download_release_success(sample_manifest):
    """Happy Path: Successful download, checksum verification, S3 raw upload, and manifest creation."""
    s3_client = boto3.client("s3", region_name="us-east-1")
    s3_client.create_bucket(Bucket="test-rxnorm-bucket")

    mock_zip_content = b"fake-zip-file-binary-contents"
    expected_md5 = hashlib.md5(mock_zip_content).hexdigest()
    expected_sha256 = hashlib.sha256(mock_zip_content).hexdigest()

    # Mock CAS auth
    _mock_cas(respx)

    # Mock the MD5 and ZIP downloads (authenticated via ?ticket=)
    respx.get(f"{_DOWNLOAD_BASE}.md5?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, text=f"{expected_md5} RxNorm_full_01062025.zip")
    )
    respx.get(f"{_DOWNLOAD_BASE}?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, content=mock_zip_content)
    )

    record = download_release(sample_manifest, s3_client=s3_client)

    assert record.status == "success"
    assert record.file_size_bytes == len(mock_zip_content)
    assert record.checksum_md5 == expected_md5
    assert record.checksum_sha256 == expected_sha256
    assert record.destination_uri == "s3://test-rxnorm-bucket/raw/202501/RxNorm_full_01062025.zip"
    assert record.error_message == ""

    # Verify S3 raw ZIP upload
    s3_response = s3_client.get_object(Bucket="test-rxnorm-bucket", Key="raw/202501/RxNorm_full_01062025.zip")
    assert s3_response["Body"].read() == mock_zip_content

    # Verify S3 manifest creation
    manifest_response = s3_client.get_object(Bucket="test-rxnorm-bucket", Key="manifests/download_manifest.jsonl")
    manifest_content = manifest_response["Body"].read().decode("utf-8")
    lines = manifest_content.strip().split("\n")
    assert len(lines) == 1
    logged_record = json.loads(lines[0])
    assert logged_record["status"] == "success"
    assert logged_record["zip_filename"] == "RxNorm_full_01062025.zip"
    assert logged_record["checksum_md5"] == expected_md5


@mock_aws
@respx.mock
def test_download_release_manifest_append(sample_manifest):
    """Happy Path: New runs append to the existing S3 manifest."""
    s3_client = boto3.client("s3", region_name="us-east-1")
    s3_client.create_bucket(Bucket="test-rxnorm-bucket")

    pre_existing_record = {
        "release_page_url": "https://example.com/releases",
        "zip_filename": "RxNorm_full_12022024.zip",
        "release_version": "2024-12",
        "download_url": "https://download.nlm.nih.gov/umls/kss/rxnorm/RxNorm_full_12022024.zip",
        "destination_uri": "s3://test-rxnorm-bucket/raw/202412/RxNorm_full_12022024.zip",
        "download_utc": "2024-12-02T10:00:00Z",
        "file_size_bytes": 12345,
        "checksum_md5": "oldmd5hash",
        "checksum_sha256": "oldsha256hash",
        "status": "success",
        "error_message": "",
    }
    s3_client.put_object(
        Bucket="test-rxnorm-bucket",
        Key="manifests/download_manifest.jsonl",
        Body=json.dumps(pre_existing_record) + "\n",
    )

    mock_zip_content = b"new-release-zip-content"
    expected_md5 = hashlib.md5(mock_zip_content).hexdigest()

    _mock_cas(respx)
    respx.get(f"{_DOWNLOAD_BASE}.md5?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, text=expected_md5)
    )
    respx.get(f"{_DOWNLOAD_BASE}?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, content=mock_zip_content)
    )

    download_release(sample_manifest, s3_client=s3_client)

    manifest_response = s3_client.get_object(Bucket="test-rxnorm-bucket", Key="manifests/download_manifest.jsonl")
    manifest_content = manifest_response["Body"].read().decode("utf-8")
    lines = manifest_content.strip().split("\n")
    assert len(lines) == 2

    first_record = json.loads(lines[0])
    second_record = json.loads(lines[1])
    assert first_record["zip_filename"] == "RxNorm_full_12022024.zip"
    assert second_record["zip_filename"] == "RxNorm_full_01062025.zip"


# ── Failure Mode Tests ────────────────────────────────────────────────────────

@mock_aws
def test_download_release_missing_api_key(sample_manifest, monkeypatch):
    """Failure: UMLS API key is missing. Verify it fails and logs to manifest."""
    s3_client = boto3.client("s3", region_name="us-east-1")
    s3_client.create_bucket(Bucket="test-rxnorm-bucket")
    monkeypatch.setattr(settings, "umls_api_key", None)

    with pytest.raises(DownloadError, match="UMLS_API_KEY is not configured"):
        download_release(sample_manifest, s3_client=s3_client)

    manifest_response = s3_client.get_object(Bucket="test-rxnorm-bucket", Key="manifests/download_manifest.jsonl")
    manifest_content = manifest_response["Body"].read().decode("utf-8")
    logged_record = json.loads(manifest_content.strip())
    assert logged_record["status"] == "failed"
    assert "UMLS_API_KEY is not configured" in logged_record["error_message"]


@mock_aws
@respx.mock
def test_download_release_http_auth_error(sample_manifest):
    """Failure: CAS TGT request fails (bad API key / 401 from NLM)."""
    s3_client = boto3.client("s3", region_name="us-east-1")
    s3_client.create_bucket(Bucket="test-rxnorm-bucket")

    # CAS endpoint returns 401 (bad API key) — the response body has no extractable TGT URL
    respx.post(_CAS_TGT_ENDPOINT).mock(return_value=httpx.Response(401, text="Unauthorized"))

    with pytest.raises(DownloadError, match="CAS authentication failed"):
        download_release(sample_manifest, s3_client=s3_client)

    # When the CAS TGT call itself fails (pre-S3), _log_failed_attempt is still
    # called but will silently swallow its own error (logged to stderr). The
    # manifest key will NOT exist in S3 in this path.



@mock_aws
@respx.mock
def test_download_release_checksum_mismatch(sample_manifest):
    """Failure: Computed checksum does not match official NLM MD5 checksum."""
    s3_client = boto3.client("s3", region_name="us-east-1")
    s3_client.create_bucket(Bucket="test-rxnorm-bucket")

    mock_zip_content = b"fake-zip-file-binary-contents"
    different_md5 = "e10adc3949ba59abbe56e057f20f883e"

    _mock_cas(respx)
    respx.get(f"{_DOWNLOAD_BASE}.md5?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, text=different_md5)
    )
    respx.get(f"{_DOWNLOAD_BASE}?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, content=mock_zip_content)
    )

    with pytest.raises(DownloadError, match="MD5 checksum mismatch"):
        download_release(sample_manifest, s3_client=s3_client)

    with pytest.raises(s3_client.exceptions.NoSuchKey):
        s3_client.get_object(Bucket="test-rxnorm-bucket", Key="raw/202501/RxNorm_full_01062025.zip")

    manifest_response = s3_client.get_object(Bucket="test-rxnorm-bucket", Key="manifests/download_manifest.jsonl")
    logged_record = json.loads(manifest_response["Body"].read().decode("utf-8").strip())
    assert logged_record["status"] == "failed"
    assert "MD5 checksum mismatch" in logged_record["error_message"]


@mock_aws
@respx.mock
def test_download_release_s3_upload_failure(sample_manifest):
    """Failure: S3 service raises write/client error during upload."""
    s3_client = boto3.client("s3", region_name="us-east-1")
    # Bucket NOT created → triggers ClientError on upload

    mock_zip_content = b"fake-zip-file-binary-contents"
    expected_md5 = hashlib.md5(mock_zip_content).hexdigest()

    _mock_cas(respx)
    respx.get(f"{_DOWNLOAD_BASE}.md5?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, text=expected_md5)
    )
    respx.get(f"{_DOWNLOAD_BASE}?ticket={_MOCK_TICKET}").mock(
        return_value=httpx.Response(200, content=mock_zip_content)
    )

    with pytest.raises(DownloadError, match="Failed to upload ZIP to S3"):
        download_release(sample_manifest, s3_client=s3_client)
