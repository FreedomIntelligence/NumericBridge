# Load a kernel as an operator override

Keep the framework's call site intact and replace only the operator behind it inside a case-private environment. Record how each variant is loaded so the original workload runs identically with and without it.

| Stack | Override point | Kernel language |
|---|---|---|
| PyTorch eager (GPU or NPU) | Module `forward`, or `torch.library` implementation for the op's dispatch key | Triton, CUDA extension, Ascend C via `torch_npu` custom op |
| vLLM | Layer custom op (`CustomOp.forward_cuda` / `forward_native`) | Triton, CUDA |
| vLLM-Ascend | Layer `forward_oot`, or its registered `torch.ops` call | `triton-ascend`, Ascend C |
| Transformers | Modeling class method or kernel hook | Triton, CUDA, Ascend C |

## Optional `cannbot` interface (Ascend NPU)

Like `msprobe` for layerwise capture, `cannbot` is an optional Ascend kernel optimization backend with no hard runtime dependency. Use it only on Ascend NPU when available in the authorized environment:

| Situation | Generator |
|---|---|
| Ascend NPU with `cannbot` available (CLI / MCP / skill) | Optional `cannbot` via [`cannbot_handoff.py`](../scripts/cannbot_handoff.py) |
| Ascend NPU without `cannbot`, or simple elementwise/reduction ops | Direct `triton-ascend`, Ascend C, or `torch_npu` custom op |
| GPU (CUDA / Triton) | Direct Triton or CUDA extension |

**Delegation flow:**
1. Export a bounded request from `handoff.json` (`python scripts/cannbot_handoff.py plan --handoff handoff.json --output-dir DIR [--bound X] [--max-attempts N] --output cannbot-request.json`), passing `--bound` explicitly from `operator-verdict.json` (since `handoff.json` does not carry `bound`) so `cannbot` receives exact shapes, operand SHA-256s, FP64 reference semantics, precision bound, and attempt budget.
2. Run `cannbot` strictly inside the case-private directory; never modify shared images or system CANN toolchains.
3. Convert `candidates.json` into a `kernel_check.py` spec (`python scripts/cannbot_handoff.py ingest --request REQ --candidates CAND --base-spec SPEC --output OUT`), replace any `cannbot`-reported `timing_ms` with fresh interleaved same-session timings matching baseline's sample count, and run `kernel_check.py` + native end-to-end checks. Self-reported `cannbot` scores never replace NumericBridge verification.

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
