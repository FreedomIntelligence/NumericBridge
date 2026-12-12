---
name: numericbridge
description: Run the NumericBridge precision workflow for inference, SFT, RL, or diffusion/video stacks—from confirming scope and optional community lookup to environment setup, comparison, acceptance, diagnosis, repair, verification, and delivery.
---

# NumericBridge

## Quick route

<stage_routing>

| Situation | First action | Reference |
|---|---|---|
| **New case** | Confirm missing scope/grants, then run `tools/bootstrap_case.py` (1-shot init) | [request.md](references/request.md) · [workflow.md](references/workflow.md) |
| **Resume existing case** | Read and validate `case-state.json`, reconcile live jobs, load only the active stage | [workflow.md](references/workflow.md#stages-and-handoffs) |
| **User needs a prompt template** | Share the bilingual XML-structured template | [prompt-template.md](references/prompt-template.md) |

</stage_routing>

## Execution rules

<execution_rules>

- **Load minimally**: Read only the current stage playbook (`stage-setup-compare.md`, `stage-diagnose-repair.md`, or `stage-deliver-contribute.md`).
- **Keep stdout compact**: Pass `--output FILE` to CLI tools so full JSON stays on disk, and pipe verbose test/training logs through `tools/summarize_log.py --save-raw <path>.log`.
- **Keep cases moving**: A reply ends a turn, not a case; save `case-state.json` before replying.

</execution_rules>

## Hard boundary — upstream contributions

<guardrails>

- "Upstream contribution" means preparing a local PR/MR draft and sending it **only** to [NumericBridge community intake](references/workflow.md#community-contribution).
- **NEVER** open or update upstream PRs/MRs, create public forks, or push branches to publish drafts from this workflow. NumericBridge maintainers handle all upstream filing after review.

</guardrails>
