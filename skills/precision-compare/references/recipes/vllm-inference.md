# Recipe: vLLM / Serving Engine Inference (NVIDIA, Ascend 910C, CPU Guard)

## Scope

- **Frameworks**: `vLLM`, `vLLM-Ascend`, `SGLang`, `TensorRT-LLM`, `MindIE-LLM`, `LMDeploy`
- **Task**: `inference` (`nb-default-v1`)

## Hardware matrix

| Hardware | Collection path | Key rules |
|---|---|---|
| **Ascend 910C** (`vLLM-Ascend`) | Native `vLLM` + `vllm-ascend` | Bind node-local scratch for CANN/Triton caches; record `enforce_eager` / ACLGraph mode, TP size, KV dtype, and `torch-npu` / CANN versions. |
| **NVIDIA GPU** (`vLLM`) | Native `vLLM` | Record exact attention backend (FlashAttention / FlashInfer), CUDA version, TP size, KV dtype; set `CUBLAS_WORKSPACE_CONFIG=:4096:8`. |
| **CPU (single-card vs CPU)** | **Redirect to PyTorch/Transformers eager CPU** | **Do not compile or port `vLLM-CPU`** unless the task explicitly tests vLLM's CPU backend. Run `tools/cpu_reference.py plan --framework vLLM --task inference` and compare card vLLM outputs against deterministic PyTorch/Transformers CPU FP64/FP32 on identical token IDs and checkpoint weights. |

## Standard capture contract

1. Freeze exact token IDs, BOS/chat template, and fixed continuation tokens before launch.
2. Disable sampling transforms; capture raw full-vocabulary logprobs (`prompt_logprobs` + output `logprobs`) before `top_p`/`top_k`/temperature distortion.
3. Account for vLLM's initial `None` prompt entry and chunked-prefill coordinate offsets before calling `compare_target_scores.py` and `compare_distributions.py`.
4. Keep same-side repeat noise capture on the accelerator side (`--noise-for`); omit repeat on deterministic CPU reference.
