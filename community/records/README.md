# Community records

Local Python validator, indexer, and read-only query engine over versioned JSON catalogs (no browser or running site required).

```sh
SITE=/path/to/reviewed/catalog/site
python -B -m community.records validate --site "$SITE"
python -B -m community.records search --site "$SITE" --hardware H200 --model Qwen3.5 --model-size 9B --library PEFT
python -B -m community.records case --site "$SITE" --id case-qwen35-weighted-lora-bias
python -B -m community.records verification --site "$SITE" --id verification-qwen35-weighted-lora-bias
python -B -m community.records inventory --site "$SITE"
```

All commands accept `--site DIRECTORY`; read commands accept `--output NEW_JSON`. For agent lookups, query by hardware/model/framework, then inspect returned case IDs (`case` returns settings, metrics, relations) or solution `verification_ids` (`verification` returns original measurements, source refs, and acceptance).

## Record organization

| Information | Authoritative field / file |
|---|---|
| Model architecture, size, checkpoint, revision | Evaluation or repair `model` |
| Hardware, libraries, settings | Evaluation sides or repair environment |
| Framework under test | Evaluation side `frameworks`, repair `affected_library`, or historical `data/frameworks.json` |
| Measurements, coverage, run status, acceptance | Original evaluation or repair verification |
| Report-only recommendation veto | Evaluation `recommendation_eligible` |
| Cases, issues, solutions, relationships | `data/relations.json` |
| Upstream PR/MR tracking & append-only events | `data/upstream.json` |
| Public titles, summaries, affected workflows | Record `content`, or historical `data/content.json` |
| Reproduction, details, immutable evidence | Referenced source records and evidence files |
| Search projection | Compiled `data/search-index.json` |

**Field hygiene**: Keep each fact in its owning field—titles state the topic, summaries state observation/change; put versions, commits, configs, and verdicts in structured fields (local patch/backport notes belong in solution records, commits in revision fields). Record concrete usage caveats only where applicable; omit boilerplate disclaimers.

### Public content

Attach `content` on new evaluations/repairs (or `details.content` on lifecycle entities) with required localized `title` (≤ 120 chars/lang, `zh` and/or `en`, one language suffices), optional localized `summary` (≤ 400 chars/lang), and optional `workflows` (list of distinct task names: `inference`, `sft`, `rl`, `diffusion`):

```json
{
  "title": {"zh": "LoRA 合并后的输出不一致", "en": "LoRA output changes after merging"},
  "summary": {"zh": "合并适配器时遗漏偏置。", "en": "Adapter merging omits the bias."}
}
```

For historical records, add the entry to `data/content.json` (keeps editorial edits separate from immutable measurements; each typed ID must exist and have at most one definition):

```json
{
  "schema_version": 1,
  "records": [
    {
      "kind": "issue",
      "id": "issue-qwen35-weighted-lora-bias",
      "content": {"title": {"zh": "LoRA 合并后的输出不一致"}}
    }
  ]
}
```

`Catalog.content(kind, id)` reads the description; `Catalog.get(kind, id)` returns record, locator, and content. Website and search compiler share these fields.

## Demand retrieval

```python
from community.records.catalog import Catalog
catalog = Catalog('/path/to/reviewed/catalog/site')
result = catalog.search({'hardware': '910_9382', 'model': 'Qwen3', 'model_size': '0.6B',
                         'library': 'ms_swift', 'task': 'rl'}, limit=10)
```

- **Query keys & options**:
  - Query dict keys: `hardware`, `model` (model group like `Qwen3 Dense` / `Qwen3 MoE` for browsing, or exact checkpoint for recommendations), `library` (framework under test / repair target; full stack stays in `libraries`; legacy `cases` searches full env), `model_size` (requires `model`), `task` (`inference|sft|rl|diffusion`), `version` (requires `library`), and `query`.
  - Search kwargs / CLI flags: `limit` (`--limit`), `offset` (`--offset`), `related_limit` (`--related-limit`), `allow_alternatives` (`--allow-alternatives`), `include_workflows` (`--include-workflows`).
- **Alias normalization**: The search index normalizes `H20Z → NVIDIA H200`, `B20Z → NVIDIA B200`, and `910_9382 → Ascend 910C` while keeping device counts and execution settings on the config; unknown names remain searchable verbatim.
- **Framework tagging**: List evaluated frameworks in `frameworks` (subset of `libraries`; omit for reference-only sides). Historical sides use `data/frameworks.json` (`null` = all sides; `repairs` map lists tested frameworks without blaming cause).
- **Response & recommendations**: Returns normalized input, matches (cases/issues/solutions), recommendations, `recommendation_gaps` codes, `alternatives` (same hardware/model/size/library/task on other versions), and source IDs. Empty match → proceed with normal workflow.
  - Recommendation eligibility requires exact checkpoint, pinned versions, measured coverage, acceptance, and verification links (solutions expose `issue_ids` and `verification_ids`).
  - `recommendation_eligible: false` keeps an evaluation searchable as report-only (`recommendation_gaps` includes `report-only`, excluded from recommendations/alternatives; `true` never overrides other gates).
- **Model metadata & archives**: Populate `model.architecture` and `model.size` (`0.5B` scale, integer parameter count, `tiny` for miniature fixtures, or `unknown`). If public evidence exists without a separate replay archive, set `archive: null`.
- **Standalone tool & index refresh**: [tools/community_search.py](../../tools/community_search.py) (`--request JSON`, `--index FILE_OR_HTTPS_URL`, `--sha256 HASH`) is bundled into exported Compare skills. Refresh and verify `data/search-index.json` after record/content updates (observation dates stay unchanged on editorial edits):
  ```sh
  python -B -m scripts export-search --site "$SITE" --refresh
  python -B -m scripts export-search --site "$SITE" --check
  ```

## Relationships

Lifecycle entities (`id`, `kind`, `scope`, `evidence`, `details` — required on `case`, optional on others — with `title`, `sources`, optional `content`, `limitations`):

| Kind | Additional fields / enum values |
|---|---|
| `case` | `request` (`hardware`, `model`, `framework`, `task`, `goal`); optional `category` (`precision-evaluation`, `repair-investigation`, `workflow-benchmark`) |
| `issue` | `classification`: `confirmed-defect` / `numerical-discrepancy` / `unconfirmed-hypothesis` |
| `candidate` (storage name for solution) | `solution_type` (`patch`, `backport`, `upgrade`, `configuration`, `numerical-policy`), `target` (`library`, `version`, `commit`), `applicability`, `evidence_level` (`runtime-tested-in-scope`, `source-inspected`), `decision` (`selected-for-further-study`, `not-selected`, `not-recorded`), optional `upstream` (`affected`, `fixed_in`, `fixed_commit`, `upgrade_blocker`, `refs`) |
| `verification` | `method` (`native-runtime`, `retained-measurements`), `outcome` (`scoped-checks-passed`, `partial`, `mixed-results`, `not-adopted`), `acceptance` source ref |
| `workload` / `investigation` | Base fields only |

Links (`id`, `relation`, `from`, `to`, `scope`, `evidence`):

| Relation | From → To | Relation | From → To |
|---|---|---|---|
| `investigates` | investigation → comparison | `documents` | issue → repair |
| `confirms` | investigation → issue | `measures` | verification → comparison |
| `addresses` | candidate → issue | `derived_from` | measurement → comparison |
| `verifies` | verification → candidate | `includes` | case → member record |
| `uses_workload` | verification → workload | | |

- **Evidence & pointers**: Evidence items use `{file, sha256}` relative to site; structured sources use `{file, sha256, pointer}` or `{kind, id, pointer}` (RFC 6901; acceptance refs point to `acceptance` or `numerical_acceptance`). Validation checks endpoint types, required members, duplicate links, and hashes.
- **Python API**: `case_bundle(id)`, `verification_bundle(id)`, `resolve_source(source)`, `index()`, `get()`, `related()`, `search()` (target-facing); `find_cases()` / `find_comparisons()` retain exact historical label matching.

## Add or update a record

Put measurements/configs in structured fields, link issue → observations, solution → issue, and verification → solution + workload. Preserve original IDs, values, and evidence on follow-ups; edit public text via `content` metadata only.

```sh
python -B -m scripts export-search --refresh --site "$SITE"
python -B -m community.records validate --site "$SITE"
# Then dry-run and promote with community.catalog_store as an authorized operator.
```

References: [submission writing guide](../../skills/precision-compare/references/community-records.md) · [publication policy](../../docs/publication.md) · [association ledger](https://numericbridge.com/evidence/community-record-associations-20261117.json) · [H200 naming correction](https://numericbridge.com/evidence/hardware-name-correction-H200-20261117.json) · [token-mean clarification](https://numericbridge.com/evidence/token-mean-scope-clarification-20261117.md)
