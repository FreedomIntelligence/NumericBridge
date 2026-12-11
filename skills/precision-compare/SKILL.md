---
name: precision-compare
description: Collect and compare numerical observations for inference, SFT and RL against an aligned reference or another configuration, and judge them with a versioned acceptance profile.
---

# Precision comparison

Start from the workload, reference, observation points and available evidence.

## Collect

First check for a standard `hardware × task × framework` collection recipe using
`tools/recipe_lookup.py --hardware HW --task TASK --framework FW` (backed by
[recipes/index.json](references/recipes/index.json)):

- [vLLM / serving engines](references/recipes/vllm-inference.md): NVIDIA, Ascend 910C, and the CPU redirect guard (`→ PyTorch eager CPU`).
- [Transformers / PyTorch](references/recipes/transformers-inference-sft.md): NVIDIA, Ascend 910C, and CPU FP64/FP32.
- [SFT & RL trainers](references/recipes/sft-trainers.md): LlamaFactory, Axolotl, ms-swift, TRL, OpenRLHF, Slime, MindSpeed.
- [Diffusion & video generation](references/recipes/diffusion-generation.md): Diffusers / DiT / MiniMax H3 (`nb-diffusion-v1`).

Then read only the task reference needed:

- [Inference](references/inference.md): scores, distributions, cache stages.
- [Diffusion & video generation](references/diffusion.md): DiT single-step outputs, final latents, decoded pixels/frames (`nb-diffusion-v1`).
- [SFT, full / LoRA](references/sft.md): objectives, gradients, stored updates.
- [RL](references/rl.md): trajectories, objectives, updates.
- [CPU reference](references/cpu-reference.md): single-accelerator vs. CPU FP64/FP32 planning, RAM checks and serving-engine CPU rules.

Read [comparison](references/comparison.md) for tools, shared execution and
metric definitions, and [layerwise](references/layerwise.md) only when the scope
includes internal observations. Run independent captures concurrently when
resources and isolation allow. Preserve native operators, state transitions and
dtype identity.

## Judge

Judge every formal comparison with [acceptance](references/acceptance.md) and
follow its route: deliver, diagnose, stabilize or
recover the capture.

## Tool use

Install with the repository exporter to bundle the shared tools. Use Python 3.10+
and NumPy for array tools; native execution uses the task's runtime. Select a
[comparator](references/comparison.md#tools) and keep task-specific coordinates,
masks, shifts and state in adapters. Read [tool help](scripts/tool_help.py) for
interface details. Recompute affected results when their evidence changes.
