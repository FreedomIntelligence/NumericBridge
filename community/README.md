# NumericBridge community

This repository holds community service code and schemas, **not** catalog records. The [server catalog](../docs/community-storage.md) owns approved records, evidence, and report archives; [NumericBridge Site](https://github.com/FreedomIntelligence/NumericBridge-site) holds public frontend code only; the private workbench reads catalog metadata.

| Path | Responsibility |
|---|---|
| [site/](site/README.md) | Frontend revision pin and production guide |
| [records/](records/README.md) | Python validation, read-only search, and relations |
| [mcp_search.py](mcp_search.py) | Optional MCP community search server |
| [mcp_submission.py](mcp_submission.py) | Local previews and confirmed uploads |
| [intake.py](intake.py) | Private inbox for received submissions |

Quick local validation and preview (run from repository root):

```sh
SITE=/path/to/reviewed/catalog/site
python -B -m community.records validate --site "$SITE"
python -B -m community.records index --site "$SITE" --output /tmp/numericbridge-records.json
work=$(mktemp -d)
python -B -m scripts.site_bundle --data-site "$SITE" --output "$work/site"
python -m http.server 8000 --bind 127.0.0.1 --directory "$work/site"
```

Production (`https://numericbridge.com/`) serves the pinned frontend, canonical public records, community search MCP, authenticated intake, and (when operator-enabled) token-free anonymous intake.

## MCP search

- **Production workflow client**: Connect via Streamable HTTP to `https://numericbridge.com/mcp` (read-only, no token or tunnel). If unavailable or empty, continue the workflow without fallback.
- **Local maintenance / tests only**:
  ```sh
  python -m pip install -r community/requirements-mcp.txt
  python -B -m community.mcp_search --index /path/to/search-index.json
  ```
  Local HTTP endpoint: `http://127.0.0.1:8769/mcp` (or `--transport stdio`). Pass `--sha256` to verify a local snapshot; restart the server after replacing the snapshot.
- **Public reverse proxy**: Preserve the external `Host` header and pass `--allow-host` (plus `--allow-origin` if needed):
  ```sh
  python -B -m community.mcp_search --index /path/to/search-index.json --allow-host mcp.example.org
  ```

### Tool contract (`search_community`)

Aligned with `tools/community_search.py` (reads public records only; never uploads, modifies data, or runs workloads):

- **Required args**: `hardware`, `model`, `library` (tested framework), `task` (`inference`, `sft`, `rl`, or `diffusion`).
- **Optional args**: `version`, `model_size`, `query`, `limit` (1–100, default `20`), `offset`, `related_limit` (0–20, default `5`), `allow_alternatives` (default `false`), `include_workflows` (default `false`).
- **Example**:
  ```json
  {"hardware":"Ascend 910C","model":"Qwen3.5-9B-Base","library":"MindSpeed","task":"rl"}
  ```
- **Output (`kind: "community-search"`, `schema_version: 1`)**: Save directly as `community-search.json` for `triage.py --community` and `case_state.py`. Returns `status` (`matched` / `related-only` / `no-keyword-match` / `no-records` / `needs-input`), `matches`, `related`, `recommendation` (`null` if evidence is insufficient), `alternatives` (evidenced versions of the same stack), and `retrieval` (`index_sha256`, `bytes`, `transport: "mcp"`).

## MCP contribution

Agent-facing interface: [Numeric workflow integration](numeric-workflow-integration.md). Private maintainer review CLI & ops guide: [NumericBridge Admin](https://github.com/FreedomIntelligence/NumericBridge-admin).

The [workflow](../skills/numericbridge/references/workflow.md#community-contribution) builds an anonymized preview and obtains single-step consent before sending—no GitHub account or fork is needed.

| Tool | Input | Output / behavior |
|---|---|---|
| `prepare_community_submission` *(legacy)* | `title`, optional `evaluations`, `repairs`, `library_groups`, `entities`, `links`, `evidence` map (`evidence/submissions/*.json` → JSON), and optional `attribution_mode` / `attribution_name` / `supersedes` | `ready` (`draft_id`, `draft_sha256`, local `preview`), `invalid` (findings), or `catalog_unavailable`. Never uploads. |
| `submit_community` | `draft_id`, `draft_sha256` (after preview); asks for consent via MCP form unless a valid `consent_record` is supplied | `received` (`receipt_id`, `review_state: pending_review`, `reused`; duplicate send returns original receipt) or `declined` / `cancelled` / `approval_unavailable` / `consent_missing` / `scan_findings` / `intake_unavailable` / `invalid_draft` / `submission_failed`. |
| `community_submission_status` | `receipt_id` and optional `draft_sha256` (same configured inbox and draft dir for public intake) | Current review state (plus `receipt_binding` or `invalid_binding` when `draft_sha256` is supplied), or `status_unavailable` / `intake_unavailable` / `unknown_receipt`. |

**Draft constraints:** Follow [record format](records/README.md) and [writing guide](../skills/precision-compare/references/community-records.md). Max size: `1 MiB` total. Evidence hashes use UTF-8 JSON, 2-space indent, unescaped Unicode, trailing newline, in supplied key order. Preview validates against a pinned catalog generation; intake revalidates against the server catalog before storing. Any content or destination change requires a fresh preview and consent.

### Get a verified catalog snapshot

- The local contribution MCP fetches the [official HTTPS manifest](https://numericbridge.com/catalog-snapshots/current.json), verifies archive size and SHA-256, caches it locally, and pins one published generation's `data/` and `evidence/`.
- `check_contribution_catalog` reads no case data and uploads nothing; preparation retries automatically if an earlier check failed. Neither the workflow checkout nor the standalone search index is a valid baseline.
- **Offline / managed environments only**: pass `--catalog-site` or `NUMERICBRIDGE_CATALOG_SITE` pointing to an already verified local site. Never ask contributors for a snapshot, hand-assemble trees, or bypass validation. If unavailable, finish local delivery with a resume point (catalog availability is independent of sharing consent).

### Typed contribution input

Call `community_contribution_capabilities` first, then `prepare_contribution({contribution, attribution_mode?, attribution_name?, supersedes?})` (full schema advertised via MCP).

- **Envelope**: `contribution` requires `schema_version: 1`, `id` (stable lowercase slug), `title`, `measured_on` (`YYYY-MM-DD`), and 1–12 `items` from one task.
- **Limits**: Each item produces 1 public evidence object and each patch 1 private attachment; combined cap is **20 objects / 1 MiB**. The compiler generates case records, refs, and IDs—never supply catalog collections, library groups, virtual paths, or file hashes.

| Item `kind` | Required input |
|---|---|
| `evaluation` | Archive PASS and non-pass alike (no issue/patch required). Supply task, model/revision, workload, both tested configs, `execution_mode` (`stock` \| `patched` \| `operator_policy`), structured `baseline` (`fail`/`noise_limited` with `summary` + metrics, or `not_run` with `summary`) whenever `execution_mode != "stock"`, coverage, metrics with units, `acceptance: {verdict, policy, criterion}`, and a minimal public reproducer or HTTPS evidence. Run completion is separate from acceptance. |
| `issue` | Task, model or operator subject (include shape/dtype for synthetic operator issues), setup, classification, trigger, expected/observed behavior, and minimal public reproducer or HTTPS evidence. Every `confirmed-defect` requires either a matching `patch_candidate` or an explicit `contribution_decision` (`fixed_upstream` + `fixed_in` + `reason`, or `record_only` + `reason`). |
| `patch_candidate` | Issue ID, target, exact diff, and scoped red/green verification (tested versions, command, coverage). `verification.metrics` MUST include ≥ 1 `{id, before, after, unit}` pair measured under the identical workload, config, and metric definition. Original acceptance is separate. |

**Upstream PR template & visibility rules:**
1. Call `inspect_upstream_pr_template({target})` before preparing a patch.
2. When the repo is configured in `--upstream-registry` with a supported official template, map its ordered `slots` via `template_slots` entries `{sections, note?}`, placing `problem`, `change`, `validation` (one `Metric | Before | After | Unit` table), and `patch` (separating target and tested versions) once each; use `{"sections": []}` for `checklist_only_slots`, and specify `template_path` when multiple templates exist. Unsupported official layouts are accepted only as manual-format review items without a generated body. When **no** trusted local clone is configured for the repo in `--upstream-registry`, `prepare_contribution` renders an `unverified_default` 4-section draft (`source: "numericbridge_default"`, unified NumericBridge Community footer, `template_body`/`upstream_checklist` marked pending for maintainer verification). Only specifying an explicit `template_path` without a trusted repo—or a missing/unreachable commit inside a configured trusted clone—is rejected.
3. The upstream filer handles human checkboxes, sign-off, and unrun checks; stale/offline regressions never mark native target validation passed.
4. `ready` splits `preview.additions` (publicly publishable) from `preview.review_evidence` (full diff + PR draft, maintainers only); `preview_metadata` is local validation metadata excluded from wire bytes/digest. v5 intake revalidates against its trusted mirror when configured (or validates `unverified_default` drafts directly) and never publishes private attachments. Always keep raw inputs and full logs local.

**Registry & version compatibility:**
- Local MCP and intake operators may configure `--upstream-registry` (operator-owned JSON mapping `owner/repo` → read-only local Git clone; never contributor-supplied) for template-verified PR drafts. Clones must expose authoritative `refs/remotes/origin/<base_branch>`, and the pinned commit must be reachable from it (not an unmerged PR ref). Without a configured entry in `--upstream-registry`, typed patches are still accepted via `unverified_default` for maintainer verification.
- Deploy v5 intake before pointing clients at it; use MCP/terminal for v5 (browser upload requires matching v5 frontend support). Legacy v2–v4 drafts/receipts remain immutable and retryable; new patch-bearing legacy drafts are rejected (legacy catalog tool stays for specialized schemas like operator optimization only).

### Intake rollout checklist

- Deploy `community.intake` and publication tooling together. Both POST routes accept schema-5 `{schema_version, title, destination, attribution, additions, review_evidence, supersedes?}` (`supersedes` is authenticated-only; never send `preview_metadata`). Wire bytes and `X-Draft-SHA256` must match without rewriting.
- Set `--upstream-registry` / `NUMERICBRIDGE_UPSTREAM_REGISTRY`. Private patch attachment and public paired metrics must match on `patch_sha256`, `tested_commit`, and `tested_patch_sha256` (service checks identity/format, not test execution).
- Publish only `additions`; store `review_evidence` privately; keep old receipts immutable.
- Smoke-test before cutover: standalone PASS evaluation, matched patch with checklist-only slot, rejection of patch missing public metrics, and an exact legacy retry.

### Configure agent contribution

The [request template](../skills/numericbridge/references/prompt-template.md) defaults to **local delivery**; contributors opt in explicitly when they want a redacted preview and separate confirmation before sending. Honor any explicit choice from the request without re-asking; if unspecified, leave consent unset and use the interactive draft confirmation.

**Choose endpoint from trusted `data/community-service.json`** (the local MCP fetches the official catalog automatically; add `--catalog-site` only in offline/managed environments):
- **Public anonymous intake** (only if `public_submission` with `method: "POST"`, `auth: "none"` is advertised; no `supersedes`, anonymous only):
  ```sh
  python -B -m community.mcp_submission \
    --intake https://numericbridge.com/v1/public-submissions
  ```
- **Authenticated intake** (if `submission` with `auth: "bearer"` is advertised; supports revisions via `supersedes` and `anonymous` / `nickname` / GitHub `@username` credit via `attribution_mode` + `attribution_name`):
  ```sh
  python -B -m community.mcp_submission \
    --intake https://numericbridge.com/v1/submissions \
    --token-file /path/to/upload-token
  ```
- **Local-only**: omit `--intake` and `--token-file` (or upload saved `draft-<sha256>.json` in a browser at [numericbridge.com/submit.html](https://numericbridge.com/submit.html), which previews locally before confirmation).
- Named credit covers the community site and related NumericBridge/upstream PRs.

**Consent & fallback terminal flow:**
- Always show the exact preview and wait for MCP confirmation unless a validated `consent_record` (`request.json`) authorizes `share`. Token-free transport never waives consent; never send after refusal or bypass via raw HTTP.
- If `submit_community` returns `approval_unavailable`, confirm from your own terminal using the same Python env, inbox, and `--drafts` directory (add `--token-file` for authenticated intake):
  ```sh
  python -B -m community.submit_reviewed --draft-sha256 DRAFT_SHA256 \
    --intake https://numericbridge.com/v1/public-submissions
  ```
  Type `SEND` to transmit. A receipt confirms inbox storage, not GitHub publication.
- **Public status token**: `POST /v1/public-submissions` returns a secret 64-hex `status_token` required by `GET /v1/public-submissions/{receipt}` (`Authorization: Bearer …`). Clients save it in mode `0600` under `.status-tokens/` inside the draft dir—never log, display, or paste it. If lost, retain the receipt ID and resubmit the exact reviewed draft through the consent flow to recover access.
- **Notes**: `--search-index` exposes search for local tests only (workflows use the official search MCP). Launch from another cwd with an absolute Python path + `PYTHONPATH`. Without MCP, generate a local preview via:
  ```sh
  python -B -m community.records.submission --catalog-site "$SITE" --input submission.json --output preview.json
  ```
  (`submission.json` holds `title` + `additions` groups `evaluations`, `repairs`, `relations`, `evidence`, empty objects for unused groups).

### Community operator setup

Linux host deployment (static catalog + HTTPS API + private inbox storage):

1. **Service user & checkout**: Create `numericbridge` user/group, check out current `origin/main` at `/opt/numericbridge` owned by `numericbridge`, and install deps:
   ```sh
   python3 -m venv /opt/numericbridge/.venv
   /opt/numericbridge/.venv/bin/python -m pip install -r /opt/numericbridge/community/requirements-mcp.txt
   ```
2. **Intake service**: Store a URL-safe token at `/etc/numericbridge/upload-token` (`root`, `0600`), install [numericbridge-intake.service](deploy/numericbridge-intake.service), and run `sudo systemctl enable --now numericbridge-intake`. Binds loopback; back up `/var/lib/numericbridge/inbox` separately; restart on token rotation.
3. **Search service & ingress**: Set `NUMERICBRIDGE_COMMUNITY_HOST=numericbridge.com` in `/etc/numericbridge/search.env`, install [numericbridge-search.service](deploy/numericbridge-search.service), and enable it.
   - Staging reference: [numericbridge-nginx.conf](deploy/numericbridge-nginx.conf) (loopback `:8788`) or Caddy ≥ 2.10 [Caddyfile](deploy/Caddyfile).
   - Routes: `POST /mcp` (stateless Streamable HTTP), `POST /v1/submissions`, `GET /v1/submissions/RECEIPT`, `GET /healthz`, plus optional `POST /v1/public-submissions` and `GET /v1/public-submissions/RECEIPT`. Enforce rate limits at public ingress.
   - Optional public intake: set both `NUMERICBRIDGE_PUBLIC_INTAKE_URL` (`--public-url`) and a dedicated persistent `NUMERICBRIDGE_PUBLIC_STATUS_KEY_FILE` (`--public-status-key-file`, separate from the upload token), and configure ingress rate limits before advertising.
4. **Verify & publish descriptor**:
   - Check `GET /healthz`, confirm unauthorized `POST` returns `401`, test a synthetic draft, verify `tools/list` + `search_community` on `/mcp`, and verify token-free POST + receipt-scoped GET if public intake is enabled.
   - Generate `data/community-service.json` via `python -B -m community.service_manifest --output PATH` (`NUMERICBRIDGE_INTAKE_URL` / `NUMERICBRIDGE_PUBLIC_INTAKE_URL`; never put upload tokens in the manifest).
   - Restart `numericbridge-search` after every catalog promotion.

**Local intake testing & maintainer acknowledgments:**
- Local server: `python -B -m community.intake --inbox PATH --token-file PATH` (`http://127.0.0.1:8770/v1/submissions`). For local public intake, add `--public-url http://127.0.0.1:8770/v1/public-submissions --public-status-key-file /path/to/dedicated-secret` (persistent, separate from upload token).
- Keep `origin/main` current on the review host; each `submission-<sha256>.json` holds reviewed bytes.
- After accepting a named submission, generate the acknowledgment entry (anonymous receipts return `null`; keep receipts private):
  ```sh
  python -B -m community.records.acknowledgments --site "$SITE" --receipt RECEIPT --case CASE_ID --zh DESCRIPTION --en DESCRIPTION
  ```
  Append the returned object to `data/acknowledgments.json` and reuse the same attribution in community/upstream PRs.

**Migration note**: Former `precision_community` is now `community.records` (same flags); former root `site/` moved to `community/site/` (published URLs and frozen provenance paths unchanged).
