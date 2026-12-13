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
| **Approval-gated repos** (hard bot/maintainer gate requiring Issue triage approval before PR, e.g. `huggingface/peft`, `pytorch/pytorch` `actionable` label) | Open one concise Bug Issue first matching `.github/ISSUE_TEMPLATE*` with **symptoms, minimal reproducer, and expected behavior only** (never leak the line-by-line patch in the Issue to prevent PR sniping). Note that a tested fix + regression tests are ready, then open the PR (`Fixes #<issue>`) immediately upon approval. |
| **All other upstream repos** (`transformers` standalone single-file PR or Issue-first for modular parents; paired Issue+PR on `vllm`, `vllm-ascend`, `diffusers`, `ms-swift`, `slime`, `axolotl`, `LlamaFactory`, `OpenRLHF`, `accelerate`, `flashinfer`, `lmdeploy`, `ROLL`, etc.) | Submit **Issue + PR as an immediate pair** in the same session (`Fixes #<issue>`) to close the sniping window (or standalone PR when repo `CONTRIBUTING.md` specifies it for focused single-file fixes). Pace submissions to the same repo over time (hours/days apart)—never burst-submit multiple PRs to one repo at once. |
| **New public API / config-switch changes** | Default to **Case Library only** (publish verified workaround/recommended config without an unsolicited PR). Only open an RFC/Feature Issue first if upstream adoption is clearly warranted. |

## 3. Two-Stage Body Convention

### Stage A — NumericBridge Inbox Draft (`review_evidence`)

When `prepare_contribution` runs without a local upstream clone (`format_status="unverified_default"`), it renders a 4-section draft (`Problem` / `Change` / `Validation` / `Patch`) with the canonical single-line footer and binds `target_commit`, `tested_commit`, `patch_sha256`, and `tested_patch_sha256` in `candidate_version` for maintainer verification.

### Stage B — Public Upstream GitHub PR

1. **Outer frame follows the upstream template**: Read `.github/PULL_REQUEST_TEMPLATE*` and `CONTRIBUTING.md` at the target commit (`tools/strict_pr.py:inspect_template` / `pr_draft.py inspect --repo CLONE --ref TARGET_COMMIT [--repository OWNER/REPO]`). Match official headings, title prefixes (`[Bugfix]`, `fix(scope):`), lint/style rules, DCO (`Signed-off-by` when required), word caps, and checklists (check only completed items; never forge attestations; drop unfilled optional placeholder sections).
2. **Unified inner content structure** (used directly as the 3-section layout when no template exists, and mapped into corresponding headings when an official template exists):
   ```markdown
   Fixes #<issue>

   ## Problem
   <1-sentence summary of trigger and impact.>

   - **Affected path:** `<file:symbol>` (`<hardware / framework / dtype>`)
   - **Root cause:** <concise mechanism>
   - **Reproducer:** `<minimal command or trigger>`

   ## Change
   - <minimal fix bullet>
   - <added/updated regression test bullet>
   - **Scope / non-goals:** <explicitly state untouched paths/dtypes/backends>

   ## Validation
   | Check | Before | After | Scope / Environment |
   |---|---|---|---|
   | <key precision or failure metric> | <baseline> | <patched> | `<hardware, framework, dtype>` |
   | <unit / regression test> | <status> | `<N/N passed>` | `<test scope>` |

   ```sh
   <exact runnable test command>
   ```

   <1-line honest scope limitation; add AI-assistance + human diff review disclosure in the repo's designated section when required.>
   ```
   - **Preserve quantitative precision evidence & case deep-link**: For numerical/precision PRs, carry over the real workload/model/hardware context (zero `H20Z`) and measured Before/After metric rows (e.g., relative RMSE/L2, max abs error, NLL error, nonfinite count) directly from `review_evidence[*].upstream_pr_draft` rather than replacing them with only a toy dtype assertion, and link the published `https://numericbridge.com/#/cases/<case_id>`.
   - **Strip internal inbox metadata** (`Attached diff SHA-256`, `Native on target: Pending`, `## Patch` blocks): GitHub displays the diff natively.
   - **Avoid bare cross-PR `#<num>` references** (only link our own tracking Issue with `Fixes #<issue>`).
3. **Minimal regression test**: Include a clean unit/regression test matching the repo's layout and linters (`compileall`, `pytest`, `black`/`isort`/`ruff`).

## 4. Canonical Single-Line Footer (No Badges or Images)

Every NumericBridge PR draft and public upstream PR ends with one restrained plain-Markdown line (auto-rendered by `tools/pr_draft.py:render_pr_footer` and `tools/strict_pr.py` — **no shields.io badges, no inline logos, no HTML tables**):

```markdown
---
*Diagnosed and verified with [NumericBridge](https://numericbridge.com) ([Case Library](https://numericbridge.com/#/cases)).*
```

When a published public `case_id` exists, link directly to that case (`https://numericbridge.com/#/cases/<case_id>`):

```markdown
---
*Diagnosed and verified with [NumericBridge](https://numericbridge.com) ([Case <case_id>](https://numericbridge.com/#/cases/<case_id>)).*
```

When a contributor has explicitly authorized named attribution (`github` or `nickname`), append ` · Discovered by @handle` inside the same line:

```markdown
---
*Diagnosed and verified with [NumericBridge](https://numericbridge.com) ([Case Library](https://numericbridge.com/#/cases)) · Discovered by @handle.*
```
