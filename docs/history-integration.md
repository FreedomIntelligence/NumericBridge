# Evaluation integration planning

Implementation lives in `scripts/` (GitHub CI config lives separately in `.github/`).

`plan_history_integration.py` builds a private append-only candidate from a base evaluation history and named sources without publishing, editing inputs, copying evidence, merging branches, or asserting numerical acceptance.

```sh
python -B -m tools.record_run \
  --output-root runs --side compare --task history-integration --timeout 600 \
  -- python -B -m scripts plan-history \
  --base "$SITE/data/evaluations.json" \
  --source supplement=/private/staging/site/data/evaluations.json \
  --output /private/new-integration-plan
```

## Planning & audit rules

- **Isolated staging**: Write to a fresh private output dir and keep plans out of Git (they embed local paths and may contain private records). Each source's parent `site` dir must hold its referenced evidence; for a Git branch, stage its catalog and evidence together first (the tool never fetches URLs or assumes local commits are public).
- **Merge semantics**: Base order, metadata, and `updated_at` remain intact. New IDs append in source order; identical records deduplicate while tracking every source. Conflicting content for an existing ID exits with code `2` and writes no candidate. Missing/duplicate IDs, duplicate JSON keys, schema mismatches, and non-finite numbers are rejected.
- **`audit.json` bounds**: Pins input SHA-256s and flags missing/escaping paths, unresolved URLs, private archive provenance, unverified archive revision reachability, files > `50 MiB`, unreviewed archives, and selected runtime IDs (text scan capped at `8 MiB`/file; archives hashed without unpacking). **Not a privacy or validity certification**—manually review every addition, including shared evidence.
- **Sanitization & provenance**: Publish derived stats/sanitized reports under new paths when raw files hold private details. Keep original records immutable (never rewrite partial runs as completed or swap historical archive links). Hardware display aliases belong in presentation mappings, not mutated source bytes. Compare results never establish Repair causality; preserve unknown acceptance.
- **Pre-proposal gate**: Validate staged `$SITE` with `python -B -m community.records validate --site "$SITE"`, `python -B -m scripts export-search --check --site "$SITE"`, and `python -B -m community.catalog_store promote --dry-run` (plus `python -B -m scripts validate` and the tracked `scripts/test_*.py` / `community/test_*.py` unit suites). Frontend integration is separate.

## Statistics-only evidence

`export_statistics.py` extracts a standalone bundle for source IDs absent from the base catalog (existing conflicting IDs fail), preserving comparison metrics, coordinates, coverage, settings, dates/status/acceptance, limitations, explicit framework metadata, and source record hashes:

```sh
python -B -m scripts export-statistics --base "$SITE/data/evaluations.json" \
  --source /private/staging/site/data/evaluations.json \
  --output /private/new-statistics.json
```

- **Display normalization**: Normalizes the owner's confirmed GPU label to `H200` in side hardware labels only (recording a provenance flag if changed); IDs, revisions, versions, settings, prose, and coordinates stay verbatim.
- **Bundle schema**: `kind: "statistics-only"`, source catalog hash, snapshot date, and `evaluations` (each carries `provenance` instead of `archive`/`evidence`, with `raw_artifacts_public: false` and `independent_replay_provided: false`). Unknown top-level fields and private details require manual review.
- **Boundary**: Deliberately separate from the replay-backed live evaluation catalog—do **not** feed it into live `evaluations.json` or imply source Git commits are public. Exporting establishes faithful projection, not numerical recomputation.
- **Historical note**: The 13 historical supplemental evaluations are already indexed in the main catalog—do not republish them or commit another snapshot.
