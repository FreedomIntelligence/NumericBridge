# Phase 4: Contribution Decisions & Audit

Load this reference before final delivery to assign ownership, upstream decisions, and pass `diagnosis_state.py audit`.

## Audit gate rules

`diagnosis_state.py audit --state diagnosis.json --case-dir .` enforces:
- A recorded conclusion (`diagnosis_state.py conclude --state diagnosis.json --classification CLASS --summary TEXT`) and one decision on every confirmed or blocked hypothesis.
- Rejects closing an upstream `library_defect` (`still_present` or `upstream.main=present`) as `record_only`/`no_action`, **except** when `decision=record_only` + `reason=existing_upstream_pr` cites a canonical `--existing-pr URL` already tracking the same defect (cross-hardware supporting evidence without redrafting a duplicate PR).
- Requires `--repository OWNER/REPO` on `library_defect` and `numerical_policy` decisions, `--operator-verdict` on confirmed `numerical_policy` decisions, and `--fixed-in` / `--fixed-commit` (40-char lowercase SHA-1) on fixed-upstream reasons.
- `--draft` must point to a **non-empty file path** (not a directory); `--case-dir .` verifies draft, verdict, and evidence files exist on disk.

## Ownership & decision matrix

- **Ownership** names who changes the code: `library_defect`, `numerical_policy`,
  `environment` (a launch, dependency or host hazard that does not reproduce in a
  clean documented environment), `adapter` (the case's own integration) or
  `unlocalized`. `environment` needs that clean-environment evidence or the
  recorded image name and digest; without either, use `unlocalized`.
- **Decision** follows the upstream state:
  - Present on `main` and already tracked by an open upstream PR covering the exact same defect (e.g. surfaced in `search_community` `known_defects.upstream_prs`) → still verify the fix on your new hardware pair as supporting cross-hardware evidence, and record `decision=record_only` with `reason=existing_upstream_pr`, `--existing-pr URL` (and optional `--existing-case CASE_ID`) rather than drafting a duplicate PR.
  - Present on `main` and untracked (or distinct root cause / uncovered scope) → `pr_draft_main`.
  - Fixed on `main` but present on the pinned ref → **default to `record_only`
    (`reason=fixed_upstream_no_target`) with `fixed_in`/`fixed_commit`** (and
    `contribution_decision={"decision": "fixed_upstream", "fixed_in": "...", "reason": "..."}` in
    typed intake, with no upstream PR draft).
  - Use `backport_draft` **only** when an active maintained upstream release
    branch (`ref_kind="branch"`, `pr_target_eligible=true` in
    `upstream_status.py` — never a version tag such as `v0.15.0`, an invented
    name such as `community-0.7.5-backport`, or a frozen historical branch) is
    confirmed AND an explicit `--upgrade-blocker` is recorded.
  - Environment, adapter or matching-reference results → `record_only`;
    nothing to share → `no_action`.
- **Numerical policy** (reference semantics first):
  - Reference keeps higher precision than the library + patch moves operator closer to FP64 → draft with `reference_semantics` (end-to-end delta is recorded as secondary evidence and does not veto the draft).
  - Operator confirmed outside its FP64 bound → draft on that evidence alone (independent of original-case acceptance).
  - Closer to FP64 without a reference preference → `benefit_measured`.
  - `matches_reference` or `no_measured_benefit` (`record_only`) apply **only** when the reference does not keep higher precision.
- Decide each issue from its current evidence and these rules; re-derive a
  decision carried over from an earlier session instead of copying it. Treat
  issues with the same evidence pattern the same way.
- A draft with a failed or missing check is still submitted, marked incomplete
  with that check named.
