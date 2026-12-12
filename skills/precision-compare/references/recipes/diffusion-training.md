# Recipe: Diffusion & Video Training / LoRA (Diffusers, PEFT, DiffSynth-Studio, kohya-ss, MindSpeed-MM)

## Scope

- **Frameworks**: `Diffusers`, `PEFT`, `Accelerate`, `DiffSynth-Studio`, `kohya-ss`, `MindSpeed-MM`, `PyTorch`
- **Task**: `diffusion-train` (maps to `task=sft`, `--profile nb-diffusion-train-v1`)

## Hardware matrix

| Hardware | Collection path | Key rules |
|---|---|---|
| **NVIDIA GPU / Ascend 910C** | Native trainer | Record DiT/UNet, LoRA adapter, VAE, text-encoder, optimizer-state, and EMA dtypes separately; record attention backend and grad-scaler / loss-scale settings. |
| **CPU (single-card vs CPU)** | Native PyTorch / Diffusers eager CPU | Run `python -B -m tools.cpu_reference plan --framework <FW> --task diffusion-train --checkpoint-bytes <bytes> --output cpu-reference-plan.json`. Do not port `MindSpeed-MM` to CPU; compare against identical weights/batch/noise in `diffusers-eager-cpu`. |

## Standard capture contract

1. Pre-generate and freeze the exact training batch, sampled timestep $t$, and Gaussian noise $\varepsilon$ on CPU (`.npz`) and load identically on both sides; disable dropout, shuffling, and random augmentation.
2. Capture `diffusion-step` (forward noise/velocity prediction $\hat{\varepsilon}$ or $\hat{v}$), training `objective` (flow-matching / MSE loss), `gradients` / `postclip-gradients`, and single-step `updates` (including LoRA `lora_A`/`lora_B` or EMA deltas).
3. Judge with `acceptance.py --profile nb-diffusion-train-v1` (combines `diffusion_step_*` with `objective_rel`, `gradient_*`, `tensor_gradient_*`, `update_cosine_*`, and `optimizer_recompute_rel`); see [diffusion guide](../diffusion.md) and [acceptance](../acceptance.md).
