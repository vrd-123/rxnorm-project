"""
rxnorm_pipeline.extractor
~~~~~~~~~~~~~~~~~~~~~~~~~
Stage 3 — ZIP Extraction
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md

Responsibilities:
  - Download the raw ZIP from S3.
  - Inspect and iterate over the ZIP members.
  - Yield ONLY the .RRF files from the `rrf/` subdirectory, skipping all
    documentation, licence files, and unrelated subdirectories.
  - Produce an ExtractionResult for each .RRF file (name + raw bytes).

Non-responsibilities:
  - Reading column headers              (Stage 4 / transformer.py)
  - Applying transformations or writes  (Stages 5-6)
  - Bronze loading                      (Stage 7)
  - Validation                          (Stage 8)
"""

from __future__ import annotations

import io
import logging
import zipfile
from dataclasses import dataclass

import boto3
from botocore.exceptions import ClientError

from rxnorm_pipeline.config import settings

logger = logging.getLogger(__name__)


# ── Data contract ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ExtractionResult:
    """
    Carries the raw bytes of one .RRF member from the release ZIP.

    Attributes:
        rrf_filename: Base name of the file (e.g. 'RXNCONSO.RRF').
        zip_member:   Full path inside the ZIP (e.g. 'rrf/RXNCONSO.RRF').
        content:      Raw byte content of the file.
    """
    rrf_filename: str
    zip_member: str
    content: bytes


# ── Exceptions ────────────────────────────────────────────────────────────────


class ExtractionError(Exception):
    """Raised when the ZIP cannot be read or contains no valid .RRF files."""


# ── Public API ────────────────────────────────────────────────────────────────

_RRF_SUBDIR = "rrf/"      # NLM always places RRF files inside rrf/ folder


def extract_rrf_files(
    release_version: str,
    zip_filename: str,
    *,
    s3_client=None,
) -> list[ExtractionResult]:
    """
    Download the raw ZIP from S3 and extract all .RRF files from the rrf/
    subdirectory.

    Args:
        release_version: The release version string in YYYY-MM format
                         (used to build the S3 raw key prefix).
        zip_filename:    The ZIP filename (e.g. 'RxNorm_full_01062025.zip').
        s3_client:       Optional pre-configured boto3 S3 client (for testing/DI).

    Returns:
        A list of ExtractionResult objects, one per .RRF file found.

    Raises:
        ExtractionError: If the ZIP cannot be fetched from S3, cannot be parsed
                         as a ZIP, or contains no .RRF members.
    """
    s3 = s3_client or boto3.client("s3")
    bucket = settings.s3_bucket
    yyyymm = release_version.replace("-", "")
    s3_key = f"raw/{yyyymm}/{zip_filename}"

    logger.info("Fetching ZIP from S3", extra={"s3_key": s3_key, "bucket": bucket})
    zip_bytes = _fetch_zip_from_s3(s3, bucket, s3_key)

    logger.info("Inspecting ZIP members")
    results = _extract_rrf_members(zip_bytes, zip_filename)

    logger.info(
        "Extraction complete",
        extra={"rrf_file_count": len(results), "files": [r.rrf_filename for r in results]},
    )
    return results


# ── Private helpers ───────────────────────────────────────────────────────────


def _fetch_zip_from_s3(s3_client, bucket: str, s3_key: str) -> bytes:
    """
    Downloads the entire ZIP from S3 into memory.

    Raises:
        ExtractionError: On S3 access errors or missing key.
    """
    try:
        response = s3_client.get_object(Bucket=bucket, Key=s3_key)
        return response["Body"].read()
    except ClientError as exc:
        error_code = exc.response["Error"]["Code"]
        raise ExtractionError(
            f"Failed to fetch ZIP from S3 (s3://{bucket}/{s3_key}): {error_code} — {exc}"
        ) from exc


def _extract_rrf_members(zip_bytes: bytes, zip_filename: str) -> list[ExtractionResult]:
    """
    Open the ZIP from bytes, find every .RRF file under the rrf/ subdirectory,
    and return their contents.

    Raises:
        ExtractionError: If the bytes are not a valid ZIP or no .RRF members exist.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            all_members = zf.namelist()
            logger.debug("ZIP members: %s", all_members)

            rrf_members = _filter_rrf_members(all_members)

            if not rrf_members:
                raise ExtractionError(
                    f"No .RRF files found under '{_RRF_SUBDIR}' in ZIP '{zip_filename}'. "
                    f"Available members: {all_members}"
                )

            results: list[ExtractionResult] = []
            for member in rrf_members:
                rrf_filename = member.split("/")[-1]  # strip subdirectory prefix
                content = zf.read(member)
                logger.debug("Extracted %s (%d bytes)", rrf_filename, len(content))
                results.append(
                    ExtractionResult(
                        rrf_filename=rrf_filename,
                        zip_member=member,
                        content=content,
                    )
                )
            return results

    except zipfile.BadZipFile as exc:
        raise ExtractionError(
            f"ZIP '{zip_filename}' is not a valid ZIP archive: {exc}"
        ) from exc


def _filter_rrf_members(all_members: list[str]) -> list[str]:
    """
    Return only members that:
    1. Live inside the rrf/ subdirectory (case-insensitive).
    2. Have a .RRF extension (case-insensitive).
    3. Are not directories themselves (i.e. do not end with '/').
    """
    return [
        m for m in all_members
        if m.lower().startswith(_RRF_SUBDIR)
        and m.lower().endswith(".rrf")
        and not m.endswith("/")
    ]
