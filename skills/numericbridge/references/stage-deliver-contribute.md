# Stage playbook: Local Delivery and Community Contribution

Load this playbook when entering `delivery` or `community_contribution`.

## Local delivery

Methods: [checkpoint validator](../../precision-compare/scripts/case_state.py), [contribution decisions](../../precision-repair/SKILL.md#declare-contribution-decisions).

- Reconcile all jobs and evidence against `request.json`. Keep `in_progress` while required work can still run or jobs remain active.
- If diagnosis was entered, record a conclusion (`diagnosis_state.py conclude --state diagnosis.json --classification CLASS --summary TEXT`), pass `diagnosis_state.py audit --state diagnosis.json --case-dir .`, and export `diagnosis_state.py decisions --state diagnosis.json --case-dir . --output result/contribution-decisions.json` (linked in `delivery_summary.delivery.contribution_decisions` when `contribution_decisions=required_on_diagnosis`). If no diagnosis was entered, report `N/A` and do not create an empty diagnosis.
- Delivery outcomes:
  - `pass` or `gap` after numerical failure: `acceptance_restored` (changed) or `acceptance_retested` (unchanged when `restore_original_acceptance`).
  - Other `pass` or `gap`: `acceptance_passed`.
  - `fail` with explicit standalone `measure_only` (no `completion_goal`): `bounded_attribution` without claiming a cause.
  - `fail` with standalone diagnostic scope complete (no `completion_goal`): `bounded_attribution` with audited `diagnosis.json` linked in `delivery_summary.delivery.diagnosis_evidence` and `delivery.evidence`.
  - Reproduced native failure without numerical acceptance: record `original.native_failure` and `verdict: not_run`.
  - Required work blocked and jobs settled: deliver `partial` with `open_items`, `resume_when`, tested evidence, exact blocker, and smallest grant needed to resume (do not submit).
- Write the local report (versions, coverage, criterion, verdict, blockers, focused results, paired metrics, linked evidence, optional work, and `incomplete_drafts`). Validate `case-state.json` against `request.json` via `case_state.py check --state case-state.json --request request.json`.
- Route: if local result is complete and community submission was requested (including upfront `auto_submit_sanitized` from Quick Start `<authorizations>`), route to `community_contribution`; if `local_only` or declined, deliver locally (`done`, `next_action=null`).

## Community contribution

Methods: [submission guide](../../precision-compare/references/community-records.md), [privacy scan](../../precision-compare/scripts/anonymize_scan.py), [PR format](../../precision-repair/references/upstream-pr-format.md).

- Validate local completion against the confirmed request first. An unresolved required diagnosis or repair is `partial` and ineligible regardless of consent or prior receipt.
- **Hard boundary**: Submit **only** to NumericBridge intake. Never open or update upstream PRs/MRs, fork publicly, or push; runners hold no upstream write credentials (maintainers file upstream PRs).
- If declined or nothing shareable, keep local and do not ask again.
- Check `community_contribution_capabilities` (public accepts anonymous drafts; named credit requires authenticated intake) and `check_contribution_catalog` (official catalog resolved by the local contribution tool; never use a search index or stale workspace).
- Call `inspect_upstream_pr_template({target})` before any `patch_candidate`, then call `prepare_contribution`:
  - Run privacy scan (`anonymize_scan.py`). Review public and maintainer-only contents.
  - Set `execution_mode` (`stock`, `patched`, or `operator_policy`) and supply structured baseline `fail`/`noise_limited` (with `summary` + ≥1 measured baseline metric) or `not_run` (with `summary`) whenever `execution_mode != stock`.
  - Every confirmed-defect issue requires a matching `patch_candidate` (rendered with `unverified_default` slots and the single-line plain-Markdown NumericBridge footer when no trusted local clone is configured in `--upstream-registry`) or an explicit `contribution_decision` (`fixed_upstream` with `fixed_in` + `reason`, or `record_only` with `reason` — including cross-hardware supporting evidence referencing an already-open upstream PR via `existing_pr` + optional `existing_case`, without duplicating the PR draft).
  - Target only the official upstream library repository and a real maintained branch (never `FreedomIntelligence/NumericBridge`, its admin/site repos, a personal fork, a version tag, or an invented backport branch; case-local operator policies belong in the evaluation record, not a PR draft).
- Save `community_draft_sha256` for the current preview; after edits, prepare and review a new draft.
- Legacy catalog blocker or local MCP not mounted (when `case-state.json` is already at `stage: "community_contribution"` with a saved typed input at `community-draft/contribution.json` or `--input PATH`): run `python -B -m community.contribution_resume --case-dir CASE --drafts PRIVATE_DRAFTS` to build a local preview (`sent: false`, distinguishing `setup_required`, `catalog_unavailable`, and `status="preview_ready"` with `consent="recorded"|"awaiting_consent"`; never reconstruct a send from an unverified receipt or repeat evaluation). To transmit a reviewed preview from a terminal without MCP, use `python -B -m community.submit_reviewed`.
- On `catalog_unavailable`, preserve local result and sanitized draft source, record blocker and resume action, and retry preparation on resume without rerunning evaluation.
- Send via `submit_community` with reviewed draft ID, SHA, and `consent_record` (when the user granted upfront `auto_submit_sanitized` in Quick Start `<authorizations>` and `anonymize_scan.py` reports zero unredacted secrets, record that upfront authorization + configured `attribution` (`github`/`nickname`/`anonymous`) in `consent_record` and submit directly to NumericBridge intake without pausing for a second confirmation; otherwise require explicit user confirmation on the exact preview). If declined/cancelled, keep local. On uncertain send, retry only the same reviewed draft with unchanged consent.
- Record `delivery_summary.community` (`receipt_binding` + `review_state`) when received, or `delivery_summary.community_local_only` (`draft_sha256` + `reason`) when resolved locally. Claim public visibility only after a deployed index match. Set `done` and `next_action=null`.
