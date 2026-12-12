---
name: framework-adapt
description: Establish reproducible native execution for the requested model, framework, and hardware (inference, SFT, RL, or diffusion) without modifying shared environments.
---

# Framework adaptation

## Execute

1. **Reuse before installing**: Reuse matching verified environments, caches, and launch commands inside a case-private workspace. Never modify shared images, drivers, or system packages.
2. **Verify pinned artifacts**: Check required weights/files on every host that needs them. On Hugging Face connectivity failure (when download is authorized), use the [mirror / ModelScope fallback](references/public-model-download.md) and verify all files against the official pinned revision.
3. **Adapt cleanly**: If native support is missing, start from the pinned revision's support notes and nearest native example. Preserve native operators, dtype identity, and state transitions; log any checkpoint/layout conversion.
   - **Optional Ascend NPU accelerator (agent choice)**: On Ascend NPU, if direct adaptation stalls after >=2 attempts, probe installed tools via `python -B -m tools.discover_plugins --stage framework-adapt --case-dir .` and optionally delegate via [ascendbridge_handoff.py](scripts/ascendbridge_handoff.py) (`plan` / `ingest`). Keep any plugin clone inside `<case_dir>/plugins/`, fall back immediately to the default path after 1 plugin/install failure, and independently verify readiness with `environment_receipt.py` + `check_env_parity.py`.
4. **Diagnose launch hazards on demand**: Run [preflight_env.py](../precision-compare/scripts/preflight_env.py) with the launch interpreter when dependency or launcher issues are suspected.
5. **Check parity before capture**: For A/B runs, run `environment_receipt.py --include-source-state --parity-output parity-SIDE.json` per side and `python -B -m tools.check_env_parity` (from checkout root or installed `precision-compare/scripts/`). For single-accelerator vs. CPU, run `python -B -m tools.cpu_reference plan` first and never port serving engines (`vLLM`, `vLLM-Ascend`, `SGLang`, `TRT-LLM`, `MindIE-LLM`) to CPU.

## Native preflight

<guardrails>

- **Scratch & mounts (required before compilers / vLLM)**: Independently verify the case work mount and an [authorized node-local scratch root](../precision-compare/references/automation.md#native-vllm-worker). Use a fresh `0700` child on local scratch for compiler temp/cache and IPC—never for models, logs, or evidence. Check free bytes, inodes, and quotas. (`ENOTEMPTY` during shared-dir cleanup does not prove a full disk; reconcile the prior run before retrying.)
- **Smallest valid check**: Reuse valid evidence if the device binding still matches; otherwise validate the first formal batch (or smallest valid preflight for costly launches) keeping target checkpoint, dtype, device, backend, and topology. Load only the needed task recipe: [inference](../precision-compare/references/inference.md), [SFT](../precision-compare/references/sft.md), [RL](../precision-compare/references/rl.md#native-preflight), or [diffusion](../precision-compare/references/diffusion.md).
- **Readiness gate**: Set `ready: true` **only** when the target native path succeeds and produces required keys, shapes, and sample mapping (no silent CPU fallback). Keep debug hooks optional; measure repeat noise during formal capture.
- **Recovery & routing**: [Recover interrupted jobs](../precision-compare/references/comparison.md#recover-an-interrupted-stage) before retrying. Fix in-scope setup issues directly, report unsupported paths, and route reproducible supported-path failures to diagnosis.

</guardrails>

## Return

<output_contract>

Hand off: launch command, execution profile, inputs/state, readiness receipt, and gaps. Record the structured side receipt with [environment_receipt.py](../precision-compare/scripts/environment_receipt.py) (`--include-source-state` for device, framework/plugin, runtime, driver, container digest, and source commit; distinguish `unknown` from `not-applicable`), and run [runtime_probe.py](../precision-compare/scripts/runtime_probe.py) inside the worker for import/symbol/module-path/file-identity probes and task-owned checks.

</output_contract>
