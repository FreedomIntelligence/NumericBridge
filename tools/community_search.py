"""Search a pinned community metadata index without model execution (stdlib).
Call: python scripts/community_search.py --index SNAPSHOT --hardware H200 --model MODEL --library LIB
Input: --index local JSON / explicit HTTPS URL, optional --sha256; demand flags or --request JSON.
Output: normalized demand, matching cases, issues, solutions and supported version combinations.
Requires: Standard library. No index is bundled. Only an explicit URL triggers a fetch.

Details:
Library matches the tested framework or repair target. Dependencies remain in each stack.
Version is optional. Alternatives list other recorded versions of the requested
configuration; --allow-alternatives permits selecting one. Empty matches supply
no community context. Results include source hashes and the loaded index SHA.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import urlopen

__all__ = ['hardware_platforms', 'normalize_request', 'search', 'load_index', 'validate_search_receipt', 'UPSTREAM_LIBRARIES']
FIELDS = ('hardware', 'model', 'library', 'task', 'version', 'model_size')
CORE = ('hardware', 'model', 'library')
STATUSES = ('needs-input', 'matched', 'no-keyword-match', 'related-only', 'no-records')
TRANSPORTS = ('mcp', 'local_file', 'https')
MAX_BYTES = 16 * 1024 * 1024
# Cross-hardware downstream porting stack -> upstream analogous library lineage.
# Used for cross-hardware isomorphic defect recall (excluding hardware-specific RC6 defects).
UPSTREAM_LIBRARIES = {
    'vllm_ascend': ('vllm',),
    'vllm-ascend': ('vllm',),
    'mindspeed': ('megatron core', 'megatron-lm'),
    'mindspeed-llm': ('megatron core', 'megatron-lm', 'mindspeed'),
    'mindspeed_llm': ('megatron core', 'megatron-lm', 'mindspeed'),
    'mindspeed-rl': ('megatron core', 'megatron-lm', 'mindspeed'),
    'mindspeed_rl': ('megatron core', 'megatron-lm', 'mindspeed'),
    'triton-ascend': ('triton',),
    'triton_ascend': ('triton',),
    'sgl-kernel-npu': ('sglang',),
    'sgl_kernel_npu': ('sglang',),
    'torch_npu': ('pytorch',),
    'torch-npu': ('pytorch',),
    'flaggems': ('triton', 'pytorch'),
    'flag_gems': ('triton', 'pytorch'),
    'flag-gems': ('triton', 'pytorch'),
}


def _key(value):
    return ' '.join(str(value).strip().lower().split())


def hardware_platforms(value, index):
    """Apply the index's explicit SKU rules, retaining unknown names and all named accelerators."""
    text = str(value).strip()
    hardware = re.sub(r'\bno\s+(?:model\s+or\s+)?(?:accelerators?|gpus?|npus?)\b', ' ', text.lower())
    found = [(r['name'], r['family']) for r in index['hardware_rules']
             if re.search(r['pattern'], hardware)]
    names = list(dict.fromkeys(name for name, _ in found))
    if any(name in names for name in ('Ascend 910C', 'Ascend 910B')):
        names = [name for name in names if name != 'Ascend NPU']
    if any(name != 'NVIDIA GPU' and name.startswith(('NVIDIA ', 'RTX ')) for name in names):
        names = [name for name in names if name != 'NVIDIA GPU']
    if any(name != 'CPU' for name in names):
        names = [name for name in names if name != 'CPU']
    if names == ['NVIDIA GPU'] and re.search(r'(?:nvidia|geforce)\s*(?:[a-z]+\s*)?\d', hardware):
        return [text]
    if names == ['CPU'] and re.search(r'offload|gpu|npu|accelerator', hardware):
        return [text]
    return names or [text]


def _valid_index(index):
    if (not isinstance(index, dict) or type(index.get('schema_version')) is not int or index.get('schema_version') != 1 or
            index.get('kind') != 'numericbridge-search-index' or type(index.get('policy_version')) is not int or index.get('policy_version') != 2 or
            not isinstance(index.get('cases'), list) or not isinstance(index.get('aliases'), dict) or
            not isinstance(index.get('sources'), list) or not isinstance(index.get('hardware_rules'), list)):
        raise ValueError('Unsupported community search index')
    for source in index['sources']:
        if (not isinstance(source, dict) or set(source) != {'file', 'sha256'} or
                source.get('file') not in ('data/evaluations.json', 'data/repairs.json', 'data/relations.json',
                                           'data/content.json', 'data/frameworks.json') or
                not isinstance(source.get('sha256'), str) or
                not re.fullmatch('[a-f0-9]{64}', source.get('sha256', ''))):
            raise ValueError('Invalid source identity in search metadata')
    files = [s['file'] for s in index['sources']]
    if (len(files) != len(set(files)) or not
            {'data/evaluations.json', 'data/repairs.json', 'data/relations.json'} <= set(files)):
        raise ValueError('Search metadata must pin distinct source catalogs')
    for rule in index['hardware_rules']:
        try:
            re.compile(rule['pattern'])
        except (KeyError, TypeError, re.error) as error:
            raise ValueError('Invalid hardware rule') from error
    ids = set()
    for case in index['cases']:
        if not isinstance(case.get('id'), str) or case['id'] in ids or not isinstance(case.get('configurations'), list):
            raise ValueError('Invalid or duplicate search case')
        ids.add(case['id'])


def normalize_request(request, index):
    """Validate fields and resolve only explicit, unambiguous indexed aliases."""
    if not isinstance(request, dict) or set(request) - set(FIELDS) - {'query'}:
        raise ValueError('Request supports hardware, model, library, task, version, model_size and query only')
    values = {}
    for field in (*FIELDS, 'query'):
        value = request.get(field)
        if value is not None and not isinstance(value, str):
            raise ValueError(field + ' must be text or null')
        value = (value or '').strip()
        if len(value) > 1000:
            raise ValueError(field + ' is too long')
        values[field] = index['aliases'].get(field, {}).get(_key(value), value) if value else ''
    if values['hardware']:
        platforms = hardware_platforms(values['hardware'], index)
        if len(platforms) != 1:
            raise ValueError('Choose one target hardware platform; cross-platform evidence remains in results')
        values['hardware'] = platforms[0]
    if values['version'] and not values['library']:
        raise ValueError('version requires library')
    if values['model_size'] and not values['model']:
        raise ValueError('model_size requires model')
    if values['task'] and values['task'] not in ('inference', 'sft', 'rl', 'diffusion', 'diffusion-train'):
        raise ValueError('task must be inference, sft, rl, diffusion or diffusion-train')
    return values


def _differences(config, request, *, ignore_version=False):
    differences = []
    for field in FIELDS:
        value = request[field]
        if not value or ignore_version and field == 'version':
            continue
        if field == 'version':
            matches = any(_key(request['library']) in lib['keys'] and lib.get('version') == value
                          for lib in config['libraries'])
        elif field == 'task':
            matches = value in config['tasks']
        elif field == 'model_size':
            matches = _key(value) == _key(config.get('model_size', ''))
        else:
            matches = _key(value) in config['keys'][field]
        if not matches:
            differences.append(field)
    return differences


def _configuration(config):
    result = {k: deepcopy(v) for k, v in config.items() if k not in ('keys', 'recommendations')}
    result['libraries'] = [{k: v for k, v in lib.items() if k != 'keys'} for lib in result['libraries']]
    return result


def _case_result(case, configurations, differences=None, *, all_issues=False):
    record_ids = {c['record']['id'] for c in configurations}
    return dict(id=case['id'], title=case['title'], category=case['category'], scope=case['scope'],
                content=deepcopy(case.get('content', {})),
                source=deepcopy(case['source']), evidence=deepcopy(case['evidence']),
                configurations=[_configuration(c) for c in configurations],
                issues=deepcopy([i for i in case['issues']
                                 if all_issues or not i.get('record_ids') or record_ids.intersection(i['record_ids'])]),
                solutions=deepcopy(case['solutions']), differences=differences or [])


def _latest_date(case):
    return max(
        (int(c['date'].replace('-', '')) for c in (case.get('configurations') or [])
         if isinstance(c.get('date'), str) and len(c['date']) == 10 and c['date'].replace('-', '').isdigit()),
        default=0,
    )


def _match_rank(case):
    solutions = case.get('solutions') or []
    has_verified_solution = any(
        s.get('verification_summary') or s.get('verification_ids') or s.get('solution_type') == 'upgrade'
        for s in solutions
    )
    has_solution = bool(solutions)
    has_confirmed_issue = any(i.get('classification') == 'confirmed-defect' for i in (case.get('issues') or []))
    return (0 if has_verified_solution else 1 if has_solution else 2,
            0 if has_confirmed_issue else 1, -_latest_date(case), case['id'])


def _related_rank(diff, case):
    solutions = case.get('solutions') or []
    has_verified = any(
        s.get('verification_summary') or s.get('verification_ids') or s.get('solution_type') == 'upgrade'
        for s in solutions
    )
    has_confirmed = any(i.get('classification') == 'confirmed-defect' for i in (case.get('issues') or []))
    return (
        len(diff),
        0 if 'library' not in diff else 1,
        0 if has_confirmed else 1,
        0 if has_verified else 1 if solutions else 2,
        -_latest_date(case),
        case['id'],
    )


def _canonical_lib_key(name, index):
    if not name:
        return ''
    aliases = index.get('aliases', {}).get('library', {})
    k = _key(name)
    alias = aliases.get(k)
    if alias:
        return _key(alias)
    if '/' in k:
        short = k.rsplit('/', 1)[1]
        alias = aliases.get(short)
        return _key(alias) if alias else short
    return k


def _match_upstream_prs(case_id, issue_title, target_libs, issue_decision, solutions, upstream_by_case, index, *, case_issue_count=1):
    prs = []
    seen = set()
    def add_pr(entry):
        url = (entry.get('url') or '').strip()
        if not url or url.lower() in seen:
            return
        seen.add(url.lower())
        prs.append(dict(
            url=url,
            repository=entry.get('repository'),
            number=entry.get('number'),
            title=entry.get('title'),
            state=entry.get('state') or 'unknown',
        ))
    if isinstance(issue_decision, dict) and issue_decision.get('existing_pr'):
        add_pr(dict(url=issue_decision['existing_pr'], state='referenced'))
    for sol in solutions:
        up = sol.get('upstream_status') or {}
        if up.get('pr_url'):
            add_pr(dict(url=up['pr_url'], state=up.get('state') or 'unknown'))
    case_prs = (upstream_by_case or {}).get(case_id) or []
    stop = {'the', 'and', 'for', 'with', 'from', 'when', 'that', 'this', 'into', 'under', 'only', 'fix', 'use', 'add'}
    issue_text = _key(issue_title + ' ' + ' '.join((s.get('title') or '') for s in solutions))
    issue_tokens = {tok for tok in re.findall(r'[a-z0-9_]{3,}', issue_text) if tok not in stop}
    for pr in case_prs:
        pr_keys = {
            _canonical_lib_key(pr.get('project') or '', index),
            _canonical_lib_key(pr.get('repository') or '', index),
        } - {''}
        if target_libs and pr_keys and not target_libs.intersection(pr_keys):
            continue
        if len(case_prs) == 1 and case_issue_count <= 1:
            add_pr(pr)
            continue
        pr_tokens = {tok for tok in re.findall(r'[a-z0-9_]{3,}', _key(pr.get('title') or '')) if tok not in stop}
        min_overlap = 1 if (len(case_prs) == 1 or len(pr_tokens) <= 3) else 2
        if len(issue_tokens.intersection(pr_tokens)) >= min_overlap:
            add_pr(pr)
    return prs


def _hardware_family(name, index):
    if not name:
        return None
    platforms = hardware_platforms(name, index)
    if len(platforms) == 1:
        low = _key(platforms[0])
        for rule in index.get('hardware_rules') or ():
            if _key(rule.get('name', '')) == low:
                return rule.get('family')
    low = _key(name)
    for rule in index.get('hardware_rules') or ():
        if _key(rule.get('name', '')) == low:
            return rule.get('family')
    cleaned = re.sub(r'\bno\s+(?:model\s+or\s+)?(?:accelerators?|gpus?|npus?)\b', ' ', low)
    families = []
    for rule in index.get('hardware_rules') or ():
        try:
            if re.search(rule['pattern'], cleaned) and rule.get('family'):
                families.append(rule['family'])
        except (KeyError, TypeError, re.error):
            continue
    distinct_non_cpu = list(dict.fromkeys(f for f in families if f != 'cpu'))
    if len(distinct_non_cpu) == 1:
        return distinct_non_cpu[0]
    if len(distinct_non_cpu) > 1:
        return None
    if 'cpu' in families:
        if re.search(r'\b(?:offload|gpu|npu|accelerator)s?\b', cleaned):
            return None
        return 'cpu'
    return None


def _lib_key_variants(name):
    key = _key(name)
    if not key:
        return set()
    return {
        key,
        key.replace('_', '-'),
        key.replace('-', '_'),
        key.replace(' ', '-'),
        key.replace('-', ' '),
        key.replace(' ', '_'),
        key.replace('_', ' '),
    }


def _upstream_lib_keys(req_lib, index):
    req_key = _key(req_lib)
    if not req_key:
        return set()
    canon = _canonical_lib_key(req_key, index)
    req_variants = _lib_key_variants(req_key) | _lib_key_variants(canon)
    out = set()
    for var in req_variants:
        for target in UPSTREAM_LIBRARIES.get(var, ()):
            out.update(_lib_key_variants(target))
            ck = _canonical_lib_key(target, index)
            if ck:
                out.update(_lib_key_variants(ck))
    out.difference_update(req_variants)
    return out


def _extract_taxonomy(issue, linked_sols):
    merged = {}
    hw_specific = False
    for sol in linked_sols or ():
        tax = sol.get('taxonomy') if isinstance(sol, dict) else None
        if isinstance(tax, dict) and tax:
            if tax.get('hw_divergence_specific') is True:
                hw_specific = True
            for k, v in tax.items():
                if k not in merged and v is not None:
                    merged[k] = v
    issue_tax = issue.get('taxonomy') if isinstance(issue, dict) else None
    if isinstance(issue_tax, dict) and issue_tax:
        if issue_tax.get('hw_divergence_specific') is True:
            hw_specific = True
        for k, v in issue_tax.items():
            if v is not None:
                merged[k] = v
    if hw_specific:
        merged['hw_divergence_specific'] = True
    return merged or None


def _entry_hw_families(configs, issue, target_lib_keys, index, fallback_families):
    subset = list(configs)
    rec_ids = set(issue.get('record_ids') or ()) if isinstance(issue, dict) else set()
    if rec_ids:
        by_rec = [c for c in subset if (c.get('record') or {}).get('id') in rec_ids]
        if by_rec:
            subset = by_rec
    if target_lib_keys:
        by_lib = [c for c in subset if target_lib_keys.intersection(c.get('keys', {}).get('library') or ())]
        if not by_lib:
            by_lib = [
                c for c in subset
                if any(target_lib_keys.intersection(lib.get('keys') or ()) for lib in (c.get('libraries') or ()))
            ]
        if by_lib:
            subset = by_lib
    fams = set()
    for cfg in subset:
        for p in (cfg.get('platforms') or ()) or (cfg.get('keys', {}).get('hardware') or ()):
            fam = _hardware_family(p, index)
            if fam:
                fams.add(fam)
    return fams or fallback_families


def _is_hw_specific_defect(taxonomy):
    if not isinstance(taxonomy, dict):
        return False
    if taxonomy.get('hw_divergence_specific') is True:
        return True
    return str(taxonomy.get('root_cause') or '').strip().upper() == 'RC6_BACKEND_HW_ADAPT'


def _collect_known_defects(index, normalized, terms, *, defect_limit, include_workflows,
                           upstream_by_case=None, include_upstream_lineage=True):
    """Cross-hardware/cross-model recall of confirmed library/model defects and tracked upstream PRs."""
    if defect_limit <= 0:
        return []
    req_lib = _key(normalized['library'])
    req_model = _key(normalized['model'])
    req_task = normalized['task']
    req_hw = _key(normalized['hardware'])
    req_hw_family = _hardware_family(normalized['hardware'], index)
    upstream_lib_keys = _upstream_lib_keys(req_lib, index) if include_upstream_lineage else set()
    if not (req_lib or req_model or terms):
        return []

    req_archs = set()
    known_archs = set()
    if req_model:
        for case in index['cases']:
            for cfg in case.get('configurations', []):
                arch = _key(cfg.get('model_architecture') or '')
                if arch and arch != 'unclassified':
                    known_archs.add(arch)
                    if req_model in (cfg.get('keys', {}).get('model') or ()):
                        req_archs.add(arch)
        if not req_archs:
            for arch in known_archs:
                if re.search(r'(?<![a-z0-9])' + re.escape(arch) + r'(?![a-z0-9])', req_model):
                    req_archs.add(arch)

    raw_items = []
    for case in sorted(index['cases'], key=lambda c: c['id']):
        if case['category'] == 'workflow-benchmark' and not include_workflows:
            continue
        term_match = (not terms) or all(term in case['search_text'] for term in terms)
        if terms and not term_match and not (req_lib or req_model):
            continue
        configs = case.get('configurations') or []
        issues = [i for i in (case.get('issues') or []) if i.get('classification') == 'confirmed-defect']
        solutions = case.get('solutions') or []
        if not issues and not any(s.get('solution_type') in ('patch', 'upgrade') for s in solutions):
            continue

        case_model_keys = set()
        case_archs = set()
        case_models = []
        case_tasks = set()
        case_hw_keys = set()
        case_hw_labels = []
        case_fw_keys = set()
        for cfg in configs:
            case_model_keys.update(cfg.get('keys', {}).get('model') or ())
            arch = _key(cfg.get('model_architecture') or '')
            if arch and arch != 'unclassified':
                case_archs.add(arch)
            if cfg.get('model') and cfg['model'] not in case_models:
                case_models.append(cfg['model'])
            case_tasks.update(cfg.get('tasks') or ())
            case_hw_keys.update(cfg.get('keys', {}).get('hardware') or ())
            for p in (cfg.get('platforms') or ()):
                if p not in case_hw_labels:
                    case_hw_labels.append(p)
            case_fw_keys.update(cfg.get('keys', {}).get('library') or ())

        exact_model_match = bool(req_model) and (req_model in case_model_keys)
        arch_match = bool(req_archs) and bool(req_archs.intersection(case_archs))
        model_match = exact_model_match or arch_match
        task_match = (not req_task) or (req_task in case_tasks)
        hw_match = bool(req_hw) and (req_hw in case_hw_keys)
        case_hw_families = {fam for p in (case_hw_labels or list(case_hw_keys)) if (fam := _hardware_family(p, index))}
        latest = _latest_date(case)

        entries = []
        if issues:
            for issue in issues:
                linked_sols = [s for s in solutions if issue['id'] in (s.get('issue_ids') or ())]
                if not linked_sols and len(issues) == 1:
                    linked_sols = list(solutions)
                entries.append((issue, linked_sols))
        else:
            for sol in solutions:
                if sol.get('solution_type') in ('patch', 'upgrade'):
                    entries.append((None, [sol]))

        for issue, linked_sols in entries:
            target_lib_keys = set()
            target_lib_labels = []
            for sol in linked_sols:
                tlib = (sol.get('target') or {}).get('library')
                if tlib:
                    ck = _canonical_lib_key(tlib, index)
                    if ck:
                        target_lib_keys.add(ck)
                    if tlib not in target_lib_labels:
                        target_lib_labels.append(tlib)
            effective_lib_keys = target_lib_keys or case_fw_keys
            lib_match = bool(req_lib) and (req_lib in effective_lib_keys)
            upstream_lib_match = (not lib_match) and bool(upstream_lib_keys) and bool(upstream_lib_keys.intersection(effective_lib_keys))
            taxonomy = _extract_taxonomy(issue, linked_sols)
            entry_hw_fams = _entry_hw_families(configs, issue, target_lib_keys, index, case_hw_families)
            same_hw_family_confirmed = bool(req_hw_family and entry_hw_fams and req_hw_family in entry_hw_fams)
            cross_hw_family = bool(req_hw_family and entry_hw_fams and req_hw_family not in entry_hw_fams)

            # Prevent negative transfer: never surface hardware-specific (RC6 / hw_divergence_specific)
            # defects across different accelerator families (or via upstream lineage without confirmed same-family evidence).
            if _is_hw_specific_defect(taxonomy):
                if cross_hw_family:
                    continue
                if upstream_lib_match and not same_hw_family_confirmed:
                    continue

            if lib_match and model_match:
                tier, match_scope = 0, 'library+model'
            elif lib_match:
                tier, match_scope = 1, 'library'
            elif upstream_lib_match and model_match:
                tier, match_scope = 2, 'upstream_library+model'
            elif upstream_lib_match:
                tier, match_scope = 3, 'upstream_library'
            elif model_match and task_match:
                tier, match_scope = 4, 'model_family'
            elif not (req_lib or req_model) and terms:
                tier, match_scope = 5, 'keyword'
            else:
                continue

            title = (issue.get('title') if issue else linked_sols[0].get('title')) or case['title']
            issue_id = issue['id'] if issue else linked_sols[0]['id']
            cdec = (issue.get('contribution_decision') if issue else None) or {}
            prs = _match_upstream_prs(
                case['id'], title, effective_lib_keys, cdec, linked_sols, upstream_by_case, index,
                case_issue_count=len(entries),
            )

            differing = []
            if req_hw and not hw_match:
                differing.append('hardware')
            if req_model and not exact_model_match:
                differing.append('model')
            if req_lib and not lib_match:
                differing.append('library')
            if req_task and not task_match:
                differing.append('task')

            compact_sols = []
            has_verified = False
            for sol in linked_sols:
                if sol.get('verification_summary') or sol.get('verification_ids') or sol.get('solution_type') == 'upgrade':
                    has_verified = True
                compact_sols.append(dict(
                    id=sol['id'],
                    title=sol.get('title'),
                    solution_type=sol.get('solution_type'),
                    target=deepcopy(sol.get('target')),
                    change=sol.get('change') or sol.get('summary'),
                    upstream_status=deepcopy(sol.get('upstream_status')),
                ))

            rank = (
                0 if term_match else 1,
                tier,
                0 if task_match else 1,
                0 if prs else 1,
                0 if issue else 1,
                0 if has_verified else 1 if compact_sols else 2,
                0 if hw_match else 1,
                -latest,
                case['id'],
                issue_id,
            )
            item = dict(
                case_id=case['id'],
                issue_id=issue_id,
                title=title,
                classification=issue.get('classification') if issue else 'confirmed-defect',
                match_scope=match_scope,
                differing_fields=differing,
                target_libraries=target_lib_labels or sorted(effective_lib_keys),
                models=list(case_models[:4]),
                hardware_tested=list(case_hw_labels[:6]),
                tasks=sorted(case_tasks),
                trigger=issue.get('trigger') if issue else None,
                observed=issue.get('observed') if issue else None,
                solutions=compact_sols,
                upstream_prs=prs,
                supporting_case_ids=[case['id']],
                supporting_case_count=1,
                guidance=(
                    'Known upstream isomorphic defect with an upstream PR on the analogous library; verify whether '
                    'it reproduces on this downstream target hardware (a downstream port may still be required) and '
                    'rule out immediately if divergence is hardware-specific (RC6).'
                    if (upstream_lib_match and prs) else
                    'Known defect already tracked by an upstream PR; verify whether it reproduces on your target '
                    'hardware (valuable cross-hardware supporting evidence) and record with '
                    'decision=record_only + reason=existing_upstream_pr instead of drafting a duplicate PR.'
                    if prs else
                    'Known upstream isomorphic defect from analogous library; verify whether it reproduces on '
                    'this target hardware before reusing its fix, and rule out immediately if divergence is '
                    'hardware-specific (RC6).'
                    if upstream_lib_match else
                    'Known cross-hardware/cross-model defect; check whether it reproduces on your target hardware '
                    'and reuse or validate its recorded fix before bisecting from scratch.'
                ),
            )
            if taxonomy is not None:
                item['taxonomy'] = deepcopy(taxonomy)
            if upstream_lib_match:
                item['upstream_lineage'] = True
            if terms and not term_match:
                item['query_fallback'] = True
            dedup_key = ('pr', prs[0]['url'].lower()) if len(prs) == 1 else ('title', tuple(sorted(effective_lib_keys)), _key(title))
            raw_items.append((rank, dedup_key, item))

    raw_items.sort(key=lambda row: row[0])
    merged = {}
    ordered_keys = []
    for _, dedup_key, item in raw_items:
        existing = merged.get(dedup_key)
        if existing is None:
            merged[dedup_key] = item
            ordered_keys.append(dedup_key)
        else:
            if item['case_id'] not in existing['supporting_case_ids']:
                existing['supporting_case_count'] += 1
                if len(existing['supporting_case_ids']) < 6:
                    existing['supporting_case_ids'].append(item['case_id'])
            for hw in item['hardware_tested']:
                if hw not in existing['hardware_tested'] and len(existing['hardware_tested']) < 8:
                    existing['hardware_tested'].append(hw)
            for model in item['models']:
                if model not in existing['models'] and len(existing['models']) < 6:
                    existing['models'].append(model)
            existing_pr_urls = {p['url'].lower() for p in existing['upstream_prs']}
            for pr in item['upstream_prs']:
                if pr['url'].lower() not in existing_pr_urls:
                    existing['upstream_prs'].append(pr)
                    existing_pr_urls.add(pr['url'].lower())
            if 'taxonomy' not in existing and 'taxonomy' in item:
                existing['taxonomy'] = deepcopy(item['taxonomy'])
    return [merged[k] for k in ordered_keys[:defect_limit]]


def search(index, request, *, limit=20, offset=0, related_limit=0, defect_limit=10,
           include_workflows=False, allow_alternatives=False, upstream_by_case=None,
           include_upstream_lineage=True):
    """Return bounded configuration retrieval; scientific recommendation support is index-owned."""
    _valid_index(index)
    for value, lower, upper, name in ((limit, 1, 100, 'limit'), (offset, 0, 100000, 'offset'),
                                       (related_limit, 0, 20, 'related_limit'),
                                       (defect_limit, 0, 30, 'defect_limit')):
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError(f'{name} must be an integer between {lower} and {upper}')
    normalized = normalize_request(request, index)
    if (type(include_workflows) is not bool or type(allow_alternatives) is not bool or
            type(include_upstream_lineage) is not bool):
        raise ValueError('Workflow/alternative/upstream-lineage options must be booleans')
    missing = [f for f in CORE if not normalized[f]]
    terms = _key(normalized['query']).split()
    matches, related, choices, alternatives, gaps = [], [], [], [], set()
    configuration_count = 0
    for case in sorted(index['cases'], key=lambda c: c['id']):
        if case['category'] == 'workflow-benchmark' and not include_workflows:
            continue
        exact = [c for c in case['configurations'] if not _differences(c, normalized)]
        if exact:
            configuration_count += 1
        if not all(term in case['search_text'] for term in terms):
            continue
        if exact:
            matches.append(_case_result(case, exact))
            gaps.update(g for c in exact for g in c['recommendation_gaps'])
        if not exact and related_limit:
            ranked = [(len(diff), c['id'], diff, c) for c in case['configurations']
                      if (diff := _differences(c, normalized))]
            ranked.sort(key=lambda row: row[:2])
            if (ranked and len(ranked[0][2]) < sum(bool(normalized[f]) for f in FIELDS) and
                    sum(f in ranked[0][2] for f in CORE) <= 1):
                diff, config = ranked[0][2:]
                # A related case differs in one field, so list all of its issues as checks to reproduce.
                related.append((_related_rank(diff, case), _case_result(case, [config], diff, all_issues=True)))
        if missing or case['category'] == 'workflow-benchmark':
            continue
        for config in case['configurations']:
            if _differences(config, normalized, ignore_version=True):
                continue
            model_key = _key(normalized['model'])
            if model_key not in config['keys'].get('model_identity', [_key(config['model'])]):
                if config['recommendations']:
                    gaps.add('specific-model-required-for-recommendation')
                continue
            for support in config['recommendations']:
                if support.get('library_keys') and _key(normalized['library']) not in support['library_keys']:
                    continue
                option = dict(case_id=case['id'], configuration=_configuration(config),
                              **{k: deepcopy(v) for k, v in support.items() if k != 'library_keys'})
                option['differences'] = _differences(config, normalized)
                option['version_match'] = 'alternative' if 'version' in option['differences'] else 'exact'
                (alternatives if option['differences'] else choices).append(option)
    def order(option):
        config = option['configuration']
        return (0 if option.get('candidate_id') else 1, -(int(config['date'].replace('-', '')) if config.get('date') else 0),
                config['record']['id'], config['id'], option.get('candidate_id') or '', option['case_id'])
    def distinct(options):
        found = {}
        for option in sorted(options, key=order):
            found.setdefault((option['configuration']['id'], option.get('candidate_id')), option)
        return list(found.values())
    choices, alternatives = distinct(choices), distinct(alternatives)
    recommendations = choices or (alternatives if allow_alternatives else [])
    if missing:
        gaps.add('missing-required-input')
    elif not configuration_count:
        gaps.add('no-matching-configuration')
    elif not recommendations:
        gaps.add('insufficient-recommendation-evidence')
    status = ('needs-input' if missing else 'matched' if matches else 'no-keyword-match' if configuration_count
              else 'related-only' if related else 'no-records')
    matches.sort(key=_match_rank)
    known_defects = _collect_known_defects(
        index, normalized, terms, defect_limit=defect_limit,
        include_workflows=include_workflows, upstream_by_case=upstream_by_case,
        include_upstream_lineage=include_upstream_lineage,
    )
    return dict(kind='community-search', schema_version=1, normalized_request=normalized, missing_input=missing, status=status,
                snapshot=dict(sources=deepcopy(index['sources']), policy_version=index['policy_version'],
                              observation_date=index['observation_date']),
                configuration_case_count=configuration_count, total=len(matches), offset=offset, limit=limit,
                matches=matches[offset:offset + limit],
                related=[] if matches else [row[1] for row in sorted(related, key=lambda r: r[0])[:related_limit]],
                known_defects=known_defects,
                recommendation_status='available' if recommendations else 'needs-input' if missing else 'insufficient-evidence',
                recommendation=recommendations[0] if recommendations else None,
                recommendations=recommendations[:10], alternatives=alternatives[:10],
                recommendation_gaps=[] if recommendations else sorted(gaps))


def validate_search_receipt(document):
    """Validate a saved community-search receipt from either MCP search_community or CLI community_search."""
    if isinstance(document, dict) and 'kind' not in document:
        for wrapper in ('structuredContent', 'structured_content'):
            if isinstance(document.get(wrapper), dict):
                document = document[wrapper]
                break
    if not isinstance(document, dict):
        raise ValueError('community search receipt must be a JSON object')
    if document.get('kind') != 'community-search' or type(document.get('schema_version')) is not int or document['schema_version'] != 1:
        raise ValueError('community search receipt requires kind="community-search" and schema_version=1')
    if document.get('status') not in STATUSES:
        raise ValueError('community search receipt has invalid status')
    if not isinstance(document.get('normalized_request'), dict):
        raise ValueError('community search receipt missing normalized_request')
    for key in ('matches', 'related'):
        if not isinstance(document.get(key), list):
            raise ValueError(f'community search receipt missing {key} list')
    snapshot = document.get('snapshot')
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('sources'), list) or type(snapshot.get('policy_version')) is not int:
        raise ValueError('community search receipt missing valid snapshot metadata')
    retrieval = document.get('retrieval')
    if not isinstance(retrieval, dict):
        raise ValueError('community search receipt missing retrieval identity')
    digest = retrieval.get('index_sha256')
    if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
        raise ValueError('community search receipt requires retrieval.index_sha256')
    size = retrieval.get('bytes')
    if type(size) is not int or size <= 0:
        raise ValueError('community search receipt requires positive retrieval.bytes')
    transport = retrieval.get('transport')
    if transport not in TRANSPORTS:
        raise ValueError('community search receipt requires retrieval.transport in ' + '|'.join(TRANSPORTS))
    if transport in ('local_file', 'https') and (not isinstance(retrieval.get('source'), str) or not retrieval['source'].strip()):
        raise ValueError('local/https community search receipt requires retrieval.source')
    return document


def _decode(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key)
            result[key] = value
        return result
    def invalid(value):
        raise ValueError('Non-finite JSON value: ' + value)
    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            invalid(value)
        return number
    return json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=invalid, parse_float=finite)


def load_index(source, expected_sha256=None):
    """Read bounded metadata from a local file or an explicit HTTPS endpoint; return digest receipt."""
    source = str(source)
    url = urlsplit(source)
    if url.scheme in ('http', 'https'):
        if url.scheme != 'https' and url.hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('Remote metadata requires HTTPS')
        with urlopen(source, timeout=20) as response:
            final = urlsplit(response.geturl())
            if final.scheme != 'https' and final.hostname not in ('127.0.0.1', 'localhost', '::1'):
                raise ValueError('Metadata redirected to an unsupported endpoint')
            raw = response.read(MAX_BYTES + 1)
    elif url.scheme:
        raise ValueError('Unsupported metadata URL scheme')
    else:
        with Path(source).open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('Community index exceeds 16 MiB metadata limit')
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and expected_sha256 != digest:
        raise ValueError('Community index SHA-256 mismatch')
    index = _decode(raw)
    _valid_index(index)
    transport = 'https' if url.scheme in ('http', 'https') else 'local_file'
    return index, dict(index_sha256=digest, bytes=len(raw), source=source, transport=transport)


def main():
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:')[0])
    parser.add_argument('--index', required=True, help='metadata JSON file or explicit HTTPS URL')
    parser.add_argument('--sha256', help='expected SHA-256 of the metadata index')
    parser.add_argument('--request', type=Path, help='request JSON; cannot be combined with demand flags')
    for field in (*FIELDS, 'query'):
        parser.add_argument('--' + field.replace('_', '-'))
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--related-limit', type=int, default=5,
                        help='maximum related cases (one differing field) when no exact match exists (0-20; default 5)')
    parser.add_argument('--defect-limit', type=int, default=10,
                        help='maximum cross-hardware/cross-model known defects to return (0-30; default 10)')
    parser.add_argument('--include-workflows', action='store_true')
    parser.add_argument('--allow-alternatives', action='store_true')
    parser.add_argument('--no-upstream-lineage', action='store_true',
                        help='disable cross-hardware upstream library lineage recall in known_defects (for ablations)')
    parser.add_argument('--output', type=Path, help='new output file; existing paths are rejected')
    args = parser.parse_args()
    try:
        request = {f: getattr(args, f) for f in (*FIELDS, 'query') if getattr(args, f) is not None}
        if args.request:
            if request:
                raise ValueError('--request cannot be combined with demand flags')
            request = _decode(args.request.read_bytes())
        index, receipt = load_index(args.index, args.sha256)
        result = search(index, request, limit=args.limit, offset=args.offset, related_limit=args.related_limit,
                        defect_limit=args.defect_limit,
                        include_workflows=args.include_workflows, allow_alternatives=args.allow_alternatives,
                        include_upstream_lineage=not args.no_upstream_lineage)
        result['retrieval'] = receipt
        text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
        if args.output:
            with args.output.open('x', encoding='utf-8') as stream:
                stream.write(text)
            rec = result.get('recommendation')
            print(json.dumps(dict(
                status=result.get('status'),
                output=str(args.output.resolve()),
                total_matches=result.get('total_matches', len(result.get('matches', []))),
                related_count=len(result.get('related', [])),
                known_defects_count=len(result.get('known_defects', [])),
                has_recommendation=bool(rec),
            ), ensure_ascii=False))
        else:
            print(text, end='')
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
