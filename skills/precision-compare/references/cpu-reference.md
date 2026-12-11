# CPU reference collection

Use this recipe whenever comparing a single accelerator against a deterministic
CPU reference (`card-cpu` dispatch or `workflow.py init --mode cpu-ref` /
`--mode cpu-fp64`).

## Choose the CPU role first

1. **Golden numerical reference (default for single-accelerator checks):**
   - When the accelerator runs an accelerator-focused serving or training engine
     (`vLLM`, `vLLM-Ascend`, `SGLang`, `TensorRT-LLM`, `MindIE-LLM`, `LMDeploy`,
     `MindSpeed-LLM`, `FlashInfer`), **do not spend budget porting or compiling
     that engine for CPU** unless the user explicitly asks to test its CPU
     backend.
   - Run **native PyTorch / Transformers / Diffusers eager CPU** on the exact
     same checkpoint weights and frozen inputs, and record the intentional
     backend difference (`accelerator engine ↔ PyTorch eager CPU`) in the
     comparison contract.
2. **Same-framework CPU backend:**
   - Use only when the target framework natively supports deterministic CPU
     execution (`PyTorch`, `Transformers`, `Diffusers`, `llama.cpp`, `PEFT`,
     `TRL`, `Accelerate`) or when the task specifically evaluates that engine's
     CPU backend.

## Plan RAM and precision before loading weights

Run the standard planner before initializing or loading a model on CPU:

```sh
python tools/cpu_reference.py plan --framework vLLM --task inference \
  --checkpoint-bytes <bytes> --output cpu-reference-plan.json
```

- **CPU FP64 (`cpu-fp64`)**: default when `params * 8 * 1.6` fits within 75% of
  available host RAM.
- **CPU FP32 (`cpu-fp32`)**: recorded fallback when FP64 exceeds host RAM (still
  strictly higher precision than BF16/FP16 accelerator compute). Initialize the
  plan with `workflow.py init --mode cpu-ref --cpu-dtype fp32`.
- **Bounded scope (`bounded-layer-or-window`)**: when even full-model FP32
  exceeds host RAM (e.g. large 30B+ or video checkpoints on small-RAM hosts),
  narrow the contract to bounded prompt/step length or isolated layer/module
  replays and record the narrowed scope explicitly.

## Protocol rules across the workflow

- **Single-platform handoff (`card-cpu`)**: Only one platform access entry is
  required; do not block waiting for a second remote host (`b-access`).
- **Acceptance dtype**: Pass the accelerator's compute dtype (`--dtype bf16` or
  `fp16`) to `acceptance.py`, never the CPU reference dtype.
- **Repeat noise**: Deterministic CPU reference captures do not require a
  same-side repeat run; keep the repeat capture on the accelerator side.
- **Determinism**: Fix `OMP_NUM_THREADS`, `MKL_NUM_THREADS`,
  `OPENBLAS_NUM_THREADS`, `PYTHONHASHSEED=0`, and enable deterministic PyTorch
  algorithms before capture.
- **Input parity**:
  - For LLM inference (`vLLM`/`SGLang` ↔ `Transformers CPU`): verify identical
    checkpoint SHA-256, exact token IDs, BOS/chat template, position IDs,
    attention mask, and raw pre-sampling full-vocabulary logprobs.
  - For Diffusion/DiT (`Diffusers`/native ↔ CPU): freeze and share initial noise
    `.npy`, timestep schedule, CFG scale, and condition embeddings.
