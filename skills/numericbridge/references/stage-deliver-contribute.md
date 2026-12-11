# Stage playbook: Local Delivery and Community Contribution

Load this playbook when entering `delivery` or `community_contribution`.

## Local delivery

Methods: [checkpoint validator](../../precision-compare/scripts/case_state.py), [contribution decisions](../../precision-repair/SKILL.md#declare-contribution-decisions).

- Reconcile all jobs and evidence against `request.json`. Keep `in_progress` while required work can still run or jobs remain active.
- If diagnosis was entered, run `diagnosis_state.py audit` and write `result/contribution-decisions.json` (linked in `delivery_summary.delivery.contribution_decisions` when `contribution_decisions=required_on_diagnosis`). If no diagnosis was entered, report `N/A` and do not create an empty diagnosis.
- Delivery outcomes:
  - `pass` or `gap` after numerical failure: `acceptance_restored` (changed) or `acceptance_retested` (unchanged when `restore_original_acceptance`).
  - Other `pass` or `gap`: `acceptance_passed`.
  - `fail` with explicit standalone `measure_only` (no `completion_goal`): `bounded_attribution` without claiming a cause.
  - `fail` with standalone diagnostic scope complete (no `completion_goal`): `bounded_attribution` with audited `diagnosis.json` linked in `delivery_summary.delivery.diagnosis_evidence` and `delivery.evidence`.
  - Reproduced native failure without numerical acceptance: record `original.native_failure` and `verdict: not_run`.
  - Required work blocked and jobs settled: deliver `partial` with `open_items`, `resume_when`, tested evidence, exact blocker, and smallest grant needed to resume (do not submit).
- Write the local report (versions, coverage, criterion, verdict, blockers, focused results, paired metrics, linked evidence, optional work, and `incomplete_drafts`). Validate `case-state.json` against `request.json` via `case_state.py check`.
- Route: if local result is complete and community review was explicitly requested (or exact draft already authorized), route to `community_contribution`; otherwise deliver locally (`done`, `next_action=null`).

## Community contribution

Methods: [submission guide](../../precision-compare/references/community-records.md), [privacy scan](../../precision-compare/scripts/anonymize_scan.py), [PR format](../../precision-repair/references/upstream-pr-format.md).

- Validate local completion against the confirmed request first. An unresolved required diagnosis or repair is `partial` and ineligible regardless of consent or prior receipt.
- **Hard boundary**: Submit **only** to NumericBridge intake. Never open or update upstream PRs/MRs, fork publicly, or push; runners hold no upstream write credentials (maintainers file upstream PRs).
- If declined or nothing shareable, keep local and do not ask again.
- Check `community_contribution_capabilities` (public accepts anonymous drafts; named credit requires authenticated intake) and `check_contribution_catalog` (official catalog resolved by the local contribution tool; never use a search index or stale workspace).
- Call `prepare_contribution`:
  - Run privacy scan (`anonymize_scan.py`). Review public and maintainer-only contents.
  - Set `execution_mode` (`stock`, `patched`, or `operator_policy`) and supply structured baseline `fail`/`not_run` data whenever `execution_mode != stock`.
  - Every confirmed-defect issue requires a matching `patch_candidate` (rendered with `unverified_default` slots and unified NumericBridge Community footer when no local upstream Git clone exists) or an explicit `contribution_decision` (`fixed_upstream` with `fixed_in`, or `record_only` with reason).
  - Target only the official upstream library repository and a real maintained branch (never `FreedomIntelligence/NumericBridge`, its admin/site repos, a personal fork, a version tag, or an invented backport branch; case-local operator policies and new public API / Config-switch workarounds default to `record_only` in the evaluation record/case library rather than an unsolicited upstream PR draft). Maintainers follow the tiered Issue-first filing policy in `upstream-pr-format.md`.
- Save `community_draft_sha256` for the current preview; after edits, prepare and review a new draft.
- Legacy catalog blocker or local MCP not mounted: run `python -B -m community.contribution_resume --case-dir CASE --drafts PRIVATE_DRAFTS` (distinguish `setup_required`, `catalog_unavailable`, and `preview_ready`/`awaiting_consent`; never reconstruct a send from an unverified receipt or repeat evaluation).
- On `catalog_unavailable`, preserve local result and sanitized draft source, record blocker and resume action, and retry preparation on resume without rerunning evaluation.
- Send via `submit_community` with reviewed draft ID, SHA, and `consent_record` (or single client confirmation). If declined/cancelled, keep local. On uncertain send, retry only the same reviewed draft with unchanged consent.
- Record `delivery_summary.community` (`receipt_binding` + `review_state`) when received, or `delivery_summary.community_local_only` (`draft_sha256` + `reason`) when resolved locally. Claim public visibility only after a deployed index match. Set `done` and `next_action=null`.
