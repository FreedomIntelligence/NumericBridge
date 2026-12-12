---
name: framework-adapt
description: Establish reproducible native execution for the requested model, framework, and hardware (inference, SFT, RL, or diffusion) without modifying shared environments.
---

# Framework adaptation

## Execute

1. **Reuse before installing**: Reuse matching verified environments, caches, and launch commands inside a case-private workspace. Never modify shared images, drivers, or system packages.
2. **Verify pinned artifacts**: Check required weights/files on every host that needs them. On Hugging Face connectivity failure (when download is authorized), use the [mirror / ModelScope fallback](references/public-model-download.md) and verify all files against the official pinned revision.
3. **Adapt cleanly**: If native support is missing, start from the pinned revision's support notes and nearest native example. Preserve native operators, dtype identity, and state transitions; log any checkpoint/layout conversion.
4. **Diagnose launch hazards on demand**: Run [preflight_env.py](../precision-compare/scripts/preflight_env.py) with the launch interpreter when dependency or launcher issues are suspected.
5. **Check parity before capture**: For A/B runs, run `tools/check_env_parity.py` across both sides' environment receipts. For single-accelerator vs. CPU, run `tools/cpu_reference.py plan` first and never port serving engines (`vLLM`, `SGLang`, `TRT-LLM`, `MindIE-LLM`) to CPU.

## Native preflight

<guardrails>

- **Scratch & mounts (required before compilers / vLLM)**: Independently verify the case work mount and an [authorized node-local scratch root](../precision-compare/references/automation.md#native-vllm-worker). Use a fresh `0700` child on local scratch for compiler temp/cache and IPC—never for models, logs, or evidence. Check free bytes, inodes, and quotas. (`ENOTEMPTY` during shared-dir cleanup does not prove a full disk; reconcile the prior run before retrying.)
- **Smallest valid check**: Reuse valid evidence if the device binding still matches; otherwise validate the first formal batch (or smallest valid preflight for costly launches) keeping target checkpoint, dtype, device, backend, and topology. Load only the needed task recipe: [inference](../precision-compare/references/inference.md), [SFT](../precision-compare/references/sft.md), [RL](../precision-compare/references/rl.md#native-preflight), or [diffusion](../precision-compare/references/diffusion.md).
- **Readiness gate**: Set `ready: true` **only** when the target native path succeeds and produces required keys, shapes, and sample mapping (no silent CPU fallback). Keep debug hooks optional; measure repeat noise during formal capture.
- **Recovery & routing**: [Recover interrupted jobs](../precision-compare/references/comparison.md#recover-an-interrupted-stage) before retrying. Fix in-scope setup issues directly, report unsupported paths, and route reproducible supported-path failures to diagnosis.

</guardrails>

## Return

<output_contract>

Hand off: launch command, execution profile, inputs/state, readiness receipt, and gaps. Run [runtime_probe.py](../precision-compare/scripts/runtime_probe.py) inside the worker to record device, loaded framework/backend, driver, toolkit, collective library, and image digest or source commit (use exact source commit when release version is ambiguous; distinguish `unknown` from `not_applicable`).

</output_contract>
