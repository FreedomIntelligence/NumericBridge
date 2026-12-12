# Load a kernel as an operator override

Keep the framework's call site intact and replace only the operator behind it inside a case-private environment. Record how each variant is loaded so the original workload runs identically with and without it.

| Stack | Override point | Kernel language |
|---|---|---|
| PyTorch eager (GPU or NPU) | Module `forward`, or `torch.library` implementation for the op's dispatch key | Triton, CUDA extension, Ascend C via `torch_npu` custom op |
| vLLM | Layer custom op (`CustomOp.forward_cuda` / `forward_native`) | Triton, CUDA |
| vLLM-Ascend | Layer `forward_oot`, or its registered `torch.ops` call | `triton-ascend`, Ascend C |
| Transformers | Modeling class method or kernel hook | Triton, CUDA, Ascend C |

## Optional efficiency plugins (agent choice, fail-fast fallback)

Probe available environment tools first with `python -B -m tools.discover_plugins --stage operator-optimize --case-dir .` (never assume a plugin is installed). The agent decides freely between the default hand-written path and optional plugins—take the default path directly for simple ops, fall back immediately after 1 plugin/install failure, and **always** verify returned code through NumericBridge's own `kernel_check.py` and `acceptance.py`.

| Priority | Tool / backend | Activation & footprint | Scope & when to choose | Interface / install policy |
|---|---|---|---|---|
| **0. Profile digest** | `summarize_profile.py` + `msProf` / PyTorch Profiler / `nsys` | **`default_on`** (zero install/storage cost when profiler preinstalled) | Large traces (>50 KB) → condense to Top-10 hotspots & Cube/Vector/Comm share before picking targets | `python -B -m tools.summarize_profile --input TRACE` (`preinstalled_only`) |
| **1. Drop-in op** | `FlagGems` | **`default_on` if preinstalled**, else **`opt_in`** (`medium_pip_pkg`) | Ready-made cross-chip Triton op (GPU + Ascend NPU) before writing a custom kernel | `pip_no_deps_guarded` (only with `routine-setup`, free disk, and zero `torch`/`torch_npu` drift; re-check `check_env_parity.py`) |
| **2. Single-op kernel** | `CANNBot` (Ascend NPU) | **`opt_in`** (`heavy_toolchain_or_service`) | Complex single slow/inaccurate Ascend op needing automated Ascend C / `triton-ascend` candidates | [`cannbot_handoff.py`](../scripts/cannbot_handoff.py) (`preinstalled_only`) |
| **3. Training graph** | `TrainBridge` (Ascend NPU) | **`opt_in`** (`light_clone_mb`, ~10–30 MB in `<case_dir>/plugins/`) | Whole-graph training fusion/throughput recovery guided by GPU `torch.compile` IR + profile hotspots | [`trainbridge_handoff.py`](../scripts/trainbridge_handoff.py) (`clone_private_only`) |
| **Default** | Direct Triton / CUDA / `triton-ascend` / Ascend C | Built-in default | Simple elementwise/reduction ops, GPU targets, or whenever plugins are absent/fail | Built-in default path |

**`cannbot` single-op delegation flow:**
1. Export a bounded request from `handoff.json` (`python scripts/cannbot_handoff.py plan --handoff handoff.json --output-dir DIR [--bound X] [--max-attempts N] --output cannbot-request.json`), passing `--bound` explicitly from `operator-verdict.json` (since `handoff.json` does not carry `bound`) so `cannbot` receives exact shapes, operand SHA-256s, FP64 reference semantics, precision bound, and attempt budget.
2. Run `cannbot` strictly inside the case-private directory; never modify shared images or system CANN toolchains.
3. Convert `candidates.json` into a `kernel_check.py` spec (`python scripts/cannbot_handoff.py ingest --request REQ --candidates CAND --base-spec SPEC --output OUT`), replace any `cannbot`-reported `timing_ms` with fresh interleaved same-session timings matching baseline's sample count, and run `kernel_check.py` + native end-to-end checks. Self-reported `cannbot` scores never replace NumericBridge verification.

**`trainbridge` training-graph delegation flow:**
1. Summarize NPU profiling data with `python -B -m tools.summarize_profile --input OP_SUMMARY.csv --output profile-summary.json` and export a bounded request (`python scripts/trainbridge_handoff.py plan --model MODEL --task sft|rl|diffusion-train --framework FW --output-dir DIR --gpu-evidence-json GPU_IR.json --profile-summary-json profile-summary.json --output trainbridge-request.json`).
2. Run TrainBridge strictly inside `<case_dir>/plugins/` / `DIR`; never mutate shared images.
3. Ingest returned candidates (`python scripts/trainbridge_handoff.py ingest --request REQ --result DIR/candidates.json --output trainbridge-ingest.json`), re-verify precision with `acceptance.py --profile <profile>` on frozen inputs, and measure fresh interleaved ABBA step timings. Self-reported speedups are never trusted.

## Rules

- **Private injection**: Patch via a case-directory module (plugin or `sitecustomize` on case `PYTHONPATH`); never edit packages in shared images.
- **Env-var switch**: Select the variant via an import-time environment variable so one build runs baseline, slow fix, and every kernel; record the variable in the command receipt.
- **Activation check**: Count calls or verify the dispatched function on the first forward; fail the run if call count is `0`.
- **Execution mode**: Preserve the original graph/compile mode; if a variant requires eager mode, declare it and time the baseline in eager mode too.
- **Private caches & offline builds**: Build toolchains/kernels under the case directory (`TRITON_CACHE_DIR`, `TORCH_EXTENSIONS_DIR`, CANN kernel cache). On offline hosts, use image toolchains or approved transferred wheels/sources and record versions.

## Timing

- **Operator timing**: Run on original hardware and shapes, sync device before reading the clock, discard warmup iterations, interleave variants in one session with equal sample counts per variant, and pass raw per-iteration samples to `kernel_check.py`.
- **Metadata**: Record shareable `host`/`session` IDs (no connection details), device, driver, toolkit, framework versions, and non-negative integer `timing.conditions.warmup`.
- **Repeats & coverage**: Save each independent repeat to its own output path (never reuse paths/aliases; the checker uses the worst error across repeats). Measure any slow fix on **every** compared shape (partial overlap is insufficient).
- **End-to-end**: Pair speed (tokens/s or step time, TTFT/TPOT for serving) and peak memory on the original workload against a same-host baseline.
