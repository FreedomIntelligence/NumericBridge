# NumericBridge request template / 通用任务模板

Fill in what you want to evaluate or fix and leave optional fields blank. The semantic XML tags separate task parameters and custom constraints from workflow instructions so agents parse them without ambiguity. The agent follows [request confirmation](request.md) and initializes the case via `tools/bootstrap_case.py`.

## 中文

```xml
<numericbridge_request>
<workflow_pin>
始终使用最新 NumericBridge 仓库（https://github.com/FreedomIntelligence/NumericBridge.git，main 分支），先记录实际检出的 commit SHA，再按工作流执行。
</workflow_pin>
<task_spec>
任务目标：【测什么，或解决什么精度问题】（推理 / SFT / RL / 扩散视频）
对比双端：【如 Ascend 910C vs NVIDIA H200 + 框架版本，或单卡 vs CPU 参考】
模型与版本：【模型名/commit 或本地路径，建议提前准备好模型以节省下载时间】
已有材料（可选）：【案例目录、交接记录或链接】
</task_spec>
<constraints>
资源与客制化需求（可选）：【可用硬件/队列、时间预算、不能改动的内容或自定义约束】
社区分享（可选）：【默认仅本地交付；如需审核，注明“允许生成脱敏预览，发送前单独确认”】
</constraints>
<execution_rules>
1. 标准 A/B 任务按原工作负载与固定验收档位（nb-default-v1 / nb-diffusion-v1）执行，验收通过后才结案；独立测量或诊断请明确说明范围。
2. 优先用 tools/bootstrap_case.py 一键建案并查标准配方，开跑前用 tools/check_env_parity.py 核对双端库版本，长日志通过 tools/summarize_log.py 落盘摘要。
3. 跨轮保存检查点与下一步；若受阻，说明阻塞点与最小恢复条件。
</execution_rules>
</numericbridge_request>
```

## English

```xml
<numericbridge_request>
<workflow_pin>
Always use the latest NumericBridge repository (https://github.com/FreedomIntelligence/NumericBridge.git, main branch) and record the checked-out commit SHA before running.
</workflow_pin>
<task_spec>
Goal: [evaluate or fix a precision issue] (inference / SFT / RL / diffusion)
Stacks to compare: [e.g. Ascend 910C vs NVIDIA H200 + framework versions, or single accelerator vs CPU reference]
Model and revision: [pinned model/commit or local path; pre-downloading saves setup time]
Existing material (optional): [case directory, handoff, or link]
</task_spec>
<constraints>
Resources and custom requirements (optional): [authorized hardware/queues, budget, untouched paths, or custom rules]
Community sharing (optional): [local delivery by default; write "prepare a redacted preview, require separate approval before sending" if desired]
</constraints>
<execution_rules>
1. Standard A/B tasks run on the original workload against the fixed profile (nb-default-v1 / nb-diffusion-v1) until acceptance passes; state scope explicitly for standalone measurement or diagnosis.
2. Prefer tools/bootstrap_case.py for 1-shot case setup and recipe lookup, run tools/check_env_parity.py before capture, and condense verbose logs with tools/summarize_log.py.
3. Save checkpoints and next actions between turns; if blocked, report the exact blocker and smallest resume condition.
</execution_rules>
</numericbridge_request>
```
