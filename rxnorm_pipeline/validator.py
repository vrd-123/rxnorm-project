"""
rxnorm_pipeline.validator
~~~~~~~~~~~~~~~~~~~~~~~~~
Stage 8 — End-to-End Validation
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md

Responsibilities:
  - Perform end-to-end row count parity checks between source and output.
  - Build validation reports using Pydantic models.
  - Persist validation reports to S3 in the validation log layer.
  - Fail the run on any mismatch.

Non-responsibilities:
  - Writing transformed data files (Stage 6 / writer.py)
  - Loading data into Parquet (Stage 7 / bronze_loader.py)
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.models import FileValidationResult, ValidationReport

logger = logging.getLogger(__name__)


class ValidationError(Exception):
    """Raised when validation fails or validation logs cannot be written."""


def validate_row_counts(
    source_row_count: int,
    output_row_count: int,
    rrf_filename: str,
) -> FileValidationResult:
    """
    Compare source and output row counts for a single file and return the result.

    Args:
        source_row_count: Row count from the raw source RRF file.
        output_row_count: Row count in the processed pandas DataFrame.
        rrf_filename: Base name of the file (e.g. 'RXNCONSO.RRF').

    Returns:
        A FileValidationResult Pydantic model.
    """
    passed = source_row_count == output_row_count
    logger.info(
        "Row count validation",
        extra={
            "rrf_filename": rrf_filename,
            "source_row_count": source_row_count,
            "output_row_count": output_row_count,
            "passed": passed,
        },
    )
    return FileValidationResult(
        file_name=rrf_filename,
        source_row_count=source_row_count,
        output_row_count=output_row_count,
        passed=passed,
        checked_at_utc=datetime.now(tz=timezone.utc),
    )


def create_validation_report(
    release_version: str,
    results: list[FileValidationResult],
) -> ValidationReport:
    """
    Aggregate individual file validation results into a run report.

    Args:
        release_version: Release version string in YYYY-MM format.
        results: List of FileValidationResult objects.

    Returns:
        A ValidationReport Pydantic model.
    """
    all_passed = all(r.passed for r in results)
    logger.info(
        "Aggregated validation report created",
        extra={
            "release_version": release_version,
            "total_files_checked": len(results),
            "all_passed": all_passed,
        },
    )
    return ValidationReport(
        release_version=release_version,
        run_completed_utc=datetime.now(tz=timezone.utc),
        all_passed=all_passed,
        results=results,
    )


def write_validation_report_to_s3(
    report: ValidationReport,
    *,
    s3_client=None,
) -> str:
    """
    Persist the run validation report as JSON to S3.

    S3 target path: validation/YYYYMM/validation_report.json
    E.g. validation/202501/validation_report.json

    Args:
        report: The ValidationReport Pydantic object.
        s3_client: Optional pre-configured boto3 S3 client (for testing/DI).

    Returns:
        The full S3 URI of the uploaded validation report.

    Raises:
        ValidationError: If report serialization or S3 upload fails.
    """
    yyyymm = report.release_version.replace("-", "")
    s3_key = f"validation/{yyyymm}/validation_report.json"
    bucket = settings.s3_bucket

    logger.info("Uploading validation report to S3", extra={"s3_key": s3_key, "bucket": bucket})
    try:
        report_json = report.model_dump_json(indent=2)
        report_bytes = report_json.encode("utf-8")

        s3 = s3_client or boto3.client("s3")
        s3.put_object(
            Bucket=bucket,
            Key=s3_key,
            Body=report_bytes,
            ContentType="application/json",
        )

        s3_uri = f"s3://{bucket}/{s3_key}"
        logger.info("Successfully uploaded validation report", extra={"s3_uri": s3_uri})
        return s3_uri

    except ClientError as exc:
        raise ValidationError(f"Failed to upload validation report to S3: {exc}") from exc
    except Exception as exc:
        raise ValidationError(f"Error writing validation report: {exc}") from exc
