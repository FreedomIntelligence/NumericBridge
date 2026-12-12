# Maintainer scripts

Python modules in `scripts/` handle collection, integration planning, public projections, statistics export, publication guardrails, skill export, and validation. CI calls these modules directly (business logic does not live in `.github/` YAML). Modules load lazily; RSI snapshots read retained receipts without importing or running the RSI engine.

Install dev dependencies: `python -m pip install -r requirements-dev.txt`.

## Common commands

```sh
python -B -m scripts --help
python -B -m scripts validate
python -B -m scripts plan-history --help
python -B -m scripts export-statistics --help
python -B -m scripts export-search --refresh --site "$SITE"
python -B -m scripts export-search --check --site "$SITE"
python -B -m scripts install --output /tmp/exported-skills
python -B -m scripts smoke-install
```

| Command | Purpose |
|---|---|
| `validate` | Validates skill frontmatter/structure and tracked Markdown links & heading anchors (for catalog validation, run `python -B -m community.records validate --site "$SITE"`). |
| `export-search` | Builds deterministic `data/search-index.json` for browser and standalone skill search (`--check` fails on missing, stale, or edited snapshots). |
| `install` | Exports self-contained skills (bundling required `tools/`) into a fresh directory. |
| `smoke-install` | Requires NumPy + Torch; exports skills and runs a CPU gradient/repair smoke test (no downloads or accelerator). |
| Additional CLI commands | `collect-differences`, `prepare-public`, `export-paper`, `rsi-snapshot`, `validate-immutability` (see module docstrings; [history-integration.md](../docs/history-integration.md) defines planning vs. publication). Note: legacy `validate-history` and `validate-differences` hardcode `community/site/` (no `--site` flag) and fail on this catalog-free checkout; use `community.records validate --site "$SITE"` instead. |
| Direct-invocation scripts | `python -B -m scripts.workflow_release` (release ZIP + SHA-256), `python -B -m scripts.site_bundle` (static site preview bundle), `python -B -m scripts.skills_release` (legacy skill release helper). |
| Public CI unit suites | 13 tracked `unittest` modules (`scripts/test_*.py`) plus 10 in `community/test_*.py`, run automatically by `.github/workflows/ci.yml`. |

**Execution invariants**: Paths resolve against the checkout root regardless of cwd. Network/external access happens **only** on explicit collector/refresh invocations (never during import or validation). Exporters keep no-overwrite and privacy bounds and never upgrade partial evidence to numerical acceptance.

## Evaluate workflow efficiency

At equal numerical acceptance and required coverage, a workflow revision must show lower elapsed time or lower total agent tokens against a comparable baseline (report both and tradeoffs; keep separate from the task's numerical verdict).

- Match task, agent model/settings, resources, starting evidence, and acceptance checks; evaluate cold starts and repeated tasks separately; reuse verified matching baselines.
- **Time**: Workflow start to accepted handoff (setup, tools, retries); report scheduler queue time separately.
- **Tokens**: Sum reported input + output across all agent calls (including tool outputs and retries) with provider breakdown; never double-count cached/reasoning subtotals or treat missing usage as zero.
- If neither metric improves reliably (repeat noisy runs if needed), report efficiency as unproven.

## Migrating old script commands

Run from repository root (flags unchanged; `.github/` retains GitHub platform config only; final reports live in the [server catalog](../docs/community-storage.md); frozen provenance strings stay untouched):

| Retired `.github/` script | Current command |
|---|---|
| `validate.py` | `python -B -m scripts validate` |
| `validate_history.py` | `python -B -m community.records validate --site "$SITE"` (catalog-free checkout; legacy `scripts validate-history` hardcodes `community/site/`) |
| `validate_differences.py` | `python -B -m community.records validate --site "$SITE"` (catalog-free checkout; legacy `scripts validate-differences` hardcodes `community/site/`) |
| `validate_immutability.py` | `python -B -m scripts validate-immutability` |
| `collect_differences.py` | `python -B -m scripts collect-differences` |
| `export_paper_results.py` | `python -B -m scripts export-paper` |
| `export_statistics.py` | `python -B -m scripts export-statistics` |
| `plan_history_integration.py` | `python -B -m scripts plan-history` |
| `prepare_public_results.py` | `python -B -m scripts prepare-public` |
| `rsi_snapshot.py` | `python -B -m scripts rsi-snapshot` |
| `smoke_install.py` | `python -B -m scripts smoke-install` |

## Repository layout migration

| Former checkout entrypoint | Current entrypoint |
|---|---|
| `python -m precision_maintenance ...` | `python -m scripts ...` |
| `python -m precision_core.record_run ...` | `python -m tools.record_run ...` |
| `from precision_core.workflow import run_workflow` | `from tools.workflow import run_workflow` |
| `python -m precision_rsi ...` | Local research only (excluded from public checkout) |

Flags and formats are unchanged. Update active caller commands and re-export standalone skills; historical plans, command receipts, and version identities remain unchanged.
