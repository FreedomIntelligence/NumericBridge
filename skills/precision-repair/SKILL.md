---
name: precision-repair
description: Diagnose reproducible failures of supported native paths and numerical defects; verify fixes on the original workload.
---

# Precision repair

Run tools from this skill directory. Each tool's `--help` gives its interface. Load only the stage reference needed for your current phase to keep context lean:

<phase_routing>

| Phase | Playbook | Primary tools |
|---|---|---|
| 1. Triage, boundary localization & causal replay | [stage-localize.md](references/stage-localize.md) | [triage](scripts/triage.py), [localize](scripts/localize.py), [replay](scripts/replay.py), [diagnosis_state](scripts/diagnosis_state.py), [diagnostic_round](scripts/diagnostic_round.py), [operator_verdict](scripts/operator_verdict.py) |
| 2. Operator optimization handoff | [operator-optimize](../operator-optimize/SKILL.md) | [operator_verdict](scripts/operator_verdict.py), [kernel_check](../operator-optimize/scripts/kernel_check.py), [operator_optimization](../precision-compare/scripts/operator_optimization.py), optional [cannbot_handoff](../operator-optimize/scripts/cannbot_handoff.py) |
| 3. Patch, focused regression & original-workload verification | [stage-patch-verify.md](references/stage-patch-verify.md) | [replay](scripts/replay.py), [focused_verify](../precision-compare/scripts/focused_verify.py), [upstream_status](../precision-compare/scripts/upstream_status.py), [pr_draft](../precision-compare/scripts/pr_draft.py) |
| 4. Contribution decisions & audit | [stage-decisions.md](references/stage-decisions.md) | [diagnosis_state](scripts/diagnosis_state.py), [upstream-pr-format](references/upstream-pr-format.md) |

</phase_routing>

<guardrails>

- **Compact logs**: Pipe verbose tests (`pytest`, training, or NPU logs) through `python -B -m tools.summarize_log --save-raw <path>.log` from the repo root (or `python -B ../precision-compare/scripts/tools/summarize_log.py --save-raw <path>.log` in an installed skill) so full logs stay on disk while stdout stays compact.
- **Acceptance integrity**: A focused red/green pass never changes original acceptance—verify fixes on the original workload under the frozen criterion.
- **Upstream boundary**: Draft PRs strictly against real maintained upstream branches and submit only to NumericBridge intake; never open upstream PRs directly from the workflow.

</guardrails>

## Diagnose

Run triage on existing evidence and initialize `diagnosis.json` (for a native failure, omit `--acceptance` in `triage.py` and pass `--report`, then pass `--native-failure TRIGGER.json` to `diagnosis_state.py init`):

```sh
python scripts/triage.py --acceptance acceptance.json --report scores.json [--community search.json] --output triage.json
python scripts/diagnosis_state.py init --state diagnosis.json --acceptance acceptance.json --triage triage.json
python scripts/diagnosis_state.py next --state diagnosis.json
python scripts/diagnosis_state.py record --state diagnosis.json --hypothesis H1 --label LABEL --finding TEXT --evidence PATH
```

Follow [stage-localize.md](references/stage-localize.md) for comparability checks, boundary narrowing, cross-replay attribution, hypothesis labels, and [diagnostic-round](references/diagnostic-round.md) budgeting. `diagnosis_state.py render --state diagnosis.json --output issues.md` writes `issues.md`.

## Hand off to optimization

For each localized operator judged with `operator_verdict.py`, write `result/optimize/<operator>/handoff.json` in the [handoff format](../operator-optimize/references/handoff.md) and route it by the reading: outside the bound requires [operator optimization](../operator-optimize/SKILL.md); within the bound enters it only when `operator_optimize.enabled`. Include the slow fix when one exists and the operator's end-to-end contribution with only that operator changed. Keep diagnosing the remaining difference meanwhile.

## Patch and verify

Follow [stage-patch-verify.md](references/stage-patch-verify.md) to evaluate the lowest-cost fix (setting, upgrade or minimal patch), record paired before/after `focused-verification` JSON evidence via [focused_verify.py](../precision-compare/scripts/focused_verify.py), verify acceptance on the original workload, and check upstream branch eligibility via [upstream_status.py](../precision-compare/scripts/upstream_status.py) and [pr_draft.py](../precision-compare/scripts/pr_draft.py).

## Declare contribution decisions

<completion_gate>

Before local delivery, record a conclusion (`conclude`), give every confirmed or blocked hypothesis one decision (`--draft` must be a non-empty file path, not a directory), and pass `diagnosis_state.py audit`:

```sh
python scripts/diagnosis_state.py conclude --state diagnosis.json \
  --classification supported_defect --summary "Confirmed root cause and fix scope"
python scripts/diagnosis_state.py decide --state diagnosis.json --hypothesis H3 \
  --ownership library_defect --decision pr_draft_main --reason still_present \
  --repository OWNER/REPO --target-branch main --upstream-main present \
  --upstream-release present --upstream-pinned present --draft result/upstream/H3/pr-draft.json \
  --check-item applies_cleanly=pass --check-item repo_style_test=pass \
  --check-item native_on_target=fail --check-item performance=na --check-item template_body=pass
python scripts/diagnosis_state.py audit --state diagnosis.json --case-dir .
python scripts/diagnosis_state.py decisions --state diagnosis.json --case-dir . --output result/contribution-decisions.json
```

Read [stage-decisions.md](references/stage-decisions.md) for ownership definitions, upstream-state routing (`pr_draft_main`, `record_only` / `fixed_upstream`, `backport_draft`), numerical-policy rules, and audit checks.

</completion_gate>
