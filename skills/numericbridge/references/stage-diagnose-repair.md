# Stage playbook: Diagnosis, Repair, and Operator Optimization

Load this playbook only after acceptance fails, a native failure reproduces, or a named defect/localized operator enters optimization.

## Diagnose a difference

Methods: [triage](../../precision-repair/SKILL.md#diagnose), [diagnostic rounds](../../precision-repair/references/diagnostic-round.md), [layerwise](../../precision-compare/references/layerwise.md).

- Reconcile jobs and budget before launching a check. Start from setup/parity (`check_env_parity.py`) and the first observed difference.
- **Narrow layerwise captures hierarchically**: screen coarse block boundaries (`capture_boundaries.py` + `localize.py`) before dumping fine-grained child modules (never dump every layer on the first pass).
- Only valid, decisive results unlock `depends_on`; verify probes against native controls. Record findings, blockers, and hypotheses in `diagnosis.json` and render `issues.md` (`diagnosis_state.py render --state diagnosis.json --output issues.md`, distinguishing workarounds from original-path fixes).
- Route via `diagnosis_state.py next`: `recompare` → `comparison`, `check`/`refine` → cheapest decisive check, `repair` → `repair`, `stop` → `delivery`. Route a localized operator judged with `operator_verdict.py` to `operator_optimization` per the entry gate below.

## Upstream status check (on confirmed library defect)

- Run `upstream_status.py` in a local clone: check merged `main`, latest release, and the pinned ref. Inspect the PR template at the resolved target commit, not at a PR ref.
- **Already tracked by an open upstream PR** (from `search_community` `known_defects.upstream_prs` or verified open upstream PR covering the exact same defect & code path): still reproduce and validate the fix on the new hardware pair as supporting cross-hardware evidence, then record `decision=record_only` with `reason=existing_upstream_pr`, `--existing-pr URL` (and `--existing-case CASE_ID` if linked) instead of drafting a duplicate `upstream_pr_draft`. Draft a new PR only when the root cause, touched code path, or uncovered scope is genuinely distinct.
- **Fixed on `main` but present on pin**: prefer upgrade and default to `decision=record_only` (`reason=fixed_upstream_no_target`) with `contribution_decision={"decision":"fixed_upstream","fixed_in":"...","reason":"..."}`. Only create a `backport_draft` / `PatchCandidate` when `upstream_status.py` confirms an active maintained release branch (`ref_kind="branch"`, `pr_target_eligible=true` — never a version tag like `v0.15.0`, invented `community-*-backport` branch, or frozen historical branch) AND an explicit `upgrade_blocker` prevents upgrading.
- **Present on `main` and untracked**: draft against `main`.

## Repair and verify

Method: [repair and verification](../../precision-repair/SKILL.md#patch-and-verify).

- Verify the smallest focused fix using `focused_verify.py` (`record_run` red/green receipt) and reuse single-change results before testing combinations.
- When `acceptance_restored`: set `delivery.execution_mode` to `patched` (requiring `focused_report`) or `operator_policy` (requiring `delivery.operator_optimization` validated with `operator_optimization.py` against `operator_verdict.py`; note `diagnosis_state.py decide --ownership numerical_policy` also requires `--operator-verdict`). Never close a `library_defect` still present upstream with `record_only`.
- When a candidate is fit for original-workload verification, return to `comparison` under the frozen original workload and criterion (reusing unaffected valid captures). Keep baseline evidence alongside candidate results; separate focused results from original-workload acceptance.
- If retest still fails and an untried in-scope check can change the decision, reopen `diagnosis` without weakening the criterion.
- Completion gate: require `pass` or `gap` on the exact final change, bind `delivery.candidate_id` (plus `base_sha256`, `patch_sha256`/`change_sha256`, `focused_report`, and `original_workload` whenever `completion_goal` is set or restoring via a changed candidate), and validate against `request.json`. If required work is blocked after jobs settle, deliver `partial`.

## Operator optimization

Methods: [operator optimization](../../operator-optimize/SKILL.md), [handoff](../../operator-optimize/references/handoff.md), [backends](../../operator-optimize/references/backends.md), [shareable evidence](../../precision-compare/references/community-records.md#operator-variants).

- Enter only with a localized operator checked against FP64 on captured operands (`operator_verdict.py`):
  - Outside bound → required round (does not grant new resources).
  - Within bound + `operator_optimize.enabled` → optional optimization.
  - Within bound + disabled, or `gap` without a localized operator → skip.
- Try cheap variants (settings, backend switch, upstream version, slow fix) before writing a kernel. On Ascend NPU when `cannbot` is available, optionally delegate kernel generation via `skills/operator-optimize/scripts/cannbot_handoff.py` and verify every candidate with `kernel_check.py` + native end-to-end checks.
- Run independent repeats on all required shapes, score against FP64, pair timing on one host/session, and record native workload results per kept change. Package with `operator_optimization.py` (`handoff_open` if measurements are missing, `round_delivered` when complete). Optional work never delays local delivery or alters original acceptance.
