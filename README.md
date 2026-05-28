# RxNorm Pipeline

An automated, production-grade ETL pipeline that downloads the latest NLM RxNorm full release every month, transforms it, and loads it into an AWS S3 Bronze layer as Parquet files — fully hands-off.

---

## What It Does

Each month, this pipeline automatically:

1. **Discovers** the latest RxNorm release from the NLM website
2. **Authenticates** with NLM via the UMLS CAS (Central Authentication Service) API
3. **Downloads** the full RxNorm ZIP (~250 MB) and uploads it to S3
4. **Extracts** all `.RRF` (Rich Release Format) files from the ZIP
5. **Transforms** each file — maps column headers, normalizes dates, and cleans nulls
6. **Writes** processed pipe-delimited `.txt` files to the S3 processed layer
7. **Loads** each table as Parquet to the S3 Bronze layer, partitioned by release month
8. **Validates** row parity between source and output and publishes a JSON validation report to S3

---

## Tables Processed

| RRF File | Description |
|---|---|
| `RXNCONSO.RRF` | Concept Names and Sources |
| `RXNREL.RRF` | Relationships |
| `RXNSAT.RRF` | Attributes |
| `RXNATOMARCHIVE.RRF` | Atom Archive |
| `RXNCUICHANGES.RRF` | CUI Changes |
| `RXNDOC.RRF` | Documentation |
| `RXNSAB.RRF` | Source Abbreviations |

---

## S3 Bucket Layout

```
rxnorm-project--bucket/
├── raw/202605/                         # Raw ZIP from NLM
│   └── RxNorm_full_05042026.zip
├── processed/202605/                   # Cleaned pipe-delimited .txt files
│   ├── RXNCONSO.txt
│   └── ...
├── bronze/202605/                      # Parquet files partitioned by release month
│   ├── RXNCONSO/
│   └── ...
└── validation/202605/                  # Validation reports
    └── validation_report.json
```

---

## Project Structure

```
rxnorm_pipeline/
├── config.py               # Environment-driven settings (Pydantic)
├── models.py               # Pydantic data models
├── release_discovery.py    # Stage 1 — Discover latest NLM release
├── downloader.py           # Stage 2 — Authenticate + download + upload to S3
├── extractor.py            # Stage 3 — Extract RRF files from ZIP in memory
├── transformer.py          # Stages 4–5 — Map headers, clean, normalize dates
├── writer.py               # Stage 6 — Write processed files to S3
├── bronze_loader.py        # Stage 7 — Load Parquet to Bronze layer
├── validator.py            # Stage 8 — Row count parity validation
└── pipeline.py             # Stage 9 — End-to-end orchestrator (entry point)

tests/                      # Full unit test suite (51 tests)
mapping/RXNORM.xlsx         # Column header mapping workbook
infra/                      # AWS infrastructure setup guides and scripts
scripts/                    # Utility scripts
rxnorm_spec_pack/           # Specification files (source of truth)
```

---

## Quick Start (Local)

### 1. Prerequisites
- Python 3.11+
- AWS credentials configured (`~/.aws/credentials`)
- A UMLS account with an API key (free — see below)

### 2. Get your UMLS API key (free)
> The full RxNorm release requires UMLS authentication — it's **completely free**.
> 1. Register at: https://uts.nlm.nih.gov/uts/signup-login
> 2. Approval takes 1–3 business days
> 3. Get your API key from: https://uts.nlm.nih.gov/uts/edit-profile

### 3. Install dependencies
```bash
python -m pip install -e ".[dev]"
```

### 4. Configure environment
```bash
cp .env.example .env
# Edit .env — fill in S3_BUCKET and UMLS_API_KEY
```

### 5. Run the full pipeline
```bash
python -m rxnorm_pipeline.pipeline
```

### 6. Run tests
```bash
pytest
```

---

## Infrastructure

| Resource | Name | Purpose |
|---|---|---|
| S3 Bucket | `rxnorm-project--bucket` | Raw ZIP, processed files, Bronze Parquet, validation reports |
| IAM Role | `RxNormPipelineRole` | EC2 service role — no static credentials needed |
| EC2 Instance | `rxnorm-pipeline` (t2.micro) | Compute for monthly pipeline runs |
| Cron Schedule | `0 6 1 * *` | Runs on the 1st of every month at 06:00 UTC |

For full AWS deployment instructions, see [`infra/README.md`](infra/README.md).

---

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `UMLS_API_KEY` | ✅ Yes | Your NLM UMLS API key for authenticated downloads |
| `S3_BUCKET` | ✅ Yes | Target S3 bucket name |
| `AWS_REGION` | No | AWS region (default: `us-east-1`) |
| `AWS_ACCESS_KEY_ID` | No | Not needed on EC2 with IAM role attached |
| `AWS_SECRET_ACCESS_KEY` | No | Not needed on EC2 with IAM role attached |

---

## License

This project is for internal use. RxNorm data is provided by the U.S. National Library of Medicine (NLM) and requires a [UMLS license](https://www.nlm.nih.gov/research/umls/license.html).
