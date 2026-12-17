# NumericBridge：项目组成

**定位：面向多硬件与软件栈（Inference / SFT / RL / Diffusion）的精度对比、诊断、修复与算子优化框架，主要交付形态为 Skill + Tools。**

## 入口与执行链路

- Agent 从 [NumericBridge Skill](../skills/numericbridge/SKILL.md) 进入，由 [流程规范](../skills/numericbridge/references/workflow.md) 与阶段 playbook 路由各阶段交接。
- 按需加载对应专业 Skill：`framework-adapt`（环境适配）、`precision-compare`（采集对比与验收，含 [RL 方法](../skills/precision-compare/references/rl.md) 与 [Diffusion 方法](../skills/precision-compare/references/diffusion.md)）、`precision-repair`（分诊、二分定位、交叉重放与最小修复）、`operator-optimize`（对照 FP64 测量配置、后端与 kernel 变体，Ascend NPU 可选 `cannbot` 接口）。
- 专题设计参考：[RL 首例设计](rl-precision-workflow-proposal.md)、[整模型评测手册](model-precision-evaluation-plan.md)。

## 目录与仓库分工

| 目录 / 仓库 | 归属与职责 |
|---|---|
| [skills/](../skills/numericbridge/SKILL.md) | 6 个可安装 Skill：5 个大模型精度工作流 Skill（`numericbridge`、`framework-adapt`、`precision-compare`、`precision-repair`、`operator-optimize`）+ 1 个独立算子库 PR 工作流 Skill（`ops-pr`，与大模型收件箱工作流解耦）及其专用脚本与参考文档 |
| [ops-pr](../skills/ops-pr/SKILL.md) | 独立算子库 PR 工作流。五个入口调用 `tools/ops_pr/`，执行在线查重、静态审计、沙箱验证、模板预检、经授权的 AtomGit 提交和只读分诊。C9 和性能声明要求同一提交的精度与性能证据。运行产物及恢复日志保存在安装目录外的 `$WORK_DIR`。 |
| [tools/](../tools/README.md) | 跨 Skill 复用的工作流编排、案例引导（`bootstrap_case.py`）、环境对齐检查（`check_env_parity.py`）、CPU 参考规划（`cpu_reference.py`）、配方索引（`recipe_lookup.py`）、日志摘要（`summarize_log.py`）与证据工具 |
| [community/](../community/README.md) | `site/` 记录前端版本 pin；`records/` 提供校验与检索；`mcp_search.py` / `mcp_submission.py` / `intake.py` 提供社区检索与投稿服务；正式数据由 [服务器目录](community-storage.md) 发布 |
| [scripts/](../scripts/README.md) | 独立 Skill 安装导出、搜索索引生成、仓库与发布校验脚本 |
| `docs/` | 现行架构、存储、历史整合与发布规范 |
| `.github/` | GitHub Actions 自动化校验配置 |
| 本地私有目录（Git 忽略） | `projects/`、`runs/`（案例、原始数组与完整日志）、`tests/`（本地回归）、`research/`（可选 RSI 研究实验） |
| 关联独立仓库 | `NumericBridge-site`（纯前端代码）、`NumericBridge-admin`（私有维护者审稿后台、派单与持久运维记忆） |

## 工具分层与独立安装

- 对比专用脚本（数组/分布比较、采集适配器与专用回放）保留在 `precision-compare/scripts/`；被多 Skill 复用的工具统一放在根目录 `tools/`，只维护一份实现。
- 使用 `python -B -m scripts install --output NEW_DIRECTORY` 导出离线可运行的独立 Skill 包（自动打包所需 `tools/`，无需 `research/`、维护脚本或网站服务；详见 [scripts/README.md](../scripts/README.md)）。

## 可选研究与版本边界

- 日常精度任务不依赖 RSI；`research/` 仅本地启用且不随公开仓库分发。
- 工具变更后须重新验证受影响范围，历史运行与旧回执不自动升级；路径调整不篡改历史证据中的原始路径，也不补造缺失证据。

## 数值与发布边界

- **严格区分语义**：存在差异不等于缺陷，GPU 不是数学 oracle，跑通采集不等于数值验收通过；组件通过不等于完整 RL/更新/长链通过。
- **默认验收档位**：未指定标准时，文本/训练使用 `nb-default-v1`，扩散/视频生成使用 `nb-diffusion-v1`（见 [acceptance.md](../skills/precision-compare/references/acceptance.md)），交付时明确注明所用档位。
- **社区与不可变性**：公开内容遵循 [发布规则](publication.md)，原始测量与证据不可变；社区以 Case 串联评测、问题、多套方案（本地补丁、配置策略、升级版本）及原任务复验，发布范围以 [官网归档](https://numericbridge.com/archive.html) 与 [精度案例库](https://numericbridge.com/#/cases) 为准，机器检索见 [community/records/README.md](../community/records/README.md)。
