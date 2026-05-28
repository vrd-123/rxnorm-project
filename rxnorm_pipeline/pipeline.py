"""
rxnorm_pipeline.pipeline
~~~~~~~~~~~~~~~~~~~~~~~~
Stage 9 — Orchestration
Spec reference: rxnorm_spec_pack/00_master_spec.md §9 (Definition of Done)
                rxnorm_spec_pack/04_anti_gravity_execution_prompt.md (Orchestration rules)

Responsibilities:
  - Chain all pipeline stages (1→2→3→4→5→6→7→8) into a single run function.
  - Fail the run on any stage error (no silent failures).
  - Log each stage boundary so a failed run is always debuggable.
  - Expose a CLI entry-point (python -m rxnorm_pipeline.pipeline) for the
    CloudWatch Events monthly cron trigger running on EC2.

Non-responsibilities:
  - Any business logic (handled by individual stage modules).
  - Infrastructure provisioning (see infra/ directory).
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timezone

import boto3

from rxnorm_pipeline.config import settings
from rxnorm_pipeline.release_discovery import ReleaseDiscoveryError, discover_latest_release
from rxnorm_pipeline.downloader import DownloadError, download_release
from rxnorm_pipeline.extractor import ExtractionError, extract_rrf_files
from rxnorm_pipeline.transformer import TransformationError, load_header_mapping, transform_rrf
from rxnorm_pipeline.writer import WriterError, write_to_s3
from rxnorm_pipeline.bronze_loader import BronzeLoaderError, load_to_bronze
from rxnorm_pipeline.validator import (
    ValidationError,
    validate_row_counts,
    create_validation_report,
    write_validation_report_to_s3,
)
from rxnorm_pipeline.models import FileValidationResult

logger = logging.getLogger(__name__)


class PipelineError(Exception):
    """Raised when any pipeline stage fails. Wraps the underlying stage error."""


def run_pipeline(
    *,
    s3_client=None,
    http_client=None,
    workbook_path: str | None = None,
) -> None:
    """
    Execute the full RxNorm ingestion pipeline end-to-end.

    Stages executed (in order):
      1. Release Discovery  — discover_latest_release()
      2. Download           — download_release()
      3. Extraction         — extract_rrf_files()
      4. Header Mapping     — load_header_mapping()
      5. Transformation     — transform_rrf() per file
      6. Writing            — write_to_s3() per file
      7. Bronze Load        — load_to_bronze() per file
      8. Validation         — validate_row_counts() per file → create/upload report

    Args:
        s3_client:     Optional boto3 S3 client (injected in tests via moto).
        http_client:   Optional httpx.Client (injected in tests via respx).
        workbook_path: Optional override for the header mapping workbook path.
                       Defaults to settings.rxnorm_mapping_workbook.

    Raises:
        PipelineError: If any stage fails. The run is aborted immediately
                       (no partial success is reported).
    """
    run_id = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    logger.info("=" * 60)
    logger.info("RxNorm pipeline starting", extra={"run_id": run_id})
    logger.info("=" * 60)

    s3 = s3_client or boto3.client("s3", region_name=settings.aws_region)
    wb_path = workbook_path or settings.rxnorm_mapping_workbook

    # ── Stage 1 — Release Discovery ───────────────────────────────────────────
    logger.info("[Stage 1] Release Discovery")
    try:
        manifest = discover_latest_release(
            settings.rxnorm_release_page_url,
            http_client=http_client,
        )
    except ReleaseDiscoveryError as exc:
        raise PipelineError(f"Stage 1 (Release Discovery) failed: {exc}") from exc

    logger.info(
        "[Stage 1] Complete",
        extra={
            "release_version": manifest.release_version,
            "zip_filename": manifest.zip_filename,
        },
    )

    # ── Stage 2 — Download + Manifest Logging ────────────────────────────────
    logger.info("[Stage 2] Download + Manifest Logging")
    try:
        download_record = download_release(
            manifest,
            s3_client=s3,
            http_client=http_client,
        )
    except DownloadError as exc:
        raise PipelineError(f"Stage 2 (Download) failed: {exc}") from exc

    logger.info(
        "[Stage 2] Complete",
        extra={
            "destination_uri": download_record.destination_uri,
            "file_size_bytes": download_record.file_size_bytes,
            "checksum_md5": download_record.checksum_md5,
        },
    )

    # ── Stage 3 — ZIP Extraction ──────────────────────────────────────────────
    logger.info("[Stage 3] ZIP Extraction")
    try:
        extraction_results = extract_rrf_files(
            manifest.release_version,
            manifest.zip_filename,
            s3_client=s3,
        )
    except ExtractionError as exc:
        raise PipelineError(f"Stage 3 (Extraction) failed: {exc}") from exc

    logger.info(
        "[Stage 3] Complete",
        extra={"rrf_file_count": len(extraction_results)},
    )

    # ── Stage 4 — Header Mapping ──────────────────────────────────────────────
    logger.info("[Stage 4] Header Mapping")
    try:
        header_mapping = load_header_mapping(wb_path, s3_client=s3)
    except TransformationError as exc:
        raise PipelineError(f"Stage 4 (Header Mapping) failed: {exc}") from exc

    logger.info(
        "[Stage 4] Complete",
        extra={"sheets_loaded": list(header_mapping.keys())},
    )

    # ── Stages 5–8 — Transform → Write → Load → Validate (per RRF file) ──────
    validation_results: list[FileValidationResult] = []

    for result in extraction_results:
        rrf_filename = result.rrf_filename
        sheet_key = rrf_filename.upper().replace(".RRF", "")

        logger.info(f"Processing {rrf_filename}")

        # Determine headers for this file
        if sheet_key not in header_mapping:
            logger.warning(
                f"Skipping '{rrf_filename}': no header mapping found (looked up key: '{sheet_key}'). "
                f"Available sheets: {list(header_mapping.keys())}"
            )
            continue
        headers = header_mapping[sheet_key]

        # Count source rows (before transformation, excluding empty trailing newlines)
        source_row_count = sum(
            1 for line in result.content.splitlines() if line.strip()
        )

        # ── Stage 5 — Transformation ─────────────────────────────────────────
        logger.info(f"[Stage 5] Transforming {rrf_filename}")
        try:
            df = transform_rrf(
                rrf_filename,
                result.content,
                headers,
                manifest.release_version,
            )
        except TransformationError as exc:
            raise PipelineError(f"Stage 5 (Transform) failed for '{rrf_filename}': {exc}") from exc

        # ── Stage 6 — Write .txt to S3 processed layer ───────────────────────
        logger.info(f"[Stage 6] Writing {rrf_filename}")
        try:
            write_to_s3(df, rrf_filename, manifest.release_version, s3_client=s3)
        except WriterError as exc:
            raise PipelineError(f"Stage 6 (Write) failed for '{rrf_filename}': {exc}") from exc

        # ── Stage 7 — Load Parquet to Bronze layer ────────────────────────────
        logger.info(f"[Stage 7] Bronze loading {rrf_filename}")
        try:
            load_to_bronze(df, rrf_filename, manifest.release_version, s3_client=s3)
        except BronzeLoaderError as exc:
            raise PipelineError(f"Stage 7 (Bronze Load) failed for '{rrf_filename}': {exc}") from exc

        # ── Stage 8 — Row count validation ────────────────────────────────────
        output_row_count = len(df)
        val_result = validate_row_counts(source_row_count, output_row_count, rrf_filename)
        validation_results.append(val_result)

        if not val_result.passed:
            logger.error(
                "Row count mismatch detected",
                extra={
                    "rrf_filename": rrf_filename,
                    "source_row_count": source_row_count,
                    "output_row_count": output_row_count,
                },
            )
            # Persist a failed validation report and then abort
            report = create_validation_report(manifest.release_version, validation_results)
            try:
                write_validation_report_to_s3(report, s3_client=s3)
            except ValidationError as verr:
                logger.error(f"Failed to write validation report: {verr}")
            raise PipelineError(
                f"Stage 8 (Validation) FAILED for '{rrf_filename}': "
                f"source_row_count={source_row_count} != output_row_count={output_row_count}"
            )

        logger.info(
            f"[Stage 8] Validation OK for {rrf_filename}",
            extra={"source_row_count": source_row_count, "output_row_count": output_row_count},
        )

    # ── Finalize — Write consolidated validation report ───────────────────────
    report = create_validation_report(manifest.release_version, validation_results)
    try:
        report_uri = write_validation_report_to_s3(report, s3_client=s3)
    except ValidationError as exc:
        raise PipelineError(f"Failed to write validation report to S3: {exc}") from exc

    logger.info("=" * 60)
    logger.info(
        "RxNorm pipeline completed successfully",
        extra={
            "run_id": run_id,
            "release_version": manifest.release_version,
            "files_processed": len(extraction_results),
            "all_passed": report.all_passed,
            "validation_report_uri": report_uri,
        },
    )
    logger.info("=" * 60)


def _configure_logging() -> None:
    """Configure root logger for human-readable output on EC2/CloudWatch."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
        stream=sys.stdout,
    )


# ── CLI entry-point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    _configure_logging()
    try:
        run_pipeline()
    except PipelineError as exc:
        logger.error(f"PIPELINE FAILED: {exc}")
        sys.exit(1)
