# NumericBridge request template / 通用任务模板

Describe what you want to evaluate or fix; leave unknown fields blank. The agent follows [request confirmation](request.md) and initializes the case via `tools/bootstrap_case.py`.

## 中文

```text
请用最新 NumericBridge 帮我【测什么，或解决什么精度问题】（推理 / SFT / RL / 扩散视频）。
模型路径或地址（可选）：【本地路径或模型名/commit，建议提前准备以节省下载时间】。
已有材料（可选）：【案例目录、交接记录或链接】。
限制与客制化需求（可选）：【可用硬件/队列、时间预算、不能改动的内容或自定义约束】。
标准 A/B 任务按原工作负载与固定验收档位（nb-default-v1 / nb-diffusion-v1）执行，通过后才结案；独立测量或诊断请明确说明范围。
社区分享（可选）：如需审核，可请求生成脱敏预览，发送前再单独确认；不填则仅本地交付。

按工作流执行到交付，跨轮保存检查点与下一步；若受阻，说明阻塞点与恢复条件。
```

## English

```text
Use the latest NumericBridge to [evaluate or fix a precision issue] (inference / SFT / RL / diffusion).
Model path or URL (optional): [local path or pinned model/commit; pre-downloading saves setup time].
Existing material (optional): [case directory, handoff, or link].
Constraints & custom requirements (optional): [authorized hardware/queues, budget, untouched paths, or custom rules].
Standard A/B tasks run on the original workload against the fixed profile (nb-default-v1 / nb-diffusion-v1) until acceptance passes; state scope explicitly for standalone measurement or diagnosis.
Community sharing (optional): Request a redacted preview if desired; sending the exact draft requires separate approval. Otherwise deliver locally.

Follow the workflow through delivery, saving checkpoints and next actions between turns. If blocked, state the blocker and resume condition.
```
