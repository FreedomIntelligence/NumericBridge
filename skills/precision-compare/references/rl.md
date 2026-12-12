# RL

## Native preflight

Verify [capture readiness](../../framework-adapt/SKILL.md#native-preflight) on the first valid batch (or a small preflight). Keep complete groups, valid unmasked actions, the accumulation window, and required topology—a single sample can zero out group-based advantages or invalidate the update.

| Requested path | Required preflight evidence |
|---|---|
| Rollout only | Native generation returns valid actions and requested scores. |
| Training update | Native trainer consumes valid trajectories, evaluates objective, runs backward, and applies an optimizer update (verified from captured state). Fixed trajectories are valid; label injected dependencies. |
| Online rollout-to-update loop | Native rollout + reward/advantage drive a training update, and the next rollout records the updated policy version. |

One valid update + next rollout checks a single handoff; multi-step drift, long sequences, or scale require more iterations or the target workload.

## Collection

**First full-loop baseline:** Start with a fixed prompt set sized for one valid update, run one optimizer update, and verify the first rollout on the updated policy.
- Separate **policy-consumption** evidence from **numerical-agreement** evidence.
- Pair per-action scores **only** while token histories match, and distinguish common model state from independently updated state at the same step number.

**Pairing & replay rules:**
1. Verify common initial model and optimizer state, then pair scoring, reward/advantage, loss, selected gradients, and actual parameter deltas for each in-scope stage.
2. If online rollout divergence breaks pairing, replay the smallest valid fixed trajectory batch on both stacks from matched state (reuse existing paired captures; replay only missing stages).
3. Missing required native capture → mark aligned comparison incomplete. CPU recomputation or score-only probes cover only their own stages.
4. **Group-centered reward gradient check**: Record post-filter/post-mask mixed-group and valid-action counts on both sides plus a nonzero reward-driven reference gradient **before** cross-prompt aggregation in the comparison receipt (an optimizer step or nonzero total gradient does **not** satisfy this check). If missing, reuse matching evidence or run the smallest [fixed mixed-reward replay](../examples/minimal-precision-batch.md#fixed-precision-batch); keep online and replay results separate and do not rerun the online batch just to fill this gap.

**Fixed inputs & exact checks:**
- For replay, fix prompt/response IDs, action positions, masks, and EOS/truncation.
- For objectives, record effective old/reference scores, rewards, advantages, returns, and values (marked `injected` or `recomputed`); preserve native score transforms, detach behavior, and dynamic masks.
- Rewards, masks, and valid counts are **exact checks** in [acceptance](acceptance.md).
- Apply [training stages](sft.md#training-stages) to actor and critic; record optimizer step, accumulation window, and actor/critic update order.

| Objective component | State to capture |
|---|---|
| Clipped policy objective | Ratios, bounds, branch decisions (token PPO: $r=\exp(\log\pi_{current}-\log\pi_{old})$) |
| PPO critic | Current/old values, returns, bootstrap masks, value clipping |
| GRPO | Complete groups, reward components, mean/std, normalization, epsilon |
| KL / entropy | Estimator, direction, coefficient, sampling distribution |

## Framework integration

Inspect the installed implementation whenever trajectory, objective, or capture semantics are unclear:

| Framework / entrypoint | Inspect in the installed implementation |
|---|---|
| [TRL](https://huggingface.co/docs/trl/grpo_trainer) | Batch prep, action scoring, loss, optimizer steps; completion/tool/truncation masks, group normalization, detached old scores, fused loss |
| [verl](https://verl.readthedocs.io/en/latest/) | Sample/group/action mappings through repeats, filtering, balancing, packing, rank redistribution; old-policy anchors, correction weights, reward/KL placement, aggregation |
| [OpenRLHF](https://github.com/OpenRLHF/OpenRLHF) | Experience construction, worker roles, action masks, advantage estimator, actor/critic steps |
| [slime](https://github.com/THUDM/slime) | Rollout-data conversion, Megatron loss inputs, rollout/training weight versions |
| [NeMo RL](https://docs.nvidia.com/nemo/rl/latest/index.html) | Policy/generation backends, batch layout, objective reduction, policy update |
| [ms-swift](https://github.com/modelscope/ms-swift) | RLHF algorithm, template/masks, reward/group normalization, trainer backend |
| [AReaL](https://github.com/areal-project/AReaL) | Asynchronous trajectory/policy versions, action rescoring, off-policy corrections |
| [ROLL](https://github.com/alibaba/ROLL) | Role pipeline, sample dispatch, reward/advantage processing, training backend |
| [MindSpeed-RL](https://github.com/Ascend/MindSpeed-RL) | Actor/rollout/reward steps, sample redistribution, distributed parameter/gradient storage |

Record RL framework, training backend, and rollout engine separately, along with each fixed trajectory's policy/state version. Use [training stages](sft.md#training-stages) for distributed tensors, [inference integration](inference.md#framework-integration) for rollout scores, and [native adaptation](../../framework-adapt/SKILL.md#execute) for unlisted frameworks.

## Metrics

| Observations | Measures |
|---|---|
| Action scores | Logprob MAE, P99, max at paired valid actions |
| Native objective | Loss components and relative differences; reward/advantage/value inputs for localization |
| Advantages | Max absolute difference given equal rewards |
| Gradients, postclip gradients, updates | L2 error, RMSE, cosine, norm ratio, max abs error |
| Coverage | Paired trajectories/groups/actions, effective masks, parameter/element counts, optimizer events |

Definitions: [comparison.md](comparison.md). Verdict: [acceptance.md](acceptance.md).
