# Phase 1: Triage, Localization & Causal Replay

Load this reference during diagnosis before running probes or editing code.

## Core sequence

1. **Check comparability.** Verify inputs, state, effective settings and readout
   coordinates. For a native fault, record the tested revision, failing command
   and earliest failing operation. Test exact or related community cases against
   this workload before reusing their fixes.
2. **Narrow the boundary.** Use existing captures to find the nearest upstream
   agreement, first observed difference and later error growth. Prefer offline
   checks; sample [internal boundaries](../../precision-compare/references/layerwise.md)
   only if that can distinguish plausible causes. Reuse a valid same-side repeat.
3. **Test the cause.** Reproduce each side's own result, then replay both with
   the same captured operands and state (including incoming gradients).
   [Cross-replay](../examples/causal-replay.md) on the other side's inputs when it
   can change the result. Attribute with an invariant, analytic result or FP64
   recomputation from those operands (`operator_verdict.py`).

| Replay result | Next check |
| --- | --- |
| A native self-replay fails | Check capture, state and dispatch before attributing a cause. |
| A difference persists with matched inputs | Narrow to a child operation; compare with the intended algorithm, an invariant or an independent reference. |
| The difference falls within expected variation with matched inputs | Trace back to the differing inputs. If amplification matters, hold the implementation fixed and vary only the suspect input. |
| A single change improves the local check | Check its effect on the original task endpoint. If that endpoint does not improve, keep the local finding and revisit the remaining candidates. |

An operation can introduce and amplify error at the same time. Keep injected
state and diagnostic constraints out of original workload verification. Use
the task's existing metrics and comparable observations.

```xml
<diagnosis_handoff>
  <output>In issues.md, record the discrepancy, coordinates, coverage, gaps and checked boundaries.</output>
  <probe>Record hypothesis, one-factor control, finding and next check. Cite evidence, revision and code when known.</probe>
  <classify>Use exact diagnosis_state.py conclude classes: setup_capture | unsupported | expected_policy | inherent_difference | supported_defect | unresolved.</classify>
  <continue>Stage localization is a checkpoint unless the scope ends there. Reuse the case and run the smallest check that separates the remaining explanations.</continue>
  <blocked>Once no check or pending result can help within the grant, record the narrowest proven interval, ruled-out causes, blocker and next check.</blocked>
  <repair when="supported defect and repair in scope">Hand off a candidate patch and focused regression.</repair>
</diagnosis_handoff>
```

For broad differences, rank a small paired boundary capture with `localize.py`
and narrow only the relevant intervals. Recompute scaling, loss or updates from
captured operands before launching another native run. Use same-hardware stack
controls only when changing the stack can distinguish a hypothesis. A failed
control shows stack sensitivity; it does not rule out a hardware contribution.

## Hypothesis labels

| Label | Meaning | Next check |
|---|---|---|
| `config_mismatch` / `config_corrected` | Inputs, state or settings differ (or mismatch fixed on rerun) | Correct setup, rerun comparison; record `config_corrected` after rerun |
| `replay_invalid` | Self-replay does not reproduce the capture | Check capture, state restoration, dispatch |
| `local_source_candidate` | Difference persists on matched inputs | Narrow to a child op; compare with reference or invariant |
| `propagation_candidate` | Matched-input difference is within noise | Trace the differing input upstream |
| `amplification_supported` | Output difference grows faster than the input difference | Perturb along the real input difference; check upstream source too |
| `local_source_confirmed` | Child op deviates from reference or invariant | Intervention test |
| `primary_cause_confirmed` / `secondary_factor_confirmed` | Controlled evidence ties a cause to the original failure | Repair; keep any unexplained part open |
| `not_reproduced` / `ruled_out` | Trigger absent or hypothesis disproved (status `ruled_out`) | Move to next candidate |
| `unresolved` | No actionable check left (status `blocked`) | Record `--blocker access\|budget\|no_actionable_check`; deliver with blocker and next check |

## Round budgeting & stopping rules

A local improvement does not establish original-task acceptance.

For multi-check or resumed cases, reconcile the
[diagnostic round ledger](diagnostic-round.md) before allocating more
native resources. `diagnosis_state.py next` routes hypotheses; it does not prove
acceptance or account for remaining accelerator time. Use only usable probe
results for attribution. To investigate the probe itself, wait for its terminal
result with `after`; that follow-up is diagnostic-only.

- `recompare`: correct the active setup or capture mismatch and rerun a comparable
  comparison. Record `--label config_corrected --evidence RERUN` on that hypothesis
  once the rerun demonstrates the correction, even if the discrepancy persists.
- `check` / `refine`: continue a discriminating check within the grant. Keep any
  `confirmed_primary` findings while investigating the remaining difference.
- `repair`: hand off the confirmed cause only if repair is authorized. This is
  not a pass or an instruction to exceed limits.
- `stop`: no further diagnosis is proposed. If acceptance has not been restored,
  deliver the proved boundary, its limits and the condition that would reopen it.

**Stopping, blocking, and conclusion rules:**
- **No blind retries**: Do not retry ruled-out or inconclusive checks without a material change in inputs, runtime, coverage, or method.
- **Explicit blockers**: Record a hypothesis as blocked only with `--blocker access|budget|no_actionable_check` (`next` keeps returning a blocked hypothesis without one; a finding that names a next check is not `no_actionable_check`).
- **Side-branch errors**: An execution error in an optional/diagnostic branch (crash, out-of-range index, ignored setting) opens its own hypothesis with a minimal reproducer instead of skipping the branch; harmless setup/adapter mistakes go in the case log.
- **Mandatory conclusion before audit**: Run `diagnosis_state.py conclude --state diagnosis.json --classification CLASS --summary TEXT` with `CLASS` in `setup_capture | unsupported | expected_policy | inherent_difference | supported_defect | unresolved` (an in-bound operator alone does not establish `inherent_difference`—explain the failure with evidence or keep `unresolved`).
- **Render report**: Run `diagnosis_state.py render --state diagnosis.json --output issues.md` to write `issues.md` with checked boundaries, ruled-out explanations, and evidence.
