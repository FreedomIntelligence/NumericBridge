# Shared Skill tools

Command execution, resource identities and portable evidence shared by the
skills and the optional research runner. Numerical comparators, acceptance,
collection adapters and comparison-specific replay live in
[precision-compare](../skills/precision-compare/SKILL.md); diagnosis tools live in
[precision-repair](../skills/precision-repair/SKILL.md). Import on demand:

```python
from tools.bootstrap_case import bootstrap_case
from tools.check_env_parity import check_parity
from tools.cpu_reference import plan_cpu_reference
from tools.recipe_lookup import lookup_recipe
from tools.summarize_log import summarize_log_text
from tools.record_run import record_run, summarize_run, classify_failure
from tools.workflow import run_workflow, inspect_workflow, init_plan
from tools.resource_catalog import find, register
from tools.runtime_probe import probe_runtime
from tools.evidence_bundle import fetch, pack, verify
from tools.community_search import load_index, search
```

- **Dependencies**: Contracts live in module docstrings; most modules use only the standard library (`tools/minimal_exchange.py` requires NumPy for distribution-source operations; `tools/preflight_env.py` optionally uses `packaging.requirements` with a stdlib fallback).
- **Invocation**: From a checkout root (or an installed `precision-compare/scripts/` directory), run `python -B -m tools.<module> --help` (e.g. `tools.workflow`, `tools.bootstrap_case`, `tools.summarize_log`). Core shared modules keep compatibility wrappers under `skills/precision-compare/scripts/`, while `v0.3.0+` helpers (`bootstrap_case`, `check_env_parity`, `cpu_reference`, `recipe_lookup`, `summarize_log`, `workflow_controller`, `native_vllm`, `remote_stage`, `minimal_exchange`, `strict_pr`) are invoked via `-m tools.<module>`; RSI imports `tools` directly.

## Portable skills

Use the [download and verification steps](../README.md#getting-started) to install
without a checkout. For updates, verify and extract the new version into a fresh
directory, then switch the client to it or replace all installed skill
folders together. Keep the previous directory if you need to roll back.

For an unreleased checkout, export from the repository root:

```sh
python -B -m scripts install --output /path/to/fresh/skills
```

Checkout installs and new ZIP builds bundle this package once inside Compare's
`scripts/tools/`, without community record data or a search index. Once installed, the skills do not
require a checkout, the RSI package or `PYTHONPATH`. Installation and local
workflow execution do not fetch the community index.

### Operator library pull requests

Current source exports include [Ops PR](../skills/ops-pr/SKILL.md) alongside
the five model-precision skills. Its five wrappers resolve `tools.ops_pr` in
the shared Compare package. Use a private `$WORK_DIR` outside the export for
all snapshots, reports and the submission journal. The verifier runs static
checks before sandboxed structured tests. Preflight and submission replay the
signed receipt against the pinned commits. C9 and any public performance claim
require [paired timing and full precision evidence](../skills/ops-pr/references/track-performance.md).
Submission defaults to a dry run. Live writes require explicit authorization
and a POSIX journal lock. The watch command only reads PR state.

### Test a catalog index locally

The workflow uses only the [official search MCP](../community/README.md#mcp-search).
For maintenance and local index tests, pass a snapshot path and optionally its
expected SHA-256 digest:

```sh
python -B /path/to/skills/precision-compare/scripts/community_search.py \
  --index /path/to/search-index.json --sha256 "$snapshot_sha256" \
  --hardware H200 --model Qwen3.5-9B-Base --library peft --task inference --limit 1
```

From a checkout, use `python -B -m tools.community_search` with the same flags.
The CLI requires an explicit index. It is not a fallback for the workflow.

### Build a workflow release

From a clean checkout with development requirements and CPU Torch installed:

```sh
python -B -m scripts validate
python -B -m scripts.workflow_release --version v1.2.3 --output /path/to/fresh/dist
```

1. The builder reuses the standalone exporter and tests a fresh extraction before writing `numericbridge-workflow-v1.2.3.zip` and `.zip.sha256`.
2. Tag the reviewed source commit as `workflow-v1.2.3` and either upload the locally built assets to a GitHub Release draft titled `NumericBridge Workflow v1.2.3` or dispatch [workflow-release.yml](../.github/workflows/workflow-release.yml) on that tag. Verify the checksum on a fresh GitHub download before publishing (never overwrite existing releases or assets).
3. Legacy `skills-v*` releases keep their tags, downloads, and [legacy release workflow](../.github/workflows/skills-release.yml).

The workflow engine fingerprints its own implementation files, so engine changes
invalidate earlier reuse identities. Historical runs stay untouched; affected
validations need a new run rather than rewritten receipts.

## Which tools belong here?

Tools used by several skills or the research runner. Comparison arithmetic and collectors stay in `skills/precision-compare/scripts/`; diagnosis tools stay in `skills/precision-repair/scripts/`; operator kernel checks and `cannbot` handoff stay in `skills/operator-optimize/scripts/`. Maintainer commands use `python -B -m scripts`.
