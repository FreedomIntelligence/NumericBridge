# Confirm the request

Methods: [acceptance](../../precision-compare/references/acceptance.md), [community lookup](workflow.md#route-community-results).

## Dispatch handoff

A version-pinned `<numericbridge-task>` carries the task configuration and the grants
for this case. It does not define the execution procedure.

| Field | How to use it |
| --- | --- |
| `mode="prepare-only"` | Prepare locally only. Do not connect to runners, probe remote hosts, or allocate devices, even if one side or an optional field is filled. |
| `mode="verify-before-run"` | With both `a-access` and `b-access` present (or only `a-access` for a single-platform card-vs-CPU comparison), verify the handoff before executing. Use only the specified authorized accounts or queues and cards or quotas. If a required runner entry is missing, stay in preparation mode. |
| `routine-setup` = `allow` | Authorizes the [environment stage](workflow.md#prepare-the-environment) within the specified resources, including case-private workspace, compatible cache or environment reuse, approved pinned public models and dependencies, and permitted node-local compiler scratch. It does not authorize changes to shared software or bypassing host/network rules. |
| `background-run` = `allow` | Authorizes [bounded continuation](../../precision-compare/references/automation.md#bind-and-run) of the same case in the granted resources, using a platform-approved supervisor or queue. It does not grant more resources, unbounded retries, or permission to send a contribution. |
| `extra-limits` | Apply any narrower operator restrictions together with platform, queue, network and budget limits. If no extra time cap is given, use applicable platform limits and the workflow's bounded execution; do not demand a new user cap just to start an otherwise authorized run. |
| `evidence-transfer` | If explicitly filled, apply only the stated fields and destinations and the minimal exchange rules below. An empty field grants no private transfer. This never grants submission consent. |
| `community_contribution` attributes | Record `review_requested`, `patch_pr_draft` (`required_on_library_defect`), `contribution_decisions` (`required_on_diagnosis`), and `upstream_filing` (`maintainers_only`) verbatim in `request.json`. None of these grants sending consent. |

An empty runtime grant adds no permission; a separate explicit grant still
applies within its scope. Establish no new authorization from a preparation-only
prompt. Preserve settled grants and restrictions on resume; recheck only changes.

```xml
<request file="request.json">
  <confirm>
    <input>Model, both stacks, task (inference, SFT or RL), and requested outcome.</input>
    <default>Start general precision checks with a small end-to-end case.</default>
    <ask>Ask only if the answer changes the test or permission.</ask>
    <resume>Reuse request.json. Recheck only what changed.</resume>
  </confirm>

  <boundaries>
    <scope>Keep pinned versions, model, dtype and workload. Resolve launch details during setup.</scope>
    <resources>Reuse grants across comparison, diagnosis, isolated reversible candidate tests and original-workload verification to the extent covered. Check access and disk quota. Respect narrower grants and queue, host and budget limits. Do not request fresh approval for each step already covered. Ask only for a missing decision or permission after advancing other in-scope work.</resources>
    <approval>Ask before changing shared systems or moving private data outside authorized hosts.</approval>
    <exchange when="cross-host inference">If authorized, record allowed fields, source, peer and local comparison destination once. Default: no private transfer. A peer inventory grant does not permit sending scores to the peer or posting to the community; bind the exact per-run artifacts before export.</exchange>
    <fallback>Try in-scope alternatives or wait for busy devices. Report partial results if budget ends.</fallback>
    <acceptance>Use nb-default-v1 for LLM/SFT/RL or nb-diffusion-v1 for diffusion/video generation. Do not ask for thresholds or change them after observing results.</acceptance>
    <decisions>Choose routine setup, capture, controls and retries within the grant. Log material choices.</decisions>
  </boundaries>

  <record>
    <required>Scope, pins, resource limits, acceptance profile and open items.</required>
    <failure_policy record_in="request.json, case-state.json">
      <default value="diagnose">Diagnose failed acceptance. Record this for a new case; do not ask the user to confirm it.</default>
      <route when="explicit standalone measurement-only request without an acceptance goal" value="measure_only">Deliver the observed result without diagnosis. This is not an alternate completion path for a standard A/B dispatch.</route>
      <rule>Record before formal capture and reuse on resume. Do not retrofit fields on historical pinned cases. An acceptance completion_goal is incompatible with measure_only.</rule>
    </failure_policy>
    <completion_goal record_in="request.json, case-state.json">
      <default when="new standard A/B evaluation" value="restore_original_acceptance">Required for dispatches. Keep working within the existing grant until the original acceptance passes; do not ask whether to stop at diagnosis.</default>
      <route when="require a named defect fixed and acceptance" value="repair_defect_and_restore_acceptance"/>
      <require when="named defect">Record defect_id in request.json.</require>
      <route when="explicit standalone measurement or diagnosis task (not a standard A/B dispatch)" action="omit"/>
    </completion_goal>
    <original_contract when="completion_goal set" freeze="before formal capture">
      <fields>workload_sha256, base_sha256, criterion_sha256</fields>
    </original_contract>
    <community_contribution>
      <default>Local delivery. Do not treat the task, handoff or optimization choice as a request to share.</default>
      <fields when="user requests community review">review_requested=true; carry dispatch contract attributes patch_pr_draft (required_on_library_defect), contribution_decisions (required_on_diagnosis), and upstream_filing (maintainers_only) when present. A request for a preview does not authorize a send, but closing the case requires resolving community_contribution (receipt or community_local_only reason).</fields>
      <fields when="user approves or declines the exact draft">consent (share or decline), attribution_mode, attribution_name, confirmed_at, reviewed_draft_sha256 and destination when sharing.</fields>
      <route when="no choice">Leave consent unset and deliver locally. Do not ask during request confirmation.</route>
    </community_contribution>
    <operator_optimize>
      <defaults enabled="false" max_attempts="8"/>
      <rule>A confirmed out-of-bound operator still requires an optimization round.</rule>
    </operator_optimize>
  </record>
  <route to="community_lookup"/>
</request>
```
