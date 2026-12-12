---
name: precision-compare
description: Collect and compare numerical observations for inference, SFT, RL, or diffusion/video stacks against an aligned reference or peer platform, and judge them with a fixed acceptance profile (nb-default-v1 or nb-diffusion-v1).
---

# Precision comparison

Start from the confirmed workload, reference, observation points, and existing evidence.

## Collect

1. **Look up the standard recipe**: Run `python -B -m tools.recipe_lookup --hardware HW --task inference|sft|rl --framework FW --output recipe.json` from the checkout root or installed `precision-compare/scripts/` (diffusion uses `--task inference`; backed by [recipes/index.json](references/recipes/index.json)):
   - [vLLM / serving engines](references/recipes/vllm-inference.md) (NVIDIA, Ascend 910C, and CPU redirect → PyTorch eager CPU)
   - [Transformers / PyTorch](references/recipes/transformers-inference-sft.md) (NVIDIA, Ascend 910C, CPU FP64/FP32)
   - [SFT & RL trainers](references/recipes/sft-trainers.md) (LlamaFactory, Axolotl, ms-swift, TRL, OpenRLHF, Slime, VeRL, MindSpeed)
   - [Diffusion & video generation](references/recipes/diffusion-generation.md) (Diffusers / DiT / MiniMax H3)
2. **Read only the matching task guide**:
   - [Inference](references/inference.md) — target scores, top-100 distributions, cache stages
   - [Diffusion & video](references/diffusion.md) — DiT `diffusion-step`, `diffusion-latent`, `compare_media.py` pixels/frames (`nb-diffusion-v1`)
   - [SFT (full / LoRA)](references/sft.md) — objectives, gradients, stored updates
   - [RL](references/rl.md) — trajectories, objectives, updates
   - [CPU reference](references/cpu-reference.md) — single-accelerator vs. CPU FP64/FP32 planning and RAM budget
   - Load [layerwise](references/layerwise.md) **only** when internal boundary observations are in scope.
3. **Run cleanly and in parallel**:
   - Verify cross-side parity with `python -B -m tools.check_env_parity` before burning compute.
   - Prefer built-in adapters (`scripts/adapters/vllm_capture.py`, `transformers_capture.py`, `diffusion_capture.py`) over writing boilerplate from scratch.
   - Run independent A/B captures concurrently (`--jobs 2`) while preserving native operators, state transitions, and dtype identity. Read [comparison.md](references/comparison.md) for comparator CLI contracts and metric definitions.

## Judge

<acceptance_gate>

Judge every formal comparison with [acceptance.md](references/acceptance.md) (`--profile nb-default-v1` or `nb-diffusion-v1`, `--noise-for`, `--exact-report`) and follow its exact route: `pass` → deliver, `gap` → deliver (or optional `operator-optimize`), `fail` → diagnose, `noise_limited` → stabilize, `incomplete` → recover capture (candidate or named-defect runs route through repair completion).

</acceptance_gate>

## Tool use

<guardrails>

- Export via `python -B -m scripts install --output DIR` to bundle shared `tools/` once inside Compare.
- Array comparators require Python 3.10+ and NumPy; native capture uses the workload's runtime.
- Pick the right [comparator](references/comparison.md#tools) and keep coordinates, masks, shifts, and state inside adapters. Query interfaces via [tool_help.py](scripts/tool_help.py) (`--list` / `--full TOOL`). Recompute downstream reports whenever underlying evidence changes.

</guardrails>
