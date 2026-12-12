# Public repository scope

This repository owns reusable workflow code, schemas, and active guides—**not** catalog data or private experiments:

| Surface | Owns |
|---|---|
| `NumericBridge` (this repo) | Skills, tools, schemas, minimal reproducers, validators, active guides, `.github/` CI config |
| [NumericBridge-site](https://github.com/FreedomIntelligence/NumericBridge-site) | Public frontend code only |
| [Server-owned catalog](community-storage.md) | Approved records, evidence, reports, and SVG figures |
| Local Git-ignored `tests/` & `research/` | Developer regression suites, browser tests, optional RSI runners/traces |

Every published result must record hardware, model, software revisions, settings, measured scope, metrics, limitations, and immutable evidence references—with run completion and numerical acceptance kept separate. See [record format](../community/records/README.md) and [writing guide](../skills/precision-compare/references/community-records.md).

Contributors send anonymized drafts only to [private intake](../community/README.md#mcp-contribution). Maintainers review receipts, select records for publication, and handle upstream submissions. Typed submissions keep full diffs and PR drafts in the private inbox; the public catalog materializes only reviewed public additions (never copy or link maintainer-only attachments into public records).

## Publish on the appropriate surface

- Workflow/skill code, minimal reproducers, verified patches, validators, and current architecture/usage/maintenance guides.
- Reviewed reports, scoped metrics, SVG figures, records, and immutable evidence in an approved server catalog generation—including failures and unresolved gaps (newer results never rewrite historical observations).

## Keep local

- Developer regression/browser suites (`tests/`), permanent local cases, and optional RSI runner source/state/traces (`research/`; public dashboard snapshots are allowed only when containing reviewed summaries).
- Unreviewed inbox receipts, raw execution logs, handoffs, completed one-off plans, and exploratory candidates.
- Raw tensors, checkpoints, full responses, traces, historical delivery ZIPs, and duplicate PNG/PDF copies when the public SVG + canonical JSON already carry the result.

## Retention and cleanup rules

- **Single canonical metrics file**: Reports link to it rather than copying JSON per report directory. Retain aggregate CSVs where documented as an interface, and retain any public snapshot referenced by live pages or immutable provenance (file size alone never makes a source redundant).
- **Before deleting**: Inspect all code, page, and record references; keep a byte-verified local backup; verify the replacement source; preserve numerical coverage, failure states, caveats, and local regression tests; re-run link, history, and tool validators.
- **Immutable history**: Cleanup modifies only the active branch—never rewrite published Git history.
