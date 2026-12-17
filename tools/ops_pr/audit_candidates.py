"""Static candidate auditor producing labeled hypotheses with strict containment and honest collision status."""

import argparse
import json
import os
from pathlib import Path
import posixpath
import re

from . import atomic_write_json, utc_now_iso
from .repo_sync import detect_collisions, validate_sync_snapshot

__all__ = ['audit_repo']

MD_LINK_RE = re.compile(r'\[[^\]]*\]\(([^)\s]+)\)')


def _safe_resolve_inside(repo_root, path):
    """Ensure path and every intermediate component inside repo_root is non-symlink and contained."""
    repo_real = repo_root.resolve()
    if repo_root.is_symlink():
        raise ValueError(f'Repository root must not be a symlink: {repo_root}')
    try:
        rel = path.relative_to(repo_root)
    except ValueError:
        return None
    cur = repo_root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return None
    resolved = path.resolve()
    if not resolved.is_relative_to(repo_real):
        return None
    return resolved


def _read_text_safe(repo_root, path, inaccessible):
    resolved = _safe_resolve_inside(repo_root, path)
    if resolved is None or not resolved.is_file():
        inaccessible.append(str(path))
        return None
    try:
        return resolved.read_text(encoding='utf-8', errors='replace')
    except OSError:
        inaccessible.append(str(path))
        return None


def _iter_safe_files(repo_root, rel_dir, suffixes, inaccessible):
    """Containment-aware non-symlink directory walker."""
    start = repo_root / rel_dir if rel_dir else repo_root
    if not start.exists() or start.is_symlink():
        return
    if _safe_resolve_inside(repo_root, start) is None:
        return
    for root, dirs, files in os.walk(start, followlinks=False):
        root_p = Path(root)
        # Prune symlinked directories and .git
        kept = []
        for d in sorted(dirs):
            if d == '.git':
                continue
            dp = root_p / d
            if dp.is_symlink():
                inaccessible.append(str(dp.relative_to(repo_root)))
                continue
            kept.append(d)
        dirs[:] = kept
        for fname in sorted(files):
            fp = root_p / fname
            if fp.is_symlink():
                inaccessible.append(str(fp.relative_to(repo_root)))
                continue
            if suffixes and fp.suffix.lower() not in suffixes:
                continue
            if _safe_resolve_inside(repo_root, fp) is not None:
                yield fp


def _module_slug(rel_path):
    parts = Path(rel_path).parts
    if len(parts) >= 2:
        return f'{parts[0]}/{parts[1]}'
    return parts[0] if parts else 'root'


def _emit(out, counts, max_per_rule, rule_key, finding):
    if counts.get(rule_key, 0) >= max_per_rule:
        return
    counts[rule_key] = counts.get(rule_key, 0) + 1
    finding['confidence'] = 'hypothesis'
    finding['requires_manual_verification'] = True
    out.append(finding)


def _scan_c1_scripts(repo, out, counts, max_per_rule, inaccessible):
    candidates = []
    for root_script in ('build.sh', 'install_deps.sh', 'CMakeLists.txt'):
        p = repo / root_script
        if p.exists() and not p.is_symlink():
            candidates.append(p)
    candidates.extend(_iter_safe_files(repo, 'scripts', {'.sh', '.py'}, inaccessible))
    candidates.extend(_iter_safe_files(repo, 'cmake', {'.cmake'}, inaccessible))

    for fp in candidates:
        rel = fp.relative_to(repo).as_posix()
        text = _read_text_safe(repo, fp, inaccessible)
        if text is None:
            continue
        lines = text.splitlines()
        if fp.suffix == '.sh':
            for idx, line in enumerate(lines, 1):
                if re.search(r'\bcd\s+\$[A-Za-z_][A-Za-z0-9_]*\b', line) and '"' not in line:
                    _emit(out, counts, max_per_rule, 'sh_unquoted_cd', {
                        'category': 'C1',
                        'pattern_key': 'sh_unquoted_cd',
                        'target_module': _module_slug(rel),
                        'file': rel,
                        'line': idx,
                        'summary': 'Unquoted variable in cd may fail on whitespace paths or CDPATH.',
                    })
                    break
        elif fp.suffix == '.py':
            if 'import csv' in text and re.search(r'encoding\s*=\s*["\']utf-8["\']', text):
                _emit(out, counts, max_per_rule, 'py_csv_utf8_bom', {
                    'category': 'C1',
                    'pattern_key': 'py_csv_utf8_bom',
                    'target_module': _module_slug(rel),
                    'file': rel,
                    'line': 1,
                    'summary': 'CSV reader uses utf-8 instead of utf-8-sig; verify BOM handling.',
                })


def _scan_c2_test_and_experimental(repo, out, counts, max_per_rule, inaccessible):
    for rel_root in ('test', 'experimental'):
        for fp in _iter_safe_files(repo, rel_root, {'.py', '.cpp', '.cc', '.h', '.hpp'}, inaccessible):
            rel = fp.relative_to(repo).as_posix()
            text = _read_text_safe(repo, fp, inaccessible)
            if text is None:
                continue
            lines = text.splitlines()
            if fp.suffix == '.py':
                if 'import csv' in text and re.search(r'encoding\s*=\s*["\']utf-8["\']', text):
                    _emit(out, counts, max_per_rule, 'py_csv_utf8_bom', {
                        'category': 'C2',
                        'pattern_key': 'py_csv_utf8_bom',
                        'target_module': _module_slug(rel),
                        'file': rel,
                        'line': 1,
                        'summary': 'CSV reader uses utf-8 instead of utf-8-sig; verify BOM handling.',
                    })
            else:
                for idx, line in enumerate(lines, 1):
                    if re.search(r'std::string\s+\w+\s*\(\s*std::getenv\s*\(', line):
                        _emit(out, counts, max_per_rule, 'cpp_unchecked_getenv', {
                            'category': 'C2',
                            'pattern_key': 'cpp_unchecked_getenv',
                            'target_module': _module_slug(rel),
                            'file': rel,
                            'line': idx,
                            'summary': 'Unchecked std::getenv() passed directly to std::string constructor.',
                        })
                        break
                    if re.search(r'^\s*ReadFile\s*\(', line):
                        _emit(out, counts, max_per_rule, 'cpp_ignored_readfile_return', {
                            'category': 'C2',
                            'pattern_key': 'cpp_ignored_readfile_return',
                            'target_module': _module_slug(rel),
                            'file': rel,
                            'line': idx,
                            'summary': 'ReadFile() return value appears unchecked; verify error handling.',
                        })
                        break


def _scan_c3_c4_blas_host(repo, out, counts, max_per_rule, inaccessible):
    for fp in _iter_safe_files(repo, 'blas', {'.cpp', '.cc', '.h', '.hpp'}, inaccessible):
        rel = fp.relative_to(repo).as_posix()
        text = _read_text_safe(repo, fp, inaccessible)
        if text is None:
            continue
        lines = text.splitlines()
        for idx, line in enumerate(lines, 1):
            if re.search(r'\b(?:int32_t|int|uint32_t)\s+\w+\s*=\s*(?:lda|ldb|ldc|incx|incy|batch\w*)\s*\*\s*(?:m|n|k|stride\w*)\b', line):
                _emit(out, counts, max_per_rule, 'c4_32bit_stride_mul', {
                    'category': 'C4',
                    'pattern_key': 'c4_32bit_stride_mul',
                    'target_module': _module_slug(rel),
                    'file': rel,
                    'line': idx,
                    'summary': 'Potential 32-bit stride/dimension multiplication overflow; verify uint64_t widening.',
                })
                break


def _scan_c7_arch_gaps(repo, out, counts, max_per_rule, inaccessible):
    blas_dir = repo / 'blas'
    if not blas_dir.is_dir() or blas_dir.is_symlink() or _safe_resolve_inside(repo, blas_dir) is None:
        return
    for op_dir in sorted(blas_dir.iterdir()):
        if op_dir.is_symlink():
            inaccessible.append(str(op_dir.relative_to(repo)))
            continue
        if not op_dir.is_dir() or _safe_resolve_inside(repo, op_dir) is None:
            continue
        a22 = op_dir / 'arch22'
        a35 = op_dir / 'arch35'
        if a22.is_symlink() or a35.is_symlink():
            inaccessible.append(str(op_dir.relative_to(repo)))
            continue
        if not a35.is_dir():
            continue
        a35_subs = {p.name for p in a35.iterdir() if p.is_dir() and not p.is_symlink()}
        a22_subs = {p.name for p in a22.iterdir() if p.is_dir() and not p.is_symlink()} if a22.is_dir() else set()
        for missing in sorted(a35_subs - a22_subs):
            _emit(out, counts, max_per_rule, 'c7_arch22_parity_gap', {
                'category': 'C7',
                'pattern_key': 'c7_arch22_parity_gap',
                'target_module': f'blas/{op_dir.name}',
                'file': f'blas/{op_dir.name}/arch35/{missing}',
                'line': 1,
                'summary': f'{missing} exists under arch35 but is absent under arch22 (verify Roadmap #685 & open PRs).',
            })


def _scan_c8_broken_md_links(repo, out, counts, max_per_rule, inaccessible):
    for fp in _iter_safe_files(repo, '', {'.md'}, inaccessible):
        rel = fp.relative_to(repo).as_posix()
        text = _read_text_safe(repo, fp, inaccessible)
        if text is None:
            continue
        parent = posixpath.dirname(rel)
        for idx, line in enumerate(text.splitlines(), 1):
            for m in MD_LINK_RE.finditer(line):
                target = m.group(1).strip()
                if not target or target.startswith(('http://', 'https://', 'mailto:', '#')):
                    continue
                clean_target = target.split('#', 1)[0].split('?', 1)[0]
                if not clean_target:
                    continue
                norm = posixpath.normpath(posixpath.join(parent, clean_target))
                if norm.startswith('../'):
                    continue
                resolved = _safe_resolve_inside(repo, repo / Path(*norm.split('/')))
                if resolved is None or not resolved.exists():
                    _emit(out, counts, max_per_rule, 'md_broken_local_link', {
                        'category': 'C8',
                        'pattern_key': 'md_broken_local_link',
                        'target_module': _module_slug(rel),
                        'file': rel,
                        'line': idx,
                        'summary': f'Local Markdown link {target!r} does not resolve in checkout.',
                    })
                    break


def audit_repo(
    repo,
    *,
    expected_repository=None,
    sync_snapshot=None,
    max_sync_age_hours=6.0,
    max_per_rule=25,
):
    """Run read-only static hypothesis scan with strict containment and honest collision classification."""
    repo_p = Path(repo)
    if repo_p.is_symlink():
        raise ValueError(f'Audit target repo must not be a symlink: {repo_p}')
    repo_p = repo_p.resolve()

    findings = []
    counts = {}
    inaccessible = []

    _scan_c1_scripts(repo_p, findings, counts, max_per_rule, inaccessible)
    _scan_c2_test_and_experimental(repo_p, findings, counts, max_per_rule, inaccessible)
    _scan_c3_c4_blas_host(repo_p, findings, counts, max_per_rule, inaccessible)
    _scan_c7_arch_gaps(repo_p, findings, counts, max_per_rule, inaccessible)
    _scan_c8_broken_md_links(repo_p, findings, counts, max_per_rule, inaccessible)

    # Validate sync snapshot strictly before classifying any candidate as 'clear'.
    sync_valid = False
    sync_issues = []
    if sync_snapshot is not None:
        if not expected_repository:
            sync_issues = [{'code': 'SYNC_REPOSITORY_UNBOUND', 'message': 'Pass --repo-slug to bind collision checks.'}]
        else:
            sync_issues = validate_sync_snapshot(
                sync_snapshot,
                expected_repository=expected_repository,
                max_age_hours=max_sync_age_hours,
                require_pr_files=True,
            )
            sync_valid = len(sync_issues) == 0

    status_counts = {'clear': 0, 'possible_overlap': 0, 'blocked': 0, 'unchecked': 0}
    for f in findings:
        if not sync_valid:
            f['collision_status'] = 'unchecked'
            status_counts['unchecked'] += 1
            continue
        col = detect_collisions(
            sync_snapshot,
            expected_repository=expected_repository,
            target_files=[f['file']],
            max_age_hours=max_sync_age_hours,
            require_pr_files=True,
        )
        if col['status'] == 'blocked':
            f['collision_status'] = 'blocked'
            f['collision_details'] = col['blockers']
            status_counts['blocked'] += 1
        elif col['status'] == 'warning':
            f['collision_status'] = 'possible_overlap'
            f['collision_details'] = col['warnings']
            status_counts['possible_overlap'] += 1
        else:
            f['collision_status'] = 'clear'
            status_counts['clear'] += 1

    # Group by (category, pattern_key) with distinct files so homogeneous findings are merged cleanly.
    groups = {}
    for f in findings:
        key = f"{f['category']}:{f['pattern_key']}"
        g = groups.setdefault(key, {
            'category': f['category'],
            'pattern_key': f['pattern_key'],
            'distinct_files': [],
            'count': 0,
        })
        g['count'] += 1
        if f['file'] not in g['distinct_files']:
            g['distinct_files'].append(f['file'])
    return {
        'kind': 'ops-pr-static-audit',
        'schema_version': 2,
        'audited_at_utc': utc_now_iso(),
        'repository': expected_repository,
        'note': 'All findings are unverified static hypotheses requiring manual root-cause inspection and red->green reproduction.',
        'sync_validated': sync_valid,
        'sync_validation_issues': sync_issues,
        'inaccessible_paths_count': len(inaccessible),
        'inaccessible_paths_sample': inaccessible[:20],
        'collision_summary': status_counts,
        'total_findings': len(findings),
        'pattern_groups': list(groups.values()),
        'findings': findings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('--repo-slug', help='Expected owner/repo slug (required to validate --sync)')
    parser.add_argument('--sync', type=Path, help='Optional fresh sync-state.json (with --fetch-pr-files)')
    parser.add_argument('--max-sync-age-hours', type=float, default=6.0)
    parser.add_argument('--max-per-rule', type=int, default=25)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)

    snap = json.loads(args.sync.read_text(encoding='utf-8')) if args.sync else None
    result = audit_repo(
        args.repo,
        expected_repository=args.repo_slug,
        sync_snapshot=snap,
        max_sync_age_hours=args.max_sync_age_hours,
        max_per_rule=args.max_per_rule,
    )
    atomic_write_json(args.output, result)
    print(json.dumps({
        'status': 'audited',
        'total_findings': result['total_findings'],
        'sync_validated': result['sync_validated'],
        'collision_summary': result['collision_summary'],
        'inaccessible_paths_count': result['inaccessible_paths_count'],
        'output': str(args.output),
    }, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
