# Spec 03 — Extraction, Transformation, Write, Load, Validate

## Goal
Convert each `.RRF` file into a validated `.txt` output and load it to bronze.

## Inputs
- raw ZIP
- header mapping workbook
- stage configuration

## Outputs
- extracted `.RRF` files or in-memory records
- transformed `.txt` files
- bronze-loaded data
- validation report

## Transformation Rules
### 1. File selection
Only process `.RRF` files relevant to the release data. Skip documentation and unrelated folders.

### 2. Header mapping
Apply column names from the workbook in the exact order defined for each `.RRF`.

### 3. Metadata columns
Append:
- `CODE_SET = "RxNorm"`
- `VERSION_MONTH = <parsed release version>`

### 4. Date normalization
Convert date-like fields to `YYYY-MM-DD` string format.
Invalid dates should become blank/null, not placeholder text.

### 5. Output format
Write pipe-delimited `.txt` files with:
- `sep='|'`
- `index=False`
- nulls preserved as blanks

## Loading Rules
- Load each output into the corresponding bronze destination.
- Loading must be idempotent or explicitly controlled by run identifier.
- Partial loads must not be treated as successful.

## Validation Rules
For every file:
- source row count must equal output row count
- mismatches must fail the run
- validation results must be logged

## Acceptance Criteria
- Every processed source file has a matching output file.
- Output row counts match source row counts.
- No nulls are emitted as stringified `NaN` / `NaT`.
- Date values are normalized consistently.
- Bronze load succeeds only after transform validation passes.

## Notes for Implementation
- Keep extraction, transform, write, load, and validation as separate functions.
- Avoid mixing parsing logic with storage logic.
- Make validation run after write but before final success is reported.
