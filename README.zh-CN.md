<p align="center">
  <img src="https://raw.githubusercontent.com/FreedomIntelligence/NumericBridge/efe48ac7f3fdd18f4c721820ff8eeab342e121af/docs/images/numericbridge-logo.svg" width="88" alt="NumericBridge 标志">
</p>

<h1 align="center">NumericBridge</h1>

<p align="center">
  <a href="https://github.com/FreedomIntelligence/NumericBridge/releases"><img src="https://img.shields.io/badge/Status-Released-2E7D32?style=for-the-badge" height="24" alt="状态：已发布"></a>
  <a href="https://arxiv.org/abs/2612.41334"><img src="https://img.shields.io/badge/Technical_Report-arXiv%3A2612.41334-1F385C?style=for-the-badge&amp;logo=arxiv&amp;logoColor=white" height="24" alt="技术报告：arXiv:2612.41334"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3F3F46?style=for-the-badge" height="24" alt="License: MIT"></a>
  <a href="https://numericbridge.com/"><img src="https://img.shields.io/badge/%E9%A1%B9%E7%9B%AE%E4%B8%BB%E9%A1%B5-%E7%A4%BE%E5%8C%BA-2563EB.svg?style=for-the-badge" height="24" alt="项目主页：NumericBridge 社区"></a>
  <a href="https://github.com/FreedomIntelligence/NumericBridge/stargazers"><img src="https://img.shields.io/github/stars/FreedomIntelligence/NumericBridge?logo=github&amp;style=for-the-badge" height="24" alt="GitHub 星标数"></a>
</p>

<p align="center"><strong>面向推理、训练、强化学习与扩散生成的跨栈精度对齐框架与协作社区</strong></p>

<p align="center"><a href="README.md">English</a> · 简体中文</p>

<p align="center"><a href="#框架概览">框架概览</a> · <a href="#快速开始">快速开始</a> · <a href="#典型案例">典型案例</a> · <a href="#评测与修复历史">评测与修复历史</a> · <a href="#未来计划">未来计划</a></p>

NumericBridge 用于对比、诊断和修复推理、训练、强化学习（RL）与扩散生成中的数值差异。确认配置后，可选择查阅社区案例，再在自己的环境中运行检查。修复用原负载复验，结果可选择分享给社区。

## 框架概览

![NumericBridge 依次进行数值对比、问题诊断和修复优化，通过迭代验证检查修复效果，交付适配实现、运行配置和修复摘要。](docs/images/numericbridge-workflow.webp)

工作流在原生环境准备、精度对比、问题诊断和原任务复验之间复用已确认的配置与证据。

## 快速开始

**无需克隆即可安装。** 从 [NumericBridge Workflow 发行页](https://github.com/FreedomIntelligence/NumericBridge/releases/tag/workflow-v0.3.1) 下载 `numericbridge-workflow-*.zip` 和对应的 `.zip.sha256` 校验文件到同一目录。不要下载 GitHub 自动生成的 “Source code” 压缩包。将 `version` 设为下载的版本：

```sh
version=v0.3.1
archive="numericbridge-workflow-$version.zip"
workflow="numericbridge-workflow-$version"
shasum -a 256 -c "$archive.sha256" && mkdir "$workflow" && unzip "$archive" -d "$workflow"
```

在 Linux 上也可以使用 `sha256sum -c "$archive.sha256"`。工作流 ZIP 保持 Agent Skills 安装结构：让客户端从解压目录加载，或把五个目录一起安装。包内含共享工具，不含社区记录或检索索引。[更新与从仓库安装](tools/README.md#portable-skills)

**需要源码时**，用 `git clone --depth 1 https://github.com/FreedomIntelligence/NumericBridge.git` 获取干净的当前版本；完整 Git 历史仍保留以前公开发布过的记录。

**社区检索不阻塞检测。** 工作流只查 [NumericBridge 官方 MCP](community/README.md#mcp-search)。接口不可用或没有匹配时，跳过检索，继续准备环境。

**跑一次梯度比较。** 安装 PyTorch 和 NumPy 后，运行下面的 CPU 示例。它使用相同的分类器、初始权重和同一批输入，分别用 FP32 和 BF16 做反向传播。输出会列出梯度差异，并给出两份采集结果及 `report.json` 的保存路径。

```sh
python -B "$workflow/precision-compare/examples/compare_gradients.py"
```

自己的任务从 [NumericBridge Skill](skills/numericbridge/SKILL.md) 开始，也可以复制[通用任务模板](skills/numericbridge/references/prompt-template.md)。讲清楚你想解决什么，有已有案例或运行材料就一并给出，不用自己写实验步骤。

## 工作流与 Skill

[工作流](skills/numericbridge/references/workflow.md)按需加载当前阶段对应的 Skill，并全程复用已确认的需求与证据：
- [Framework Adapt](skills/framework-adapt/SKILL.md) — 原生环境准备与预检
- [Precision Compare](skills/precision-compare/SKILL.md) — 采集对比与固定档位验收
- [Precision Repair](skills/precision-repair/SKILL.md) — 分诊定位、最小修复与原任务复验
- [Operator Optimize](skills/operator-optimize/SKILL.md) — 面向 FP64 的配置、后端与算子优化（附配对耗时）

任务配方与判定档位：[推理](skills/precision-compare/references/inference.md) · [SFT](skills/precision-compare/references/sft.md) · [RL](skills/precision-compare/references/rl.md) · [扩散 / 视频生成](skills/precision-compare/references/diffusion.md)（[`nb-diffusion-v1`](skills/precision-compare/references/acceptance.md)，内置纯 NumPy `compare_media.py` SSIM / PSNR / 时序一致性比对）。

`v0.3.1` 提效与扩展工具：
- **建案与对齐**：一站式案例初始化（`tools/bootstrap_case.py`）、运行前环境一致性门禁（`tools/check_env_parity.py`）与全链路 CPU 参考协议（`tools/cpu_reference.py`）。
- **采集与优化**：`算力 × 任务 × 框架` 标准采集配方与内置适配器（`tools/recipe_lookup.py` + `skills/precision-compare/scripts/adapters/`）、原生扩散张量对比与分诊（`compare_tensors.py` / `triage.py`）以及可选 `cannbot` 算子优化接口（`skills/operator-optimize/scripts/cannbot_handoff.py`）。
- **低 Token 上下文**：分层阶段手册（`stage-*.md`）、轻量语义 XML 红线边界与日志摘要（`tools/summarize_log.py`）。

[双端自动化](skills/precision-compare/references/automation.md)包括可执行计划、有界后台续跑、Ascend 910C 与 B200 的原生 vLLM 预检，以及经明确授权的最小推理证据交换。对已完成本地评测但卡在目录校验的旧案例，可[恢复正式预览](community/numeric-workflow-integration.md#recover-a-legacy-checkpoint)，无需重评或提交。

## 典型案例

实测案例见[社区案例库](https://numericbridge.com/#/cases)、[上游贡献追踪](https://numericbridge.com/#/upstream)及[结果与证据](https://numericbridge.com/paper.html)。公开记录和证据由官网独立提供，不随工作流检出或发行包分发。

## 评测与修复历史

在[社区案例库](https://numericbridge.com/#/cases)中选择模型、硬件和框架版本。打开匹配的案例，可以查看观测到的差异、候选修复，以及每个已测试修复所用的验证负载。

- [历史归档](https://numericbridge.com/archive.html)可按配置查找既有评测和修复记录。
- [结果与证据](https://numericbridge.com/paper.html)可查阅报告中的图表、实测数值及其来源。

## 未来计划

NumericBridge 仍在持续演进，当前重点推进以下方向：

- **持续扩展真实案例覆盖** — 围绕更多 GPU / NPU 硬件平台、模型系列、框架版本与任务类型（推理、训练、RL 与扩散生成），不断补充经实测验证的精度评测、根因诊断、最小修复与上游贡献。
- **持续优化流程 Token 效率与任务性能** — 进一步精简端到端工作流的上下文与 Token 开销，同时持续提升问题诊断准确率、修复成功率与整体执行效率。

## 参与贡献

投稿工具会自动获取并校验官方目录，无需投稿人提供目录压缩包或校验码。通过[社区投稿 MCP](community/README.md#typed-contribution-input) 的 `prepare_contribution` 分享实测结果、已验证问题或补丁候选，附上可复现范围与证据，并将原始验收与补丁局部回归分开记录。

完整补丁与上游 PR 草稿仅提交给维护者评审，由维护者决定发布范围与上游提交策略。[社区记录指南](skills/precision-compare/references/community-records.md) · [发布规则](docs/publication.md)

[社区鸣谢](https://numericbridge.com/#/acknowledgments)记录已收录案例的贡献。

提交前，在仓库根目录运行仓库和社区记录检查。[开发指南](AGENTS.md)

```sh
python -m pip install -r requirements-dev.txt
python -B -m scripts validate
```

## 支持单位

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/FreedomIntelligence/NumericBridge-site/88c51c49cb5f1da694bfdfd76d88bb3adc4ca0b8/assets/readme-supporters-dark.png">
  <img src="https://raw.githubusercontent.com/FreedomIntelligence/NumericBridge-site/88c51c49cb5f1da694bfdfd76d88bb3adc4ca0b8/assets/readme-supporters-light.png" alt="中山大学、香港中文大学（深圳）、深圳河套学院、招商局狮子山人工智能实验室、智子芯元（深圳）科技有限责任公司、深圳市大数据研究院和华为">
</picture>

[中山大学](https://www.sysu.edu.cn/) · [香港中文大学（深圳）](https://www.cuhk.edu.cn/) · [深圳河套学院](https://www.slai.edu.cn/) · [招商局狮子山人工智能实验室](https://lionrocklab.com/) · [智子芯元（深圳）科技有限责任公司](https://autokernel.cn/) · [深圳市大数据研究院](https://www.sribd.cn/) · [华为](https://www.huawei.com/cn/)

## 引用

如果您的研究使用了 NumericBridge，请引用我们的[技术报告（arXiv:2612.41334）](https://arxiv.org/abs/2612.41334)。

```bibtex
@misc{xie2026numericbridgemitigatingnumericaldiscrepancies,
  title={NumericBridge: Mitigating Numerical Discrepancies in Existing GPU and NPU Stacks at Scale},
  author={Xinyuan Xie and Zheng Yu and Ruijie Zhang and
          Yibo Feng and Peizheng Yuan and Yexing Zhang and
          Xinfei Deng and Shuncai Wang and Liang Zhang and
          Tian Ding and Xiang Li and Bingyi Jing and Benyou Wang},
  year={2026},
  eprint={2612.41334},
  archivePrefix={arXiv},
  primaryClass={cs.AI},
  url={https://arxiv.org/abs/2612.41334},
}
```
