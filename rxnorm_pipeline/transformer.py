"""
rxnorm_pipeline.transformer
~~~~~~~~~~~~~~~~~~~~~~~~~~~
Stage 4 & 5 — Header Mapping & Transformation
Spec reference: rxnorm_spec_pack/03_transform_and_write_spec.md

Responsibilities:
  - Load header mapping from the mapping spreadsheet (local Excel or S3).
  - Map correct headers to raw RRF bytes.
  - Append metadata columns (CODE_SET, VERSION_MONTH).
  - Normalize date-like columns to YYYY-MM-DD format (invalid dates coerced to null).

Non-responsibilities:
  - Streaming ZIP / Extraction (Stage 3 / extractor.py)
  - Uploading processed files to S3 (Stage 6 / writer.py)
"""

from __future__ import annotations

import io
import logging
from typing import Any

import boto3
import openpyxl
import pandas as pd
from urllib.parse import urlparse

from rxnorm_pipeline.config import settings

logger = logging.getLogger(__name__)

# Heuristic patterns to identify date/timestamp columns
_DATE_COLUMN_PATTERNS = ["_DATE", "TIMESTAMP", "VSTART", "VEND", "LAST_RELEASED"]


class TransformationError(Exception):
    """Raised when header loading or transformation fails."""


def load_header_mapping(workbook_path: str, *, s3_client=None) -> dict[str, list[str]]:
    """
    Load column header mappings from the RXNORM.xlsx workbook.
    Supports both local files and s3:// URIs.

    Each sheet in the workbook represents an RRF file (e.g. 'RXNCONSO').
    Row 1 contains headers: COLUMN_NAME, POSITION.
    Rows 2+ contain actual definitions. Column names are returned ordered by POSITION.

    Args:
        workbook_path: Local filepath or s3:// URI to the workbook.
        s3_client: Optional pre-configured boto3 S3 client for S3 workbook reading.

    Returns:
        A dict of {SHEET_NAME_UPPER: [list of column names in order]}.
    """
    logger.info("Loading header mapping workbook", extra={"path": workbook_path})
    try:
        if workbook_path.startswith("s3://"):
            parsed_url = urlparse(workbook_path)
            bucket = parsed_url.netloc
            key = parsed_url.path.lstrip("/")
            
            s3 = s3_client or boto3.client("s3")
            logger.debug("Downloading workbook from S3", extra={"bucket": bucket, "key": key})
            response = s3.get_object(Bucket=bucket, Key=key)
            wb_bytes = response["Body"].read()
            wb = openpyxl.load_workbook(io.BytesIO(wb_bytes), data_only=True)
        else:
            wb = openpyxl.load_workbook(workbook_path, data_only=True)

        mapping: dict[str, list[str]] = {}
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            cols: list[tuple[str, int]] = []
            
            # Start iterating from row 2 (row 1 is COLUMN_NAME, POSITION)
            for row in ws.iter_rows(min_row=2, max_col=2, values_only=True):
                col_name, pos = row[0], row[1]
                if col_name is not None:
                    col_str = str(col_name).strip()
                    if col_str:
                        cols.append((col_str, int(pos) if pos is not None else 9999))
            
            # Sort by position
            cols.sort(key=lambda x: x[1])
            mapping[sheet_name.upper()] = [c[0] for c in cols]

        logger.info(
            "Loaded header mapping",
            extra={"sheets": list(mapping.keys()), "total_columns": sum(len(v) for v in mapping.values())}
        )
        return mapping

    except Exception as exc:
        raise TransformationError(f"Failed to load header mapping workbook from '{workbook_path}': {exc}") from exc


def transform_rrf(
    rrf_filename: str,
    content: bytes,
    headers: list[str],
    release_version: str,
) -> pd.DataFrame:
    """
    Parse raw RRF bytes, assign column names, enrich with metadata, and normalize dates.

    Args:
        rrf_filename: Base name of the file (e.g. 'RXNCONSO.RRF').
        content: Raw byte content of the .RRF file.
        headers: List of ordered column names to map.
        release_version: Release version string in YYYY-MM format.

    Returns:
        A transformed pandas DataFrame.

    Raises:
        TransformationError: If parsing or transforming the RRF content fails.
    """
    logger.info("Transforming RRF file", extra={"rrf_filename": rrf_filename, "rows_approx": len(content.splitlines())})
    try:
        # Handle empty/blank file case
        if not content or content.strip() == b"":
            df = pd.DataFrame(columns=headers)
        else:
            # We use usecols=range(len(headers)) to ignore trailing empty fields/pipes.
            # We set keep_default_na=False and na_values=[""] to prevent Pandas from
            # converting terminology strings like "NA" or "NULL" into NaN.
            df = pd.read_csv(
                io.BytesIO(content),
                sep="|",
                header=None,
                names=headers,
                usecols=range(len(headers)),
                dtype=str,
                keep_default_na=False,
                na_values=[""],
            )
            # Replace all pandas NaN/NaT values with Python None
            df = df.where(df.notna(), None)

        # Enrich with metadata
        df["CODE_SET"] = "RxNorm"
        df["VERSION_MONTH"] = release_version

        # Normalize date-like columns
        for col in df.columns:
            if col in ["CODE_SET", "VERSION_MONTH"]:
                continue
            if any(pat in col.upper() for pat in _DATE_COLUMN_PATTERNS):
                df[col] = _normalize_date_column(df[col])

        logger.debug(
            "Transformation complete",
            extra={"rrf_filename": rrf_filename, "row_count": len(df), "columns": list(df.columns)}
        )
        return df

    except Exception as exc:
        raise TransformationError(f"Failed to transform RRF file '{rrf_filename}': {exc}") from exc


def _normalize_date_column(series: pd.Series) -> pd.Series:
    """
    Normalize date-like values to YYYY-MM-DD format.
    Invalid dates or blanks are coerced to None (not string 'NaN' / 'NaT').
    """
    # Keep track of originally null/blank values to guarantee they remain None
    originally_null = series.isna() | (series.astype(str).str.strip() == "")

    # Clean the strings (handles non-standard delimiters like _ or /)
    s_clean = series.fillna("").astype(str).str.strip()
    s_clean = s_clean.str.replace(r"^(\d{4})(\d{2})(\d{2})$", r"\1-\2-\3", regex=True)
    s_clean = s_clean.str.replace("_", "-", regex=False).str.replace("/", "-", regex=False)

    # Parse using pd.to_datetime (coercing errors to NaT)
    dt_series = pd.to_datetime(s_clean, errors="coerce")
    formatted = dt_series.dt.strftime("%Y-%m-%d")

    # Return formatted strings, setting NaT or originally nulls to None
    return formatted.where(dt_series.notna() & ~originally_null, None)
