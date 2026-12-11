# Recipe: Diffusion & Video Generation (Diffusers, DiT, MiniMax H3)

## Scope

- **Frameworks**: `Diffusers`, custom `DiT` / flow-matching / video pipelines (e.g. MiniMax H3, Wan, HunyuanVideo)
- **Task**: `inference` (`--profile nb-diffusion-v1`)

## Hardware matrix

| Hardware | Collection path | Key rules |
|---|---|---|
| **NVIDIA GPU / Ascend 910C** | Native pipeline | Record DiT, text-encoder, and VAE dtypes separately; record attention backend (SDPA/Flash/NPU fused attention) and RoPE precision. |
| **CPU (single-card vs CPU)** | Native PyTorch / Diffusers eager CPU | Run `tools/cpu_reference.py plan --profile nb-diffusion-v1`; for large video checkpoints (>10B), use `cpu-fp32` or a bounded single-step DiT + reduced-frame/resolution contract to stay within host RAM and time budget. |

## Standard capture contract

1. Generate initial noise $x_T$ once on CPU and save as `.npy`/`.npz`; load the exact same file on both sides.
2. Freeze timestep schedule, CFG scale, prompt embeddings, resolution, and frame count; disable dropout.
3. Capture `diffusion-step` (DiT single-step prediction at representative timesteps), `diffusion-latent` (final $z_0$ pre-VAE), and optional `diffusion-pixel` + frame `SSIM / PSNR / temporal_diff_cosine`.
4. Judge with `acceptance.py --profile nb-diffusion-v1`; see [diffusion guide](../diffusion.md).
