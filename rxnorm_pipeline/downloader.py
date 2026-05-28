"""
Stage 2 — Download and Manifest Logging
Spec reference: rxnorm_spec_pack/02_download_and_manifest_spec.md

Covers:
  - CAS ticket-based authentication against NLM's UTS download server.
  - Streaming ZIP contents chunk-by-chunk to avoid loading large files in memory.
  - Calculating MD5 and SHA-256 checksums during download.
  - Verifying downloaded file MD5 against the official NLM .md5 file.
  - Uploading the validated ZIP to S3 raw prefix.
  - Logging download attempts (success/failure) in an append-only S3 JSONL manifest.

NLM Authentication note (CAS flow):
  NLM's file download server does NOT accept ?apiKey= query parameters.
  It uses the CAS (Central Authentication Service) protocol:
    1. POST apikey to https://utslogin.nlm.nih.gov/cas/v1/api-key → TGT URL
    2. POST service URL to TGT URL → single-use service ticket
    3. Append ?ticket=<ST> to the download URL
  Each service ticket is single-use; get a fresh one for every URL fetched.
"""

import hashlib
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from typing import Any

import boto3
import httpx
from botocore.exceptions import ClientError
from boto3.exceptions import S3UploadFailedError

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.models import DownloadRecord, ReleaseManifest

logger = logging.getLogger(__name__)

# CAS endpoint for getting a Ticket-Granting Ticket
_CAS_TGT_ENDPOINT = "https://utslogin.nlm.nih.gov/cas/v1/api-key"


class DownloadError(Exception):
    """Raised when downloading a release or writing the manifest fails."""


def download_release(
    manifest: ReleaseManifest,
    *,
    s3_client: Any = None,
    http_client: httpx.Client | None = None,
) -> DownloadRecord:
    """
    Downloads the RxNorm release ZIP file, computes checksums, validates integrity,
    uploads to the S3 raw folder, and logs the run to the S3 download manifest.

    Args:
        manifest: The ReleaseManifest from Stage 1.
        s3_client: Optional pre-configured boto3 S3 client (for testing/DI).
        http_client: Optional pre-configured httpx.Client (for testing/DI).

    Returns:
        A DownloadRecord representing the result of the download.

    Raises:
        DownloadError: If download, checksum verification, S3 upload, or logging fails.
    """
    # 1. Enforce that UMLS API key is configured
    api_key = settings.umls_api_key
    if not api_key:
        err_msg = "UMLS_API_KEY is not configured in the environment or .env file."
        logger.error(err_msg)
        # Attempt to log failed record to S3 even if credentials aren't set
        _log_failed_attempt(manifest, err_msg, s3_client=s3_client)
        raise DownloadError(err_msg)

    # 2. Derive S3 Bucket, Paths, and URIs
    bucket = settings.s3_bucket
    yyyymm = manifest.release_version.replace("-", "")
    s3_key = f"raw/{yyyymm}/{manifest.zip_filename}"
    destination_uri = f"s3://{bucket}/{s3_key}"

    local_temp_path = None
    # follow_redirects=False: we must NOT follow CAS redirects automatically;
    # CAS redirects land on a login HTML page, not the content.
    client = http_client or httpx.Client(follow_redirects=False, timeout=60.0)
    s3 = s3_client or boto3.client("s3")

    # 3. Obtain a CAS Ticket-Granting Ticket (TGT) — valid for this session
    try:
        logger.info("Obtaining CAS TGT from NLM UTS")
        tgt_url = _get_tgt(api_key, client)
        logger.info("TGT obtained successfully")
    except Exception as exc:
        raise DownloadError(f"CAS authentication failed (TGT): {exc}") from exc

    zip_download_url = manifest.download_url
    md5_download_url = f"{manifest.download_url}.md5"

    try:
        # 4. Fetch NLM MD5 Checksum using a fresh service ticket (best-effort)
        expected_md5: str | None = None
        logger.info(f"Fetching official NLM MD5 checksum for {manifest.zip_filename}")
        try:
            md5_ticket = _get_service_ticket(tgt_url, md5_download_url, client)
            md5_response = client.get(
                f"{md5_download_url}?ticket={md5_ticket}",
                follow_redirects=True,
            )
            if md5_response.status_code == 404:
                # NLM does not always publish a .md5 companion file; treat as advisory.
                logger.warning(
                    f"No .md5 companion file found for {manifest.zip_filename} (HTTP 404). "
                    "Skipping official checksum verification; SHA-256 will still be recorded."
                )
            else:
                md5_response.raise_for_status()
                text = md5_response.text.strip()
                # Validate: a real MD5 hash is a 32-char hex string
                parts = text.split()
                if not parts or not re.match(r'^[0-9a-f]{32}$', parts[0].lower()):
                    raise DownloadError(
                        f"MD5 response does not look like an MD5 hash (got: {text[:80]!r}). "
                        "Check that your UMLS API key is valid and licensed for RxNorm downloads."
                    )
                expected_md5 = parts[0].lower()
                logger.info(f"Expected MD5 checksum: {expected_md5}")
        except DownloadError:
            raise
        except Exception as e:
            raise DownloadError(f"Failed to fetch official .md5 checksum from NLM: {e}") from e

        # 5. Stream download to temp file while calculating hashes
        logger.info(f"Streaming download from {zip_download_url}")
        md5_hasher = hashlib.md5()
        sha256_hasher = hashlib.sha256()
        file_size_bytes = 0

        # Get a fresh service ticket for the ZIP download (tickets are single-use)
        zip_ticket = _get_service_ticket(tgt_url, zip_download_url, client)
        authenticated_zip_url = f"{zip_download_url}?ticket={zip_ticket}"

        # Create a named temp file that won't auto-delete so we can upload it via boto3
        with tempfile.NamedTemporaryFile(delete=False) as temp_file:
            local_temp_path = temp_file.name
            with client.stream("GET", authenticated_zip_url, follow_redirects=True) as response:
                if response.status_code != 200:
                    raise DownloadError(f"NLM download server returned HTTP status {response.status_code}")

                # Stream in 1MB chunks
                for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                    temp_file.write(chunk)
                    md5_hasher.update(chunk)
                    sha256_hasher.update(chunk)
                    file_size_bytes += len(chunk)

        computed_md5 = md5_hasher.hexdigest().lower()
        computed_sha256 = sha256_hasher.hexdigest().lower()
        logger.info(f"Download complete. Size: {file_size_bytes} bytes. Computed MD5: {computed_md5}")

        # 6. Checksum Verification (only if NLM published an .md5 companion file)
        if expected_md5 is not None:
            if computed_md5 != expected_md5:
                raise DownloadError(
                    f"MD5 checksum mismatch! Expected: {expected_md5}, Computed: {computed_md5}"
                )
            logger.info("MD5 checksum verification passed.")
        else:
            logger.info("MD5 checksum verification skipped (no .md5 companion file published by NLM).")

        # 7. S3 Upload
        logger.info(f"Uploading validated ZIP to {destination_uri}")
        try:
            s3.upload_file(local_temp_path, bucket, s3_key)
        except (ClientError, S3UploadFailedError) as e:
            raise DownloadError(f"Failed to upload ZIP to S3: {e}") from e

        # 8. Create DownloadRecord
        record = DownloadRecord(
            release_page_url=manifest.release_page_url,
            zip_filename=manifest.zip_filename,
            release_version=manifest.release_version,
            download_url=manifest.download_url,
            destination_uri=destination_uri,
            download_utc=datetime.now(timezone.utc),
            file_size_bytes=file_size_bytes,
            checksum_md5=computed_md5,
            checksum_sha256=computed_sha256,
            status="success",
            error_message="",
        )

        # 9. Append Record to S3 JSONL Manifest
        _append_to_manifest_s3(record, s3_client=s3)
        logger.info(f"Successfully downloaded and logged Stage 2 for release {manifest.release_version}")
        return record

    except Exception as exc:
        err_msg = str(exc)
        logger.error(f"Stage 2 download failed: {err_msg}")
        _log_failed_attempt(manifest, err_msg, s3_client=s3)
        raise DownloadError(err_msg) from exc

    finally:
        # Ensure temporary file is always cleaned up
        if local_temp_path and os.path.exists(local_temp_path):
            try:
                os.unlink(local_temp_path)
                logger.debug(f"Cleaned up local temporary file: {local_temp_path}")
            except Exception as e:
                logger.warning(f"Failed to delete temp file {local_temp_path}: {e}")


def _append_to_manifest_s3(record: DownloadRecord, *, s3_client: Any) -> None:
    """Appends the DownloadRecord JSONL to S3 manifests/download_manifest.jsonl."""
    bucket = settings.s3_bucket
    manifest_key = "manifests/download_manifest.jsonl"

    s3 = s3_client or boto3.client("s3")
    existing_content = ""

    # Attempt to read existing manifest from S3
    try:
        response = s3.get_object(Bucket=bucket, Key=manifest_key)
        existing_content = response["Body"].read().decode("utf-8")
        if existing_content and not existing_content.endswith("\n"):
            existing_content += "\n"
    except ClientError as e:
        # If the key does not exist, start a fresh manifest
        if e.response["Error"]["Code"] != "NoSuchKey":
            raise DownloadError(f"Error fetching existing manifest from S3: {e}") from e

    # Append new record to manifest
    new_line = record.model_dump_json() + "\n"
    updated_content = existing_content + new_line

    # Upload updated manifest back to S3
    try:
        s3.put_object(
            Bucket=bucket,
            Key=manifest_key,
            Body=updated_content.encode("utf-8"),
            ContentType="application/x-jsonlines",
        )
    except ClientError as e:
        raise DownloadError(f"Failed to write download manifest to S3: {e}") from e


def _log_failed_attempt(manifest: ReleaseManifest, error_message: str, *, s3_client: Any) -> None:
    """Creates a failed DownloadRecord and attempts to append it to S3 manifest."""
    bucket = settings.s3_bucket
    yyyymm = manifest.release_version.replace("-", "")
    s3_key = f"raw/{yyyymm}/{manifest.zip_filename}"
    destination_uri = f"s3://{bucket}/{s3_key}"

    record = DownloadRecord(
        release_page_url=manifest.release_page_url,
        zip_filename=manifest.zip_filename,
        release_version=manifest.release_version,
        download_url=manifest.download_url,
        destination_uri=destination_uri,
        download_utc=datetime.now(timezone.utc),
        file_size_bytes=0,
        checksum_md5="",
        checksum_sha256="",
        status="failed",
        error_message=error_message,
    )
    try:
        _append_to_manifest_s3(record, s3_client=s3_client)
    except Exception as e:
        # Log to CloudWatch/stdout but do not mask the original failure
        logger.error(f"Failed to log download failure to S3 manifest: {e}")


# ── NLM CAS Authentication Helpers ───────────────────────────────────────────


def _get_tgt(api_key: str, client: httpx.Client) -> str:
    """
    Exchange a UMLS API key for a Ticket-Granting Ticket (TGT) URL.

    The NLM CAS flow requires a TGT as an intermediate credential.
    A TGT is valid for 8 hours and can be reused to get multiple service tickets.

    Args:
        api_key: The UMLS API key from settings.
        client:  The httpx.Client to use for the request.

    Returns:
        The TGT URL (a full HTTPS URL to POST to for service tickets).

    Raises:
        DownloadError: If the TGT request fails or the response is unexpected.
    """
    try:
        response = client.post(
            _CAS_TGT_ENDPOINT,
            data={"apikey": api_key},
            follow_redirects=True,
        )
        # NLM responds with 201 Created; the TGT URL is in the Location header.
        # If it returns 200 with an HTML form, parse the action= attribute.
        if response.status_code == 201 and "location" in response.headers:
            tgt_url = response.headers["location"]
        else:
            # Parse the TGT URL from the HTML form's action attribute
            import re as _re
            match = _re.search(r'action=["\']([^"\']+)["\']', response.text)
            if not match:
                raise DownloadError(
                    f"Cannot extract TGT URL from NLM CAS response "
                    f"(status={response.status_code}). "
                    "Check your UMLS_API_KEY."
                )
            tgt_url = match.group(1)

        logger.debug(f"TGT URL: {tgt_url}")
        return tgt_url

    except DownloadError:
        raise
    except Exception as exc:
        raise DownloadError(f"Failed to obtain TGT from NLM CAS: {exc}") from exc


def _get_service_ticket(tgt_url: str, service_url: str, client: httpx.Client) -> str:
    """
    Exchange a TGT for a single-use Service Ticket tied to a specific download URL.

    NLM's download server validates that the ticket was issued for the exact URL
    being requested. You must pass the actual download URL as the service parameter.
    Service tickets are single-use: get a fresh one for every URL fetched.

    Args:
        tgt_url:     The TGT URL obtained from _get_tgt().
        service_url: The exact download URL that the ticket should authorize.
        client:      The httpx.Client to use for the request.

    Returns:
        The service ticket string (to be appended as ?ticket=<ST> to the URL).

    Raises:
        DownloadError: If the service ticket request fails.
    """
    try:
        response = client.post(
            tgt_url,
            data={"service": service_url},
            follow_redirects=True,
        )
        response.raise_for_status()
        ticket = response.text.strip()
        if not ticket or ticket.startswith("<"):
            raise DownloadError(
                f"Service ticket response does not look valid: {ticket[:80]!r}"
            )
        logger.debug(f"Service ticket obtained: {ticket[:20]}...")
        return ticket

    except DownloadError:
        raise
    except Exception as exc:
        raise DownloadError(f"Failed to obtain service ticket from NLM CAS: {exc}") from exc
