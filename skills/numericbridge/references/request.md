# Confirm the request

Methods: [acceptance](../../precision-compare/references/acceptance.md), [community lookup](workflow.md#route-community-results).

## Dispatch handoff

A version-pinned `<numericbridge-task>` defines scope and grants only—not execution procedure. Empty runtime grants add no permission; preserve settled grants on resume and recheck only changes.

| Field | Rule |
|---|---|
| `mode="prepare-only"` | Prepare locally only. Never connect to runners, probe remote hosts, or allocate devices. |
| `mode="verify-before-run"` | Verify `a-access` + `b-access` (or `a-access` only for single-platform card-vs-CPU) before running. Use only stated accounts/queues/quotas; stay in prepare mode if a required runner entry is missing. |
| `routine-setup="allow"` | Authorizes [environment setup](workflow.md#prepare-the-environment) in case-private workspace (cache reuse, pinned public downloads, node-local scratch). Never edit shared systems or bypass host/network rules. |
| `background-run="allow"` | Authorizes [bounded continuation](../../precision-compare/references/automation.md#bind-and-run) inside granted resources via an approved supervisor/queue. Never adds extra resources, unbounded retries, or submission consent. |
| `extra-limits` | Combine narrower operator caps with platform/queue/budget limits. If omitted, use platform defaults and bounded workflow execution—do not demand an extra time cap just to start. |
| `evidence-transfer` | Allow only stated fields and destinations under the minimal exchange protocol; empty = no private transfer. Never grants submission consent. |
| `community_contribution` | Copy `review_requested`, `patch_pr_draft` (`required_on_library_defect`), `contribution_decisions` (`required_on_diagnosis`), and `upstream_filing` (`maintainers_only`) verbatim into `request.json`. None grants sending consent. |

## Confirm and record (`request.json`)

- **Confirm minimally**: Identify model, both stacks, task (`inference`, `sft`, `rl`, or `diffusion`; note that `bootstrap_case.py`/`workflow.py`/`cpu_reference.py`/`recipe_lookup.py` CLIs pass `--task inference --profile nb-diffusion-v1`, whereas community lookup/contribution use `task: "diffusion"`), and requested outcome. Ask **only** if the answer changes the test or a required permission. On resume, reuse `request.json` and recheck only deltas.
- **Keep scope fixed**: Preserve pinned versions, model, dtype, and workload; resolve paths and launch commands during setup.
- **Reuse grants**: Reuse granted resources across comparison, diagnosis, reversible candidate tests, and original-workload verification—never re-ask for steps already covered. Always ask before editing shared systems or exporting private data outside authorized hosts.
- **Cross-host inference exchange**: Record allowed fields, source, peer, and comparison destination once; default is no private transfer. Bind exact per-run artifacts before export.
- **Fixed acceptance profile**: Use `nb-default-v1` (LLM/SFT/RL) or `nb-diffusion-v1` (diffusion/video). Never ask the user for thresholds or alter them after seeing results.

### Required `request.json` fields

| Field | Default / Rule |
|---|---|
| `failure_policy` | Default `diagnose` for every new case (do not ask user to confirm). Use `measure_only` **only** for explicit standalone measurement requests without an acceptance goal (incompatible with `completion_goal`). Record in `request.json` + `case-state.json` before formal capture. |
| `completion_goal` | Default `restore_original_acceptance` for standard A/B evaluations (keep working within grant until acceptance passes; never ask whether to stop at diagnosis). Use `repair_defect_and_restore_acceptance` (+ `defect_id`) when fixing a named defect; omit only for standalone measurement/diagnosis tasks. |
| `original_contract` | Freeze `workload_sha256`, `base_sha256`, `criterion_sha256` before formal capture whenever `completion_goal` is set. |
| `community_contribution` | Default local delivery. When `review_requested=true`, carry dispatch attributes verbatim; closing requires either a submission receipt or `community_local_only` reason. Never ask for sharing consent during request confirmation: leave `consent` unset unless explicitly stated by the user (e.g. an explicit decline), and otherwise record `consent` (`share`/`decline`), `attribution_mode`, `attribution_name`, `confirmed_at` (plus optional `reviewed_draft_sha256` and `destination` audit metadata) only after exact-draft review. |
| `operator_optimize` | Default `enabled: false, max_attempts: 8`. An operator confirmed outside its FP64 bound still requires optimization regardless of `enabled`. |

Route next to `community_lookup`.
