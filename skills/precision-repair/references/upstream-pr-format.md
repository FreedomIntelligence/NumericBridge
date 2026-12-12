# Unified NumericBridge Upstream PR Format

All upstream pull requests filed from NumericBridge diagnoses—whether drafted by agents for maintainer review or filed publicly against upstream repositories—follow this single specification.

## 1. Target Repository & Branch Rules

- **Official upstream repository only**: Target the canonical upstream library/framework repository (`owner/repo`). Never target `FreedomIntelligence/NumericBridge`, `FreedomIntelligence/NumericBridge-admin`, `FreedomIntelligence/NumericBridge-site`, or a personal fork.
- **Real maintained branch only**: Target `main` (or an active maintained official release branch with `ref_kind="branch"` and `pr_target_eligible=true` in `upstream_status.py`). Never target a Git version tag (e.g., `v0.15.0`, `0.7.5`), never invent a branch name (e.g., `community-0.7.5-backport`), and never target a frozen historical branch. When a defect is already fixed on upstream `main` and no active maintained release branch exists, default to `contribution_decision={"decision": "fixed_upstream", "fixed_in": "..."}` (no `PatchCandidate` / PR draft) so community users still get the upgrade path without unmergeable backport drafts.
- **No duplicate or cross-linked PRs**: Before filing publicly, verify the defect is still present on the latest target branch and check open upstream PRs for merged/overlapping work. Never add `Related: #<other-pr>` cross-links to unrelated PRs; link only our own paired tracking Issue via `Fixes #<issue>`.

## 2. Maintainer-Side Upstream Filing Policy (Anti-Sniping & Paced)

Runners/contributors only submit confirmed patch drafts to the NumericBridge inbox; **community maintainers** make all upstream filing decisions during backend review (also surfaced by `tools/pr_draft.py:classify_filing_policy` and the admin inbox):

1. **Approval-gated repositories only** (repositories with a hard bot/maintainer gate requiring Issue triage approval before a PR can stay open, e.g. `huggingface/peft`):
   - **Open one concise Bug Issue first** matching `.github/ISSUE_TEMPLATE*` — include **symptoms, minimal reproducer, and expected behavior ONLY** (**do not leak the exact line-by-line code patch in the Issue** to avoid third-party PR sniping).
   - State explicitly that the issue author already has a tested fix & regression tests ready to open once triaged/assigned, then open the PR (`Fixes #<issue>`) immediately upon approval.
2. **All other upstream repositories** (including `huggingface/transformers`, `vllm-project/vllm`, `vllm-project/vllm-ascend`, `modelscope/ms-swift`, `THUDM/slime`, `axolotl-ai-cloud/axolotl`, `hiyouga/LlamaFactory`, `OpenRLHF/OpenRLHF`, `huggingface/accelerate`, `flashinfer-ai/flashinfer`, etc.):
   - **Submit Issue + PR as an immediate pair** (open the concise Bug Issue and immediately open the paired PR citing `Fixes #<issue>` in the same session so there is no unguarded window for PR sniping).
   - **Pace submissions**: stagger submissions to the same repository over time (e.g., hours or days apart); never burst-submit multiple PRs to the same repository at once.
3. **New public API / Config-switch changes (maintainer triage)**:
   - During inbox review, **default to Case Library only**: publish the verified workaround/recommended configuration in NumericBridge without opening an unsolicited upstream PR.
   - Only if upstream adoption is clearly needed, open an RFC / Feature Issue first to align with maintainers before submitting code.

## 3. Two-Stage Body Convention

### Stage A — NumericBridge Inbox Draft (`review_evidence`)
When an agent submits via `prepare_contribution` without a local upstream clone (`format_status="unverified_default"`), the tool renders a 4-section draft (`Problem` / `Change` / `Validation` / `Patch`) with the canonical branding footer and binds exact `target_commit`, `tested_commit`, `patch_sha256`, and `tested_patch_sha256` metadata in `candidate_version` for maintainer verification.

### Stage B — Public Upstream GitHub PR
Before opening a public PR against an upstream repository:
1. **Follow the official upstream PR template when present**: Read `.github/PULL_REQUEST_TEMPLATE*` and `CONTRIBUTING.md` at the target commit (`strict_pr.py` / `pr_draft.py inspect --repo`). Match headings, title prefix conventions (e.g. `[Bugfix]`, `fix(scope):`), style/lint rules, DCO (`Signed-off-by` when required), and checklist items (only check items actually completed; never forge human attestations).
2. **Use the concise 3-section format when no upstream template exists**:
   - `## Problem` — concise trigger, expected vs. observed behavior, and relevant upstream context/links.
   - `## Change` — bullet summary of the minimal fix and added tests.
   - `## Validation` — exact commands run, Python/framework/hardware environment, measured before/after results, and honest scope limits (never claim "all tests passed" when only a subset ran).
   - **Omit internal NumericBridge metadata** (`Attached diff SHA-256`, `Native on target: Pending`, internal `## Patch` blocks): GitHub displays the diff directly.
3. **Minimal regression test gate**: Include a clean, minimal unit or regression test whenever feasible, following the target repository's test layout and formatting (`compileall`, `pytest`, `black`/`isort`/`ruff`).

## 4. Canonical Community Branding Footer (Plan B)

Every NumericBridge PR draft and public upstream PR ends with the unified **NumericBridge Community** footer (rendered automatically by `tools/pr_draft.py:render_pr_footer` and `tools/strict_pr.py`):

```html
---
<p>
  <a href="https://numericbridge.com"><img src="https://raw.githubusercontent.com/FreedomIntelligence/NumericBridge/efe48ac7f3fdd18f4c721820ff8eeab342e121af/docs/images/numericbridge-logo.svg" height="22" align="absmiddle" alt="NumericBridge" /></a>
  <strong><a href="https://numericbridge.com">NumericBridge Community</a></strong> — Cross-stack precision alignment &amp; repair
  <a href="https://github.com/FreedomIntelligence/NumericBridge"><img src="https://img.shields.io/badge/GitHub-NumericBridge-2563EB?style=flat-square&logo=github" align="absmiddle" alt="NumericBridge GitHub" /></a>
  <a href="https://numericbridge.com/#/cases"><img src="https://img.shields.io/badge/Case%20Library-numericbridge.com-009688?style=flat-square" align="absmiddle" alt="Case Library" /></a>
</p>
```

When a contributor has explicitly authorized named attribution (`github` or `nickname`), append one subtitle line inside `<p>`:

```html
  <br />
  <sub>Discovered by @handle</sub>
```
