# Unified NumericBridge Upstream PR Format

Single specification for all upstream pull requests drafted from NumericBridge diagnoses (agent inbox drafts and maintainer-filed public PRs).

## 1. Target Repository & Branch Rules

- **Official upstream repo only**: Target the canonical library/framework (`owner/repo`). **Never** target `FreedomIntelligence/NumericBridge`, `NumericBridge-admin`, `NumericBridge-site`, or a personal fork.
- **Real maintained branch only**: Target `main` or an active maintained release branch (`ref_kind="branch"` and `pr_target_eligible=true` in `upstream_status.py`). **Never** target a Git tag (e.g. `v0.15.0`, `0.7.5`), invented branch (`community-*-backport`), or frozen branch. If already fixed on `main` with no maintained release branch, emit `contribution_decision={"decision": "fixed_upstream", "fixed_in": "...", "reason": "..."}` (no `PatchCandidate` / PR draft).
- **Clean linking**: Before filing publicly, confirm the bug still exists on target HEAD and is not already merged. Link only our own tracking Issue via `Fixes #<issue>`—never add `Related: #<other-pr>` cross-links to unrelated PRs.

## 2. Maintainer-Side Upstream Filing Policy (Anti-Sniping & Paced)

Contributors submit confirmed patch drafts only to the NumericBridge inbox; **maintainers** own all public filing decisions (surfaced by `tools/pr_draft.py:classify_filing_policy` and the admin inbox):

| Case | Maintainer policy |
|---|---|
| **Approval-gated repos** (hard bot/maintainer gate requiring Issue triage approval before PR, e.g. `huggingface/peft`) | Open one concise Bug Issue first matching `.github/ISSUE_TEMPLATE*` with **symptoms, minimal reproducer, and expected behavior only** (never leak the line-by-line patch in the Issue to prevent PR sniping). Note that a tested fix + regression tests are ready, then open the PR (`Fixes #<issue>`) immediately upon approval. |
| **All other upstream repos** (`transformers`, `vllm`, `vllm-ascend`, `ms-swift`, `slime`, `axolotl`, `LlamaFactory`, `OpenRLHF`, `accelerate`, `flashinfer`, etc.) | Submit **Issue + PR as an immediate pair** in the same session (`Fixes #<issue>`) to close the sniping window. Pace submissions to the same repo over time (hours/days apart)—never burst-submit multiple PRs to one repo at once. |
| **New public API / config-switch changes** | Default to **Case Library only** (publish verified workaround/recommended config without an unsolicited PR). Only open an RFC/Feature Issue first if upstream adoption is clearly warranted. |

## 3. Two-Stage Body Convention

### Stage A — NumericBridge Inbox Draft (`review_evidence`)

When `prepare_contribution` runs without a local upstream clone (`format_status="unverified_default"`), it renders a 4-section draft (`Problem` / `Change` / `Validation` / `Patch`) with the canonical footer and binds `target_commit`, `tested_commit`, `patch_sha256`, and `tested_patch_sha256` in `candidate_version` for maintainer verification.

### Stage B — Public Upstream GitHub PR

1. **Follow the upstream template**: Read `.github/PULL_REQUEST_TEMPLATE*` and `CONTRIBUTING.md` at the target commit (`tools/strict_pr.py:inspect_template` / `pr_draft.py inspect --repo CLONE --ref TARGET_COMMIT [--repository OWNER/REPO]`). Match headings, title prefixes (`[Bugfix]`, `fix(scope):`), lint/style rules, DCO (`Signed-off-by` when required), and checklists (check only completed items; never forge attestations).
2. **Fallback 3-section layout (when no template exists)**:
   - `## Problem` — concise trigger, expected vs. observed behavior, and relevant context.
   - `## Change` — bullet summary of the minimal fix and added tests.
   - `## Validation` — exact commands, environment, measured before/after metrics, and honest scope limits (never claim "all tests passed" for a subset).
   - **Strip internal inbox metadata** (`Attached diff SHA-256`, `Native on target: Pending`, `## Patch` blocks): GitHub displays the diff natively.
3. **Minimal regression test**: Include a clean unit/regression test matching the repo's layout and linters (`compileall`, `pytest`, `black`/`isort`/`ruff`).

## 4. Canonical Community Branding Footer

Every NumericBridge PR draft and public upstream PR ends with the unified footer (auto-rendered by `tools/pr_draft.py:render_pr_footer` and `tools/strict_pr.py`):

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
