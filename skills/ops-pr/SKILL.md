---
name: ops-pr
description: >-
  Audit, verify and prepare operator-library pull requests, including BLAS and
  Ascend C changes on GitCode. Use for live collision checks, structured
  Red-to-Green regressions, numerical and performance evidence, AtomGit submission
  with explicit authorization, and read-only PR triage. Use numericbridge for
  model-level diagnosis and its separate inbox workflow.
---

# Operator Library PR Workflow

Use a clean target checkout and one private working directory outside all skill
and source trees. Keep the same directory for recovery. Set `OPS` to this skill's
absolute path and keep exported `precision-compare` beside it for shared tools.
Run each wrapper with `python3 -I -S -B` and consult its `--help` for options.
Keep all evidence, snapshots, drafts, reports and journals under `$WORK_DIR`.

```sh
umask 077
WORK_DIR="$(mktemp -d)"
python3 -I -S -B "$OPS/scripts/repo_sync.py" sync --repo cann/ops-blas \
  --fetch-pr-files --output "$WORK_DIR/sync.json"
python3 -I -S -B "$OPS/scripts/audit_candidates.py" --repo "$REPO" \
  --repo-slug cann/ops-blas --sync "$WORK_DIR/sync.json" --output "$WORK_DIR/audit.json"
```

## Choose the next step

1. Check live Issues and PRs with [repo_sync.py](scripts/repo_sync.py).
   Treat [audit_candidates.py](scripts/audit_candidates.py) findings as hypotheses.
   Verify each against source and the [category table](references/taxonomy-and-routing.md).
2. Read the active track card. Reproduce one concrete defect or define a measurable
   optimization. Preserve tests, tolerances, CI controls and asynchronous APIs.
   Do not modify deprecated `op_kernel/*_apt.cpp` files or do opportunistic helper
   refactors during minimal C1/C2 fixes.
3. Run [verify_patch.py](scripts/verify_patch.py) on exact base and head commits.
   Static checks precede execution (Python 3.9 CI compatibility, `CXX`/`g++`
   portability, CSV `newline=""`, checked `RunCompareData`, and
   `ASSERT_NO_FATAL_FAILURE` around `ASSERT_*` helpers). Use a structured runner
   and strict OS confinement. Supply `OPS_PR_VERIFIER_KEY` through a trusted
   environment outside the checkout.
4. Run an isolated-context diff review and [preflight_check.py](scripts/preflight_check.py)
   with the same evidence, a fresh complete snapshot, exact branches, CLA status,
   real linked Issue (never `"无"`/`"None"` when required), and official PR sections
   (preflight appends the unified single-line NumericBridge attribution footer).
   Review the rendered Issue and PR. Never include credentials, private paths,
   or internal workflow references (verifier scripts, `$OPS`, `$WORK_DIR`, receipts, or sandbox names).
5. Preview [pr_lifecycle.py](scripts/pr_lifecycle.py) with `submit --dry-run`.
   Follow the [AtomGit card](references/repo-cann-ops-blas.md) for authorized writes,
   recovery and read-only `watch`. Keep the model-diagnosis inbox separate.

## Track cards

| Category | Scope | Load on demand |
|---|---|---|
| C1–C2 | Build and harness regressions | [Build and test](references/track-build-test.md) |
| C3–C6 | Host contracts, overflow, numerical correctness and golden tests | [Host and numerical](references/track-host-numerical.md) |
| C7 | One architecture or dtype slice | [Operator slice](references/track-op-slice.md) |
| C8 | Documentation and executable examples | [Contract documentation](references/track-doc-contract.md) |
| C9 or any performance claim | Kernel and host performance, P-AH1 through P-AH5 | [Performance evidence](references/track-performance.md) |

## Evidence required for submission

- C1–C5 require Red-to-Green proof of the same failing cases becoming passing
  cases, with no skips or collection failures. Use `unittest`, `pytest` or `gtest`
  under macOS Seatbelt or Linux bubblewrap. Only pure C8 documentation may use
  `doc_only`. Unsigned and unsandboxed execution results are preview-only.
- C5, C7 and C9 require `npu_real`, hardware provenance and a full
  [kernel report](../operator-optimize/scripts/kernel_check.py). One passing
  candidate must cover captured, random and edge cases, each reproducible across
  at least two independent outputs, in bounds with zero nonfinite mismatches
  and no wider output storage.
- C9 and performance claims in either public payload require paired performance
  evidence and a precision report explicitly identifying the same head.
  Pass both artifacts to verification and preflight. Never claim unverified CI,
  hardware or performance results.
- Require authenticated, submit-eligible verification and unexpired preflight
  with no blockers. A dry run makes no remote changes. Only execute with explicit
  authorization. A created PR or accepted CI comment does not establish CI success
  or merge.
