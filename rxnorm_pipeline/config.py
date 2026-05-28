"""
rxnorm_pipeline.config
~~~~~~~~~~~~~~~~~~~~~~
Environment-driven configuration using pydantic-settings.

No value is ever hardcoded. All settings come from environment variables
or a .env file (local dev only). On EC2, use IAM instance role instead
of embedding AWS credentials.

Usage:
    from rxnorm_pipeline.config import settings
    print(settings.s3_bucket)
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",          # ignore unknown env vars
        case_sensitive=False,
    )

    # ── AWS ───────────────────────────────────────────────────────────────────
    aws_region: str = Field(default="us-east-1", description="AWS region for S3 and CloudWatch")
    aws_access_key_id: str | None = Field(
        default=None,
        description="Leave empty on EC2; IAM instance role is preferred",
    )
    aws_secret_access_key: str | None = Field(
        default=None,
        description="Leave empty on EC2; IAM instance role is preferred",
    )

    # ── S3 ────────────────────────────────────────────────────────────────────
    s3_bucket: str = Field(
        default="rxnorm-project--bucket",
        description="S3 bucket that holds raw ZIPs, processed files, and manifests",
    )

    # ── UMLS / NLM authentication ─────────────────────────────────────────────
    # Required for downloading the full RxNorm release.
    # Free registration: https://uts.nlm.nih.gov/uts/signup-login
    umls_api_key: str | None = Field(
        default=None,
        description="UMLS Terminology Services API key (free, required for download)",
    )

    # ── Pipeline ──────────────────────────────────────────────────────────────
    rxnorm_release_page_url: str = Field(
        default="https://www.nlm.nih.gov/research/umls/rxnorm/docs/rxnormfiles.html",
        description="URL of the NLM RxNorm files page to scrape for the latest release",
    )
    environment: str = Field(
        default="dev",
        description="Runtime environment: dev | prod",
    )

    # ── Paths ─────────────────────────────────────────────────────────────────
    rxnorm_mapping_workbook: str = Field(
        default="mapping/RXNORM.xlsx",
        description="Local path or s3:// URI for the header mapping workbook",
    )

    # ── S3 path helpers (derived, not env vars) ───────────────────────────────
    def s3_raw_prefix(self, release_version: str) -> str:
        """s3://bucket/raw/YYYYMM/"""
        yyyymm = release_version.replace("-", "")
        return f"s3://{self.s3_bucket}/raw/{yyyymm}/"

    def s3_processed_prefix(self, release_version: str) -> str:
        """s3://bucket/processed/YYYYMM/"""
        yyyymm = release_version.replace("-", "")
        return f"s3://{self.s3_bucket}/processed/{yyyymm}/"

    def s3_manifest_key(self) -> str:
        """s3://bucket/manifests/download_manifest.jsonl"""
        return f"s3://{self.s3_bucket}/manifests/download_manifest.jsonl"

    def s3_validation_prefix(self, release_version: str) -> str:
        """s3://bucket/validation/YYYYMM/"""
        yyyymm = release_version.replace("-", "")
        return f"s3://{self.s3_bucket}/validation/{yyyymm}/"


# Singleton — import this everywhere
settings = Settings()
