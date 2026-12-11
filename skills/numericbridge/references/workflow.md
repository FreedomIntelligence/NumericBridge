# NumericBridge workflow

## Stages and handoffs

Tools: [workflow plan](../../precision-compare/references/comparison.md#shared-tasks), [durable execution and minimal exchange](../../precision-compare/references/automation.md), [checkpoint](../../precision-compare/scripts/case_state.py), [upstream status](../../precision-compare/scripts/upstream_status.py).

```xml
<workflow_rules>
  <plan>Use workflow.py init per task. Reuse verified stages and run independent sides in parallel.</plan>
  <handoff>Carry request, plan, workspace, tested identities, job records, evidence, diagnosis, budget and next_action.</handoff>
  <scope>For standard A/B evaluation, keep the case open until the supported original workload produces pass or gap under the fixed acceptance criterion. A failed measurement, a supported attribution, or a focused fix is evidence to continue from, not completion. Only then proceed to eligible contribution.</scope>
  <priority>Use the same authorized resources across stages. Advance independent work while blocked. Do not wait for confirmation when an actionable check, isolated candidate or original-workload verification is already authorized.</priority>
  <jobs>Track each job to terminal status. Record host, ID or PID, and status command.</jobs>
  <failure>Read failure_class and logs. Retry only in scope; record unverified branches and reproducers.</failure>

  <checkpoint file="case-state.json">
    <save at="stage change, job launch or exit, new evidence, before reply"/>
    <require when="in_progress">Set a concrete next_action.</require>
    <validate>Run case_state.py check --state case-state.json --request request.json.</validate>
    <rule>Do not weaken the confirmed goal to close the case.</rule>
  </checkpoint>

  <resume>
    <action>Validate the checkpoint first. Reconcile jobs, reuse evidence, and load only the current method.</action>
    <action when="verified adapters available">Bind the plan and run it. For long authorized remote stages use the bounded controller; record its report and workspace in the checkpoint.</action>
    <rule>A reply ends a turn, not a detached authorized controller. Any authorized caller can resume the same plan and workspace. A legacy PID alone is not an adoptable job; reconcile it separately before enabling any fresh launch.</rule>
    <route when="missing or invalid checkpoint">Recover from verified evidence and job records. Do not start over.</route>
    <route when="in_progress and runnable">Start one turn with the same grant and next_action.</route>
    <route when="job still running">Wait for a signal or bounded check. Do not relaunch or loop on unchanged state.</route>
    <route when="transient access failure">Retry within the grant.</route>
    <route when="user action needed">Set needs_human and name the blocker.</route>
    <route when="needs_human or partial">Wait for the named access or resume condition to change.</route>
    <route when="validated done">Stop.</route>
    <route when="no automatic caller">Leave the checkpoint for manual continuation.</route>
  </resume>

  <delegation>
    <owner>One owner handles both sides through verification. Split only independent cases.</owner>
    <coordinator>Check state on progress or return. Reconcile jobs before replacing an owner.</coordinator>
    <ask>Ask the user only for a missing decision or grant.</ask>
  </delegation>

  <issues>
    <record>Use diagnosis.json for findings affecting execution or results, including setup blockers.</record>
    <render>Generate issues.md. Distinguish workarounds from fixes on the original path.</render>
  </issues>

  <upstream_status when="confirmed library defect or policy difference">
    <check>Use upstream_status.py in a local clone. Check merged main, latest release and the pinned ref.</check>
    <check>Inspect the template at the resolved target commit, not at a PR ref.</check>
    <rule>Open PRs are related work, not merged fixes. Do not change draft scope to avoid them.</rule>
    <route when="fixed on main but present on pin">Prefer upgrade and default to decision=record_only (reason=fixed_upstream_no_target) with contribution_decision={"decision":"fixed_upstream","fixed_in":"..."} rather than an upstream PR draft. Only create a backport_draft / PatchCandidate when upstream_status.py confirms an active maintained release branch (ref_kind="branch", pr_target_eligible=true — never a version tag like v0.15.0, an invented branch like community-*-backport, or a frozen historical branch) AND an explicit upgrade_blocker prevents upgrading.</route>
    <route when="present on main">Draft against main.</route>
    <output>First fixed release, merge commit and upgrade blocker.</output>
  </upstream_status>
</workflow_rules>
```

## Request

Method: [request confirmation](request.md).

```xml
<stage id="request">
  <action>Confirm only missing scope or permission. Reuse the current grant.</action>
  <output file="request.json">Scope, resource limits and open items.</output>
  <checkpoint when="new case">Run case_state.py template --state case-state.json.</checkpoint>
  <route to="community_lookup"/>
</stage>
```

## Route community results

```xml
<stage id="community_lookup">
  <action tool="search_community" endpoint="https://numericbridge.com/mcp"/>
  <input>Public hardware, model, library and task per stack. Add pinned version or model_size when relevant.</input>
  <output file="community-search.json">Canonical kind="community-search" document (identical across MCP search_community and scripts/community_search.py, with retrieval.transport and index_sha256). Record community_lookup in case-state.json and pass to triage.py --community on diagnosis.</output>
  <route when="no match or unavailable" to="environment">Record which. Do not use a fallback.</route>
  <route when="pinned version" to="environment">Keep the pin.</route>
  <route when="unpinned version" to="environment">Try a supported recommendation; verify locally.</route>
  <rule>Past PASS does not transfer. Use prior issues to prioritize checks.</rule>
  <optional when="contribution allowed and local contribution MCP available">Call check_contribution_catalog early. It fetches only official public data. Do not block local evaluation on this check.</optional>
</stage>
```

## Prepare and compare

### Prepare the environment

Methods: [framework adaptation](../../framework-adapt/SKILL.md), [pinned public model download and mirror fallback](../../framework-adapt/references/public-model-download.md).

```xml
<stage id="environment">
  <action>Prepare each side independently. Reuse valid readiness evidence.</action>
  <ownership>Model, workspace and output paths, runtime and launch commands are environment-stage outputs, not required handoff inputs. Discover approved workspaces, caches, modules and images; reuse what matches. Within the grant, check write access and quota and prepare what is missing in an isolated case directory without overwriting existing files. Do not ask again for routine setup already covered.</ownership>
  <blocker>Try reasonable in-scope alternatives and advance the independent side before asking for the smallest missing permission or decision. Record the affected side, evidence, and what would unblock it. Do not clean unrelated files or modify shared environments.</blocker>
  <fallback when="Hugging Face connectivity failure and public download authorized">If permitted by host policy, try https://hf-mirror.com or ModelScope without credentials. Use the exact pinned revision on hf-mirror; on ModelScope use only a verified mapped snapshot. Verify all required files against the original official pinned manifest before loading. Do not prompt again for an in-scope fallback.</fallback>
  <check when="vLLM on 910C or B200">Use the shared native launcher for fixed model files, explicit device namespace, process occupancy, runtime imports and visibility. Bind an already authorized node-local scratch root before launch for private compiler temp/cache and IPC; check workspace and scratch bytes and inodes separately. Do not use a shared filesystem for compiler scratch. Environment success does not show native readiness.</check>
  <check when="not verified">Check device, native path and capture in the first formal batch. Retain valid samples.</check>
  <exception>Run separate preflight only before a costly or risky launch.</exception>
  <output>Launch command, execution profile, environment_receipt.py JSON (including canonical hardware and optional source_state cleanliness, bound in case-state.json environment_receipts) and gaps.</output>
  <route to="comparison">Advance each ready side.</route>
</stage>
```

### Run the comparison

Methods: [capture](../../precision-compare/SKILL.md#collect), [default batch](../../precision-compare/examples/minimal-precision-batch.md), [acceptance](../../precision-compare/references/acceptance.md).

```xml
<stage id="comparison">
  <capture>Align inputs, start state and capture points. Record intended differences.</capture>
  <capture>Reuse valid records. If no dataset is supplied, use the same default batch and order.</capture>
  <rule>Pair online RL at matching histories. Disagreement does not identify the wrong side.</rule>
  <check>Use independent A/B captures (or workflow.py init --mode cpu-ref / --mode cpu-fp64 after tools/cpu_reference.py plan for single-side vs deterministic CPU reference), observed accelerator dtype, nb-default-v1 (or nb-diffusion-v1 for diffusion/video generation) and exact checks.</check>
  <check when="single-side accelerator vs CPU">Run tools/cpu_reference.py plan first to check RAM headroom (fp64 vs fp32) and CPU backend rules. Do not port accelerator-only serving engines (vLLM, vLLM-Ascend, SGLang, TensorRT-LLM, MindIE-LLM) to CPU; use native PyTorch/Transformers/Diffusers eager CPU on identical weights and inputs and record the intentional backend difference.</check>
  <check>Pass --execution-mode stock|patched|operator_policy (and --side-modifications when either side deviates from stock) to acceptance.py so non-stock runs are never confused with stock baselines.</check>
  <check>Bind same-side repeats to their primary reports with --noise-for.</check>
  <transfer when="inference evidence must cross hosts">Use the approved minimal exchange protocol. Only top-100 ID inventories go to the authorized peer; only verified reviewer-addressed summaries go to the authorized comparison destination. Keep raw logs and full rows in place. No transfer without the specific grant.</transfer>
  <check when="completion_goal set">Freeze request.original_contract and validate the comparison checkpoint before formal capture. Embed tested_identity from the unchanged baseline onward. Never replace the locked workload, base or criterion with a candidate's values.</check>
  <output>Workload, stack versions, coverage, metrics and verdict.</output>
  <route when="one side only">Report standalone checks, not A/B acceptance. Stay partial if A/B was required.</route>
  <route when="pass or gap on the unchanged original workload with no named defect" to="delivery">Apply the acceptance gate. Retain an earlier failure if this was an unchanged retest. Optional optimization of a gap does not delay accepted delivery.</route>
  <route when="pass or gap on a candidate or a named defect is requested" to="repair">Apply the completion gate to the exact final candidate and focused verification; do not skip a named defect.</route>
  <route when="fail and explicit standalone measure_only with no completion_goal" to="delivery">Report the observed failure; do not imply attribution or repair.</route>
  <route when="fail otherwise" to="diagnosis">Continue within the existing grant; do not deliver a failure as a completed standard A/B evaluation.</route>
  <route when="noise_limited">Stabilize the run.</route>
  <route when="incomplete">Fill missing coverage.</route>
</stage>
```

## Diagnose a difference

Methods: [triage](../../precision-repair/SKILL.md#diagnose), [diagnostic rounds](../../precision-repair/references/diagnostic-round.md).

```xml
<stage id="diagnosis">
  <entry>Numerical failure, reproduced native failure or unverified requested defect.</entry>
  <action>Check setup and the first observed difference. Reconcile jobs and budget before launching a check.</action>
  <check>Only valid, decisive results unlock depends_on. Verify probes against native controls.</check>
  <rule>Use after for probe troubleshooting. Local findings do not change original acceptance.</rule>
  <output file="diagnosis.json">Findings and evidence. Read diagnosis_state.py next.</output>
  <route when="recompare" to="comparison">Correct the setup mismatch first.</route>
  <route when="check or refine">Run the cheapest remaining check that can change the decision.</route>
  <route when="repair" to="repair">Hand off the confirmed cause under existing authorization.</route>
  <route when="localized operator" to="operator_optimization">Check against FP64 on captured operands.</route>
  <route when="stop" to="delivery">Record findings and gaps. Apply the delivery gate.</route>
</stage>
```

## Repair and verify

Method: [repair and verification](../../precision-repair/SKILL.md#patch-and-verify).

```xml
<stage id="repair">
  <entry>Authorized change and comparable reproducer.</entry>
  <action>Verify the smallest focused fix using focused_verify.py (record_run red/green receipt) and reuse single-change results before testing a combination.</action>
  <check when="acceptance_restored">Set delivery.execution_mode to patched (requiring focused_report) or operator_policy (requiring an operator_optimization.py payload validated against operator_verdict.py). Do not close a library_defect still present upstream with record_only.</check>
  <check when="original metric worsens">Check for regressions and remaining defects. Keep verified local findings.</check>
  <route when="candidate is fit for original-workload verification" to="comparison">Collect comparable native evidence for the exact candidate under the fixed original workload and criterion. Reuse unaffected valid captures.</route>
  <route when="retest still fails and an untried in-scope check can change the decision" to="diagnosis">Keep the baseline and failed candidate evidence. Reopen the remaining difference without weakening the criterion or repeating the same failed check.</route>
  <output>Separate focused results from original-workload acceptance.</output>
  <completion>
    <changed>Keep the baseline. Verify focused fail-before/pass-after and match request.defect_id if specified.</changed>
    <changed>Require pass or gap on the exact final change. Set delivery.candidate_id and validate against the request.</changed>
    <unchanged when="restore_original_acceptance">Allow unchanged pass or gap. After a failure, retain both reports and use acceptance_retested.</unchanged>
    <route when="required work remains runnable">Keep in_progress and record next_action.</route>
    <route when="required work blocked and jobs settled" to="delivery">Deliver partial.</route>
  </completion>
</stage>
```

## Precision optimization

Methods: [operator optimization](../../operator-optimize/SKILL.md), [handoff](../../operator-optimize/references/handoff.md), [shareable evidence](../../precision-compare/references/community-records.md#operator-variants).

```xml
<stage id="operator_optimization">
  <entry>Localized operator with an FP64 check on captured operands.</entry>
  <route when="outside bound">Open the required round. It does not grant resources.</route>
  <route when="within bound and enabled">Try optional optimization. Record opt-in in request.json.</route>
  <route when="within bound and disabled">Skip. Continue diagnosis if acceptance fails.</route>
  <route when="gap without localized operator">Report the gap. Do not start kernel work.</route>
  <action>Reuse measurements. Try settings, backend or upstream variants and the slow fix before a new kernel.</action>
  <check>Run independent repeats on all required shapes. Score each against FP64.</check>
  <check>Pair timing on one host and session. Record native workload results per kept change.</check>
  <output>Keep measurements, missing checks and next_step under the operator directory.</output>
  <route when="missing measurements">Use handoff_open. Report measured results without a recommendation.</route>
  <route when="measurements complete">Use round_delivered. Report failures as failures.</route>
  <rule>Keep standalone rounds local. Eligible issues, evaluations and patches use typed intake.</rule>
  <rule>Optional work does not delay local delivery or change original acceptance.</rule>
</stage>
```

## Local delivery

Methods: [checkpoint validator](../../precision-compare/scripts/case_state.py), [contribution decisions](../../precision-repair/SKILL.md#declare-contribution-decisions).

```xml
<stage id="delivery">
  <entry>Reconcile jobs and evidence against the request. Keep in_progress while required work can run or jobs remain.</entry>
  <audit when="diagnosis entered">Record decisions and blockers. Run diagnosis_state.py audit.</audit>
  <output when="diagnosis entered" file="result/contribution-decisions.json">Contribution decisions. Link in delivery_summary.delivery.contribution_decisions when contribution_decisions=required_on_diagnosis.</output>
  <audit when="no diagnosis">Report N/A. Do not create an empty diagnosis.</audit>
  <outcome when="pass or gap after numerical failure">
    <changed>acceptance_restored</changed>
    <unchanged when="restore_original_acceptance">acceptance_retested</unchanged>
  </outcome>
  <outcome when="other pass or gap">acceptance_passed</outcome>
  <outcome when="fail and explicit standalone measure_only with no completion_goal">Deliver the observed failure as bounded_attribution without claiming a cause.</outcome>
  <outcome when="fail and standalone diagnostic scope complete with no completion_goal">Use bounded_attribution only with a supported conclusion and checks in diagnosis.json. Run the diagnosis audit and reference the file in delivery_summary.delivery.diagnosis_evidence and delivery.evidence.</outcome>
  <outcome when="reproduced native failure without numerical acceptance">Record original.native_failure and verdict not_run. Do not treat it as an accepted result.</outcome>
  <route when="completion_goal is set and original acceptance is unmet and required work remains runnable">Keep in_progress and record the next action. Continue diagnosis, repair or verification under the existing grant.</route>
  <route when="required work blocked and jobs settled">Deliver partial with open_items and resume_when. Record the tested evidence, exact blocker and smallest grant or change needed to resume. Do not submit.</route>
  <output>Write the local report: versions, coverage, criterion, verdict, blockers, focused results and paired metrics.</output>
  <output>Link saved evidence. List optional work and incomplete_drafts separately.</output>
  <check>Apply any repair completion gate. Validate case-state.json against request.json.</check>
  <route when="local result complete and community review explicitly requested or exact draft already authorized" to="community_contribution">Keep in_progress and save next_action.</route>
  <route when="local result complete and no explicit contribution request">Deliver locally; set done and next_action=null.</route>
</stage>
```

## Community contribution

Methods: [submission guide](../../precision-compare/references/community-records.md), [privacy scan](../../precision-compare/scripts/anonymize_scan.py).

```xml
<stage id="community_contribution">
  <entry>Validate local completion against the confirmed request first. An unresolved required diagnosis or repair is partial and ineligible, regardless of consent or a prior receipt. A complete measured result can be shared without an issue or patch if the task's policy allows it.</entry>
  <boundary>Only submit to NumericBridge. Never open or update upstream PRs/MRs, fork publicly or push.</boundary>
  <boundary>Give runners no upstream write credentials. Maintainers handle upstream filing.</boundary>
  <route when="declined or nothing shareable">Keep local. Do not ask again.</route>
  <check tool="community_contribution_capabilities">Public accepts new anonymous drafts. Named credit requires authenticated intake.</check>
  <check tool="check_contribution_catalog">Use the official catalog resolved by the local contribution tool. Never ask the contributor for archives, paths or checksums. Do not use a search index or stale workspace as a validation baseline.</check>
  <prepare tool="prepare_contribution">Scan private identifiers. Review public and maintainer-only contents. Set execution_mode (stock, patched, or operator_policy) and supply structured baseline fail/not_run data whenever execution_mode is not stock. Every confirmed-defect issue requires a matching patch_candidate (rendered with NumericBridge's unverified_default PR draft when no local upstream Git clone is configured) or an explicit contribution_decision (fixed_upstream with fixed_in, or record_only with reason).</prepare>
  <resume when="legacy catalog blocker or local MCP not mounted">From a verified current tooling checkout run python -B -m community.contribution_resume --case-dir CASE --drafts PRIVATE_DRAFTS. It validates the old delivery and makes a local preview only, without replacing the case's tested identity. Treat setup_required, catalog_unavailable and preview_ready/awaiting_consent as different states. Never reconstruct a send from an unverified receipt or repeat the evaluation.</resume>
  <route when="catalog_unavailable">Preserve the local result and sanitized draft source, record the error and contribution resume action, and report the blocker. Do not ask the user to choose local-only just because the service is unavailable. Retry preparation on resume without rerunning evaluation.</route>
  <check when="patch">Follow skills/precision-repair/references/upstream-pr-format.md. Target only the official upstream library/framework repository and a real maintained branch (never FreedomIntelligence/NumericBridge, its admin/site repositories, a personal fork, or an invented backport branch; case-local operator policies belong in the evaluation record, not a PR draft). Inspect the pinned target template and exact tested diff; without a local upstream clone, use the unverified_default slots with the unified NumericBridge Community footer and ensure every required pr_draft_main or backport_draft candidate is bound in the receipt.</check>
  <record>Save community_draft_sha256 for the current preview. After edits, prepare and review a new draft.</record>
  <route when="intake or validation blocked">Keep the draft local. Report the blocker; do not bypass validation.</route>
  <send tool="submit_community">Use the reviewed draft ID and SHA. Pass consent_record or offer client confirmation once.</send>
  <route when="confirmation declined or cancelled">Keep local. Do not retry.</route>
  <resume when="known receipt">Check status by receipt ID and draft SHA.</resume>
  <resume when="uncertain send">Retry only the same reviewed draft with unchanged consent. Keep the case open.</resume>
  <record when="received" in="delivery_summary.community">Save matching receipt_binding and review_state.</record>
  <record when="local-only" in="delivery_summary.community_local_only">Save draft_sha256 (null if none) and reason.</record>
  <output>Report receipt and preview path, or why it stayed local. An upstream PR is not a receipt.</output>
  <rule>Claim public visibility only after a deployed index match.</rule>
  <route when="received or resolved locally">Set done and next_action=null. Validate; do not wait for review or publication.</route>
</stage>
```
