# Layerwise comparison

Within a confirmed scope (included in any repair request), choose samples, boundaries, collectors, and trials autonomously within the resource budget. Ask only if the comparison question or resource limit changes.

## Collection

Run [capture_boundaries.py](../scripts/capture_boundaries.py) on both sides (identical hooks on GPU and NPU; outputs feed [localize.py](../../precision-repair/scripts/localize.py) and [replay.py](../../precision-repair/scripts/replay.py) directly):

1. **Screen**: Capture block boundaries (`default_boundaries(model)`) on a shared token subset (`valid_tokens(mask, limit=64)`) with `inventory=True` on the first run. Token subsets keep capture cheap while preserving per-token cosine.
2. **Measure repeat noise**: Repeat capture once on one side and pass it as `--noise-a` to filter out run-to-run variance.
3. **Rank & refine**: Run `python ../../precision-repair/scripts/localize.py --side-a A.npz --side-b B.npz --order A.json [--noise-a A-repeat.npz] --output localize.json`, then capture the child modules listed in `next.capture` on both sides (batch multiple candidate intervals into one run).
4. **Replay the leaf**: Capture the leaf call (`save_calls=[path]`) on both sides, run each side's module on both inputs via `replay_module` (plus CPU `dtype=torch.float64` reference) to build the [cross-replay spec](../../precision-repair/examples/causal-replay.md), or use `inject` inside the full model.

**Capture rules:**
- Pair boundaries by **computational meaning**, never module names or call order; keep module path, invocation, direction, rank, and token selection (recorded in the inventory).
- Intermediate deltas include upstream propagation; only same-input replay isolates a module.
- Backward capture: use `directions=('backward',)` (`output` holds the incoming gradient). `first_nonfinite` in the inventory identifies the first NaN/Inf boundary.
- Disabling KV cache simplifies diagnosis but does **not** represent a cached native path.
- Before attributing a native-path difference from hooks, pass a same-side untapped/tapped pilot under the [exact probe gate](../../precision-repair/references/diagnostic-round.md#exact-same-side-probe-control) using actual scheduling and endpoint coordinates; unverified pilots are diagnostic-only.

## Graph execution and msProbe

PyTorch hooks fire only in **eager** execution (CUDA graphs, ACLGraph, `torch.compile`, and compiled serving paths bypass them). Compare eager vs. graph outputs first, or switch to msProbe:

| Situation | Collector |
|---|---|
| Eager PyTorch training or inference (Transformers, TRL, most trainers) | `capture_boundaries.py` |
| ACLGraph whole-network capture, Inductor comparison on Ascend | msProbe |
| vLLM/SGLang serving with dynamic start/stop | msProbe, or eager mode with hooks |
| VeRL/Slime train-inference consistency already wired to msProbe | msProbe |

## Integrate and verify

**msProbe setup:**
1. Pin a `mindstudio-probe` release ([install guide](https://msprobe.readthedocs.io/zh-cn/latest/zh/install_guide/msprobe_install_guide.html)) matching the framework/runtime; test model-class and collector imports before allocating devices.
2. Build L0 substring selectors with [`plan_modules`](../scripts/msprobe_capture.py) from the capture inventory's `modules` sizes.
3. Instantiate `PrecisionDebugger(config_path=...)` in each worker before target calls, bracket execution with `start(model=...)`/`stop()`, and call `step()` after each captured iteration. (Parameter-gradient counters track `grad_fn` triggers, not module calls.)

**Collector verification (all collectors):**
- Trial a small slice first: confirm expected boundaries fire, per-rank files complete, shapes/invocations match the plan, and capture-on vs. capture-off outputs agree.
- Map records to logical coordinates; preserve source paths, unmatched observations, and per-rank coverage.
- Export formal observations as `stage: observations` per [comparison.md](comparison.md).

msProbe references: [capture guide](https://msprobe.readthedocs.io/zh-cn/latest/zh/user_guide/dump/pytorch_data_dump_instruct.html) · [configuration guide](https://msprobe.readthedocs.io/zh-cn/latest/zh/user_guide/dump/config_json_introduct.html)
