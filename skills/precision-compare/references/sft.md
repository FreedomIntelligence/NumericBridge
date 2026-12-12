# SFT

## Collection

- Select requested objective, gradient, clipping, or update stages and their parameter/token coordinates.
- **Target scores**: Save labels, prediction/target positions, and full-vocabulary-normalized logprobs under the native loss mask (including active EOS). Plain CE is the global valid-token mean of negative logprobs; native loss keeps its implemented reduction and auxiliary terms.

### Full-parameter finetuning

Declare the logical parameter inventory (all trainable parameters for full-model requests) with tied-weight mappings and trainable flags. At every stage, retain absent gradients, present-zero gradients, and unchanged updates.

### LoRA

Verify initial adapter values, target modules, rank, alpha/scaling, dropout, bias/modules-to-save, dtype, quantization, and merged state against the contract.
- Use the requested adapter inventory and keep frozen-base identity checks.
- Under zero-B init, retain present-zero first-step A gradients/updates alongside changing B coordinates; capture merged-weight deltas when requested.

### Training stages

| Stage | Capture |
|---|---|
| Objective | Scores, masks, native losses, coefficients, and effective denominators |
| Backward | All present gradients after accumulation, unscale, and sync + presence inventory |
| Clipping (if selected) | Native norm/coefficient and postclip gradients |
| Update | Stored before/after parameters (including unchanged coordinates), applied/skipped event, and optimizer state required to recompute the update |

- Record native parameter, gradient, and master storage dtypes separately from exported/offline-reduction dtypes.
- **Distributed training**: Capture accumulated, unscaled, synchronized gradients from native storage (e.g., Megatron `main_grad`), postclip gradients before optimizer mutation, and stored parameters after mutation and copy-back; map shards/replicas via [coordinate rules](comparison.md#coordinates).
- **Continuation / optimizer-state runs**: Establish initial state (parameters, moments, step, scheduler, RNG, data position) from checkpoint/trajectory evidence and compare the requested cold/restored trajectories.

## Framework integration

Inspect the installed implementation whenever capture or reduction semantics are unclear:

| Framework / entrypoint | Inspect in the installed implementation |
|---|---|
| PyTorch training loop | Batch prep, model/loss call, optimizer boundaries; native label shift, mask, accumulation, reduction |
| [Transformers Trainer](https://huggingface.co/docs/transformers/main_classes/trainer) | Data collator, `compute_loss`, `training_step`, optimizer; effective labels and accumulation denominators |
| [TRL SFTTrainer](https://huggingface.co/docs/trl/sft_trainer) | Formatting/packing, completion/assistant masks, loss path, PEFT trainable state |
| [LLaMAFactory](https://github.com/hiyouga/LlamaFactory) | SFT workflow, resolved template, full/LoRA config, resulting trainer/model |
| [ms-swift](https://github.com/modelscope/ms-swift) | SFT entrypoint, training backend, template/loss settings, tuner state |
| [Axolotl](https://docs.axolotl.ai/) | Resolved config, preprocessing/packing, effective labels, adapter state |
| [Megatron Bridge](https://docs.nvidia.com/nemo/megatron-bridge/latest/training/peft.html) | Finetuning entrypoint, checkpoint/adapter conversion, logical tensor mapping |
| [MindSpeed-LLM](https://github.com/Ascend/MindSpeed-LLM) | Finetuning workflow, backend, checkpoint conversion, parameter/gradient storage |

Resolve the distributed backend (FSDP/ZeRO shard & optimizer ownership, offload, sync; Megatron TP/PP/CP/DP/EP layouts). For other frameworks, follow [native adaptation](../../framework-adapt/SKILL.md#execute) to locate effective labels, loss reduction, and trainable-parameter storage.

## Metrics

| Observations | Measures |
|---|---|
| Target scores | Each side's NLL and absolute difference; logprob MAE, P99, max |
| Native objective | Each side's loss components and relative differences |
| Gradients, postclip gradients, updates | L2 error, RMSE, cosine, norm ratio, max abs error; worst per-tensor cosine and norm ratio |
| Optimizer | Each side's update recomputed from its own gradient and state (relative error) |
| Coverage | Valid targets, paired parameters/elements, gradient presence, optimizer events; LoRA adapter coverage and frozen-base checks |

Definitions: [comparison.md](comparison.md). Verdict: [acceptance.md](acceptance.md) (`--optimizer adaptive` for Adam-family, `sgd` otherwise).
