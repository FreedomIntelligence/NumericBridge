# Recipe: vLLM / Serving Engine Inference (NVIDIA, Ascend 910C, CPU Guard)

## Scope

- **Frameworks**: `vLLM`, `vLLM-Ascend` (plus CPU redirect guard for `SGLang`, `TensorRT-LLM`, `MindIE-LLM`, `LMDeploy`; see [inference integration](../inference.md#framework-integration) for their native accelerator paths)
- **Task**: `inference` (`nb-default-v1`)

## Hardware matrix

| Hardware | Collection path | Key rules |
|---|---|---|
| **Ascend 910C** (`vLLM-Ascend`) | Native `vLLM` + `vllm-ascend` | Bind node-local scratch for CANN/Triton caches ([native vLLM worker](../automation.md#native-vllm-worker)); set `VLLM_USE_V1=1` and `PYTHONHASHSEED=0`; record `enforce_eager` / ACLGraph mode, TP size, KV dtype, and `torch-npu` / CANN versions. |
| **NVIDIA GPU** (`vLLM`) | Native `vLLM` | Record exact attention backend (FlashAttention / FlashInfer), CUDA version, TP size, KV dtype; set `CUBLAS_WORKSPACE_CONFIG=:4096:8`. |
| **CPU (single-card vs CPU)** | **Redirect to PyTorch/Transformers eager CPU** | **Do not compile or port accelerator serving engines (`vLLM`, `SGLang`, `TensorRT-LLM`, `MindIE-LLM`, `LMDeploy`) to CPU** unless explicitly testing a CPU backend. Run `python -B -m tools.cpu_reference plan --framework vLLM --task inference --checkpoint-bytes <bytes> --output cpu-reference-plan.json` and compare card outputs against deterministic PyTorch/Transformers CPU FP64/FP32 on identical token IDs and weights. |

## Standard capture contract

1. Freeze exact token IDs, BOS/chat template, and fixed continuation tokens before launch.
2. Disable sampling transforms; capture raw pre-sampling logprobs (`prompt_logprobs` + output `logprobs`) before `top_p`/`top_k`/temperature distortion. Note that vLLM caps `prompt_logprobs`/`logprobs` to `max_logprobs` (default 20): use `scripts/adapters/vllm_capture.py` for prompt target scores (handles initial `None` alignment), and override `max_logprobs` or capture raw logits per [inference integration](../inference.md#framework-integration) when full-vocabulary distributions are required for `compare_distributions.py`.
3. Account for vLLM's initial `None` prompt entry and chunked-prefill coordinate offsets before calling `compare_target_scores.py` and `compare_distributions.py`.
4. Keep same-side repeat noise capture on the accelerator side (`--noise-for`); omit repeat on deterministic CPU reference. See [inference](../inference.md), [CPU reference](../cpu-reference.md), and [acceptance](../acceptance.md).
