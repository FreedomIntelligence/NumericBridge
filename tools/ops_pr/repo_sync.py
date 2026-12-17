"""Live GitCode/AtomGit API v5 synchronization and fail-closed collision detection."""

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import urllib.error
import urllib.parse
import urllib.request

from . import atomic_write_json, canonical_sha256, utc_now_iso

__all__ = [
    'ATOMGIT_API_BASE',
    'MAX_SNAPSHOT_AGE_HOURS',
    'api_request',
    'detect_collisions',
    'paginate_api',
    'sync_repo',
    'validate_sync_snapshot',
]

ATOMGIT_API_BASE = 'https://api.gitcode.com/api/v5'
ALLOWED_API_HOSTS = frozenset({'api.gitcode.com'})
MAX_SNAPSHOT_AGE_HOURS = 72.0

SLUG_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
ISSUE_LINK_RE = re.compile(
    r'(?:fixes|closes|resolves|fix|close|resolve|关联(?:的)?\s*issue|issue)\s*[:：]?\s*#([0-9]+)|#([0-9]+)',
    re.IGNORECASE,
)


class _SameOriginHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject cross-origin redirects or HTTPS downgrades so auth tokens can never leak."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        orig = urllib.parse.urlparse(req.full_url)
        target = urllib.parse.urlparse(urllib.parse.urljoin(req.full_url, newurl))
        if target.scheme != 'https' or target.netloc.lower() != orig.netloc.lower():
            raise urllib.error.HTTPError(
                req.full_url, code,
                f'Blocked unsafe cross-origin or non-HTTPS redirect to {target.scheme}://{target.netloc}',
                headers, fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _validate_slug(slug):
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug.strip()):
        raise ValueError(f'Invalid repository slug: {slug!r}')
    return slug.strip()


def _scrub_error(text, token):
    s = str(text or '')
    if token:
        s = s.replace(token, '[REDACTED_TOKEN]')
    s = re.sub(r'Bearer\s+[A-Za-z0-9._-]+', 'Bearer [REDACTED]', s)
    s = re.sub(r'(?:private_token|access_token)=[^&\s]+', 'token=[REDACTED]', s, flags=re.IGNORECASE)
    return s


def api_request(path, *, token, method='GET', params=None, body=None, timeout=25, opener=None):
    """Perform an authenticated AtomGit API v5 call with header auth and same-origin redirect protection."""
    if not path.startswith('/'):
        raise ValueError(f'API path must start with "/": {path!r}')
    url = ATOMGIT_API_BASE + path
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != 'https' or parsed.netloc.lower() not in ALLOWED_API_HOSTS:
        raise ValueError(f'Refusing request to non-allowed API origin: {parsed.scheme}://{parsed.netloc}')
    if params:
        query = urllib.parse.urlencode([(k, v) for k, v in params.items() if v is not None])
        if query:
            url = f'{url}?{query}'
    headers = {
        'Accept': 'application/json',
        'User-Agent': 'NumericBridge-ops-pr/2.0',
    }
    if token:
        headers['PRIVATE-TOKEN'] = token
        headers['Authorization'] = f'Bearer {token}'
    data = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    active_opener = opener or urllib.request.build_opener(_SameOriginHTTPSRedirectHandler)
    try:
        with active_opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8', 'replace')
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        err_body = ''
        try:
            err_body = exc.read().decode('utf-8', 'replace')[:400]
        except Exception:
            pass
        raise RuntimeError(f'AtomGit API {method} {path} failed ({exc.code}): {_scrub_error(err_body, token)}') from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f'AtomGit API {method} {path} network error: {_scrub_error(exc.reason, token)}') from None


def paginate_api(path, *, token, params=None, max_pages=20, per_page=100, opener=None):
    """Paginate a list endpoint; strictly report truncation when max_pages may be incomplete."""
    if type(max_pages) is not int or max_pages <= 0 or type(per_page) is not int or per_page <= 0:
        raise ValueError('Pagination limits must be positive integers.')
    out = []
    truncated = False
    for page in range(1, max_pages + 1):
        p = dict(params or {})
        p['page'] = page
        p['per_page'] = per_page
        chunk = api_request(path, token=token, params=p, opener=opener)
        if not isinstance(chunk, list):
            raise RuntimeError(f'Expected list response from {path} page={page}, got {type(chunk).__name__}')
        out.extend(chunk)
        if len(chunk) < per_page:
            return out, False
        if page == max_pages:
            # A full final page at max_pages cannot prove pagination terminated.
            truncated = True
    return out, truncated


def _extract_issue_refs(text):
    refs = []
    for m in ISSUE_LINK_RE.finditer(text or ''):
        num = m.group(1) or m.group(2)
        if num and num not in refs:
            refs.append(num)
    return refs


def _extract_file_paths(file_rows):
    """Extract both current and previous paths (handles renames cleanly)."""
    paths = []
    for f in file_rows or []:
        if not isinstance(f, dict):
            continue
        candidates = [
            f.get('filename'),
            f.get('new_path'),
            f.get('previous_filename'),
            f.get('old_path'),
        ]
        patch = f.get('patch')
        if isinstance(patch, dict):
            candidates.extend([patch.get('new_path'), patch.get('old_path')])
        for p in candidates:
            if isinstance(p, str) and p.strip() and p.strip() not in paths:
                paths.append(p.strip())
    return paths


def _compact_issue(item):
    labels = [
        (lbl.get('name') if isinstance(lbl, dict) else str(lbl))
        for lbl in (item.get('labels') or [])
    ]
    user = item.get('user') or {}
    return {
        'number': str(item.get('number') or item.get('iid') or ''),
        'title': str(item.get('title') or ''),
        'state': str(item.get('state') or ''),
        'author': str(user.get('login') or user.get('username') or ''),
        'labels': [x for x in labels if x],
        'updated_at': str(item.get('updated_at') or ''),
        'html_url': str(item.get('html_url') or ''),
    }


def _compact_pr(item, changed_files=None, linked_issues_api=None):
    user = item.get('user') or {}
    title = str(item.get('title') or '')
    body = str(item.get('body') or '')
    linked = list(dict.fromkeys([
        *(str(x) for x in (linked_issues_api or []) if str(x)),
        *_extract_issue_refs(title + '\n' + body),
    ]))
    labels = [
        (lbl.get('name') if isinstance(lbl, dict) else str(lbl))
        for lbl in (item.get('labels') or [])
    ]
    return {
        'number': int(item.get('number') or item.get('iid') or 0),
        'title': title,
        'state': str(item.get('state') or ''),
        'author': str(user.get('login') or user.get('username') or ''),
        'labels': [x for x in labels if x],
        'linked_issues': linked,
        'files': list(changed_files) if changed_files is not None else [],
        'updated_at': str(item.get('updated_at') or ''),
        'html_url': str(item.get('html_url') or ''),
    }


def sync_repo(
    repo_slug,
    *,
    token=None,
    roadmap_issue=None,
    max_merged_pages=1,
    fetch_pr_files=False,
    max_pr_file_pages=10,
    opener=None,
):
    """Fetch live open issues, open PRs, linked issues, optional PR changed files, and roadmap."""
    slug = _validate_slug(repo_slug)
    owner, repo = slug.split('/', 1)
    tok = token if token is not None else os.environ.get('GITCODE_TOKEN', '')

    open_issues_raw, issues_trunc = paginate_api(
        f'/repos/{owner}/{repo}/issues', token=tok, params={'state': 'open'}, opener=opener,
    )
    open_prs_raw, prs_trunc = paginate_api(
        f'/repos/{owner}/{repo}/pulls', token=tok, params={'state': 'open'}, opener=opener,
    )
    merged_prs_raw, _ = paginate_api(
        f'/repos/{owner}/{repo}/pulls', token=tok, params={'state': 'merged'},
        max_pages=max(1, int(max_merged_pages)), opener=opener,
    )

    pr_files_truncated = False
    open_prs = []
    for pr in open_prs_raw:
        num = int(pr.get('number') or pr.get('iid') or 0)
        files = []
        linked_api = []
        if fetch_pr_files and num > 0:
            file_rows, f_trunc = paginate_api(
                f'/repos/{owner}/{repo}/pulls/{num}/files',
                token=tok, max_pages=max_pr_file_pages, opener=opener,
            )
            if f_trunc:
                pr_files_truncated = True
            files = _extract_file_paths(file_rows)
            # Also query AtomGit structured linked-issues endpoint if available.
            try:
                iss_rows = api_request(f'/repos/{owner}/{repo}/pulls/{num}/issues', token=tok, opener=opener)
                if isinstance(iss_rows, list):
                    for row in iss_rows:
                        if isinstance(row, dict):
                            inum = str(row.get('number') or row.get('iid') or '').strip()
                            if inum:
                                linked_api.append(inum)
            except RuntimeError:
                pass
        open_prs.append(_compact_pr(pr, changed_files=files, linked_issues_api=linked_api))

    roadmap = None
    if roadmap_issue:
        r_raw = api_request(f'/repos/{owner}/{repo}/issues/{roadmap_issue}', token=tok, opener=opener)
        if isinstance(r_raw, dict):
            roadmap = {
                'number': str(r_raw.get('number') or roadmap_issue),
                'title': str(r_raw.get('title') or ''),
                'updated_at': str(r_raw.get('updated_at') or ''),
                'body_sha256': canonical_sha256({'body': r_raw.get('body') or ''}),
            }

    truncated = bool(issues_trunc or prs_trunc or pr_files_truncated)
    snapshot = {
        'kind': 'ops-pr-repo-sync',
        'schema_version': 2,
        'host': 'gitcode.com',
        'repository': slug,
        'synced_at_utc': utc_now_iso(),
        'complete': not truncated,
        'truncated': truncated,
        'truncation_details': {
            'open_issues_truncated': bool(issues_trunc),
            'open_prs_truncated': bool(prs_trunc),
            'pr_files_truncated': bool(pr_files_truncated),
        },
        'pr_files_fetched': bool(fetch_pr_files),
        'counts': {
            'open_issues': len(open_issues_raw),
            'open_prs': len(open_prs),
            'recent_merged_prs': len(merged_prs_raw),
        },
        'roadmap': roadmap,
        'open_issues': [_compact_issue(x) for x in open_issues_raw],
        'open_prs': open_prs,
        'recent_merged_prs': [_compact_pr(x) for x in merged_prs_raw],
    }
    snapshot['snapshot_sha256'] = canonical_sha256(snapshot)
    return snapshot


def _parse_iso(ts):
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _tokens_from_paths(paths):
    tokens = set()
    skip = {'blas', 'blaslt', 'test', 'tests', 'arch22', 'arch35', 'scripts', 'cmake', 'docs', 'src', 'include', 'experimental', 'frame'}
    for p in paths or []:
        for part in re.split(r'[/._-]+', str(p).lower()):
            if len(part) >= 4 and part not in skip:
                tokens.add(part)
    return tokens


def validate_sync_snapshot(
    snapshot,
    *,
    expected_repository=None,
    max_age_hours=24.0,
    require_pr_files=False,
    now_utc=None,
):
    """Fail-closed validation of sync snapshot schema, completeness, repo binding, and freshness."""
    blockers = []
    if not isinstance(snapshot, dict):
        return [{'code': 'SYNC_SCHEMA_INVALID', 'message': 'Sync snapshot must be a JSON object.'}]
    if snapshot.get('kind') != 'ops-pr-repo-sync':
        blockers.append({'code': 'SYNC_SCHEMA_INVALID', 'message': 'Snapshot kind must be ops-pr-repo-sync.'})
    if 'snapshot_sha256' in snapshot:
        digest = canonical_sha256({k: v for k, v in snapshot.items() if k != 'snapshot_sha256'})
        if digest != snapshot['snapshot_sha256']:
            blockers.append(dict(code='SYNC_DIGEST_MISMATCH', message='Sync snapshot content changed.'))
    if type(max_age_hours) is bool or not isinstance(max_age_hours, (int, float)) or not math.isfinite(max_age_hours) or max_age_hours <= 0 or max_age_hours > MAX_SNAPSHOT_AGE_HOURS:
        blockers.append({
            'code': 'SYNC_MAX_AGE_INVALID',
            'message': f'max_age_hours must be finite in (0, {MAX_SNAPSHOT_AGE_HOURS}].',
        })
        return blockers

    snap_repo = snapshot.get('repository')
    if not isinstance(snap_repo, str) or not SLUG_RE.fullmatch(snap_repo.strip()):
        blockers.append({'code': 'SYNC_REPOSITORY_INVALID', 'message': 'Snapshot repository slug is missing or invalid.'})
    elif expected_repository and snap_repo.strip().lower() != expected_repository.strip().lower():
        blockers.append({
            'code': 'SYNC_REPOSITORY_MISMATCH',
            'message': f'Snapshot is for {snap_repo!r}, expected {expected_repository!r}.',
        })

    if snapshot.get('complete') is not True or snapshot.get('truncated') is not False:
        blockers.append({
            'code': 'SYNC_INCOMPLETE_OR_TRUNCATED',
            'message': 'Snapshot must explicitly report complete=true and truncated=false.',
        })

    td = snapshot.get('truncation_details')
    if isinstance(td, dict) and any(td.get(k) is True for k in ('open_issues_truncated', 'open_prs_truncated', 'pr_files_truncated')):
        blockers.append({
            'code': 'SYNC_INCOMPLETE_OR_TRUNCATED',
            'message': f'Snapshot reports pagination truncation: {td}.',
        })

    if require_pr_files and snapshot.get('pr_files_fetched') is not True:
        blockers.append({
            'code': 'SYNC_PR_FILES_MISSING',
            'message': 'Snapshot was synced without --fetch-pr-files; exact file collision check requires PR files.',
        })

    synced_dt = _parse_iso(snapshot.get('synced_at_utc'))
    now = now_utc or datetime.now(timezone.utc)
    if synced_dt is None:
        blockers.append({'code': 'SYNC_TIMESTAMP_INVALID', 'message': 'Snapshot synced_at_utc is missing or invalid.'})
    else:
        delta_hours = (now - synced_dt).total_seconds() / 3600.0
        if delta_hours < -0.0833:  # > 5 minutes in the future
            blockers.append({'code': 'SYNC_FUTURE_TIMESTAMP', 'message': 'Snapshot synced_at_utc is in the future.'})
        elif delta_hours > max_age_hours:
            blockers.append({
                'code': 'SYNC_STALE',
                'message': f'Snapshot is {delta_hours:.1f}h old (limit {max_age_hours:.1f}h); re-run repo_sync.py.',
            })

    open_prs = snapshot.get('open_prs')
    if not isinstance(open_prs, list):
        blockers.append({'code': 'SYNC_OPEN_PRS_INVALID', 'message': 'Snapshot open_prs must be a list.'})
    else:
        for idx, pr in enumerate(open_prs):
            if not isinstance(pr, dict):
                blockers.append({'code': 'SYNC_PR_ROW_INVALID', 'message': f'open_prs[{idx}] must be an object.'})
                break
            num = pr.get('number')
            title = pr.get('title')
            linked = pr.get('linked_issues')
            files = pr.get('files')
            if type(num) is not int or num <= 0 or not isinstance(title, str):
                blockers.append({'code': 'SYNC_PR_ROW_INVALID', 'message': f'open_prs[{idx}] missing valid integer number or string title.'})
                break
            if not isinstance(linked, list) or not all(isinstance(x, str) for x in linked):
                blockers.append({'code': 'SYNC_PR_ROW_INVALID', 'message': f'open_prs[{idx}].linked_issues must be a list of strings.'})
                break
            if not isinstance(files, list) or not all(isinstance(x, str) for x in files):
                blockers.append({'code': 'SYNC_PR_ROW_INVALID', 'message': f'open_prs[{idx}].files must be a list of strings.'})
                break

    return blockers


def detect_collisions(
    snapshot,
    *,
    expected_repository=None,
    target_files=None,
    target_symbols=None,
    issue_number=None,
    max_age_hours=24.0,
    require_pr_files=False,
    now_utc=None,
):
    """Check candidate files/symbols/issue against a validated live sync snapshot."""
    blockers = validate_sync_snapshot(
        snapshot,
        expected_repository=expected_repository,
        max_age_hours=max_age_hours,
        require_pr_files=require_pr_files,
        now_utc=now_utc,
    )
    warnings = []
    if blockers:
        return {'status': 'blocked', 'blockers': blockers, 'warnings': warnings}

    files_set = {str(p).strip() for p in (target_files or []) if str(p).strip()}
    sym_set = {str(s).strip().lower() for s in (target_symbols or []) if str(s).strip()}
    path_tokens = _tokens_from_paths(files_set)
    issue_str = str(issue_number).lstrip('#').strip() if issue_number is not None else ''

    for pr in snapshot['open_prs']:
        pr_num = pr['number']
        pr_title = pr['title']
        pr_author = pr.get('author', '')
        pr_files = set(pr['files'])
        pr_linked = set(pr['linked_issues'])

        if issue_str and issue_str in pr_linked:
            blockers.append({
                'code': 'OPEN_PR_LINKED_TO_ISSUE',
                'pr_number': pr_num,
                'author': pr_author,
                'title': pr_title,
                'message': f'Issue #{issue_str} already has open PR #{pr_num} by @{pr_author}.',
            })

        overlap = sorted(files_set & pr_files)
        if overlap:
            blockers.append({
                'code': 'OPEN_PR_FILE_COLLISION',
                'pr_number': pr_num,
                'author': pr_author,
                'files': overlap,
                'message': f'Open PR #{pr_num} (@{pr_author}) already modifies {overlap}.',
            })

        title_lower = pr_title.lower()
        sym_hits = sorted(s for s in sym_set if len(s) >= 4 and s in title_lower)
        if sym_hits:
            warnings.append({
                'code': 'OPEN_PR_SYMBOL_OVERLAP',
                'pr_number': pr_num,
                'author': pr_author,
                'symbols': sym_hits,
                'title': pr_title,
                'message': f'Open PR #{pr_num} title mentions {sym_hits}; verify non-overlap.',
            })
        elif not snapshot.get('pr_files_fetched') and path_tokens:
            tok_hits = sorted(t for t in path_tokens if t in title_lower)
            if tok_hits:
                warnings.append({
                    'code': 'OPEN_PR_TOKEN_OVERLAP',
                    'pr_number': pr_num,
                    'author': pr_author,
                    'tokens': tok_hits,
                    'title': pr_title,
                    'message': f'Open PR #{pr_num} title overlaps path tokens {tok_hits} (re-sync with --fetch-pr-files for exact check).',
                })

    return {
        'status': 'blocked' if blockers else ('warning' if warnings else 'clear'),
        'blockers': blockers,
        'warnings': warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    p_sync = sub.add_parser('sync', help='Fetch live issues, open PRs, and roadmap into a JSON snapshot.')
    p_sync.add_argument('--repo', required=True, help='owner/repo slug, e.g. cann/ops-blas')
    p_sync.add_argument('--roadmap-issue', help='Optional pinned roadmap issue number, e.g. 685')
    p_sync.add_argument('--merged-pages', type=int, default=1)
    p_sync.add_argument('--fetch-pr-files', action='store_true', help='Fetch changed files and linked issues for each open PR')
    p_sync.add_argument('--output', required=True, type=Path)

    p_col = sub.add_parser('check-collision', help='Check target issue/files/symbols against a sync snapshot.')
    p_col.add_argument('--sync', required=True, type=Path)
    p_col.add_argument('--repo', help='Expected owner/repo slug')
    p_col.add_argument('--file', action='append', default=[])
    p_col.add_argument('--symbol', action='append', default=[])
    p_col.add_argument('--issue')
    p_col.add_argument('--max-age-hours', type=float, default=24.0)
    p_col.add_argument('--require-pr-files', action='store_true')
    p_col.add_argument('--output', type=Path)

    args = parser.parse_args(argv)
    if args.command == 'sync':
        snap = sync_repo(
            args.repo,
            roadmap_issue=args.roadmap_issue,
            max_merged_pages=args.merged_pages,
            fetch_pr_files=args.fetch_pr_files,
        )
        atomic_write_json(args.output, snap)
        print(json.dumps({
            'status': 'synced',
            'repository': snap['repository'],
            'output': str(args.output),
            'complete': snap['complete'],
            'pr_files_fetched': snap['pr_files_fetched'],
            'counts': snap['counts'],
            'synced_at_utc': snap['synced_at_utc'],
            'snapshot_sha256': snap['snapshot_sha256'],
        }, ensure_ascii=False))
        return 0 if snap['complete'] else 1

    snap = json.loads(args.sync.read_text(encoding='utf-8'))
    res = detect_collisions(
        snap,
        expected_repository=args.repo,
        target_files=args.file,
        target_symbols=args.symbol,
        issue_number=args.issue,
        max_age_hours=args.max_age_hours,
        require_pr_files=args.require_pr_files,
    )
    if args.output:
        atomic_write_json(args.output, res)
    print(json.dumps({
        'status': res['status'],
        'blockers': res['blockers'],
        'warnings_count': len(res['warnings']),
    }, ensure_ascii=False))
    return 0 if res['status'] != 'blocked' else 1


if __name__ == '__main__':
    raise SystemExit(main())
