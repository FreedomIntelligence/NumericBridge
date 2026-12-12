# Inference

## Collection

- **Align contract**: Replay identical token IDs, position IDs, attention masks, and prediction positions; verify checkpoint, tokenizer, config, and numerical settings. At prediction position $t-1$, collect the distribution predicting $x_t$.
- **Target scores**: Save labels, logical positions, and full-vocabulary-normalized logprobs.
- **Distributions**: Use full-vocabulary-normalized scores **before** sampling processors, preserving model-defined scaling/softcapping.
- **Logit derivation & storage**: Declare the FP32/FP64 derivation policy, record native score dtype separately, store full rows or queryable arrays with vocabulary mapping, and retain requested label scores even outside the top 100.

### Full forward

Cache-off scoring: run eval/no-grad in the native forward pass at the requested positions; record cache flags and forward shapes.

### Cached execution

Feed the same predetermined continuation while each side evolves its native cache. Record prefill/decode stages, batching, cache settings, and context length. For generated continuations, pair scores only while token histories match.

## Framework integration

Record attention backend, TP, KV and recurrent-state dtypes, graph/cache/chunking, and batching. Map reordered requests and chunks to absolute prediction positions (prompt token $x_t$ uses position $t-1$; final prefill row supplies the first output distribution; account for BOS, templates, and initial prompt entries). Reconstruct vocabulary shards and exclude padding. Inspect the installed implementation whenever score semantics or mappings are unclear:

| Framework / entrypoint | Inspect in the installed implementation |
|---|---|
| PyTorch / [Transformers](https://huggingface.co/docs/transformers/main_classes/text_generation) | Native forward and cache state; raw logits vs. processed generation scores |
| [vLLM](https://docs.vllm.ai/en/latest/api/vllm/sampling_params/) | `prompt_logprobs`, output `logprobs`, raw-score mode, full-vocabulary limits; initial `None` entries, chunk offsets, platform plugins |
| [SGLang](https://docs.sglang.io/docs/basic_usage/sampling_params) | `return_logprob`, `logprob_start_len`, top/selected-ID queries, score transforms; radix-cache and extend/decode behavior |
| [TensorRT-LLM](https://nvidia.github.io/TensorRT-LLM/features/additional-outputs.html) | Execution backend, context/generation logits, vocabulary layout, build/precision settings |
| [LMDeploy](https://lmdeploy.readthedocs.io/en/latest/) | PyTorch/TurboMind backend, native score outputs, request/token/cache mappings |
| [MindIE-LLM](https://github.com/Ascend/MindIE-LLM) | Service/model backend, score access, scheduled request/prefill/decode mappings |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | GGUF/checkpoint identity, quantization, tokenizer conversion, context/logit-row mapping |

**Tools & adaptation:**
- [inference_capture.py](../scripts/inference_capture.py) captures full-vocabulary logprobs before forcing each fixed token, verifies prefill/decode histories, and exports distribution/target-score records (FP32 default; `logprob_dtype='float64'` derives offline from copied native values). Use `validate_generation_scores` to verify context/generation row alignment.
- Other engines: follow [native adaptation](../../framework-adapt/SKILL.md#execute) to locate the native scoring path, score transforms, token/vocab coordinates, and prefill/decode boundaries.

## Metrics

| Observations | Measures |
|---|---|
| Output distributions | Tail-merged Jensen–Shannon divergence, top-1 agreement, probability RMSE, max probability error |
| Target scores | Each side's NLL and absolute difference; logprob MAE, P99, max |
| Coverage | Paired positions/targets, each side's top-100 and union mass; top-100 overlap |

- Exact-equivalence checks: report equality, coverage, and mismatch coordinates.
- Cross-host runs: use [query_distributions.py](../scripts/query_distributions.py) to exchange top-100 inventories, union scores, and tail stats while keeping full arrays at source.
- Retain requested prefill / first-decode / later-decode and context-length breakdowns; judge with [acceptance](acceptance.md).

### Distribution comparison

1. Take each side's top 100 token IDs per position (break exact ties by ascending ID).
2. Form their union $S$ and read both sides' full-vocabulary probabilities on $S$.
3. Collapse all mass outside $S$ into one `other` category; record each side's top-100 mass and union mass.
4. Compute (equal position weights, FP64 log-space mixture in nats; $0 \cdot \log 0 = 0$) with probabilities $p$ and $q$:

| Metric | Per position | Aggregate |
|---|---|---|
| Tail-merged JS divergence | $\frac12\sum_i[p_i\log(p_i/m_i)+q_i\log(q_i/m_i)]$, $m=(p+q)/2$, $i\in S\cup\{other\}$ | Mean, P99, max and coordinate |
| Top-1 agreement | Equal argmax IDs; mismatches record both tokens' probs and each side's top-1/top-2 margin | Fraction and count |
| Probability RMSE | $\sqrt{\sum_{i\in S}(q_i-p_i)^2/\lvert S\rvert}$ | Mean, P99, max |
| Max probability error | $\max_{i\in S}\lvert q_i-p_i\rvert$ | Mean, P99, max and token |
| Mass coverage | Own top-100 and union mass per side | Mean, P1, min |
| Top-100 overlap | $\lvert T_A\cap T_B\rvert/100$ | Mean |
