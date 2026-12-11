# Recipe: SFT & RL Trainers (LlamaFactory, Axolotl, ms-swift, TRL, OpenRLHF, Slime, MindSpeed)

## Scope

- **Frameworks**: `LlamaFactory`, `Axolotl`, `ms-swift`, `TRL`, `OpenRLHF`, `Slime`, `VeRL`, `MindSpeed-LLM`
- **Tasks**: `sft`, `rl` (`nb-default-v1`)

## Pre-capture checklist

1. **Pin matching library versions across sides**: Confirm `transformers`, `peft`, `accelerate`, and trainer versions match before attributing any numerical gap to hardware.
2. **Freeze training state**: Disable shuffling and dropout; fix seed, batch micro-order, gradient accumulation steps, and optimizer hyperparameters (`betas`, `eps`, weight decay, grad clip).
3. **Single-card vs CPU**: For trainers tied to distributed GPU/NPU launchers (MindSpeed, OpenRLHF, Slime), isolate a bounded single-step forward/backward/update workload on PyTorch CPU FP64/FP32 via `tools/cpu_reference.py plan` rather than porting the distributed launcher to CPU.
4. **Capture points**: Objective loss (`objective_rel`), pre/post-clip gradients (`gradient_cosine`, `gradient_norm_ratio`, `tensor_gradient_*`), updates (`update_cosine_adaptive` + `optimizer_recompute_rel`), and for RL, reward/advantage parity (`advantage_max_abs`) on matched rollouts.
