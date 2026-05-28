# RxNorm Claim Pipeline

Automated, spec-driven ETL pipeline that ingests the latest NLM RxNorm full release into an S3 bronze layer.

## Quick Start

### 1. Install dependencies
```bash
python -m pip install -e ".[dev]"
```

### 2. Configure environment
```bash
cp .env.example .env
# Edit .env — fill in S3_BUCKET and UMLS_API_KEY at minimum
```

### 3. Get your UMLS API key (free)
> The full RxNorm release requires UMLS authentication — it's **completely free**.
> 1. Register at: https://uts.nlm.nih.gov/uts/signup-login
> 2. Approval takes 1–3 business days
> 3. Get your API key at: https://uts.nlm.nih.gov/uts/edit-profile
> 4. Add it to `.env` as `UMLS_API_KEY=<your-key>`

### 4. Generate the header mapping workbook (once)
```bash
python scripts/generate_rxnorm_mapping.py
# Creates: mapping/RXNORM.xlsx
```

### 5. Run Stage 1 — Release Discovery
```bash
python -c "
from rxnorm_pipeline.release_discovery import discover_latest_release
manifest = discover_latest_release()
print(manifest.model_dump_json(indent=2))
"
```

### 6. Run tests
```bash
pytest
```

## Project Structure

```
rxnorm_pipeline/
├── config.py               # env-driven settings
├── models.py               # Pydantic data models
├── release_discovery.py    # Stage 1 ✅
├── downloader.py           # Stage 2 (pending)
├── extractor.py            # Stage 3 (pending)
├── transformer.py          # Stages 4–6 (pending)
├── writer.py               # Stage 6 (pending)
├── bronze_loader.py        # Stage 7 (pending)
├── validator.py            # Stage 8 (pending)
└── pipeline.py             # Stage 9 orchestrator (pending)

tests/
├── test_release_discovery.py   # Stage 1 tests ✅
└── conftest.py

scripts/
└── generate_rxnorm_mapping.py  # Generates mapping/RXNORM.xlsx

rxnorm_spec_pack/               # Spec files (source of truth — do not modify)
```

## Infrastructure

- **AWS S3** — object store (raw ZIP, processed `.txt`, manifests, validation logs)
- **EC2 t2.micro** — pipeline execution host
- **CloudWatch Events** — monthly scheduled trigger
- **IAM** — scoped role for S3 access (no hardcoded credentials on EC2)

## Spec-Driven Development Rules

1. Read the relevant spec before implementing each stage.
2. Every code change must map to an acceptance criterion.
3. Failures must be explicit — no silent errors.
4. Source row counts must be preserved exactly.
5. Nulls must remain null — never serialized as `NaN`/`NaT`.
