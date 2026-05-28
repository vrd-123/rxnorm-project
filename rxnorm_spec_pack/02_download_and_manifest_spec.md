# Spec 02 — Download and Manifest Logging

## Goal
Download the release ZIP to object storage and create an immutable ingest log.

## Inputs
- release manifest from Spec 01
- object storage destination
- credentials / API key

## Outputs
- raw ZIP in object storage
- download manifest record

## Behavior
1. Build the authenticated download URL.
2. Stream the ZIP contents.
3. Upload directly to object storage.
4. Capture size, checksum, filename, destination path, and timestamp.
5. Persist the manifest as JSON or CSV.

## Manifest Fields
Required fields:
- `release_page_url`
- `zip_filename`
- `release_version`
- `download_url`
- `destination_uri`
- `download_utc`
- `file_size_bytes`
- `checksum_md5`
- `checksum_sha256`
- `status`
- `error_message` (empty on success)

## Failure Modes
- authentication failure
- network interruption
- incomplete upload
- checksum mismatch
- object storage write error

## Acceptance Criteria
- The ZIP is never manually downloaded to local disk as a required step.
- The upload destination is deterministic and reproducible.
- A manifest record exists for every attempted run.
- Failed downloads are recorded with enough context to retry safely.

## Notes for Implementation
- Separate stream handling from checksum computation.
- Prefer a manifest object that is easy to query later.
- Make the manifest append-only.
