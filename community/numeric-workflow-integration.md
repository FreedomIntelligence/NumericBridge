# NumericBridge MCP integration

**Boundary of ownership**: The Numeric workflow owns experiments and local delivery; NumericBridge owns community intake, review, publication, and upstream PRs. Workflow agents use **only** the MCP tools below—never invoke the review CLI, open upstream issues/PRs, fork, or contact upstream directly.

## Endpoints and setup

| Caller | Endpoint / command |
|---|---|
| Public search MCP client | `https://numericbridge.com/mcp` (Streamable HTTP, read-only, no token) |
| Local contribution MCP (public intake, if advertised) | `python -B -m community.mcp_submission --intake https://numericbridge.com/v1/public-submissions` (no token file) |
| Local contribution MCP (authenticated) | `python -B -m community.mcp_submission --intake https://numericbridge.com/v1/submissions --token-file /private/upload-token` |

- **Discover public intake**: Read `data/community-service.json` (`public_submission`, `auth: "none"`). If absent and no verified public URL exists, keep drafts local or use authenticated intake. Keep upload tokens out of prompts, tool args, and logs.
- **Automatic catalog resolution**: The [local contribution MCP fetches the official catalog snapshot](README.md#get-a-verified-catalog-snapshot). Call `check_contribution_catalog` early when sharing is allowed (failure never blocks evaluation; `prepare_contribution` retries). On `catalog_unavailable`, keep local results + resume point—never ask the contributor for a snapshot or checksum.
- **Transport & binding**: Use a form-elicitation client unless consent is already recorded or the user confirms in their terminal. Workflows never make direct HTTP uploads. Public HTTPS needs no SSH tunnel (for private `:8788` tunneling, use authenticated intake or match loopback URL on server and client). Changing destination requires a new preview and consent.

## Lookup after request confirmation

Call [`search_community`](README.md#mcp-search) and retain `retrieval.index_sha256` with the result. Follow [route-community-results](../skills/numericbridge/references/workflow.md#route-community-results) for how matches steer diagnosis and when to skip lookup.

## Offer contribution after local delivery

**Hard rule**: Submit PR/MR drafts **only** to NumericBridge intake. Never open/update upstream PRs/MRs (including drafts), create public forks, or push branches. Read upstream repos for verification and PR templates only. Existing upstream PRs do not count as a NumericBridge receipt.

1. **Capabilities & consent check**: Call `community_contribution_capabilities`. Respect any prior refusal/no-share instruction.
   - Public intake accepts **new anonymous drafts only** (no named credit, no `supersedes`).
   - Named credit or revisions require authenticated intake—never silently downgrade named consent to anonymous or infer a name from local identity.
2. **Prepare draft**: Call `inspect_upstream_pr_template` before any patch, then call `prepare_contribution` with a [typed contribution](README.md#typed-contribution-input).
   - Display both `preview.additions` (publishable) and `preview.review_evidence` (maintainers only).
   - Optional params: `attribution_mode` (`anonymous` without `attribution_name`, `nickname`, or `github` `@username` without login) and `supersedes` (prior receipt IDs).
   - `ready` returns `preview`, `draft_id`, `draft_sha256` (never uploads). Never use the legacy catalog tool to bypass an unsupported template or v5 patch review separation.
3. **Confirm & submit**:
   - Named credit covers the NumericBridge site, community PR, and any maintainer-filed upstream PR.
   - If `request.json` has `community_contribution.consent: "share"`, pass `consent_record` (`request.json` path) to `submit_community` (verifies matching attribution and clean privacy scan, submits without interactive form).
   - Otherwise, show preview, destination, and credit, then call `submit_community(draft_id, draft_sha256)` so the MCP form asks once. Token-free intake never waives consent; changing credit or destination requires a fresh preview and approval.
4. **Handle outcome** (finish local delivery regardless of outcome):
   - `received`: save `receipt_id` (`reused: true` means already recorded). On `status_lookup_warning`, keep `receipt_id` and retry only that exact reviewed draft via the consent flow to recover the local status credential.
   - `declined` / `cancelled`: close the offer.
   - `scan_findings`: redact flagged private identifiers, prepare a fresh draft, and re-confirm before sending.
   - `consent_missing`: fall back to interactive MCP confirmation or supply a valid `consent_record`.
   - `invalid_draft` / `approval_unavailable` / `intake_unavailable` / `submission_failed`: keep the draft and report the blocker; never bypass or auto-send.

**Status tracking**: `review_state: pending_review` confirms inbox receipt, not publication. Poll with `community_submission_status(receipt_id, draft_sha256?)` (passing `draft_sha256` verifies/returns `receipt_binding`; use the same endpoint + draft dir for public intake so the local client attaches the private credential automatically—never print or prompt for the token). States: `pending_review`, `needs_information`, `accepted`, `declined`, `published` (authenticated lookups also expose `superseded_by` and linked `community_pr`/`upstream_pr` URLs; public lookups return `receipt_id`, `review_state`, `updated_at`). Confirm public visibility via `search_community`.

## Recover a legacy checkpoint

When local delivery is finished but an older checkpoint requests a catalog archive, leave the original checkout, measurements, and request intact. From the **current verified tooling checkout** in an isolated env with [requirements-mcp.txt](requirements-mcp.txt):

```sh
python -B -m community.contribution_resume --case-dir CASE --drafts PRIVATE_DRAFTS
```

It reads saved typed input (`community-draft/contribution.json` or `--input PATH`), validates local delivery, fetches the official catalog, and writes a digest-bound preview—without editing/rerunning the case, asking consent, calling intake, or uploading case data.

| Result | Meaning & next step |
|---|---|
| `setup_required` | Local tool or inputs not ready. |
| `catalog_unavailable` | Service/cache validation blocker (not a request for a manual archive). |
| `preview_ready` (`consent: "recorded" \| "awaiting_consent"`) | Verified preview (not approval); present exact draft and submit via normal consent-aware tool with the same `--drafts` dir when authorized. |
| `preview_invalid` / `scan_findings` | Fix schema errors or redact flagged private identifiers, then re-run preview. |
| `invalid_case` / `not_applicable` | Local case not complete or not at `community_contribution` stage. |
| `local_only` | Local-only decision recorded; stays local without sending. |
| `already_received` | Reuses an existing bound receipt. |
| `receipt_unverified` | Requires reconciliation; **never** trigger a second send. |

A local-only decision always stays local.
