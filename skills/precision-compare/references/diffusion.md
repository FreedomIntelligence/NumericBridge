# Diffusion and video generation

Use this recipe for DiT, diffusion, and flow-matching image/video generation
models (for example MiniMax H3, Wan, HunyuanVideo, Flux). Judge formal
comparisons with `--profile nb-diffusion-v1` in [acceptance](acceptance.md).

## Alignment contract

Freeze and share every stochastic and conditioning input before capture:

- Identical checkpoint, scheduler/solver, timestep grid, CFG scale, resolution,
  frame count, and prompt/text embeddings (or frozen token IDs + identical text
  encoder outputs).
- Generate the initial latent noise $x_T$ once on CPU and save it as an immutable
  `.npy`/`.npz` artifact; load the exact same file on both sides rather than
  relying on cross-device RNG seeds.
- Disable random dropout and record precision settings per component (DiT, text
  encoder, VAE, RoPE, attention backend).

## Observation layers

Collect in layers so root causes separate cleanly from multi-step amplification
or VAE decoding:

| Layer | Stage name for `acceptance.py` | What to capture | Purpose |
|---|---|---|---|
| Single-step DiT prediction | `diffusion-step` | DiT velocity / noise output ($v_\theta$ or $\epsilon_\theta$) on fixed $x_t$ at selected steps (e.g. first, middle, last) | Primary diagnostic surface; sensitive and free of multi-step compounding |
| Final denoised latent | `diffusion-latent` | Denoised latent $z_0$ right before VAE decode | Measures end-to-end trajectory drift across denoising steps |
| Decoded pixels / frames | `diffusion-pixel` + `scalar-metrics` | Decoded RGB tensor and perceptual metrics (`frame_ssim_mean`, `frame_ssim_min`, `frame_psnr_mean`, `temporal_diff_cosine`) | Measures visible quality loss and video temporal flicker |
| DiT block hidden states | `observations` (diagnostic only) | Per-block outputs via [layerwise](layerwise.md) | Used after a failure to localize the first diverging DiT block / op |

### Isolating DiT vs. VAE

When pixel/frame metrics fail while `diffusion-latent` passes (or to attribute a
pixel difference cleanly), feed the exact same saved $z_0$ into both sides' VAE
decoders and compare `diffusion-pixel` separately.

### Downstream video benchmarks (e.g. VBench)

Keep VBench or other prompt-suite benchmarks as optional supplementary
evaluation, not as the primary acceptance gate: they are expensive and introduce
scoring-model variance, whereas fixed-noise `diffusion-step`, `diffusion-latent`,
and frame SSIM/PSNR/temporal-diff produce deterministic, fast attribution.

## Judging with `nb-diffusion-v1`

Initialize the workflow plan from `skills/precision-compare/` (or use `scripts/adapters/diffusion_capture.py` for `init-noise` / `capture`):

```sh
python scripts/workflow.py init --task inference --profile nb-diffusion-v1 \
  --sides A,B --dtype bf16 --output plan.json
```

Compare `diffusion-step`, `diffusion-latent`, and (when captured) `diffusion-pixel`
arrays with `scripts/array_compare.py --metrics` (or `compare_tensors.py` using
`stage: "observations"`, since `compare_tensors.py` only accepts
`observations|gradients|postclip-gradients|updates`), and bind them via
`--array-report STAGE PATH` alongside a `scalar-metrics` report produced by
[compare_media.py](../scripts/compare_media.py) for `frame_ssim_mean`,
`frame_ssim_min`, `frame_psnr_mean`, and `temporal_diff_cosine`:

```sh
python scripts/compare_media.py --side-a video-a.npy --side-b video-b.npy \
  --sides A B --output media-scalars.json
python scripts/acceptance.py --profile nb-diffusion-v1 \
  --array-report diffusion-step step-report.json \
  --array-report diffusion-latent latent-report.json \
  --report media-scalars.json --exact-report exact.json \
  --noise-for step-report.json step-repeat.json \
  --sides A B --dtype bf16 --output acceptance.json
```

Require `exact-checks` to verify identical `noise-sha256`, `timestep-schedule`,
tensor shapes, and `nan-inf-free`.
