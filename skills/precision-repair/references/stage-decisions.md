# Stage 3: Contribution Decisions & Audit

Load this reference before final delivery to assign ownership, upstream decisions, and pass `diagnosis_state.py audit`.

## Audit gate rules

`diagnosis_state.py audit` rejects closing an upstream `library_defect` (`still_present` or `upstream.main=present`) as `record_only`/`no_action` and requires `--operator-verdict` for confirmed `numerical_policy` decisions. Pass `--case-dir` to verify draft, verdict and evidence files exist on disk.

## Ownership & decision matrix

- **Ownership** names who changes the code: `library_defect`, `numerical_policy`,
  `environment` (a launch, dependency or host hazard that does not reproduce in a
  clean documented environment), `adapter` (the case's own integration) or
  `unlocalized`. `environment` needs that clean-environment evidence or the
  recorded image name and digest; without either, use `unlocalized`.
- **Decision** follows the upstream state:
  - Present on `main` → `pr_draft_main`.
  - Fixed on `main` but present on the pinned ref → **default to `record_only`
    (`reason=fixed_upstream_no_target`) with `fixed_in`/`fixed_commit`** (and
    `contribution_decision={"decision": "fixed_upstream", "fixed_in": "..."}` in
    typed intake, with no upstream PR draft).
  - Use `backport_draft` **only** when an active maintained upstream release
    branch (`ref_kind="branch"`, `pr_target_eligible=true` in
    `upstream_status.py` — never a version tag such as `v0.15.0`, an invented
    name such as `community-0.7.5-backport`, or a frozen historical branch) is
    confirmed AND an explicit `--upgrade-blocker` is recorded.
  - Environment, adapter or matching-reference results → `record_only`;
    nothing to share → `no_action`.
- **Numerical policy** is decided by the reference first: when the model's
  reference implementation keeps higher precision than the library and the patch
  moves the operator closer to FP64, the decision is a draft with
  `reference_semantics`; the end-to-end change goes into the draft as a
  secondary result and does not veto it. An operator confirmed outside its FP64
  bound gets a draft on that evidence alone; whether the original case passes
  acceptance does not decide it. `benefit_measured` covers a patch closer
  to FP64 without a reference preference. `matches_reference` or
  `no_measured_benefit` (record only) apply only when the reference does not keep
  higher precision.
- Decide each issue from its current evidence and these rules; re-derive a
  decision carried over from an earlier session instead of copying it. Treat
  issues with the same evidence pattern the same way.
- A draft with a failed or missing check is still submitted, marked incomplete
  with that check named.
