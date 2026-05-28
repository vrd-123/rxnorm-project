"""
rxnorm_pipeline.bronze_loader
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Stage 7 — Bronze Loading
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md

Responsibilities:
  - Convert the transformed DataFrame to S3 Parquet.
  - Load each processed output into the S3 Bronze layer.
  - Structure target S3 paths logically, partitioned by VERSION_MONTH.
  - Support idempotent loads.

Non-responsibilities:
  - Writing raw pipe-delimited .txt files to S3 (Stage 6 / writer.py)
  - Validation of row counts (Stage 8 / validator.py)
"""

from __future__ import annotations

import io
import logging

import boto3
import pandas as pd
from botocore.exceptions import ClientError

from rxnorm_pipeline.config import settings

logger = logging.getLogger(__name__)


class BronzeLoaderError(Exception):
    """Raised when loading data to the Bronze layer fails."""


def load_to_bronze(
    df: pd.DataFrame,
    rrf_filename: str,
    release_version: str,
    *,
    s3_client=None,
) -> str:
    """
    Serialize the DataFrame to Parquet format and upload it to the S3 Bronze layer.

    Target S3 path: bronze/<TABLE_NAME>/VERSION_MONTH=<release_version>/data.parquet
    E.g. RXNCONSO.RRF -> bronze/RXNCONSO/VERSION_MONTH=2025-01/data.parquet

    Args:
        df: The transformed pandas DataFrame.
        rrf_filename: Base name of the source RRF file (e.g. 'RXNCONSO.RRF').
        release_version: The release version in YYYY-MM format.
        s3_client: Optional pre-configured boto3 S3 client (for testing/DI).

    Returns:
        The full S3 URI of the uploaded bronze parquet object.

    Raises:
        BronzeLoaderError: If parquet serialization or S3 upload fails.
    """
    table_name = rrf_filename.upper().replace(".RRF", "")
    s3_key = f"bronze/{table_name}/VERSION_MONTH={release_version}/data.parquet"
    bucket = settings.s3_bucket

    logger.info("Loading table to Bronze S3 layer", extra={"table": table_name, "s3_key": s3_key, "bucket": bucket})
    try:
        # Convert DataFrame to Parquet in-memory using pyarrow engine
        parquet_buffer = io.BytesIO()
        df.to_parquet(parquet_buffer, index=False, engine="pyarrow")
        parquet_data = parquet_buffer.getvalue()

        s3 = s3_client or boto3.client("s3")
        s3.put_object(
            Bucket=bucket,
            Key=s3_key,
            Body=parquet_data,
        )

        s3_uri = f"s3://{bucket}/{s3_key}"
        logger.info("Successfully loaded table to Bronze", extra={"s3_uri": s3_uri, "bytes": len(parquet_data)})
        return s3_uri

    except ClientError as exc:
        raise BronzeLoaderError(f"Failed to upload bronze Parquet for '{rrf_filename}' to S3: {exc}") from exc
    except Exception as exc:
        raise BronzeLoaderError(f"Error preparing bronze Parquet for '{rrf_filename}': {exc}") from exc
