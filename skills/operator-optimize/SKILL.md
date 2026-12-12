---
name: operator-optimize
description: Bring a localized operator closer to its FP64 reference via configuration, backend selection, or custom kernels (Triton, CUDA, Ascend C, optional cannbot), reporting precision and paired speed for every kept variant.
---

# Operator optimization

Run tools from this skill directory (`--help` shows CLI options). Read [handoff.md](references/handoff.md) for input schema and [backends.md](references/backends.md) for case-private kernel loading.

| Purpose | Tool | Output |
|---|---|---|
| Score variants vs. FP64 and dtype floor + paired timing | [kernel_check.py](scripts/kernel_check.py) | Error vs. FP64, reproducibility, paired latency |
| Optional Ascend single-op delegation (agent choice) | [cannbot_handoff.py](scripts/cannbot_handoff.py) | Bounded `cannbot-request.json` and ingested `kernel_check.py` spec |
| Optional GPU-guided NPU training graph delegation (agent choice) | [trainbridge_handoff.py](scripts/trainbridge_handoff.py) | Bounded `trainbridge-request.json` and candidate verification queue |

## Entry

<entry_gate>

Enter only after diagnosis localizes one operator and runs `precision-repair`'s `operator_verdict.py` on captured operands (an original-workload `gap` alone does not trigger entry):

| Local FP64 reading | Action |
|---|---|
| `a_deviates`, `b_deviates`, or `shared_policy` (outside bound) | **Required** (regardless of `operator_optimize.enabled`) |
| `not_the_source` (within bound) + `operator_optimize.enabled` | **Optional**: move closer to FP64 |
| `not_the_source` + disabled | **Skip**: continue diagnosing any unexplained failure |

</entry_gate>

## Optimize

1. **Reproduce baseline**: Rerun `operator_verdict.py` on handoff operands; benchmark the original operator on the target host.
2. **Try cheapest variants first**: Config switch → backend/kernel selection → upstream fix version → framework slow fix (higher-precision composed ops). Measure each as a variant.
3. **Write or delegate a custom kernel** only when no cheap variant meets the bound or speed target:
   - **GPU**: Triton first; CUDA only if Triton cannot express it.
   - **Ascend NPU**: Optionally probe installed tools via `python -B -m tools.discover_plugins --stage operator-optimize --case-dir .` and choose freely among `FlagGems` (drop-in), [cannbot_handoff.py](scripts/cannbot_handoff.py) (single-op), [trainbridge_handoff.py](scripts/trainbridge_handoff.py) (training graph fusion), or direct `triton-ascend` / Ascend C / `torch_npu` custom op ([guide](references/backends.md#optional-efficiency-plugins-agent-choice-fail-fast-fallback)).
   - Match the model's reference semantics (reduction dtype, rounding point, epsilon placement, weight offset); higher-than-reference precision is a separate variant.
4. **Measure rigorously**: Screen on captured operands; benchmark kept variants + baseline on captured, random, and edge shapes with ≥2 real repeats and paired timings on the same host/session (no offline proxies or duplicated outputs). Omit `bound` in `kernel_check.py` to use the same default $c \cdot u(\text{dtype}) \cdot \sqrt{\text{reduction}}$ formula as `operator_verdict.py`; pass an explicit `bound` when diagnosis used a custom bound or justified override.
5. **Iterate within budget**: Stay within `operator_optimize.max_attempts` and granted accelerator hours; keep every attempt's source, spec, and report.
6. **Verify end to end**: Load each kept variant into the original native workload and report acceptance metrics, FP64/FP32 distance (if available), throughput/step time, TTFT/TPOT (serving), peak memory, and non-regression.

### Hard rules

<guardrails>

- **Target FP64, never the peer platform**: Matching the peer stack only copies its rounding errors.
- **Success criteria**: Required optimization passes when a variant is within bound and no worse than the slow fix on all checked shapes (end-to-end effect is measured and reported; acceptance need not pass). Optional optimization succeeds when it moves its side closer to FP64 end to end.
- **Keep precision wins**: Do not discard an in-bound variant solely for being slower; record screened-out attempts and reasons. If none meets the bound, report the best variant, remaining distance, and next idea.
- **Strict isolation**: Install toolchains/kernels only in case-private environments and load as operator overrides—never edit shared images, drivers, or system packages (missing case-private toolchain = access blocker).

</guardrails>

## Deliver a round

<delivery_contract>

Package with [operator_optimization.py](../precision-compare/scripts/operator_optimization.py). For sharing rules, see [community-records.md](../precision-compare/references/community-records.md#operator-variants).

| Field / status | Requirement |
|---|---|
| `result/optimize/<operator>/` | Save handoff, source, spec, report, timing, and native results; log attempts in `diagnosis.json`. |
| `open.json` vs. `handoff.json` | Put `round_status`, `remaining_distance` (`relative_rmse`, `bound`, `excess`), `variants_not_yet_tried`, and `next_step` in `open.json`; update `slow_fix.report` and `reproduce.kernel_check` in `handoff.json` (`operator_optimization.py scaffold` reads `issue`, `entry`, `slow_fix`, and `reproduce` exclusively from `handoff.json`). |
| `handoff_open` | Use when coverage, timing, or end-to-end results are missing; keep measurements and name the next missing check. |
| `round_delivered` | Use when required measurements exist; include a slug `candidate_id` on every variant (including baseline), equal timing sample counts matching baseline, per-kept-change `end_to_end` (`status=measured`, `verdict`, `evidence`, numeric metrics), and a non-empty top-level `--end-to-end` round summary. Never conflate measured failures with missing checks. |
| Drafts & delivery | Draft only verified source that improves toward reference and applies cleanly (mark unverified checks pending). Deliver current evidence immediately; original acceptance stays separate and server owns precision tiers/recommendations. |

</delivery_contract>
