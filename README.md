<p align="center">
  <img src="https://raw.githubusercontent.com/FreedomIntelligence/NumericBridge/efe48ac7f3fdd18f4c721820ff8eeab342e121af/docs/images/numericbridge-logo.svg" width="88" alt="NumericBridge logo">
</p>

<h1 align="center">NumericBridge</h1>

<p align="center">
  <a href="https://github.com/FreedomIntelligence/NumericBridge/releases"><img src="https://img.shields.io/badge/Status-Released-2E7D32?style=for-the-badge" height="24" alt="Status: Released"></a>
  <a href="https://arxiv.org/abs/2612.41334"><img src="https://img.shields.io/badge/Technical_Report-arXiv%3A2612.41334-1F385C?style=for-the-badge&amp;logo=arxiv&amp;logoColor=white" height="24" alt="Technical Report: arXiv:2612.41334"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3F3F46?style=for-the-badge" height="24" alt="License: MIT"></a>
  <a href="https://numericbridge.com/"><img src="https://img.shields.io/badge/Homepage-Community-2563EB.svg?style=for-the-badge" height="24" alt="Project homepage: NumericBridge community"></a>
  <a href="https://github.com/FreedomIntelligence/NumericBridge/stargazers"><img src="https://img.shields.io/github/stars/FreedomIntelligence/NumericBridge?logo=github&amp;style=for-the-badge" height="24" alt="GitHub stars"></a>
</p>

<p align="center"><strong>A framework and collaborative community for cross-stack precision alignment in inference, training, reinforcement learning, and diffusion</strong></p>

<p align="center">English · <a href="README.zh-CN.md">简体中文</a></p>

<p align="center"><a href="#framework-overview">Overview</a> · <a href="#getting-started">Getting started</a> · <a href="#typical-cases">Typical cases</a> · <a href="#evaluation-and-repair-history">Results and repair history</a> · <a href="#future-work">Future work</a></p>

NumericBridge helps compare, diagnose and repair numerical differences across inference, training, RL, and diffusion stacks. Confirm the setup, optionally look up community cases, then run the checks in your environment. Verify fixes on the original workload and share results with the community if you choose.

## Framework overview

![NumericBridge compares numerical results, diagnoses issues, and repairs and optimizes the implementation. An iterative verification loop checks the fixes. Deliverables include the adapted implementation, runtime configuration, and a repair summary.](docs/images/numericbridge-workflow.webp)

The workflow reuses the confirmed setup and evidence across native preparation, precision comparison, diagnosis, and original-workload verification.

## Getting started

**Install without cloning.** Download the `numericbridge-workflow-*.zip` asset and its matching `.zip.sha256` file from [NumericBridge Workflow releases](https://github.com/FreedomIntelligence/NumericBridge/releases/tag/workflow-v0.3.1) into the same directory. Do not use GitHub's “Source code” archives. Set `version` to the version you downloaded:

```sh
version=v0.3.1
archive="numericbridge-workflow-$version.zip"
workflow="numericbridge-workflow-$version"
shasum -a 256 -c "$archive.sha256" && mkdir "$workflow" && unzip "$archive" -d "$workflow"
```

On Linux you can use `sha256sum -c "$archive.sha256"` instead. The workflow ZIP keeps the Agent Skills layout: point your client at the extracted directory or install all five folders together. It includes the shared tools, but no community records or search index. [Updates and checkout-based installation](tools/README.md#portable-skills)

**Develop from source.** Use `git clone --depth 1 https://github.com/FreedomIntelligence/NumericBridge.git` for a clean current checkout without the historical catalog objects. Full Git history still contains independently published older revisions.

**Community lookup does not block a run.** The workflow searches only the [official NumericBridge MCP](community/README.md#mcp-search). If it is unavailable or returns no match, continue without community results.

**Run a first comparison.** With PyTorch and NumPy installed, run this CPU example. It uses the same classifier, weights and batch for two backward passes, one in FP32 and one in BF16. The output gives the gradient differences and the path to both captures and `report.json`.

```sh
python -B "$workflow/precision-compare/examples/compare_gradients.py"
```

For your workload, start with the [NumericBridge Skill](skills/numericbridge/SKILL.md) or copy the [request template](skills/numericbridge/references/prompt-template.md). Describe what you want to achieve, and include any existing case or run details you have.

## Workflow and skills

The [workflow](skills/numericbridge/references/workflow.md) loads only the method needed for the current stage and reuses the confirmed request and evidence throughout:
- [Framework Adapt](skills/framework-adapt/SKILL.md) — native environment setup and preflight
- [Precision Compare](skills/precision-compare/SKILL.md) — capture, comparison, and fixed-profile acceptance
- [Precision Repair](skills/precision-repair/SKILL.md) — triage, localization, repair, and original-workload verification
- [Operator Optimize](skills/operator-optimize/SKILL.md) — FP64-targeted config, backend, and kernel optimization with paired timing

Task recipes & profiles: [Inference](skills/precision-compare/references/inference.md) · [SFT](skills/precision-compare/references/sft.md) · [RL](skills/precision-compare/references/rl.md) · [Diffusion / Video](skills/precision-compare/references/diffusion.md) ([`nb-diffusion-v1`](skills/precision-compare/references/acceptance.md), pure-NumPy `compare_media.py` SSIM/PSNR/temporal checks).

Workflow accelerators (`v0.3.1`):
- **Setup & parity**: One-shot case init (`tools/bootstrap_case.py`), pre-run environment parity gate (`tools/check_env_parity.py`), and full-chain CPU reference protocol (`tools/cpu_reference.py`).
- **Capture & optimization**: `hardware × task × framework` recipes (`tools/recipe_lookup.py` + `skills/precision-compare/scripts/adapters/`), native diffusion tensor stages (`compare_tensors.py` / `triage.py`), and optional Ascend `cannbot` handoff (`skills/operator-optimize/scripts/cannbot_handoff.py`).
- **Lean agent context**: Progressive-disclosure stage playbooks (`stage-*.md`), lightweight semantic XML guardrails, and log condensation (`tools/summarize_log.py`).

[Two-side automation](skills/precision-compare/references/automation.md) covers validated plans, bounded remote resume, native vLLM preflight on Ascend 910C and B200, and explicitly granted minimal inference evidence exchange. For a completed legacy case held at catalog validation, [recover its official preview](community/numeric-workflow-integration.md#recover-a-legacy-checkpoint) without reevaluating or submitting it.

## Typical cases

Browse the [public case library](https://numericbridge.com/#/cases), [upstream PR tracker](https://numericbridge.com/#/upstream), and [measured reports](https://numericbridge.com/paper.html). Published records and evidence are served separately; the workflow checkout and release ZIP do not contain them.

## Evaluation and repair history

Use the [community case library](https://numericbridge.com/#/cases) to select your model, hardware and framework version. Open a matching case to see the observed difference, candidate fixes and the workload used to verify each tested fix.

- [History archive](https://numericbridge.com/archive.html) — look up earlier evaluations and repairs by configuration.
- [Results and evidence](https://numericbridge.com/paper.html) — find the figures, measured values and source records behind a report.

## Future work

NumericBridge is under active development. Ongoing work focuses on two directions:

- **Continuously expanding real-world cases** — adding verified precision evaluations, root-cause diagnoses, minimal fixes, and upstream contributions across more GPU/NPU hardware platforms, model families, frameworks, and workloads (inference, training, RL, and diffusion).
- **Improving workflow token efficiency and task performance** — further reducing agent context and token overhead across the end-to-end pipeline while improving diagnosis accuracy, repair success rate, and execution speed.

## Contributing

The contribution tool fetches and verifies the official catalog automatically (contributors never supply a catalog archive or checksum). Use `prepare_contribution` in the [community submission MCP](community/README.md#typed-contribution-input) to share tested results, verified issues, or patch candidates with reproducible scope and evidence—keeping original acceptance separate from focused patch regressions.

Only maintainers receive the full diff and upstream PR draft and decide what to publish or file upstream. [Community record guide](skills/precision-compare/references/community-records.md) · [Publication guidelines](docs/publication.md)

[Community acknowledgments](https://numericbridge.com/#/acknowledgments) recognizes contributors to published cases.

Before submitting, run the repository and record checks from the repository root. [Developer guide](AGENTS.md)

```sh
python -m pip install -r requirements-dev.txt
python -B -m scripts validate
```

## Citation

If you use NumericBridge in your research, please cite our [technical report (arXiv:2612.41334)](https://arxiv.org/abs/2612.41334).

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

## Supported by

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/FreedomIntelligence/NumericBridge-site/88c51c49cb5f1da694bfdfd76d88bb3adc4ca0b8/assets/readme-supporters-dark.png">
  <img src="https://raw.githubusercontent.com/FreedomIntelligence/NumericBridge-site/88c51c49cb5f1da694bfdfd76d88bb3adc4ca0b8/assets/readme-supporters-light.png" alt="Sun Yat-sen University, CUHK-Shenzhen, Shenzhen Loop Area Institute, China Merchants Lion Rock AI Lab, AutoKernel, Shenzhen Research Institute of Big Data and Huawei">
</picture>

[Sun Yat-sen University](https://www.sysu.edu.cn/) · [The Chinese University of Hong Kong, Shenzhen](https://www.cuhk.edu.cn/en) · [Shenzhen Loop Area Institute](https://www.slai.edu.cn/en) · [China Merchants Lion Rock AI Lab](https://lionrocklab.com/) · [AutoKernel](https://autokernel.cn/) · [Shenzhen Research Institute of Big Data](https://www.sribd.cn/en) · [Huawei](https://www.huawei.com/en/)

