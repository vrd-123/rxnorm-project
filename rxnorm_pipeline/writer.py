"""
rxnorm_pipeline.writer
~~~~~~~~~~~~~~~~~~~~~~
Stage 6 — Writing Transformed Files to S3
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md

Responsibilities:
  - Convert transformed DataFrame to a pipe-delimited text file.
  - Preserve nulls as completely empty fields (no "NaN" or "NaT").
  - Upload the processed pipe-delimited file to the processed S3 layer.
  - Return the processed S3 URI.

Non-responsibilities:
  - Transformation and metadata enrichment (Stage 5 / transformer.py)
  - Loading into target warehouse / bronze layer (Stage 7 / bronze_loader.py)
"""

from __future__ import annotations

import io
import logging

import boto3
import pandas as pd
from botocore.exceptions import ClientError

from rxnorm_pipeline.config import settings

logger = logging.getLogger(__name__)


class WriterError(Exception):
    """Raised when writing or S3 uploading of the processed data fails."""


def write_to_s3(
    df: pd.DataFrame,
    rrf_filename: str,
    release_version: str,
    *,
    s3_client=None,
) -> str:
    """
    Format the transformed DataFrame as a pipe-delimited text file and upload it to S3.

    S3 target path: processed/YYYYMM/<stem>.txt
    E.g. RXNCONSO.RRF -> processed/202501/RXNCONSO.txt

    Args:
        df: The transformed pandas DataFrame.
        rrf_filename: Base name of the source RRF file (e.g. 'RXNCONSO.RRF').
        release_version: The release version in YYYY-MM format.
        s3_client: Optional pre-configured boto3 S3 client (for testing/DI).

    Returns:
        The full S3 URI of the uploaded processed file (e.g. 's3://bucket/processed/202501/RXNCONSO.txt').

    Raises:
        WriterError: If writing to the buffer or S3 upload fails.
    """
    stem = rrf_filename.upper().replace(".RRF", "")
    yyyymm = release_version.replace("-", "")
    s3_key = f"processed/{yyyymm}/{stem}.txt"
    bucket = settings.s3_bucket

    logger.info("Writing dataframe to S3 processed layer", extra={"s3_key": s3_key, "bucket": bucket})
    try:
        # Convert DataFrame to string buffer
        # sep='|' for pipe delimited
        # index=False to exclude Pandas index
        # na_rep='' to preserve nulls as completely blank strings, avoiding stringified NaN/NaT
        csv_buffer = io.StringIO()
        df.to_csv(csv_buffer, sep="|", index=False, na_rep="")
        csv_data = csv_buffer.getvalue().encode("utf-8")

        s3 = s3_client or boto3.client("s3")
        s3.put_object(
            Bucket=bucket,
            Key=s3_key,
            Body=csv_data,
        )

        s3_uri = f"s3://{bucket}/{s3_key}"
        logger.info("Successfully uploaded processed file", extra={"s3_uri": s3_uri, "bytes": len(csv_data)})
        return s3_uri

    except ClientError as exc:
        raise WriterError(f"Failed to upload processed file '{rrf_filename}' to S3: {exc}") from exc
    except Exception as exc:
        raise WriterError(f"Error preparing processed file '{rrf_filename}': {exc}") from exc
