# RxNorm Claim Pipeline — Master Spec

## 1. Purpose
Build an automated pipeline that:
- detects the latest RxNorm full release,
- downloads the release ZIP,
- logs the ingestion event,
- extracts only `.RRF` source files,
- applies the correct headers from the mapping workbook,
- adds metadata columns,
- normalizes date fields,
- writes pipe-delimited `.txt` outputs,
- loads the results into the bronze layer,
- validates row counts end-to-end.

## 2. Success Criteria
The pipeline is successful only when all of the following are true:
- the latest release is detected automatically,
- the release ZIP is downloaded without manual intervention,
- every processed `.RRF` file produces a corresponding `.txt`,
- nulls remain null-like and are not converted into the strings `NaN` or `NaT`,
- every output row count matches its source row count,
- failures stop the run and are logged with enough detail to debug.

## 3. In Scope
- HTML scraping for the latest release link
- S3 upload or object-store upload of the ZIP
- checksum and manifest logging
- ZIP inspection and `.RRF` extraction
- header mapping from the workbook
- date normalization
- metadata enrichment
- `.txt` generation
- bronze loading
- row count validation

## 4. Out of Scope
- manual release selection
- data quality remediation beyond logging and fail-fast behavior
- UI/dashboard development
- downstream analytics logic
- schema evolution automation unless explicitly added later

## 5. Core Invariants
These rules must never be broken:
- `.RRF` files are treated as source-of-truth and are never modified in place.
- Output files must preserve row cardinality.
- Every transformed row must retain its original source lineage.
- Every run must be reproducible from the logged release version.
- Any validation failure must fail the run.

## 6. Primary Inputs
- RxNorm release webpage
- release ZIP file
- mapping workbook (`RXNORM.xlsx`)
- environment configuration for storage and loading
- optional credentials for target warehouse

## 7. Primary Outputs
- raw ZIP in object storage
- release manifest / download log
- extracted `.RRF` content
- transformed pipe-delimited `.txt` files
- bronze-layer loaded tables or objects
- validation log

## 8. Recommended Stage Order
1. Release discovery
2. ZIP download
3. Download manifest logging
4. ZIP extraction
5. Header mapping
6. Transformation and metadata enrichment
7. Writing `.txt` files
8. Bronze loading
9. Validation
10. Orchestration

## 9. Definition of Done
The project is done when a single command can run the pipeline end-to-end and produce:
- the expected transformed files,
- the bronze load,
- the validation report,
- and a failure signal whenever row counts do not match.
