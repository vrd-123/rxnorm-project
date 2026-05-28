# Spec 01 — Release Discovery

## Goal
Find the latest RxNorm full release ZIP automatically from the official RxNorm release page.

## Input
- Release webpage URL

## Output
- Release metadata object containing:
  - release page URL
  - ZIP filename
  - ZIP download URL
  - parsed version month / release date
  - source timestamp

## Behavior
1. Fetch the release page.
2. Parse the HTML.
3. Identify the link corresponding to the full release ZIP.
4. Extract the filename from the link.
5. Parse the release date from the filename convention.
6. Return a structured manifest object.

## Filename Convention
Assume filenames follow a pattern like:
- `RxNorm_full_MMDDYYYY.zip`

The parsed release date must be normalized into:
- `YYYY-MM`
- `YYYY-MM-DD` if the exact release day is needed

## Failure Modes
- page not reachable
- release link missing
- filename does not match the expected pattern
- parsing ambiguity

## Acceptance Criteria
- The latest full release is identified without manual input.
- The parsed version value is deterministic.
- Invalid patterns cause a clear error.
- The function returns metadata that can be written directly to the download manifest.

## Notes for Implementation
- Keep parsing isolated from downloading.
- Do not combine discovery and ingestion in the same function.
- Store the raw link text in the manifest for debugging.
