# Phase 3: Patch, Focused Regression & Original-Workload Verification

Load this reference once a defect or numerical-policy cause is localized and repair is in scope.

Tools: [intervention effects](../scripts/replay.py),
[focused verification](../../precision-compare/scripts/focused_verify.py),
[acceptance and measured identity](../../precision-compare/references/acceptance.md#repair-completion-evidence),
[interrupted run recovery](../../precision-compare/references/comparison.md#recover-an-interrupted-stage).

```xml
<repair>
  <candidate>Either side can be repaired. Try the lowest-cost applicable known fix, setting, upgrade or patch.</candidate>
  <baseline>Reuse a comparable baseline. Change one thing at a time.</baseline>
  <check when="execution defect">The original failing path must produce its required outputs.</check>
  <check when="semantic defect">Demonstrate that the same regression fails before and passes after.</check>
  <check when="precision change">Use the same operands and an analytic or FP64 reference. Separate improvement from meeting the bound; check the model's reference precision.</check>
  <effect>Report changes to the task metric separately. A wider A/B gap alone does not distinguish exposed errors from a new regression.</effect>
  <control>Attribute effects with a controlled comparison, not the size of the improvement. Record revert controls when available.</control>
  <combine when="interaction could explain the result">Reuse baseline and single-change results. Measure the combined effect and its departure from their sum.</combine>
  <extend when="coverage or regression risk warrants it">Add samples. Measure runtime and memory when relevant.</extend>
  <verify>Require focused checks and independent acceptance on the exact final candidate or combination.</verify>
  <route when="execution restored">Return to comparison. Report execution recovery separately from the first acceptance verdict if none existed.</route>
  <output>Record candidate identity, paired metrics, coverage and both sets of evidence with diagnosis_state.py record. Reuse unaffected captures.</output>
</repair>
```

## Focused-verification record

For a changed final candidate, generate and validate the `focused-verification` JSON automatically from `record_run` receipts via [focused_verify.py](../../precision-compare/scripts/focused_verify.py) (`run` or `from-runs`), put its path in `focused_report` on the checkpoint candidate entry, and include that path in `evidence`:

```json
{"kind":"focused-verification","schema_version":1,"defect_id":"mask-offset",
 "base_sha256":"<base digest>","change_sha256":"<final change digest>",
 "before":{"verdict":"fail","evidence":"evidence/focused-before.log"},
 "after":{"verdict":"pass","evidence":"evidence/focused-after.log"}}
```

Use `request.defect_id` for a specified defect. Keep the distinct execution
artifacts and a separate original-workload acceptance report.

## Upstream draft precheck

Draft tools: [upstream status policy](../../numericbridge/references/stage-diagnose-repair.md#upstream-status-check-on-confirmed-library-defect),
[upstream PR format](upstream-pr-format.md),
[upstream_status.py](../../precision-compare/scripts/upstream_status.py),
[pr_draft.py](../../precision-compare/scripts/pr_draft.py).

```xml
<draft_precheck>
  <refs>Check merged code on main, latest release and the pinned ref. Target only the official upstream repository (never FreedomIntelligence/NumericBridge or a personal fork) and a real maintained upstream branch (never invent a branch name like community-0.7.5-backport; keep backports for unmaintained releases in NumericBridge records only).</refs>
  <template>Follow references/upstream-pr-format.md. Use pr_draft.py inspect --repo CLONE --ref TARGET_COMMIT [--repository OWNER/REPO] to check the target template and contribution guide, including DCO, title prefix, style/lint rules and required checklist items. Public upstream PRs follow the official template when present or the unified Problem / Change / Validation layout (with Before/After table, Scope/non-goals, and exact test command, without internal diff SHA-256 metadata), include a minimal regression test whenever feasible, and end with the single-line plain-Markdown NumericBridge footer (no badges or images).</template>
  <fallback when="no template">In the NumericBridge inbox draft, use Problem / Change / Validation / Patch with the single-line plain-Markdown NumericBridge footer and record fallback_used: true for maintainer review.</fallback>
</draft_precheck>
```
