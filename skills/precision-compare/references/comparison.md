# Compare artifacts

## Tools

Inspect tool interfaces without importing dependencies (`--full` prints full contracts):

```sh
python scripts/tool_help.py --list                  # module + purpose
python scripts/tool_help.py compare_trees           # declaration + signature
python scripts/tool_help.py --full tree_compare     # full contract
```

| Operation | Tool | Input → output |
|---|---|---|
| Compare arrays | [array_compare](../scripts/array_compare.py): `compare_arrays` | Named arrays / NPZ → equality, coverage (`mode=nonfinite` adds anomaly counts) |
| Compare state | [tree_compare](../scripts/tree_compare.py): `compare_trees`, `compare_checkpoints` | Nested state / Torch files → structure, metadata, diffs |
| Group results | [group_metrics](../scripts/group_metrics.py): `reduce_groups` | Coordinates, groups, reducer → global/per-group metrics |
| Compare tensor artifacts | [compare_tensors](../scripts/compare_tensors.py) | Contract + 2 manifests → metrics (or `--mode nonfinite`) |
| Compare target scores | [compare_target_scores](../scripts/compare_target_scores.py) | Contract + score records → NLL and logprob errors |
| Compare distributions | [compare_distributions](../scripts/compare_distributions.py) | Contract + manifests → top-100 union/tail metrics |
| Query remote distributions | [query_distributions](../scripts/query_distributions.py) | Source inventories + union queries → metrics (arrays stay at source) |
| Compare assistant-body scores | [compare_scores](../scripts/compare_scores.py) | Cache-off scoring artifacts → metrics and execution checks |
| Compare diffusion media | [compare_media](../scripts/compare_media.py) | Paired image/video arrays → SSIM, PSNR, temporal diff cosine |
| Judge results | [acceptance](../scripts/acceptance.py) | Comparator reports → verdict and route ([limits](acceptance.md)) |
| Validate artifacts | [validate_artifacts](../scripts/validate_artifacts.py) | Contract + manifest → validity and coverage |
| Export / compare tensor views | [tensor_artifacts](../scripts/tensor_artifacts.py) | Rank inventories / view pairs → logical manifests / comparisons |
| Capture inference | [inference_capture](../scripts/inference_capture.py) | Fixed tokens + native logits → validated histories/scores |
| Capture module boundaries | [capture_boundaries](../scripts/capture_boundaries.py): `BoundaryCapture`, `replay_module` | Eager Torch model + module paths → token-subset arrays, replayable calls ([layerwise](layerwise.md)) |
| Plan msProbe capture | [msprobe_capture](../scripts/msprobe_capture.py): `plan_modules` | Modules + sizes → bounded L0 plan ([integration](layerwise.md#integrate-and-verify)) |
| Probe runtime | [runtime_probe](../scripts/runtime_probe.py) | Imports / selected files → runtime evidence / identity cache |
| Record execution | [record_run](../scripts/record_run.py) | Argv + execution JSON → receipt, logs, failure summary |
| Find prepared resources | [resource_catalog](../scripts/resource_catalog.py) | Resource identities + receipt → verified lookup |
| Run / resume a plan | [workflow](../scripts/workflow.py): `run`, `status` | Dependency plan + workspace → reuse, execution, `next_action` |
| Collect / package evidence | [evidence_bundle](../scripts/evidence_bundle.py) | Remote files → verified local files; portable ZIP |
| Replay evidence | [replay_bundle](../scripts/replay_bundle.py) | Bundle + replay spec → reproduced reports |

### Comparator rules

- **Adapters own alignment**: Semantic correspondence, masks, shifts, input/state, and dtype identity live in adapters (for `compare_trees(..., leaf_adapter=...)`, return `{dtype: native_dtype, values: exported_array}` to preserve dtype). Equal names/shapes do not imply correspondence.
- **Numeric precision & contracts**: `exact_equal` requires finite equal values + equal dtypes; all other metrics compute in FP64. Keep `thresholds: null` in comparator contracts; judge only with [acceptance.md](acceptance.md).
- **Manifest CLI conventions**: Run `compare_tensors.py`, `compare_target_scores.py`, `compare_distributions.py`, and `compare_scores.py` from the skill directory with fresh `--output` paths (`--contract`, `--side-a`, `--side-b`). Put shared settings in `common`, intentional differences in `side_conditions`, and actual rank settings/versions per rank (checked by [conditions.py](../scripts/conditions.py)). Exit codes: `0=metrics`, `1=unavailable`, `2=CLI error`.
- **Array & tree CLI conventions**: In `array_compare.py` (`--metrics`) and `tree_compare.py`, use `--all-findings` to emit every differing coordinate (and `groups={name: array_names}` / `--groups` in `array_compare.py` for single-scan grouped reports). Note: `tree_compare.py` uses exit codes `0`/`2`.
- Examples: [fixed-history inference](../examples/fixed-history-inference.md) · [gradient comparison](../examples/compare_gradients.py).

```sh
python scripts/compare_tensors.py --contract gradients.json --side-a a.json --side-b b.json --output report.json
python scripts/compare_tensors.py --contract gradients.json --side-a a.json --side-b a-repeat.json --output repeat.json
python scripts/acceptance.py --report report.json --noise-for report.json repeat.json \
  --sides A B --dtype fp32 --exact-report exact.json --output acceptance.json
```

## Shared tasks

Execution, resource identity, and evidence transport live in shared `tools/` (the scripts here are direct entrypoints).

- **Identity & launch JSON**: Cache runtime probes with `runtime_probe.save_identity(paths, manifest, results)` / `check_identity(manifest)`. Reuse one literal execution JSON for preflight and capture (`null` env value removes an inherited variable):
  ```json
  {"argv_prefix":["/env/bin/python"],"path_prepend":["/env/bin"],"env":{"HF_HUB_OFFLINE":"1"}}
  ```
- **Readiness**: Check `/ready: true` on the capture receipt (or preflight receipt when split).

### Wait for native execution

- Track every submitted job to native terminal status in the same session (notifications, bounded wait, or periodic checks while advancing independent work). Never end a session just to wait.
- Record commands with `record_run.py` (failures emit log tails + `failure_class`, e.g., `out_of_memory`, `import_error`, `collective_timeout`, `unsupported_operation`):
  ```sh
  python scripts/record_run.py --execution environment.json --output-root runs --side SIDE --task capture --timeout 300 -- COLLECTOR ARGS
  ```
- Fetch terminal artifacts in one verified transfer per side (large arrays stay at source):
  ```json
  {"transport":["ssh","HOST","bash -lc 'python3 -I -'"],"source_dir":"/work/native-run","include":["*.json","*/command.json","*/stderr.bin"]}
  ```
  ```sh
  python scripts/evidence_bundle.py fetch fetch.json NEW_SIDE_DIRECTORY
  ```
- **Workflow plans (`workflow.py`)**: Initialize via `workflow.py init --task inference|sft|rl [--profile nb-default-v1|nb-diffusion-v1] --sides A,B --output plan.json` (diffusion uses `--task inference --profile nb-diffusion-v1`; or run `python -B -m tools.bootstrap_case` from checkout root), then execute concurrently:
  ```sh
  python scripts/workflow.py run --plan task.json --workspace work [--jobs 2]
  python scripts/workflow.py status --plan task.json --workspace work
  ```
  - Declare adapter scripts, configs, and local runtime identity files in `inputs` (the engine hashes declared inputs/executables, not arbitrary CLI flags or installed packages—refresh identity files when remote runtimes change).
  - Declare the **full capture directory** as output so array/rank-log changes invalidate reuse.
  - Default repeats pass `--side-id A-repeat`: declare `A-repeat` in `expected_ranks` and `side_conditions` with A's settings and pair via `--noise-for` in [acceptance.md](acceptance.md). See [workflow_demo.py](../examples/workflow_demo.py).

### Recover an interrupted stage

1. Rerun the exact same `--plan` and `--workspace`.
2. If `blocked_actions` reports `observe` (still-live local child), keep its dependents blocked, do **not** rerun prerequisites, and advance only independent work within remaining budget. For remote jobs, reconcile native status on the remote host (launcher exit ≠ job completion).
3. Reuse landed terminal results only after input, runtime, device, output, and coverage checks pass; log recovery separately from the failed wrapper.
4. Use `--refresh STAGE` only after reconciling live attempts in that stage/descendants (descendants rerun; unrelated stages stay cached).

## Portable evidence

Pack selected files with verified SHA-256 and sizes (replay needs `REPLAY.json`; see [replay_bundle.py](../scripts/replay_bundle.py)):

```sh
python scripts/evidence_bundle.py pack SOURCE_DIR NEW.zip
python scripts/evidence_bundle.py verify NEW.zip
python scripts/replay_bundle.py --bundle NEW.zip --output-root runs
```

## Coordinates

- Pair target scores by `(sample, target_pos, token)`, distributions by `(sample, pred_pos)`, and tensors by `(logical_tensor, element)` (causal inference: `pred_pos = t - 1` predicts `target_pos = t`).
- For `stage: observations`, declare logical `coordinates` (sample/token slice, boundary, invocation, stage) in the contract and both manifests.
- Reconstruct logical coordinates across shards, packed batches, and fused projections; exclude padding, deduplicate identical replicas, keep differing replicas as explicit views, and distinguish absent gradients from zero gradients.

## Target-token scores

Over $N$ valid targets with logprobs $\ell_{a,i},\ell_{b,i}$ and $e_i = |\ell_{a,i}-\ell_{b,i}|$:

$$\mathrm{NLL}_{s} = -\frac{1}{N}\sum_{i=1}^{N} \ell_{s,i}$$

Report each side's NLL, $|\mathrm{NLL}_a-\mathrm{NLL}_b|$, MAE, P99 (linear at $0.99(N-1)$), and max error with its coordinate (using global valid-target count; native loss keeps its implemented reduction).

## Tensors

Compute paired metrics in FP64:

| Metric | Definition |
|---|---|
| L2 error | $\lVert a-b\rVert_2$ |
| RMSE | $\lVert a-b\rVert_2/\sqrt{N}$ |
| Cosine | $a^\top b/(\lVert a\rVert_2\lVert b\rVert_2)$ (`null` if either norm is 0) |
| Norm ratio | $\lVert b\rVert_2/\lVert a\rVert_2$ |
| Max abs error | $\max_i \lvert a_i-b_i\rvert$ |

- **Hidden states**: Also report per-valid-token cosine mean, P1, and min (global cosine can mask bad tokens).
- **Parameter updates**: Compute $\theta_{\text{after}}-\theta_{\text{before}}$ promoted to at least FP32.
- **Diffusion / video tensors** ([diffusion.md](diffusion.md)): `compare_tensors.py` accepts only `observations|gradients|postclip-gradients|updates`, so compare `diffusion-step`, `diffusion-latent`, and `diffusion-pixel` arrays via `array_compare.py --metrics` (which computes `rel L2` = $\lVert a-b\rVert_2 / \max(\lVert a\rVert_2, \lVert b\rVert_2)$) and pass them to `acceptance.py --profile nb-diffusion-v1 --array-report STAGE PATH` alongside `compare_media.py` scalar reports.
- **NaN / Inf**: Run `compare_tensors.py --mode nonfinite` and report anomaly counts + paired-finite coverage alongside finite-subset metrics.
