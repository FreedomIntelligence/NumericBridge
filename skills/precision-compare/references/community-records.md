# Community submission guide

Archive **measurements**, never raw outputs. Follow [the contribution workflow](../../numericbridge/references/workflow.md#community-contribution) for consent and delivery; check the MCP schema for exact field definitions.

## Record the result

| Record type | Required content |
|---|---|
| **Evaluation** (including PASS) | Model revision, workload, concise platform hardware names (put SKU/memory/PCI IDs in `settings`), library versions/settings, `execution_mode` (`stock`, `patched`, or `operator_policy`), structured `baseline` (`fail`/`noise_limited` with `summary` + metrics, or `not_run` with `summary`) whenever `execution_mode != "stock"`, summary metrics + units, actual/expected coverage, criterion, and verdict. No defect → submit evaluation alone. |
| **Issue** | Measured setup, trigger, expected/observed behavior, and classification. Every `confirmed-defect` requires either a matching `patch_candidate` or an explicit `contribution_decision` (`fixed_upstream` + `fixed_in` + `reason`, or `record_only` + `reason`). |
| **Patch** | Official upstream library/framework repo and real maintained branch (**never** `FreedomIntelligence/NumericBridge`, `NumericBridge-admin`, `NumericBridge-site`, a personal fork, a Git version tag, or an invented backport branch; case-local `operator_policy` workarounds belong in the evaluation record, not a PR draft) + at least one measured `{id, before, after, unit}` pair under the identical workload, config, and metric definition (e.g., numerical error, failed runs, or completion rate). |

**Patch evidence rules:**
- Include a focused red/green result, coverage, exact tested base, diff digest, and scope label (`operator`, `component`, or `end-to-end`).
- **Precision metrics required**: For numerical/precision defects, state the real workload/model/hardware in `observed` (never `H20Z`; use `NVIDIA H200`) and pair the measured numerical error (`relative-l2`, `rmse`, `max-abs-error`, `nll-error`, `nonfinite-count`, etc.) in `verification.metrics` alongside any test-pass metric—never collapse a precision bug to only a binary test count.
- **A focused pass never changes original acceptance.**
- Include a minimal public reproducer or public evidence link. Keep raw logits, tensors, private inputs, full logs, and environment receipts local.

## Prepare and inspect

1. For patches, inspect the upstream template first via `inspect_upstream_pr_template({target})`:
   - Trusted local upstream clone configured in `--upstream-registry` → map its `slots` via `template_slots` and leave unrun checks pending.
   - No local clone configured → `prepare_contribution` renders an `unverified_default` 4-section PR draft for maintainer review.
2. Build catalog records with `prepare_contribution`.
3. Visibility split: only maintainers receive the diff and PR draft (`preview.review_evidence`); only `preview.additions` is eligible for publication.

## Operator variants

- Keep standalone [operator optimization](../../operator-optimize/SKILL.md) rounds local.
- [operator_optimization.py](../scripts/operator_optimization.py) classifies rounds as `handoff_open` (missing evidence + next action) vs. `round_delivered` (complete measurements, including measured failures).
- Typed intake accepts an eligible evaluation, issue, or tested patch—never a standalone operator round. Share only approved evidence for that contribution.

## Local preview

Without MCP, keep the anonymized draft local.

[Unified upstream PR format](../../precision-repair/references/upstream-pr-format.md) · [Submission schema and operator setup](https://github.com/FreedomIntelligence/NumericBridge/blob/main/community/README.md#typed-contribution-input)
