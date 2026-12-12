# Acceptance

Judge every formal comparison with [acceptance.py](../scripts/acceptance.py) (`nb-default-v1` for LLM/SFT/RL, `nb-diffusion-v1` for diffusion/video). Freeze the profile before running; users never set custom thresholds.

```sh
python scripts/acceptance.py --report scores.json --exact-report exact.json \
  --noise-for scores.json repeat-scores.json --sides A B --dtype bf16 \
  --execution-mode stock [--side-modifications mods.json] \
  [--tested-identity tested-identity.json] --output acceptance.json
```

| Verdict | Meaning | Route |
|---|---|---|
| `pass` | All checks within optimize target | Deliver |
| `gap` | Within acceptance, outside optimize target | Deliver; report gap, or enter [operator optimization](../../operator-optimize/SKILL.md) if an operator is localized and `operator_optimize.enabled` |
| `fail` | Any acceptance or exact check failed | [Diagnose](../../precision-repair/SKILL.md#diagnose) |
| `noise_limited` | Every failing check also fails on a same-side repeat | Stabilize nondeterminism or judge against repeat noise |
| `incomplete` | Required report missing or sides mismatch requested pair | Recover capture |

- A same-capture comparison is a self-check only, never A/B evidence.
- Bind same-side repeats to their matching comparison report via `--noise-for` under unchanged conditions.

## Repair completion evidence

1. **Write `tested-identity.json` per native capture** (and pass `--tested-identity tested-identity.json` to `acceptance.py`):
   - `workload_sha256`: hash of original workload declaration (model, inputs, initial state, observations).
   - `base_sha256`: hash of pinned base runtime/code before candidate changes.
   - `change_sha256`: hash of exact patch bytes or immutable change manifest (`null` for unchanged stock run).
   - Never attach a new identity to old metrics; rerun on every change.
2. **Declare execution mode & side modifications**: Pass `--execution-mode stock|patched|operator_policy` (cross-checked against `tested_identity.change_sha256`: `stock` requires `change_sha256: null`; `patched` requires a non-null `change_sha256`; `operator_policy` requires `--side-modifications PATH` or a non-null `change_sha256`).
3. **Freeze `original_contract` in `request.json` before formal capture** (required whenever `completion_goal` is set): record `workload_sha256`, `base_sha256`, and `criterion_sha256` from `acceptance.py --criterion-only [--profile nb-default-v1|nb-diffusion-v1] --dtype DTYPE --optimizer OPTIMIZER`. Never backfill digests from a candidate to alter the original target.
4. **Link evidence cleanly**: In the final candidate entry, record `base_sha256` + `patch_sha256`/`change_sha256`, cite the same acceptance JSON in `original.evidence` and `original_workload.evidence`, and preserve the unchanged `original.baseline` report (or `original.baseline.native_failure` with `verdict: not_run` and failure/repro links).

## Default limits (BF16, same checkpoint)

| Check | Accept | Optimize |
|---|---|---|
| Target logprob MAE / P99 | ≤ 0.1 / ≤ 0.5 | ≤ 0.02 / ≤ 0.1 |
| Target NLL relative difference | ≤ 1% | ≤ 0.2% |
| Tail-merged JS mean / P99 (nats) | ≤ 1e-3 / ≤ 1e-2 | ≤ 1e-4 / ≤ 1e-3 |
| Top-1 agreement (≥ 100 positions) | ≥ 0.95 | ≥ 0.99 |
| Decisive top-1 flips (both margins ≥ 0.1) | 0 | 0 |
| Objective relative difference | ≤ 1% | ≤ 0.1% |
| Global gradient cosine / norm ratio | ≥ 0.99 / [0.95, 1.05] | ≥ 0.999 / [0.99, 1.01] |
| Worst tensor gradient cosine / norm ratio | ≥ 0.95 / [0.9, 1.1] | ≥ 0.99 / [0.98, 1.02] |
| Update cosine, SGD / Adam-family | ≥ 0.99 / ≥ 0.8 | ≥ 0.999 / ≥ 0.99 |
| Optimizer recomputation relative error | ≤ 1e-3 | ≤ 1e-5 |
| Advantage max abs (rewards equal) | ≤ 1e-3 | ≤ 1e-5 |

## Diffusion & video generation limits (`nb-diffusion-v1`, BF16, same checkpoint & noise)

Use `--profile nb-diffusion-v1` ([diffusion.md](diffusion.md)) for DiT / diffusion / flow-matching models; FP32 paths automatically apply tighter `DIFFUSION_FP32_LIMITS`.

| Check | Stage / Source | Accept | Optimize |
|---|---|---|---|
| DiT single-step cosine / rel L2 | `diffusion-step` | ≥ 0.995 / ≤ 0.10 | ≥ 0.999 / ≤ 0.02 |
| DiT single-step norm ratio | `diffusion-step` | [0.97, 1.03] | [0.99, 1.01] |
| Final latent $z_0$ cosine / rel L2 | `diffusion-latent` | ≥ 0.98 / ≤ 0.20 | ≥ 0.995 / ≤ 0.05 |
| Final latent $z_0$ norm ratio | `diffusion-latent` | [0.95, 1.05] | [0.99, 1.01] |
| Decoded pixel cosine / rel L2 | `diffusion-pixel` | ≥ 0.98 / ≤ 0.15 | ≥ 0.995 / ≤ 0.04 |
| Frame SSIM mean / min | `scalar-metrics` | ≥ 0.95 / ≥ 0.90 | ≥ 0.985 / ≥ 0.97 |
| Frame PSNR mean (dB) | `scalar-metrics` | ≥ 30 | ≥ 38 |
| Video temporal diff cosine | `scalar-metrics` | ≥ 0.95 | ≥ 0.99 |

- Pass `--dtype` as the lower-precision compute dtype (`fp32` selects `FP32_LIMITS`; `fp16` uses BF16 limits). Pass `compare_arrays` (`array_compare.py --metrics`) reports—or the extracted `numeric` sub-report of `compare_trees`—via `--array-report STAGE PATH`.
- Quantized paths (FP8, INT8, weight-only) are outside these profiles: report measured metrics and coverage without claiming a formal pass.
- Norm ratios catch scaling/denominator bugs missed by cosine; pair Adam-family update cosine with per-side optimizer recomputation.

## Exact checks

Pass task-required exact invariants (tokens, positions, masks, rule rewards, valid counts, inventory, gradient presence, optimizer events) via `--exact-report`:

```json
{"kind":"exact-checks","checks":{"token-ids":true,"loss-mask":false},"missing":[]}
```

- Put uncaptured checks in `missing` (never mark them `false`). Any `false` check fails immediately regardless of noise or missing items; otherwise missing coverage yields `incomplete`.
- Keep semantic invariants alongside numerical limits (a broken attention window can still score 0.007 logprob MAE).

## Agreement and accuracy

Acceptance profiles judge **A vs. B agreement**, not ground-truth accuracy (moving one side closer to FP64 can widen the A/B gap if prior errors cancelled). Report per-operator accuracy separately via [operator_verdict.py](../../precision-repair/scripts/operator_verdict.py) (relative RMSE and relative max error of A and B vs. FP64 on identical captured operands, before and after patching):

| A vs. FP64 | B vs. FP64 | Reading |
|---|---|---|
| near | far | B deviates at this operator |
| far | near | A deviates at this operator |
| far | far | Shared / dtype-inherent policy (not a one-side defect) |
| near | near | Not the source; trace differing inputs upstream |

("Near" = expected error for the dtype and reduction length; always state the bound used.)
