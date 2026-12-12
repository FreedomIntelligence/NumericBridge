# Community website

This repository keeps only the website guide and frontend commit pin ([frontend-revision.txt](frontend-revision.txt)), not canonical records. Public frontend source lives in [NumericBridge Site](https://github.com/FreedomIntelligence/NumericBridge-site); production is served at [`https://numericbridge.com/`](https://numericbridge.com/).

## Local preview

Run from the source checkout against an explicit read-only catalog directory (`data/` + `evidence/`):

```sh
CATALOG_SITE=/path/to/catalog/site
work=$(mktemp -d)
python -B -m scripts.site_bundle --data-site "$CATALOG_SITE" --output "$work/site"
python -m http.server 8000 --bind 127.0.0.1 --directory "$work/site"
```

- Only frontend code is read from Git; pass `--data-site` to include records, or `--frontend-only` for a shell build (data views stay empty).
- Pass `--frontend-checkout` to reuse a local frontend clone. Always review and update [frontend-revision.txt](frontend-revision.txt) before releasing a frontend change.

## Production operators

- **Separation of trees**: Keep `/opt/numericbridge` (app code), `/opt/numericbridge-site/current` (frontend web root), and `/var/lib/numericbridge-catalog/current/site` (catalog data) separate. Expose **only** `data/` and `evidence/` symlinks under the web root—never expose the catalog store, unpublished generations, checkout, or private inbox.
- **Promotion & reload**: Validate and stage each generation before flipping `current`. Grant web server and `numericbridge` read-only access; publication owns writes. Restart [numericbridge-search.service](../deploy/numericbridge-search.service) (`NUMERICBRIDGE_COMMUNITY_HOST=numericbridge.com` in `/etc/numericbridge/search.env`) after switching so the in-memory index updates.
- **Dynamic endpoints**: Keep `data/community-service.json` and live PR status in exact Nginx routes (outside versioned catalogs). [numericbridge-intake.service](../deploy/numericbridge-intake.service) reads `NUMERICBRIDGE_CATALOG_SITE=/var/lib/numericbridge-catalog/current/site` while keeping its token and `/var/lib/numericbridge/inbox` private.
- **Post-switch smoke checks**: Verify homepage, one evidence file, `data/search-index.json`, live MCP `search_community` (matching the new generation), service descriptor, and intake `/healthz`.

## Legacy GitHub Pages compatibility

- Keep the GitHub Pages custom-domain setting and DNS unchanged: `numericbridge.com` and `www.numericbridge.com` point to the production server, while legacy [`freedomintelligence.github.io/NumericBridge/`](https://freedomintelligence.github.io/NumericBridge/) returns HTTP 301 redirects preserving subpaths and query strings.
- The Pages workflow publishes redirect stubs and a JS `404.html` fallback only (no catalog, descriptor, or credentials).
- Verify production routes before merging Pages workflow changes. After a Pages release, check with `curl -I` and `curl -L` against the legacy homepage, a deep HTML link with query/fragment, `data/search-index.json`, and an `evidence/` URL. Never point the production domain back to Pages; JSON clients must target `https://numericbridge.com/`.

## Pages

| Route | Content |
|---|---|
| `index.html` | Overview, project results, comparison board, and platform views |
| `index.html#/cases` | Target selector, recommended configs, issues, and verified/community solutions |
| `index.html#/report/<case-id>` | Measured report for a comparison or verification linked from `#/cases` |
| `index.html#/compare` | Hardware platform comparison across measured targets |
| `index.html#/upstream` | Upstream PR/MR tracking with live GitHub status sync and Side Peek details |
| `index.html#/list` | Historical measurement list and record links |
| `index.html#/acknowledgments` | Public contributor acknowledgments |
| `paper.html` | Measured reports, figures, and source record links |
| `quickstart.html` | Interactive Quick Start & agent prompt generator |
| `submit.html` | Local preview and confirmed browser upload for anonymous drafts |
| `archive.html` | Evaluation, repair, and measurement archives |
| `rsi.html` | RSI iteration summaries |

Opening `#/cases` without filters displays an example; reset clears filters; query/hash deep links survive reload.

## Shared data

- **Authoritative JSON**: `data/evaluations.json`, `data/repairs.json`, `data/differences.json` (measurements/configs/diffs), `data/relations.json` (cases/issues/solutions/verifications), `data/upstream.json` (upstream PRs + append-only events), `content` / `data/content.json` (bilingual titles/summaries), plus optional `data/acknowledgments.json` and `data/frameworks.json`. See [record model](../records/README.md).
- **Derived projections**: `board-data.js` computes board aggregates at load; `community.records.search` compiles `data/search-index.json` (shared by browser `search.js` and standalone Skill search). Refresh in the **staged** catalog before promoting:
  ```sh
  python -B -m scripts export-search --site "$STAGED_SITE" --refresh
  python -B -m community.records validate --site "$STAGED_SITE"
  ```
- **Editorial discipline**: Titles name the task/problem; summaries explain impact/fix; versions, settings, and verdicts live in structured fields. Missing optional summaries render blank (no stock warning); never hardcode per-case title overrides in frontend JS.

## Configuration and issue discovery

- **Left filter panel**: Hardware, model, workload-grouped frameworks (SFT / inference / RL; selecting a framework scopes workload and versions; 3 rows per group + shared overflow drawer), and optional version. Inline choices sort by record count; `"…"` opens full inventory + custom targets; Example loads an eligible configuration.
- **Right panel**: Recommended configuration + ranked issues (including v5 comparison-backed issues and solutions with tested versions and verification outcomes). Empty queries return cleanly so agents continue their workflow; report-only records stay accessible in reports/archive.
- **Recommendation & alias rules**: Recommendations require pinned versions, coverage, acceptance, and solution→issue + verification→workload links. Search-index hardware aliases normalize `H20Z → NVIDIA H200`, `B20Z → NVIDIA B200`, and `910_9382 → Ascend 910C` while keeping device counts/settings intact.

## Maintenance

- **Frontend modules**: `cases.js`/`cases.css` (`#/cases`), `search.js` (index query + i18n), `differences.js` (measurement views + source refs), `evaluation-presentation.js` & `repair-presentation.js` (archive formatting).
- **Runtime constraints**: `#/cases` validates source catalogs against `search-index.json`; use `localhost` or HTTPS for browser hash APIs. The site is static—submissions enter only after review and catalog promotion.

References: [publication guide](../../docs/publication.md) · [association ledger](https://numericbridge.com/evidence/community-record-associations-20261117.json) · [H200 correction](https://numericbridge.com/evidence/hardware-name-correction-H200-20261117.json) · [token-mean clarification](https://numericbridge.com/evidence/token-mean-scope-clarification-20261117.md)
