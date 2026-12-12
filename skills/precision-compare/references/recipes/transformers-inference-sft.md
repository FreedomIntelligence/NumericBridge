# Recipe: Transformers / PyTorch Inference & SFT (NVIDIA, Ascend 910C, CPU)

## Scope

- **Frameworks**: `Transformers`, `PyTorch`, `PEFT`, `Accelerate`
- **Tasks**: `inference`, `sft` (`nb-default-v1`)

## Hardware matrix

| Hardware | Collection path | Key rules |
|---|---|---|
| **NVIDIA GPU** | Native PyTorch eager | Fix `attn_implementation` (`eager` / `sdpa` / `flash_attention_2`), record `torch.backends.cuda.matmul.allow_tf32`, use `torch.use_deterministic_algorithms(True)` where supported. |
| **Ascend 910C** | Native `torch_npu` eager | Record `torch`, `torch_npu`, CANN, and `attn_implementation`; disable unintended fused-op fallback differences or record them explicitly. |
| **CPU** | Native PyTorch CPU FP64/FP32 | Run `python -B -m tools.cpu_reference plan --framework Transformers --task inference\|sft --checkpoint-bytes <bytes> --output cpu-reference-plan.json` to select `fp64` vs `fp32` within host RAM; pin `OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `TOKENIZERS_PARALLELISM=false`, and `PYTHONHASHSEED=0`. |

## Standard capture contract

- **Inference**: Use `model.eval()` + `torch.no_grad()`, replay frozen token IDs/masks, and capture raw logits/logprobs via `scripts/adapters/transformers_capture.py` (standard cache-off capture) or `scripts/inference_capture.py` (fixed-history cached decoding).
- **SFT**: Disable dropout, freeze exact sample order/masks/labels, capture per-step loss (`scalar-metrics`), global & per-tensor gradients (`compare_tensors.py`, stage `gradients`), and parameter updates (`stage: updates`) plus optimizer recomputation check. See [inference](../inference.md), [SFT](../sft.md), and [acceptance](../acceptance.md).
