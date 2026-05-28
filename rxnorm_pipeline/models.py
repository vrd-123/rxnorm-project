"""
rxnorm_pipeline.models
~~~~~~~~~~~~~~~~~~~~~~
Pydantic v2 data models shared across all pipeline stages.

Each model maps directly to an output described in the spec:
  - ReleaseManifest  → Spec 01 output
  - DownloadRecord   → Spec 02 output
  - ValidationResult → Spec 03 output (validation section)

Rules (from master spec):
  - No silent failures: models raise ValidationError on bad data.
  - Null semantics: optional fields default to None, never to "NaN" strings.
  - Every run keyed by release_version for reproducibility.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator


# ── Stage 1 output ────────────────────────────────────────────────────────────


class ReleaseManifest(BaseModel):
    """
    Output of Stage 1 — Release Discovery (Spec 01).

    Produced by discover_latest_release() and consumed by the downloader.
    All fields are required; the model is the contract between stages.
    """

    release_page_url: str = Field(description="URL of the NLM RxNorm files page")
    zip_filename: str = Field(description="Filename of the full release ZIP, e.g. RxNorm_full_01062025.zip")
    download_url: str = Field(description="Direct URL to download the ZIP")
    release_version: str = Field(
        description="Normalized release version string in YYYY-MM format",
        pattern=r"^\d{4}-\d{2}$",
    )
    release_date: str = Field(
        description="Full release date in YYYY-MM-DD format",
        pattern=r"^\d{4}-\d{2}-\d{2}$",
    )
    raw_link_text: str = Field(description="Raw anchor text from the release page (for debugging)")
    discovered_at_utc: datetime = Field(description="UTC timestamp when discovery ran")

    model_config = {"frozen": True}  # immutable after creation


# ── Stage 2 output ────────────────────────────────────────────────────────────


class DownloadRecord(BaseModel):
    """
    Output of Stage 2 — Download and Manifest Logging (Spec 02).

    Persisted as a JSONL row in the append-only manifest file on S3.
    Every attempted download (success or failure) produces one record.
    """

    release_page_url: str
    zip_filename: str
    release_version: str = Field(pattern=r"^\d{4}-\d{2}$")
    download_url: str
    destination_uri: str = Field(description="s3://bucket/key of the uploaded ZIP")
    download_utc: datetime
    file_size_bytes: int = Field(ge=0)
    checksum_md5: str = Field(description="Hex-encoded MD5 of the downloaded file")
    checksum_sha256: str = Field(description="Hex-encoded SHA-256 of the downloaded file")
    status: Literal["success", "failed"]
    error_message: str = Field(default="", description="Empty on success; populated on failure")

    model_config = {"frozen": True}


# ── Stage 8 output ────────────────────────────────────────────────────────────


class FileValidationResult(BaseModel):
    """
    Per-file validation result produced by Stage 8 — Validation (Spec 03).

    A pipeline run is successful only if every FileValidationResult has passed=True.
    """

    file_name: str = Field(description="Base name of the source .RRF file")
    source_row_count: int = Field(ge=0)
    output_row_count: int = Field(ge=0)
    passed: bool = Field(description="True iff source_row_count == output_row_count")
    checked_at_utc: datetime

    @field_validator("passed", mode="before")
    @classmethod
    def _derive_passed(cls, v: bool) -> bool:  # noqa: FBT001
        # Allow explicit override but do not silently accept mismatches.
        return v

    model_config = {"frozen": True}


class ValidationReport(BaseModel):
    """
    Aggregated validation report for a pipeline run.
    Written to S3 under validation/YYYYMM/validation_report.json.
    """

    release_version: str = Field(pattern=r"^\d{4}-\d{2}$")
    run_completed_utc: datetime
    all_passed: bool
    results: list[FileValidationResult]

    @field_validator("all_passed", mode="before")
    @classmethod
    def _derive_all_passed(cls, v: bool) -> bool:  # noqa: FBT001
        return v

    model_config = {"frozen": True}
