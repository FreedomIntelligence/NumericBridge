# Server-side community catalog storage

The community catalog is operator-managed release data—never a Git checkout or upload target. Run [catalog_store.py](../community/catalog_store.py) on the catalog server from an approved checkout (no Git pushes, service restarts, or network access). Private intake, review queues, and working candidates stay outside the store; **never** grant public services or upload workers write access under the store root.

## Store layout and access

```text
/var/lib/numericbridge-catalog/
  current -> releases/<generation>
  releases/<generation>/
    site/data/
    site/evidence/
    archive/reports/
    SHA256SUMS
    SOURCE_REVISION
  .promotions/
```

- **Filesystem & permissions**: Operator-owned local POSIX filesystem supporting directory locks, atomic rename, and `fsync`. Pre-create the root; disallow group/world writes across all release paths. Grant readers read/traverse only, exposing **only** `current/site/{data,evidence}` (never the root, archive, staging dirs, or metadata).
- **Consistent reads & reloads**: Multi-file readers must resolve `current` once per snapshot. After promotion or rollback, reload/restart caching services (e.g., `numericbridge-search`) and run health checks.

### Serve a frozen public snapshot for contribution preview

Run `python -B -m community.catalog_snapshot_export --output /var/lib/numericbridge-catalog-snapshots` as the catalog operator (pre-created operator-owned dir):

- Resolves `current` under the store lock, verifies the release, packs only `site/data/` and `site/evidence/`, writes immutable `<sha256>.tar.gz`, and atomically swaps `current.json` (errors preserve the last good manifest).
- Trigger on catalog changes (e.g., systemd `PathChanged`). Never delete old archives immediately while clients may be fetching them.
- **Public HTTPS exposure (read-only GET)**: Expose **only** `/catalog-snapshots/current.json` (`Cache-Control: no-cache`) and `/catalog-snapshots/<sha256>.tar.gz` (64 lowercase hex, immutable cache). Confirm manifest generation and archive SHA-256 after setup and promotions.

## Prepare a reviewed candidate

1. Stage a clean `SITE` directory outside the store containing **only** `data/` and `evidence/` (baseline from a known release export, not by assembling workflow Git files). Keep inputs stable and unwritable by untrusted users.
2. Refresh the search index on the staged copy:
   ```sh
   python3 -B -m scripts export-search --site "$SITE" --refresh
   ```
3. **Automated & manual review gates**:
   - The CLI enforces an exact data filename allowlist, small extension allowlist for evidence/reports, pinned-hash exceptions for historical binary/report items, path safety (no dotfiles, traversal, symlinks, hard links, special files, private paths, or receipt IDs), and JSON safety (no duplicate keys or intake envelopes).
   - **Not a privacy scanner**: Manually inspect raw bytes, provenance, text attachments, SVGs, and code (never execute attachments). Review any new data filename or binary format before extending the policy.
4. **Reports archive (`--reports REPORTS`)**: Optional complete reviewed report tree stored under `archive/reports/` (omitting on `promote` carries the prior archive forward; omitting on `seed` creates an empty archive). Existing report files must remain byte-identical; never pass dossiers or private working files.

## Seed, promote, and roll back

Set `SITE`/`REPORTS` to reviewed export dirs and `REVISION` to the full lowercase Git commit SHA (recorded for traceability only; not resolved against Git). Always use a unique `--generation` name and run `--dry-run` first:

```sh
python3 -B -m community.catalog_store seed --generation seed-1 \
  --site "$SITE" --reports "$REPORTS" --source-revision "$REVISION" --dry-run

python3 -B -m community.catalog_store promote --generation release-2 \
  --expect-current seed-1 --site "$SITE" --source-revision "$REVISION" --dry-run

python3 -B -m community.catalog_store rollback --generation release-2 --dry-run
```

*(Templates are sequential—`promote` requires a seeded `current`, `rollback` requires that generation to be current; remove `--dry-run` only after verifying dry-run output; use `--root /absolute/test/store` for isolated tests.)*

- **Locking & atomicity**: Both dry-run and live runs acquire a nonblocking exclusive lock on the store dir (if busy, wait/diagnose—never force). Live promotion stages regular files privately, validates all catalogs (`evaluations`, `repairs`, `relations`, `survey`, `upstream`, `acknowledgments`, compiled `search-index.json`), diffs against the current release, writes & re-verifies deterministic `SHA256SUMS` (covering `SOURCE_REVISION` and reports), records predecessor metadata in `.promotions/`, and atomically swaps `current -> releases/<generation>`.
- **Rollback & recovery**: `rollback` restores the exact recorded predecessor bytes without recompiling (subsequent promotions diff against the restored `current`). Verification failure never moves `current`. On interrupted live runs, inspect `current` and `.promotions/`, keep prior releases intact, never reuse a generation name, and stop for manual recovery if a first seed left releases without `current`. Back up release data and metadata (checksums are integrity checks, not tamper-proof signatures).

### Append-only policy and limitations

- Historical evidence, reports, and non-appendable data stay byte-identical at their original paths.
- Appendable collections (`evaluations`, `repairs`, `library_groups`, `relations`, survey rows/sources/branches, `upstream` events/contributions, public credit, descriptions, annotation maps) may only grow—existing list order/indices and map entries cannot mutate.
- Only supported release dates, derived survey counts, and `search-index.json` regenerate. Unrecognized metadata, live RSI snapshots, and standalone historical exports stay frozen.
- Git history's automatic pinned `H20Z → H200` ledger does **not** apply automatically to server promotion (explicit per-ID flags below are required); the CLI intentionally has no force, delete, or throwaway-history mode.

### Correct reviewed H20Z and B20Z display labels

Prepare the candidate with updated rows in `evaluations.json` (and `relations.json` if needed), refresh `search-index.json`, and explicitly pass every reviewed ID to `promote` (repeatable flags):

```sh
python3 -B -m community.catalog_store promote --generation release-3 \
  --expect-current release-2 --site "$SITE" --source-revision "$REVISION" \
  --h200-evaluation eval-one --h200-entity case-one \
  --b200-evaluation eval-two --b200-case case-two --dry-run
```

- Every selected ID must already exist in `current` with ≥ 1 actual change.
- **Explicit `H20Z → H200` flags (`--h200-evaluation ID`, `--h200-entity ID`)**: Scrub standalone case-insensitive `H20Z → H200` across public display fields of selected evaluations and relation entities while keeping identity, source, and pointer fields immutable (`community/records/hardware.py`).
- **Explicit `B20Z → B200` flags (`--b200-evaluation ID`, `--b200-case ID`)**: Allow standalone case-insensitive `B20Z → B200` in evaluation `title`, `content.title`, `differences`, and side `hardware`/`label` (preserving counts/separators like `2xB20Z → 2xB200`), and in case `details.request.hardware`.
- Duplicate IDs, newly appended rows, or any other mutation to existing rows are rejected; IDs, order, settings, measurements, provenance, evidence, and prior generations stay unchanged.
