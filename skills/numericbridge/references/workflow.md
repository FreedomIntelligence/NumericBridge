# NumericBridge workflow

## Stages and handoffs

Read only the stage playbook needed for your current stage to minimize context and token overhead:

- **Request, Lookup, Environment, Comparison**: [stage-setup-compare.md](stage-setup-compare.md)
- **Diagnosis, Repair, Operator Optimization**: [stage-diagnose-repair.md](stage-diagnose-repair.md)
- **Delivery, Community Contribution**: [stage-deliver-contribute.md](stage-deliver-contribute.md)

Core tools: `tools/bootstrap_case.py`, `tools/recipe_lookup.py`, `tools/cpu_reference.py`, `tools/check_env_parity.py`, `tools/summarize_log.py`, [workflow plan](../../precision-compare/references/comparison.md#shared-tasks), [durable execution](../../precision-compare/references/automation.md), [checkpoint](../../precision-compare/scripts/case_state.py), [upstream status](../../precision-compare/scripts/upstream_status.py).

```xml
<workflow_rules>
  <plan>Bootstrap with python -B -m tools.bootstrap_case or workflow.py init. Run independent A/B sides concurrently (--jobs 2) and reuse verified stages.</plan>
  <tokens>Pass --output FILE to CLI tools that support it (1-line stdout summary) and pipe verbose test/training logs through python -B -m tools.summarize_log --save-raw LOG. Load only the current stage playbook; compact context when switching major phases.</tokens>
  <scope>Keep standard A/B cases open until the supported original workload produces pass or gap under the fixed criterion. Reuse authorized resources across stages; track every job to terminal status.</scope>
  <checkpoint file="case-state.json">Save on stage change, job launch/exit, new evidence, and before reply. Validate with case_state.py check --state case-state.json --request request.json. Never weaken the confirmed goal.</checkpoint>
  <resume>Validate checkpoint first, reconcile jobs, reuse evidence, and load only the current stage playbook. Ask the user only for a missing decision or grant; stop when validated done.</resume>
</workflow_rules>
```

## Request

Method: [request confirmation](request.md) · Playbook: [stage-setup-compare.md](stage-setup-compare.md).

```xml
<stage id="request">
  <action>Confirm only missing scope or permission. Run python -B -m tools.bootstrap_case (or write request.json, run case_state.py template, and run workflow.py init) to create request.json, case-state.json, and plan.json.</action>
  <route to="community_lookup"/>
</stage>
```

## Route community results

```xml
<stage id="community_lookup">
  <action tool="search_community" endpoint="https://numericbridge.com/mcp"/>
  <output file="community-search.json">Canonical kind="community-search" document recorded in case-state.json. Check python -B -m tools.recipe_lookup for standard hardware x task x framework collection recipes.</output>
  <route to="environment"/>
</stage>
```

## Prepare the environment

Methods: [framework adaptation](../../framework-adapt/SKILL.md) · Playbook: [stage-setup-compare.md](stage-setup-compare.md).

```xml
<stage id="environment">
  <action>Prepare sides in parallel (--jobs 2) in isolated case dirs. Write strict environment_receipt.py --include-source-state per side, plus a side parity JSON (framework, torch, libraries, source_state, checkpoint_sha256) for python -B -m tools.check_env_parity before capture.</action>
  <check when="single-side accelerator vs CPU">Run python -B -m tools.cpu_reference plan first; do not port accelerator-only serving engines (vLLM, vLLM-Ascend, SGLang, TRT-LLM, MindIE-LLM) to CPU.</check>
  <route to="comparison"/>
</stage>
```

## Run the comparison

Methods: [capture](../../precision-compare/SKILL.md#collect), [acceptance](../../precision-compare/references/acceptance.md) · Playbook: [stage-setup-compare.md](stage-setup-compare.md).

```xml
<stage id="comparison">
  <action>Run independent A/B captures concurrently (--jobs 2) using built-in adapters when applicable. Judge with acceptance.py (--profile nb-default-v1 or nb-diffusion-v1, --sides A B, --dtype DTYPE, --execution-mode, --exact-report, --noise-for, --tested-identity, --output acceptance.json).</action>
  <route when="pass or gap on unchanged original workload with no named defect" to="delivery"/>
  <route when="pass or gap on candidate or named defect" to="repair"/>
  <route when="fail with explicit standalone measure_only (no completion_goal)" to="delivery"/>
  <route when="fail otherwise" to="diagnosis"/>
  <route when="noise_limited">Stabilize nondeterminism and recompare.</route>
  <route when="incomplete">Recover missing coverage and recompare.</route>
</stage>
```

## Diagnose a difference

Methods: [triage](../../precision-repair/SKILL.md#diagnose) · Playbook: [stage-diagnose-repair.md](stage-diagnose-repair.md).

```xml
<stage id="diagnosis">
  <action>Follow stage-diagnose-repair.md. Screen coarse block boundaries (capture_boundaries.py + localize.py) before fine-grained child dumps. Check upstream_status.py on confirmed library defects and record diagnosis.json.</action>
  <route when="recompare" to="comparison"/>
  <route when="repair" to="repair"/>
  <route when="localized operator via operator_verdict.py" to="operator_optimization"/>
  <route when="stop" to="delivery"/>
</stage>
```

## Repair and verify

Methods: [repair](../../precision-repair/SKILL.md#patch-and-verify) · Playbook: [stage-diagnose-repair.md](stage-diagnose-repair.md).

```xml
<stage id="repair">
  <action>Follow stage-diagnose-repair.md. Verify smallest focused fix with focused_verify.py, then re-verify on the frozen original workload and criterion before delivery.</action>
  <route when="candidate ready" to="comparison"/>
  <route when="completion gate passed (pass or gap on exact final change)" to="delivery"/>
  <route when="retest fails with untried check" to="diagnosis"/>
  <route when="blocked" to="delivery"/>
</stage>
```

## Precision optimization

Methods: [operator optimization](../../operator-optimize/SKILL.md) · Playbook: [stage-diagnose-repair.md](stage-diagnose-repair.md).

```xml
<stage id="operator_optimization">
  <action>Follow stage-diagnose-repair.md. Score variants against FP64 with kernel_check.py (optionally delegating Ascend kernels to cannbot via cannbot_handoff.py) and package with operator_optimization.py.</action>
  <route when="kept variant ready for original-workload verification" to="comparison"/>
  <route when="unexplained failure remains" to="diagnosis"/>
  <route when="round complete or optional" to="delivery"/>
</stage>
```

## Local delivery

Methods: [checkpoint validator](../../precision-compare/scripts/case_state.py) · Playbook: [stage-deliver-contribute.md](stage-deliver-contribute.md).

```xml
<stage id="delivery">
  <action>Follow stage-deliver-contribute.md. Reconcile jobs, run diagnosis_state.py conclude + audit + decisions when diagnosis entered, write local report, and validate case-state.json against request.json.</action>
  <route when="complete and (community review requested or share consent recorded)" to="community_contribution"/>
  <route when="complete and local only">Set done and next_action=null.</route>
</stage>
```

## Community contribution

Methods: [submission guide](../../precision-compare/references/community-records.md) · Playbook: [stage-deliver-contribute.md](stage-deliver-contribute.md).

```xml
<stage id="community_contribution">
  <action>Follow stage-deliver-contribute.md. Validate local completion, run anonymize_scan.py, call inspect_upstream_pr_template before patches, prepare_contribution (with patch_candidate targeting only official upstream repo + real branch, or explicit contribution_decision), obtain consent, and submit only to NumericBridge intake.</action>
  <route when="received or resolved locally">Set done and next_action=null.</route>
</stage>
```
