"""Commit-pinned, authenticated preflight gate binding template, receipt, sync, hygiene and evidence."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import tempfile

from tools.pr_draft import (
    _normalize_attribution,
    inspect_repo as inspect_pr_templates,
    render_pr_footer,
)

from . import (
    CATEGORIES,
    DEFAULT_DIFF_LIMITS,
    POLICY_VERSION,
    atomic_write_json,
    canonical_sha256,
    diff_sha256,
    git_run,
    inspect_diff_tree,
    list_tree_entries,
    load_evidence,
    materialize_commit,
    read_blob,
    resolve_commit,
    sign_digest,
)
from .repo_sync import detect_collisions
from .verify_patch import (
    scan_antihack_repo,
    check_evidence,
    validate_hardware_evidence,
    verify_receipt,
)

__all__ = [
    'PREFLIGHT_SCHEMA_VERSION',
    'render_pr_body',
    'render_gitcode_pr_body',
    'run_preflight',
]

PREFLIGHT_SCHEMA_VERSION = 4
SUPPORTED_SUBMIT_HOSTS = frozenset({'gitcode.com'})

LICENSE_HEADER_RE = re.compile(
    r'(?:CANN\s+Open\s+Software\s+License|Apache\s+License,\s+Version\s+2\.0|Copyright\s*\(c\)\s*Huawei)',
    re.IGNORECASE,
)
PRAGMA_ONCE_RE = re.compile(r'^\s*#\s*pragma\s+once\b', re.MULTILINE)
MD_LINK_RE = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')
CPP_EXTS = frozenset({'.c', '.cc', '.cpp', '.cxx', '.h', '.hh', '.hpp', '.hxx', '.cu', '.cuh'})
HEADER_EXTS = frozenset({'.h', '.hh', '.hpp', '.hxx', '.cuh'})
QUANT_NUMBER_RE = re.compile(
    r'(?:rmse|max[_\s-]*err|rel[_\s-]*err|abs[_\s-]*err|ulp|diff|error|误差|精度)[^0-9\n]{0,30}[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?'
    r'|[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?[^0-9\n]{0,20}(?:rmse|max[_\s-]*err|rel[_\s-]*err|ulp|error|误差|%|x\b)',
    re.IGNORECASE,
)

TYPE_LABEL_MAP = {
    'C1': 'bug',
    'C2': 'bug',
    'C3': 'bug',
    'C4': 'bug',
    'C5': 'bug',
    'C6': 'test',
    'C7': 'enhancement',
    'C8': 'documentation',
    'C9': 'performance',
}

# Mapping from canonical section keys to official template heading aliases.
HEADING_ALIASES = {
    '描述': ('description', 'summary', 'background', '描述', '改动描述'),
    '关联的Issue': ('issue', 'related_issue', 'linked_issue', '关联的Issue', '关联Issue'),
    '测试': ('testing', 'tests', 'verification', 'test_plan', '测试', '验证'),
    '文档更新': ('docs', 'documentation', '文档更新', '文档'),
    '类型标签': ('type_label', 'label', 'category_label', '类型标签'),
}
NO_ISSUE_PLACEHOLDER_RE = re.compile(
    r'^(?:无(?:关联的?\s*issue)?|暂无(?:关联的?\s*issue)?|没有(?:关联的?\s*issue)?|no\s+issue|none|n/?a|null|tbd|[-—–.]+)\s*[。.]*$',
    re.IGNORECASE,
)


def _extract_section_value(sections, heading, *, category, issue_number):
    """Resolve content for an official template heading strictly from sections (no silent fabrication)."""
    h_low = heading.strip().lower()
    for canonical, aliases in HEADING_ALIASES.items():
        if h_low == canonical.lower() or h_low in {a.lower() for a in aliases}:
            for key in (canonical, *aliases):
                if isinstance(sections.get(key), str) and sections[key].strip():
                    val = str(sections[key]).strip()
                    if canonical == '关联的Issue' and issue_number:
                        clean_num = str(issue_number).lstrip('#').strip()
                        if not re.search(rf'#{re.escape(clean_num)}(?!\d)', val):
                            return f'Fixes #{clean_num}'
                    return val
            if canonical == '关联的Issue':
                return f'Fixes #{str(issue_number).lstrip("#").strip()}' if issue_number else 'Tracking issue will be linked on submission.'
            if canonical == '类型标签':
                return f'`{TYPE_LABEL_MAP.get(category, "bug")}`'
    return sections[heading].strip() if isinstance(sections.get(heading), str) else ''


def render_pr_body(
    sections,
    *,
    category,
    issue_number=None,
    template_headings=None,
    template_raw_text=None,
    provenance_note=None,
    include_footer=True,
    attribution=None,
):
    """Render PR body strictly matching the target repository's official template headings."""
    sections = dict(sections or {})
    headings = list(template_headings or [])
    missing_headings = []

    if not headings:
        # Only fall back to default Chinese ops-blas structure when caller had no discovered headings.
        headings = ['描述', '关联的Issue', '测试', '文档更新', '类型标签']

    parts = []
    for h in headings:
        val = _extract_section_value(sections, h, category=category, issue_number=issue_number)
        if not val:
            missing_headings.append(h)
        parts.append(f'## {h}\n{val}')

    # Preserve official checklist lines from the raw template if present and not already included.
    if template_raw_text:
        checklist_lines = [
            ln.strip() for ln in template_raw_text.splitlines()
            if re.match(r'^-\s*\[[ xX]\]\s+\S+', ln.strip())
        ]
        if checklist_lines:
            joined = '\n'.join(parts)
            missing_checks = [cl for cl in checklist_lines if cl[6:].strip() not in joined]
            if missing_checks:
                parts.append('## Checklist\n' + '\n'.join(missing_checks))

    if include_footer:
        normalized_attr = _normalize_attribution(attribution)
        footer = render_pr_footer(normalized_attr, escape_markdown=True)
        footer_line = footer.splitlines()[-1]
        rendered_so_far = '\n\n'.join(parts)
        if (
            footer_line not in rendered_so_far
            and 'Diagnosed and verified with [NumericBridge](' not in rendered_so_far
        ):
            parts.append(footer)

    if provenance_note:
        parts.append(f'<!-- {provenance_note} -->')

    return '\n\n'.join(parts).strip() + '\n', missing_headings


def render_gitcode_pr_body(sections, *, category, issue_number=None, template_headings=None):
    """Backward-compatible wrapper returning rendered PR body string."""
    body, _ = render_pr_body(
        sections, category=category, issue_number=issue_number, template_headings=template_headings
    )
    return body


def _resolve_git_relative_target(source_rel, href):
    clean = href.split('#', 1)[0].split('?', 1)[0].strip()
    if not clean:
        return None
    if clean.startswith('/'):
        norm = posixpath.normpath(clean.lstrip('/'))
    else:
        norm = posixpath.normpath(posixpath.join(posixpath.dirname(source_rel), clean))
    if norm in ('.', '..') or norm.startswith('../'):
        return '__ESCAPES_REPO__'
    return norm


def _check_static_hygiene(repo, head_sha, diff_entries, *, check_license=True, run_clang_format=True):
    """Commit-pinned hygiene checks using exact Git blobs and ls-tree/cat-file materialization."""
    blockers = []
    warnings = []
    head_tree = list_tree_entries(repo, head_sha)

    cpp_targets = []
    for entry in diff_entries:
        if entry['status'] == 'D' or entry['is_binary'] or entry['is_symlink'] or entry['is_submodule']:
            continue
        path = entry['new_path']
        if not path:
            continue
        blob = read_blob(repo, entry['new_oid'])
        text = blob.decode('utf-8', 'replace')
        ext = Path(path).suffix.lower()

        # 1. License header check on newly added source/header/script files.
        if check_license and entry['status'] == 'A' and ext in (CPP_EXTS | {'.py', '.sh', '.cmake'}):
            head_chunk = '\n'.join(text.splitlines()[:25])
            if not LICENSE_HEADER_RE.search(head_chunk):
                blockers.append({
                    'code': 'MISSING_LICENSE_HEADER',
                    'file': path,
                    'message': f'Newly added file {path} lacks CANN/Apache v2.0 license header.',
                })

        # 2. #pragma once check on newly added or modified C/C++ headers.
        if ext in HEADER_EXTS:
            if not PRAGMA_ONCE_RE.search(text):
                blockers.append({
                    'code': 'MISSING_PRAGMA_ONCE',
                    'file': path,
                    'message': f'Header {path} is missing #pragma once.',
                })

        # 3. Markdown local link validity checked strictly inside head_sha Git tree.
        if ext == '.md':
            for m in MD_LINK_RE.finditer(text):
                href = m.group(1).strip()
                if not href or href.startswith(('http://', 'https://', 'mailto:', '#')):
                    continue
                target = _resolve_git_relative_target(path, href)
                if target is None:
                    continue
                if target == '__ESCAPES_REPO__':
                    blockers.append({
                        'code': 'MD_LINK_ESCAPES_REPO',
                        'file': path,
                        'message': f'Markdown link {href!r} in {path} escapes repository root.',
                    })
                    continue
                exists_in_tree = (
                    target in head_tree
                    or any(k.startswith(target + '/') for k in head_tree)
                )
                if not exists_in_tree:
                    blockers.append({
                        'code': 'MD_BROKEN_LOCAL_LINK',
                        'file': path,
                        'message': f'Markdown link {href!r} in {path} does not exist at commit {head_sha[:12]}.',
                    })

        if ext in CPP_EXTS:
            cpp_targets.append(path)

    # 4. clang-format dry-run check inside exact materialized head_sha checkout (fail closed on missing files!).
    if run_clang_format and cpp_targets:
        cf_bin = shutil.which('clang-format')
        if not cf_bin:
            warnings.append({
                'code': 'CLANG_FORMAT_NOT_INSTALLED',
                'message': 'clang-format not found on host; format check deferred to CI CodeCheck.',
            })
        else:
            with tempfile.TemporaryDirectory(prefix='ops-pr-fmt-') as td:
                mat_dir, manifest = materialize_commit(repo, head_sha, Path(td) / 'head')
                missing = [p for p in cpp_targets if p not in manifest or not (mat_dir / p).is_file()]
                if missing:
                    blockers.append({
                        'code': 'STATIC_MATERIALIZATION_MISSING_FILE',
                        'file': missing[0],
                        'message': f'Changed C++ files missing from materialized commit {head_sha[:12]}: {missing}.',
                    })
                else:
                    cmd = [cf_bin, '--dry-run', '--Werror', *[str(mat_dir / p) for p in cpp_targets]]
                    res = subprocess.run(cmd, cwd=str(mat_dir), capture_output=True, text=True, timeout=60)
                    if res.returncode != 0:
                        blockers.append({
                            'code': 'CLANG_FORMAT_VIOLATION',
                            'file': cpp_targets[0],
                            'message': f'clang-format --dry-run --Werror failed: {res.stderr.strip()[:300]}',
                        })

    return blockers, warnings


def _validate_cross_fork_spec(repository_slug, head_branch, fork_repo):
    blockers = []
    if not head_branch or not isinstance(head_branch, str) or not head_branch.strip():
        return [{'code': 'HEAD_BRANCH_REQUIRED', 'message': 'head_branch must be explicitly bound for submission.'}]
    hb = head_branch.strip()
    has_colon = ':' in hb
    if fork_repo:
        if '/' not in fork_repo:
            blockers.append({'code': 'INVALID_FORK_REPO', 'message': f'fork_repo must be owner/repo: {fork_repo!r}'})
            return blockers
        fork_owner = fork_repo.split('/', 1)[0].strip()
        is_cross_fork = fork_repo.strip().lower() != repository_slug.strip().lower()
        if is_cross_fork:
            if not has_colon:
                blockers.append({
                    'code': 'CROSS_FORK_HEAD_FORMAT',
                    'message': f'Cross-fork PR ({fork_repo}) requires head_branch "{fork_owner}:<branch>".',
                })
            else:
                hb_owner = hb.split(':', 1)[0].strip()
                if hb_owner.lower() != fork_owner.lower():
                    blockers.append({
                        'code': 'CROSS_FORK_OWNER_MISMATCH',
                        'message': f'head_branch owner {hb_owner!r} does not match fork_repo owner {fork_owner!r}.',
                    })
    elif has_colon:
        hb_owner = hb.split(':', 1)[0].strip()
        up_owner = repository_slug.split('/', 1)[0].strip()
        if hb_owner.lower() != up_owner.lower():
            blockers.append({
                'code': 'CROSS_FORK_REQUIRES_FORK_REPO',
                'message': f'Cross-fork head_branch {hb!r} requires explicit --fork-repo (<owner>/<repo>).',
            })
    return blockers


def run_preflight(
    repo,
    *,
    base_ref,
    head_ref,
    repository_slug,
    category,
    pattern_key,
    target_module,
    title,
    sections,
    receipt,
    host='gitcode.com',
    base_branch='master',
    head_branch=None,
    fork_repo=None,
    sync_snapshot=None,
    issue_number=None,
    kernel_report=None,
    perf_evidence=None,
    max_sync_age_hours=24.0,
    offline_preview=False,
    allow_ci_config=False,
    allow_csv_prune=False,
    allow_multi_commit=False,
    allow_oversize_slice=False,
    check_license=True,
    run_clang_format=True,
    cla_confirmed=False,
    verifier_key=None,
    expires_in_hours=6.0,
):
    """Run all pre-submission checks and bind an authenticated submission_intent for pr_lifecycle."""
    repo = Path(repo).resolve()
    blockers = []
    warnings = []
    skipped_checks = []

    if category not in CATEGORIES:
        raise ValueError(f'Unknown category: {category!r}')

    if host not in SUPPORTED_SUBMIT_HOSTS:
        msg = f'Host {host!r} is not supported for live AtomGit submission (supported: {sorted(SUPPORTED_SUBMIT_HOSTS)}).'
        if offline_preview:
            warnings.append({'code': 'UNSUPPORTED_SUBMIT_HOST', 'message': msg})
        else:
            blockers.append({'code': 'UNSUPPORTED_SUBMIT_HOST', 'message': msg})

    base_sha = resolve_commit(repo, base_ref)
    head_sha = resolve_commit(repo, head_ref)
    d_sha = diff_sha256(repo, base_sha, head_sha)
    diff_entries = inspect_diff_tree(repo, base_sha, head_sha)
    changed_files = list(dict.fromkeys(p for e in diff_entries for p in (e['old_path'], e['new_path']) if p))
    total_changed = sum(e['added_lines'] + e['removed_lines'] for e in diff_entries)

    # 1. Working tree must be clean
    dirty = git_run(repo, 'status', '--porcelain').stdout.strip()
    if dirty:
        blockers.append({'code': 'DIRTY_WORKING_TREE', 'message': 'Target repository working tree has uncommitted changes.'})

    # 2. Single-commit discipline (unless allow_multi_commit)
    commit_count = int(git_run(repo, 'rev-list', '--count', f'{base_sha}..{head_sha}').stdout.strip() or '0')
    if commit_count == 0:
        blockers.append({'code': 'NO_COMMITS_AHEAD', 'message': f'{head_ref} has 0 commits ahead of {base_ref}.'})
    elif commit_count > 1 and not allow_multi_commit:
        blockers.append({'code': 'MULTI_COMMIT_BRANCH', 'message': f'Branch has {commit_count} commits; squash to 1 commit or pass --allow-multi-commit.'})

    # 3. Category diff size budget (C7 hard cap at 1,500 unless explicitly overridden; soft warning for others)
    soft_limit = DEFAULT_DIFF_LIMITS[category]
    if total_changed > soft_limit:
        if category == 'C7' and not allow_oversize_slice:
            blockers.append({
                'code': 'C7_SLICE_EXCEEDS_BUDGET',
                'message': f'C7 slice modifies {total_changed} lines (> {soft_limit} cap); split into smaller dtype/arch slices.',
            })
        else:
            warnings.append({
                'code': 'DIFF_EXCEEDS_SOFT_LIMIT',
                'message': f'Diff changes {total_changed} lines (soft limit for {category} is {soft_limit}).',
            })

    # 4. Cross-fork & branch identity binding
    if head_branch:
        blockers.extend(_validate_cross_fork_spec(repository_slug, head_branch, fork_repo))
    elif not offline_preview:
        blockers.append({'code': 'HEAD_BRANCH_REQUIRED', 'message': '--head-branch is required for submit-eligible preflight.'})

    # 5. Official repository template inspection & strict rendering
    repo_info = inspect_pr_templates(repo, ref=base_sha, repository=f'{host}/{repository_slug}')
    official_headings = repo_info.get('template_headings') or []
    raw_template = None
    if repo_info.get('pr_templates'):
        tpl_path = repo_info['pr_templates'][0]
        try:
            raw_template = git_run(repo, 'show', f'{base_sha}:{tpl_path}').stdout
        except ValueError:
            raw_template = None

    if repo_info.get('requires_cla') and not cla_confirmed:
        if offline_preview:
            warnings.append({'code': 'CLA_NOT_CONFIRMED', 'message': 'Repository requires CLA; pass --cla-confirmed before submission.'})
        else:
            blockers.append({'code': 'CLA_NOT_CONFIRMED', 'message': 'Repository requires CLA (cann-cla/yes); confirm with --cla-confirmed.'})

    if repo_info.get('requires_issue_link') and not issue_number:
        explicit_issue_val = ''
        for key in ('关联的Issue', *HEADING_ALIASES['关联的Issue']):
            if isinstance(sections.get(key), str) and sections[key].strip():
                explicit_issue_val = sections[key].strip()
                break
        if explicit_issue_val and NO_ISSUE_PLACEHOLDER_RE.match(explicit_issue_val):
            msg = (
                'Repository requires a linked Issue; replace placeholder '
                f'{explicit_issue_val!r} with a real --issue-number or omit it so submission creates a tracking Issue.'
            )
            if offline_preview:
                warnings.append({'code': 'MISSING_REQUIRED_ISSUE_LINK', 'message': msg})
            else:
                blockers.append({'code': 'MISSING_REQUIRED_ISSUE_LINK', 'message': msg})

    rendered_pr_body, missing_headings = render_pr_body(
        sections,
        category=category,
        issue_number=issue_number,
        template_headings=official_headings,
        template_raw_text=raw_template,
        provenance_note='standalone-ops-pr: direct operator-library workflow',
    )
    if missing_headings:
        blockers.append({
            'code': 'MISSING_OFFICIAL_TEMPLATE_SECTIONS',
            'message': f'Missing required sections for official template headings: {missing_headings}.',
        })

    # Construct Issue body (respecting Issue linkage and public-payload sanitization).
    issue_title = str(sections.get('issue_title') or title).strip()
    issue_body = str(sections.get('issue_body') or sections.get('description') or sections.get('描述') or '').strip()
    if not issue_number and not issue_body:
        blockers.append({'code': 'ISSUE_BODY_EMPTY', 'message': 'Provide --issue-number or a non-empty issue_body/description.'})

    # 6. Receipt verification (require HMAC + OS sandbox unless offline_preview)
    key = verifier_key if verifier_key is not None else os.environ.get('OPS_PR_VERIFIER_KEY')
    rec_check = verify_receipt(
        repo, receipt,
        expected_base_sha=base_sha,
        expected_head_sha=head_sha,
        verifier_key=key,
        require_auth=not offline_preview,
        require_sandbox=not offline_preview,
    )
    if rec_check['status'] != 'ok':
        for prob in rec_check['problems']:
            blockers.append({'code': 'RECEIPT_INVALID', 'message': prob})
    if isinstance(receipt, dict) and receipt.get('category') != category:
        blockers.append({
            'code': 'RECEIPT_CATEGORY_MISMATCH',
            'message': f'Receipt category {receipt.get("category")!r} != requested category {category!r}.',
        })
    if isinstance(receipt, dict) and (
        bool(receipt.get('allow_ci_edit', False)) != bool(allow_ci_config)
        or bool(receipt.get('allow_csv_deletion', False)) != bool(allow_csv_prune)
    ):
        blockers.append({
            'code': 'RECEIPT_OVERRIDE_MISMATCH',
            'message': 'Preflight override flags (allow_ci_config/allow_csv_prune) do not match receipt overrides.',
        })

    # Check the actual public fields and independently verify the same inputs signed by the verifier.
    test_sec = _extract_section_value(sections, '测试', category=category, issue_number=issue_number)
    if category in ('C5', 'C6', 'C7', 'C9') and not QUANT_NUMBER_RE.search(test_sec):
        blockers.append({
            'code': 'MISSING_QUANTITATIVE_TEST_METRICS',
            'message': f'{category} requires concrete quantitative before/after error measurements in 测试/testing.',
        })
    pr_text = title + '\n' + rendered_pr_body
    issue_text = issue_title + '\n' + issue_body
    evidence_errors = check_evidence(category, kernel_report, perf_evidence, base_sha=base_sha, head_sha=head_sha,
                                     pr_text=pr_text, issue_text=issue_text)
    blockers.extend(dict(code=b['rule'], message=b['message']) for b in evidence_errors)
    bound_evidence = {}
    for field, payload in (('kernel_report', kernel_report), ('perf_evidence', perf_evidence)):
        digest_key = field + '_sha256'
        digest = canonical_sha256(payload) if payload is not None and not evidence_errors else None
        bound_evidence[digest_key] = digest
        if isinstance(receipt, dict) and receipt.get(digest_key) != digest:
            blockers.append(dict(code='PAH5_EVIDENCE_BINDING_MISMATCH',
                                 message=f'{digest_key} disagrees with the signed verification receipt.'))
    perf_valid = (perf_evidence is not None and not evidence_errors and rec_check['status'] == 'ok'
                  and receipt.get('perf_evidence_sha256') == bound_evidence['perf_evidence_sha256']
                  and receipt.get('kernel_report_sha256') == bound_evidence['kernel_report_sha256'])

    # 8. Unified AH1-AH6 anti-hack scan on commits + title + PR body + Issue body
    tier = receipt.get('verification_tier', 'cpu_local') if isinstance(receipt, dict) else 'cpu_local'
    hw = receipt.get('hardware_evidence') if isinstance(receipt, dict) else None
    hw_valid = isinstance(hw, dict) and not validate_hardware_evidence(hw, expected_head_sha=head_sha)
    ah = scan_antihack_repo(
        repo, base_sha, head_sha,
        category=category,
        mode=receipt.get('mode', 'red_green') if isinstance(receipt, dict) else 'red_green',
        verification_tier=tier,
        has_hardware_evidence=hw_valid,
        has_perf_evidence=perf_valid,
        allow_ci_edit=allow_ci_config,
        allow_csv_deletion=allow_csv_prune,
        pr_text=pr_text,
        issue_text=issue_text,
    )
    for b in ah['blockers']:
        blockers.append({'code': b['rule'], 'file': b.get('file'), 'message': b['message']})
    warnings.extend(ah['warnings'])

    # 9. Commit-pinned static hygiene (skipping license/clang-format forces preview-only!)
    if not check_license:
        skipped_checks.append('license_header')
    if not run_clang_format:
        skipped_checks.append('clang_format')
    hyg_blockers, hyg_warnings = _check_static_hygiene(
        repo, head_sha, diff_entries,
        check_license=check_license,
        run_clang_format=run_clang_format,
    )
    blockers.extend(hyg_blockers)
    warnings.extend(hyg_warnings)

    # 10. Live collision check (mandatory & complete with pr_files for submit_eligible)
    sync_sha256 = None
    sync_synced_at = None
    if sync_snapshot is not None and not isinstance(sync_snapshot, dict):
        blockers.append(dict(code='SYNC_SCHEMA_INVALID', message='Sync snapshot must be a JSON object.'))
    elif sync_snapshot is not None:
        col = detect_collisions(
            sync_snapshot,
            expected_repository=repository_slug,
            target_files=changed_files,
            issue_number=issue_number,
            max_age_hours=max_sync_age_hours,
            require_pr_files=not offline_preview,
        )
        if col['status'] == 'blocked':
            blockers.extend(col['blockers'])
        warnings.extend(col['warnings'])
        sync_sha256 = sync_snapshot.get('snapshot_sha256') or canonical_sha256(sync_snapshot)
        sync_synced_at = sync_snapshot.get('synced_at_utc')
    elif not offline_preview:
        blockers.append({
            'code': 'SYNC_SNAPSHOT_REQUIRED',
            'message': 'Fresh --sync snapshot (with --fetch-pr-files) is required for submit-eligible preflight.',
        })

    # 11. Verifier key required for submit eligibility
    if not key and not offline_preview:
        blockers.append({
            'code': 'VERIFIER_KEY_REQUIRED_FOR_SUBMIT',
            'message': 'OPS_PR_VERIFIER_KEY is required to sign submit-eligible preflight reports.',
        })

    if skipped_checks and not offline_preview:
        blockers.append({
            'code': 'HYGIENE_CHECKS_SKIPPED_PREVIEW_ONLY',
            'message': f'Skipped static hygiene checks {skipped_checks} are allowed only in --offline-preview.',
        })

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime('%Y-%m-%dT%H:%M:%SZ')
    exp_iso = (now_dt + timedelta(hours=max(0.25, float(expires_in_hours)))).strftime('%Y-%m-%dT%H:%M:%SZ')

    # Redact sensitive fields from saved report if AH5 triggered.
    has_ah5 = any(b.get('code') == 'AH5_SECRET_OR_PRIVATE_PATH' for b in blockers)
    safe_sections = {'redacted': '[REDACTED_BY_AH5]'} if has_ah5 else sections
    safe_pr_body = '[REDACTED_BY_AH5]\n' if has_ah5 else rendered_pr_body
    safe_issue_body = '[REDACTED_BY_AH5]' if has_ah5 else issue_body
    safe_title = '[REDACTED_BY_AH5]' if has_ah5 else title
    safe_issue_title = '[REDACTED_BY_AH5]' if has_ah5 else issue_title

    passed = (len(blockers) == 0)
    submit_eligible = bool(
        passed
        and not offline_preview
        and bool(key)
        and host in SUPPORTED_SUBMIT_HOSTS
        and bool(head_branch)
        and sync_snapshot is not None
        and not skipped_checks
        and rec_check.get('submit_eligible') is True
    )

    submission_intent = {
        'schema_version': PREFLIGHT_SCHEMA_VERSION,
        'policy_version': POLICY_VERSION,
        'preflight_at_utc': now_iso,
        'expires_at_utc': exp_iso,
        'host': host,
        'repository': repository_slug,
        'fork_repo': fork_repo,
        'base_branch': base_branch,
        'head_branch': head_branch,
        'base_sha': base_sha,
        'head_sha': head_sha,
        'diff_sha256': d_sha,
        'category': category,
        'pattern_key': pattern_key,
        'target_module': target_module,
        'issue_number': str(issue_number).lstrip('#').strip() if issue_number else None,
        'receipt_sha256': rec_check.get('receipt_sha256'),
        'receipt_hmac_sha256': receipt.get('receipt_hmac_sha256') if isinstance(receipt, dict) else None,
        'verification_mode': receipt.get('mode', 'red_green') if isinstance(receipt, dict) else 'red_green',
        'verification_tier': tier,
        'has_verified_hardware_evidence': bool(hw_valid),
        **bound_evidence,
        'template_sha256': canonical_sha256(raw_template),
        'requires_issue_link': repo_info['requires_issue_link'],
        'sync_sha256': sync_sha256,
        'sync_synced_at_utc': sync_synced_at,
        'template_headings': official_headings,
        'cla_confirmed': bool(cla_confirmed),
        'provenance_policy': 'standalone_ops_pr',
        'effective_overrides': {
            'allow_ci_config': bool(allow_ci_config),
            'allow_csv_prune': bool(allow_csv_prune),
            'allow_multi_commit': bool(allow_multi_commit),
            'allow_oversize_slice': bool(allow_oversize_slice),
        },
        'skipped_checks': skipped_checks,
        'submit_eligible': submit_eligible,
        'title': safe_title,
        'issue_title': safe_issue_title,
        'issue_body_sha256': canonical_sha256({'issue_body': safe_issue_body}),
        'pr_body_sha256': canonical_sha256({'pr_body': safe_pr_body}),
        'sections_sha256': canonical_sha256(safe_sections),
    }
    intent_sha = canonical_sha256(submission_intent)
    intent_hmac = sign_digest(intent_sha, key)

    return {
        'kind': 'ops-pr-preflight-report',
        'schema_version': PREFLIGHT_SCHEMA_VERSION,
        'policy_version': POLICY_VERSION,
        'passed': passed,
        'submit_eligible': submit_eligible,
        'authenticated': bool(intent_hmac),
        'offline_preview': bool(offline_preview),
        'blockers': blockers,
        'warnings': warnings,
        'submission_intent': submission_intent,
        'preflight_sha256': intent_sha,
        'preflight_hmac_sha256': intent_hmac,
        'changed_files': changed_files,
        'total_changed_lines': total_changed,
        'repo_template_info': {
            'platform': repo_info['platform'],
            'pr_templates': repo_info['pr_templates'],
            'template_headings': official_headings,
            'requires_cla': repo_info['requires_cla'],
            'requires_issue_link': repo_info['requires_issue_link'],
        },
        'rendered_issue_title': safe_issue_title,
        'rendered_issue_body': safe_issue_body,
        'rendered_pr_body': safe_pr_body,
        'sections': safe_sections,
        'raw_template_text': raw_template,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('--base', required=True)
    parser.add_argument('--head', default='HEAD')
    parser.add_argument('--repository-slug', default='cann/ops-blas')
    parser.add_argument('--host', default='gitcode.com', choices=('gitcode.com', 'github.com'))
    parser.add_argument('--base-branch', default='master')
    parser.add_argument('--head-branch', help='Branch to submit (e.g. fix/bug or fork_owner:fix/bug)')
    parser.add_argument('--fork-repo', help='Fork owner/repo slug for cross-fork AtomGit PRs (fork_path)')
    parser.add_argument('--category', required=True, choices=sorted(CATEGORIES))
    parser.add_argument('--pattern-key', required=True)
    parser.add_argument('--target-module', required=True)
    parser.add_argument('--title', required=True)
    parser.add_argument('--sections', required=True, type=Path)
    parser.add_argument('--receipt', required=True, type=Path)
    parser.add_argument('--kernel-report', type=Path)
    parser.add_argument('--perf-evidence', type=Path)
    parser.add_argument('--sync', type=Path)
    parser.add_argument('--issue-number')
    parser.add_argument('--max-sync-age-hours', type=float, default=24.0)
    parser.add_argument('--offline-preview', action='store_true',
                        help='Preview-only check without live sync/HMAC (always marks submit_eligible=false)')
    parser.add_argument('--allow-ci-config', action='store_true')
    parser.add_argument('--allow-csv-prune', action='store_true')
    parser.add_argument('--allow-oversize-slice', action='store_true')
    parser.add_argument('--no-license-check', action='store_true')
    parser.add_argument('--no-clang-format', action='store_true')
    parser.add_argument('--allow-multi-commit', action='store_true')
    parser.add_argument('--cla-confirmed', action='store_true', help='Confirm contributor CLA (cann-cla/yes) is signed')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)

    sections = json.loads(args.sections.read_text(encoding='utf-8'))
    receipt = json.loads(args.receipt.read_text(encoding='utf-8'))
    kernel_report = load_evidence(args.kernel_report)
    sync_snap = json.loads(args.sync.read_text(encoding='utf-8')) if args.sync else None
    report = run_preflight(
        args.repo,
        base_ref=args.base,
        head_ref=args.head,
        repository_slug=args.repository_slug,
        category=args.category,
        pattern_key=args.pattern_key,
        target_module=args.target_module,
        title=args.title,
        sections=sections,
        receipt=receipt,
        host=args.host,
        base_branch=args.base_branch,
        head_branch=args.head_branch,
        fork_repo=args.fork_repo,
        sync_snapshot=sync_snap,
        issue_number=args.issue_number,
        kernel_report=kernel_report,
        perf_evidence=load_evidence(args.perf_evidence),
        max_sync_age_hours=args.max_sync_age_hours,
        offline_preview=args.offline_preview,
        allow_ci_config=args.allow_ci_config,
        allow_csv_prune=args.allow_csv_prune,
        allow_multi_commit=args.allow_multi_commit,
        allow_oversize_slice=args.allow_oversize_slice,
        check_license=not args.no_license_check,
        run_clang_format=not args.no_clang_format,
        cla_confirmed=args.cla_confirmed,
    )
    atomic_write_json(args.output, report)
    print(json.dumps({
        'passed': report['passed'],
        'submit_eligible': report['submit_eligible'],
        'authenticated': report['authenticated'],
        'preflight_sha256': report['preflight_sha256'],
        'blockers_count': len(report['blockers']),
        'warnings_count': len(report['warnings']),
        'output': str(args.output),
    }, ensure_ascii=False))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
