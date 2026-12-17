"""Authenticated, crash-safe AtomGit PR submission and authoritative watch-board triage."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

try:
    import fcntl
except ImportError:
    fcntl = None

from . import (
    POLICY_VERSION,
    _fsync_dir,
    atomic_write_json,
    canonical_sha256,
    diff_sha256,
    resolve_commit,
    sign_digest,
    utc_now_iso,
    verify_signature,
)
from .preflight_check import PREFLIGHT_SCHEMA_VERSION, SUPPORTED_SUBMIT_HOSTS, render_pr_body
from .repo_sync import api_request, paginate_api, validate_sync_snapshot
from .verify_patch import scan_antihack_repo, scan_public_text, validate_hardware_evidence, verify_receipt

__all__ = [
    'build_atomgit_issue_request',
    'build_atomgit_pr_request',
    'journal_lock',
    'submit_pr',
    'triage_prs',
    'watch_live',
]

TRUSTED_CI_BOTS = frozenset({'cann-robot', 'openeuler-ci-bot', 'atomgit-bot', 'gitcode-ci'})
APPROVE_CMD_RE = re.compile(r'^\s*/approve(?:\s+(cancel))?\s*$', re.IGNORECASE | re.MULTILINE)
CI_PASS_COMMENT_RE = re.compile(r'(?:ci-pipeline-passed|compile\s+success|流水线.*成功)', re.IGNORECASE)
TX_MARKER_FMT = '<!-- ops-pr-tx:{tx_id} -->'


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


def _split_slug(slug):
    if not isinstance(slug, str) or '/' not in slug:
        raise ValueError(f'Invalid owner/repo slug: {slug!r}')
    owner, repo = slug.strip().split('/', 1)
    if not owner or not repo:
        raise ValueError(f'Invalid owner/repo slug: {slug!r}')
    return owner, repo


def _extract_branch_name(head_branch):
    return head_branch.split(':', 1)[1] if ':' in head_branch else head_branch


def _extract_branch_sha(branch_payload):
    """Parse AtomGit documented branch response (`commit.id` first, then `commit.sha` / `sha`)."""
    if not isinstance(branch_payload, dict):
        return ''
    commit = branch_payload.get('commit')
    if isinstance(commit, dict):
        for k in ('id', 'sha'):
            val = commit.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
    for k in ('sha', 'id'):
        val = branch_payload.get(k)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ''


def _extract_pr_shas(pr_payload):
    """Parse AtomGit PR response head/base SHAs (`diff_refs`, top-level `sha`, and `head`/`base`)."""
    if not isinstance(pr_payload, dict):
        return '', ''
    diff_refs = pr_payload.get('diff_refs') if isinstance(pr_payload.get('diff_refs'), dict) else {}
    head_obj = pr_payload.get('head') if isinstance(pr_payload.get('head'), dict) else {}
    base_obj = pr_payload.get('base') if isinstance(pr_payload.get('base'), dict) else {}

    head_sha = (
        str(diff_refs.get('head_sha') or '')
        or str(pr_payload.get('sha') or '')
        or str(head_obj.get('sha') or '')
    ).strip()
    base_sha = (
        str(diff_refs.get('base_sha') or '')
        or str(base_obj.get('sha') or '')
    ).strip()
    return head_sha, base_sha


def build_atomgit_issue_request(repo_slug, *, title, body):
    """Documented AtomGit v5 Issue creation: POST /repos/{owner}/issues with repo in JSON body."""
    owner, repo = _split_slug(repo_slug)
    return {
        'method': 'POST',
        'path': f'/repos/{owner}/issues',
        'body': {
            'repo': repo,
            'title': title,
            'body': body,
        },
    }


def build_atomgit_pr_request(repo_slug, *, title, head_branch, base_branch, body, fork_repo=None, issue_number=None):
    """Documented AtomGit v5 PR creation: cross-fork fork_path and semicolon-separated inner_issue_nums string."""
    owner, repo = _split_slug(repo_slug)
    is_cross_fork = bool(fork_repo and fork_repo.strip().lower() != repo_slug.strip().lower())
    if is_cross_fork:
        fork_owner, _ = _split_slug(fork_repo)
        if ':' not in head_branch or head_branch.split(':', 1)[0].strip().lower() != fork_owner.lower():
            raise ValueError(
                f'Cross-fork PR requires head_branch "{fork_owner}:<branch>" matching fork_repo={fork_repo!r}.'
            )
    elif ':' in head_branch:
        hb_owner = head_branch.split(':', 1)[0].strip()
        if hb_owner.lower() != owner.lower():
            raise ValueError(
                f'Cross-fork head_branch {head_branch!r} requires explicit fork_repo matching owner {hb_owner!r}.'
            )

    payload = {
        'title': title,
        'head': head_branch,
        'base': base_branch,
        'body': body,
    }
    if is_cross_fork:
        payload['fork_path'] = fork_repo.strip()
    if issue_number is not None:
        if isinstance(issue_number, (list, tuple)):
            nums = [str(x).lstrip('#').strip() for x in issue_number if str(x).lstrip('#').strip()]
        else:
            nums = [x.lstrip('#').strip() for x in re.split(r'[;,\s]+', str(issue_number)) if x.lstrip('#').strip()]
        if nums:
            # Official AtomGit v5 contract: inner_issue_nums is a semicolon-separated string.
            payload['inner_issue_nums'] = ';'.join(nums)

    return {
        'method': 'POST',
        'path': f'/repos/{owner}/{repo}/pulls',
        'body': payload,
    }


def _reverify_preflight_binding(
    report,
    repo,
    *,
    head_branch,
    base_branch,
    fork_repo,
    receipt=None,
    sync_snapshot=None,
    max_sync_age_hours=24.0,
    verifier_key=None,
    execute=False,
):
    """Strictly authenticate preflight report, submission_intent, expiration, Git diff, receipt, and sync."""
    if not isinstance(report, dict) or report.get('kind') != 'ops-pr-preflight-report':
        raise ValueError('Invalid preflight report object.')
    if report.get('schema_version') != PREFLIGHT_SCHEMA_VERSION or report.get('policy_version') != POLICY_VERSION:
        raise ValueError('Preflight report schema_version or policy_version mismatch.')
    if (report.get('passed') is not True or report.get('submit_eligible') is not True
            or report.get('authenticated') is not True or report.get('blockers') != []):
        raise ValueError('Preflight report is not submit-eligible (or has blockers).')

    intent = report.get('submission_intent')
    if not isinstance(intent, dict):
        raise ValueError('Preflight report missing canonical submission_intent.')
    if intent.get('policy_version') != POLICY_VERSION or intent.get('schema_version') != PREFLIGHT_SCHEMA_VERSION:
        raise ValueError('Authenticated intent schema or policy mismatch.')
    if intent.get('submit_eligible') is not True:
        raise ValueError('submission_intent.submit_eligible is not true.')
    if intent.get('skipped_checks'):
        raise ValueError(f'Preflight skipped required hygiene checks: {intent["skipped_checks"]}.')
    if intent.get('host') not in SUPPORTED_SUBMIT_HOSTS:
        raise ValueError(f'Unsupported submission host in preflight intent: {intent.get("host")!r}.')

    # Verify expiration timestamp.
    exp_dt = _parse_iso(intent.get('expires_at_utc'))
    if exp_dt is None or datetime.now(timezone.utc) > exp_dt:
        raise ValueError('Preflight submission_intent is missing or expired; re-run preflight_check.py.')

    # Authenticate canonical digest AND mandatory HMAC signature.
    expected_sha = canonical_sha256(intent)
    if report.get('preflight_sha256') != expected_sha:
        raise ValueError('preflight_sha256 mismatch: preflight report was modified after generation.')
    key = verifier_key if verifier_key is not None else os.environ.get('OPS_PR_VERIFIER_KEY')
    if not verify_signature(expected_sha, report.get('preflight_hmac_sha256'), key, required=True):
        raise ValueError('PREFLIGHT_HMAC_REQUIRED: preflight report lacks a valid OPS_PR_VERIFIER_KEY HMAC signature.')

    # Verify exact branch and fork identity match.
    if intent.get('head_branch') != head_branch:
        raise ValueError(f'head_branch mismatch: intent={intent.get("head_branch")!r} vs arg={head_branch!r}.')
    if intent.get('base_branch') != base_branch:
        raise ValueError(f'base_branch mismatch: intent={intent.get("base_branch")!r} vs arg={base_branch!r}.')
    if (intent.get('fork_repo') or None) != (fork_repo or None):
        raise ValueError(f'fork_repo mismatch: intent={intent.get("fork_repo")!r} vs arg={fork_repo!r}.')

    # Verify rendered payloads match intent digests.
    pr_body = report.get('rendered_pr_body', '')
    issue_body = report.get('rendered_issue_body', '')
    sections = report.get('sections')
    if canonical_sha256({'pr_body': pr_body}) != intent.get('pr_body_sha256'):
        raise ValueError('rendered_pr_body digest does not match authenticated submission_intent.')
    if canonical_sha256({'issue_body': issue_body}) != intent.get('issue_body_sha256'):
        raise ValueError('rendered_issue_body digest does not match authenticated submission_intent.')
    if canonical_sha256(sections) != intent.get('sections_sha256'):
        raise ValueError('sections digest does not match authenticated submission_intent.')

    if canonical_sha256(report.get('raw_template_text')) != intent.get('template_sha256'):
        raise ValueError('The official template differs from the authenticated preflight.')

    # Re-resolve Git commits and diff digest locally.
    base_sha = resolve_commit(repo, intent['base_sha'])
    head_sha = resolve_commit(repo, intent['head_sha'])
    if base_sha != intent['base_sha'] or head_sha != intent['head_sha']:
        raise ValueError('Local commit resolution disagrees with authenticated preflight SHAs.')
    live_diff = diff_sha256(repo, base_sha, head_sha)
    if live_diff != intent['diff_sha256']:
        raise ValueError('Local diff_sha256 disagrees with authenticated preflight diff_sha256.')

    # Re-verify receipt independently when provided (mandatory for --execute).
    if receipt is not None:
        rec_res = verify_receipt(
            repo, receipt,
            expected_base_sha=base_sha,
            expected_head_sha=head_sha,
            verifier_key=key,
            require_auth=True,
            require_sandbox=True,
        )
        if rec_res['status'] != 'ok' or not rec_res['submit_eligible']:
            raise ValueError('Independent receipt verification failed: ' + '; '.join(rec_res['problems']))
        if rec_res['receipt_sha256'] != intent.get('receipt_sha256'):
            raise ValueError('Receipt SHA-256 does not match authenticated submission_intent.receipt_sha256.')
        for field in ('category', 'kernel_report_sha256', 'perf_evidence_sha256'):
            if receipt.get(field) != intent.get(field):
                raise ValueError(f'PAH5_EVIDENCE_BINDING_MISMATCH: receipt and intent disagree on {field}.')
    elif execute:
        raise ValueError('--receipt is required for --execute to independently revalidate execution evidence.')

    # Re-verify sync snapshot freshness & identity when provided (mandatory for --execute).
    if sync_snapshot is not None:
        snap_sha = sync_snapshot.get('snapshot_sha256') or canonical_sha256(sync_snapshot)
        if snap_sha != intent.get('sync_sha256'):
            raise ValueError('Sync snapshot SHA-256 does not match authenticated submission_intent.sync_sha256.')
        sync_blockers = validate_sync_snapshot(
            sync_snapshot,
            expected_repository=intent['repository'],
            max_age_hours=max_sync_age_hours,
            require_pr_files=True,
        )
        if sync_blockers:
            raise ValueError('Sync snapshot no longer valid: ' + '; '.join(b['code'] for b in sync_blockers))
    elif execute:
        raise ValueError('--sync is required for --execute to revalidate snapshot identity and freshness.')

    return intent, expected_sha, key


def _verify_remote_branch_tip(repo_slug, branch_name, expected_sha, *, token, opener=None, role='head'):
    """Query AtomGit branch endpoint and verify remote commit SHA matches expected_sha."""
    owner, repo = _split_slug(repo_slug)
    data = api_request(f'/repos/{owner}/{repo}/branches/{branch_name}', token=token, opener=opener)
    remote_sha = _extract_branch_sha(data)
    if not remote_sha:
        raise RuntimeError(f'Could not determine remote {role} branch tip SHA for {repo_slug}:{branch_name}.')
    if remote_sha != expected_sha:
        raise RuntimeError(
            f'Remote {role} branch {repo_slug}:{branch_name} tip ({remote_sha[:12]}) '
            f'does not match verified {role}_sha ({expected_sha[:12]}).'
        )
    return remote_sha


@contextmanager
def journal_lock(journal_path):
    """Lock the actual journal throughout the transaction, including atomic inode replacement."""
    if fcntl is None:
        raise RuntimeError('POSIX fcntl is required for exclusive journal locking.')
    path = Path(journal_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as held:
        while True:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            stream = held.enter_context(os.fdopen(fd, 'r+b'))
            fcntl.flock(fd, fcntl.LOCK_EX)
            # A waiter may have opened the old inode before another writer replaced it.
            if os.path.samestat(os.fstat(fd), path.stat(follow_symlinks=False)):
                break
            stream.close()

        def publish(journal, key):
            core = {k: v for k, v in journal.items() if k not in ('journal_sha256', 'journal_hmac_sha256')}
            digest = canonical_sha256(core)
            journal.update(journal_sha256=digest, journal_hmac_sha256=sign_digest(digest, key))
            data = json.dumps(journal, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
            # Take the next inode's lock BEFORE publishing it. Retain both descriptors
            # until the transaction ends so no other submitter can race a pending POST.
            tmp_fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
            try:
                out = held.enter_context(os.fdopen(tmp_fd, 'w', encoding='utf-8'))
                fcntl.flock(tmp_fd, fcntl.LOCK_EX)
                out.write(data)
                out.flush()
                os.fsync(tmp_fd)
                os.replace(tmp_path, path)
                _fsync_dir(path.parent)
            finally:
                Path(tmp_path).unlink(missing_ok=True)

        yield publish


def _verify_journal_clean(journal, *, intent_sha, key):
    if not isinstance(journal, dict) or journal.get('intent_sha256') != intent_sha:
        raise ValueError('Existing journal intent_sha256 does not match authenticated submission_intent.')
    core = {k: v for k, v in journal.items() if k not in ('journal_sha256', 'journal_hmac_sha256')}
    j_sha = canonical_sha256(core)
    if journal.get('journal_sha256') != j_sha:
        raise ValueError('Existing journal content digest mismatch (possible tampering).')
    if not verify_signature(j_sha, journal.get('journal_hmac_sha256'), key, required=True):
        raise ValueError('Existing journal failed HMAC authentication.')


def _unique_remote_match(repo_slug, resource, marker, *, token, opener):
    owner, repo = _split_slug(repo_slug)
    rows, truncated = paginate_api(f'/repos/{owner}/{repo}/{resource}', token=token,
                                   params={'state': 'open'}, max_pages=5, opener=opener)
    matches = [row for row in rows if isinstance(row, dict) and marker in str(row.get('body') or '')]
    if truncated or len(matches) != 1:
        return {}
    return matches[0]


def _reconcile_pending_issue(repo_slug, tx_marker, *, token, opener=None):
    issue = _unique_remote_match(repo_slug, 'issues', tx_marker, token=token, opener=opener)
    number = str(issue.get('number') or issue.get('iid') or '').strip()
    return number or None, str(issue.get('html_url') or '')


def _reconcile_pending_pr(repo_slug, tx_marker, *, token, opener=None):
    pr = _unique_remote_match(repo_slug, 'pulls', tx_marker, token=token, opener=opener)
    number = int(pr.get('number') or pr.get('iid') or 0)
    return number if number > 0 else None, str(pr.get('html_url') or ''), _extract_pr_shas(pr)


def submit_pr(
    preflight_report,
    *,
    repo,
    head_branch,
    base_branch='master',
    fork_repo=None,
    receipt=None,
    sync_snapshot=None,
    journal_path=None,
    create_issue=True,
    execute=False,
    token=None,
    verifier_key=None,
    max_sync_age_hours=24.0,
    opener=None,
):
    """Dry-run or execute crash-safe, journaled AtomGit submission."""
    repo = Path(repo).resolve()
    intent, intent_sha, key = _reverify_preflight_binding(
        preflight_report,
        repo,
        head_branch=head_branch,
        base_branch=base_branch,
        fork_repo=fork_repo,
        receipt=receipt,
        sync_snapshot=sync_snapshot,
        max_sync_age_hours=max_sync_age_hours,
        verifier_key=verifier_key,
        execute=execute,
    )

    repo_slug = intent['repository']
    title = intent['title']
    issue_title = intent['issue_title']
    issue_body = preflight_report['rendered_issue_body']
    sections = dict(preflight_report['sections'])
    official_headings = intent.get('template_headings') or []
    raw_template = preflight_report.get('raw_template_text')
    overrides = intent.get('effective_overrides') or {}
    existing_issue = intent.get('issue_number')

    tx_id = intent_sha[:16]
    tx_marker = TX_MARKER_FMT.format(tx_id=tx_id)
    tagged_issue_body = f'{issue_body.rstrip()}\n\n{tx_marker}\n' if issue_body else f'{tx_marker}\n'

    tier = receipt.get('verification_tier', 'cpu_local') if isinstance(receipt, dict) else intent.get('verification_tier', 'cpu_local')
    hw = receipt.get('hardware_evidence') if isinstance(receipt, dict) else None
    hw_valid = (
        isinstance(hw, dict) and not validate_hardware_evidence(hw, expected_head_sha=intent['head_sha'])
        if isinstance(receipt, dict)
        else bool(intent.get('has_verified_hardware_evidence', False))
    )
    ver_mode = receipt.get('mode', 'red_green') if isinstance(receipt, dict) else intent.get('verification_mode', 'red_green')

    # Pre-POST unified anti-hack scan on BOTH Issue and PR payloads using EXACT bound overrides!
    pre_pr_body, _ = render_pr_body(
        sections,
        category=intent['category'],
        issue_number=existing_issue,
        template_headings=official_headings,
        template_raw_text=raw_template,
        provenance_note='standalone-ops-pr: direct operator-library workflow',
    )
    tagged_pre_pr_body = f'{pre_pr_body.rstrip()}\n\n{tx_marker}\n'
    pre_ah = scan_antihack_repo(
        repo, intent['base_sha'], intent['head_sha'],
        category=intent['category'],
        mode=ver_mode,
        verification_tier=tier,
        has_hardware_evidence=hw_valid,
        has_perf_evidence=bool(intent.get('perf_evidence_sha256') and intent.get('kernel_report_sha256')),
        allow_ci_edit=bool(overrides.get('allow_ci_config', False)),
        allow_csv_deletion=bool(overrides.get('allow_csv_prune', False)),
        pr_text=title + '\n' + tagged_pre_pr_body,
        issue_text=issue_title + '\n' + tagged_issue_body,
    )
    if pre_ah['status'] != 'ok':
        raise ValueError('Pre-POST anti-hack check failed: ' + '; '.join(b['rule'] for b in pre_ah['blockers']))

    if not create_issue and not existing_issue and intent.get('requires_issue_link'):
        raise ValueError('This repository requires a linked issue.')
    # Construct dry-run plan (validating cross-fork & AtomGit schemas even in dry-run!).
    issue_req = None
    if create_issue and not existing_issue:
        issue_req = build_atomgit_issue_request(repo_slug, title=issue_title, body=tagged_issue_body)
    pr_req_preview = build_atomgit_pr_request(
        repo_slug,
        title=title,
        head_branch=head_branch,
        base_branch=base_branch,
        body=tagged_pre_pr_body,
        fork_repo=fork_repo,
        issue_number=existing_issue,
    )

    if not execute:
        return {
            'mode': 'dry_run',
            'repository': repo_slug,
            'preflight_sha256': intent_sha,
            'tx_id': tx_id,
            'planned_issue_request': issue_req,
            'planned_pr_request': pr_req_preview,
            'planned_compile_comment': '/compile',
        }

    # --- LIVE EXECUTION ---
    tok = token if token is not None else os.environ.get('GITCODE_TOKEN', '')
    if not tok:
        raise RuntimeError('GITCODE_TOKEN is required for --execute.')
    if journal_path is None:
        raise ValueError('--journal is mandatory for crash-safe --execute.')

    journal_p = Path(journal_path)

    with journal_lock(journal_p) as persist:
        if datetime.now(timezone.utc) > _parse_iso(intent['expires_at_utc']):
            raise ValueError('Preflight expired while waiting for the journal lock.')
        # Only the holder of the exclusive journal lock can reconcile or issue requests.
        head_repo = fork_repo.strip() if fork_repo else repo_slug
        head_branch_name = _extract_branch_name(head_branch)
        _verify_remote_branch_tip(repo_slug, base_branch, intent['base_sha'], token=tok, opener=opener, role='base')
        _verify_remote_branch_tip(head_repo, head_branch_name, intent['head_sha'], token=tok, opener=opener, role='head')

        if journal_p.stat().st_size:
            journal = json.loads(journal_p.read_text(encoding='utf-8'))
            _verify_journal_clean(journal, intent_sha=intent_sha, key=key)
            if journal.get('create_issue') is not create_issue:
                raise ValueError('Issue creation option differs from the existing transaction.')
        else:
            journal = {
                'kind': 'ops-pr-submit-journal',
                'schema_version': 3,
                'tx_id': tx_id,
                'intent_sha256': intent_sha,
                'repository': repo_slug,
                'create_issue': create_issue,
                'issue_state': 'existing' if existing_issue else ('skipped' if not create_issue else 'not_started'),
                'issue_number': existing_issue,
                'issue_url': '',
                'pr_state': 'not_started',
                'pr_number': None,
                'pr_url': '',
                'returned_head_sha': '',
                'returned_base_sha': '',
                'compile_state': 'not_started',
                'compile_comment_id': None,
                'created_at_utc': utc_now_iso(),
            }
            persist(journal, key)

        # 3. Issue creation with write-ahead pending state + remote reconciliation on retry
        issue_num = journal.get('issue_number')
        if journal['issue_state'] == 'pending':
            rec_num, rec_url = _reconcile_pending_issue(repo_slug, tx_marker, token=tok, opener=opener)
            if rec_num:
                issue_num = rec_num
                journal['issue_number'] = rec_num
                journal['issue_url'] = rec_url
                journal['issue_state'] = 'created'
                persist(journal, key)
            else:
                raise RuntimeError(
                    f'AMBIGUOUS_ISSUE_POST_RECONCILIATION_REQUIRED: prior Issue POST for tx={tx_id} was interrupted '
                    'and no unique open Issue could be confirmed; reconcile manually before retrying.'
                )
        elif journal['issue_state'] == 'not_started' and create_issue and not issue_num:
            journal['issue_state'] = 'pending'
            persist(journal, key)
            req = build_atomgit_issue_request(repo_slug, title=issue_title, body=tagged_issue_body)
            resp = api_request(req['path'], token=tok, method='POST', body=req['body'], opener=opener)
            issue_num = str(resp.get('number') or resp.get('iid') or '').strip()
            if not issue_num:
                raise RuntimeError('AtomGit Issue creation returned no issue number.')
            journal['issue_number'] = issue_num
            journal['issue_url'] = str(resp.get('html_url') or '')
            journal['issue_state'] = 'created'
            persist(journal, key)

        # 4. Re-render PR body cleanly with real Issue number and re-run public-text scan
        final_pr_body, _ = render_pr_body(
            sections,
            category=intent['category'],
            issue_number=issue_num,
            template_headings=official_headings,
            template_raw_text=raw_template,
            provenance_note='standalone-ops-pr: direct operator-library workflow',
        )
        tagged_final_pr_body = f'{final_pr_body.rstrip()}\n\n{tx_marker}\n'
        post_text_blockers = scan_public_text(
            title + '\n' + tagged_final_pr_body,
            field_name='final_pr_body',
            verification_tier=tier,
            has_hardware_evidence=hw_valid,
            has_perf_evidence=bool(intent.get('perf_evidence_sha256') and intent.get('kernel_report_sha256')),
        )
        if post_text_blockers:
            raise ValueError('Final PR payload failed public-text scan: ' + '; '.join(b['rule'] for b in post_text_blockers))

        # 5. PR creation with write-ahead pending state + IMMEDIATE persistence BEFORE SHA verification
        pr_num = journal.get('pr_number')
        if journal['pr_state'] == 'pending':
            rec_pr, rec_url, (r_head, r_base) = _reconcile_pending_pr(repo_slug, tx_marker, token=tok, opener=opener)
            if rec_pr:
                pr_num = rec_pr
                journal['pr_number'] = rec_pr
                journal['pr_url'] = rec_url
                journal['returned_head_sha'] = r_head
                journal['returned_base_sha'] = r_base
                journal['pr_state'] = 'created'
                persist(journal, key)
            else:
                raise RuntimeError(
                    f'AMBIGUOUS_PR_POST_RECONCILIATION_REQUIRED: prior PR POST for tx={tx_id} was interrupted '
                    'and no unique open PR could be confirmed; reconcile manually before retrying.'
                )
        elif journal['pr_state'] == 'not_started':
            journal['pr_state'] = 'pending'
            persist(journal, key)
            pr_req = build_atomgit_pr_request(
                repo_slug,
                title=title,
                head_branch=head_branch,
                base_branch=base_branch,
                body=tagged_final_pr_body,
                fork_repo=fork_repo,
                issue_number=issue_num,
            )
            pr_resp = api_request(pr_req['path'], token=tok, method='POST', body=pr_req['body'], opener=opener)
            pr_num = int(pr_resp.get('number') or pr_resp.get('iid') or 0)
            if pr_num <= 0:
                raise RuntimeError('AtomGit PR creation returned no PR number.')
            r_head, r_base = _extract_pr_shas(pr_resp)
            # Persist PR number IMMEDIATELY before secondary SHA verification so retry never creates a duplicate PR!
            journal['pr_number'] = pr_num
            journal['pr_url'] = str(pr_resp.get('html_url') or '')
            journal['returned_head_sha'] = r_head
            journal['returned_base_sha'] = r_base
            journal['pr_state'] = 'created'
            persist(journal, key)

        # Confirm returned PR head SHA (fetch single PR if missing from create response) BEFORE /compile.
        r_head = journal.get('returned_head_sha') or ''
        r_base = journal.get('returned_base_sha') or ''
        owner, repo_name = _split_slug(repo_slug)
        if not r_head:
            pr_detail = api_request(f'/repos/{owner}/{repo_name}/pulls/{pr_num}', token=tok, opener=opener)
            r_head, r_base = _extract_pr_shas(pr_detail)
            journal['returned_head_sha'] = r_head
            journal['returned_base_sha'] = r_base
            persist(journal, key)

        if r_head != intent['head_sha']:
            raise RuntimeError(
                f'Created PR #{pr_num} head SHA ({r_head or "missing"}) does not match verified head_sha ({intent["head_sha"]}); '
                'halted before /compile (PR number persisted in journal).'
            )
        if r_base and r_base != intent['base_sha']:
            raise RuntimeError(
                f'Created PR #{pr_num} base SHA ({r_base}) does not match verified base_sha ({intent["base_sha"]}); '
                'halted before /compile (PR number persisted in journal).'
            )

        # Reconcile an interrupted comment POST without re-triggering CI.
        comments_path = f'/repos/{owner}/{repo_name}/pulls/{pr_num}/comments'
        if journal['compile_state'] == 'pending':
            comments, truncated = paginate_api(comments_path, token=tok, opener=opener)
            matches = [row['id'] for row in comments if isinstance(row, dict)
                       and row.get('id') and str(row.get('body', '')).strip() == '/compile']
            if truncated or len(matches) != 1:
                raise RuntimeError('AMBIGUOUS_COMPILE_POST_RECONCILIATION_REQUIRED: inspect comment history.')
            journal.update(compile_comment_id=matches[0], compile_state='posted')
            persist(journal, key)
        elif journal['compile_state'] == 'not_started':
            journal['compile_state'] = 'pending'
            persist(journal, key)
            c_resp = api_request(comments_path, token=tok, method='POST', body={'body': '/compile'}, opener=opener)
            cid = c_resp.get('id') if isinstance(c_resp, dict) else None
            if not cid:
                raise RuntimeError(f'/compile comment on PR #{pr_num} did not return a confirmed comment id.')
            journal.update(compile_comment_id=cid, compile_state='posted')
            persist(journal, key)

        return {
            'mode': 'executed',
            'repository': repo_slug,
            'tx_id': tx_id,
            'issue_number': issue_num,
            'issue_url': journal.get('issue_url', ''),
            'pr_number': pr_num,
            'pr_url': journal.get('pr_url', ''),
            'compile_comment_accepted': True,
            'compile_comment_id': journal.get('compile_comment_id'),
            'journal': str(journal_p),
        }


def _extract_mergeable_gates(pr):
    """Read AtomGit's authoritative nested `mergeable_state` gate structure (fail closed when absent)."""
    ms = pr.get('mergeable_state')
    if not isinstance(ms, dict):
        return {
            'has_authoritative_gates': False,
            'resolve_discussion_passed': None,
            'approvals_passed': None,
            'approved_count': None,
            'required_approvals': None,
        }
    res_disc = ms.get('resolve_discussion_passed')
    if res_disc is None and isinstance(pr.get('resolve_discussion_passed'), bool):
        res_disc = pr['resolve_discussion_passed']

    app_pass = ms.get('approvals_passed')
    if app_pass is None and isinstance(ms.get('can_be_merged'), bool):
        # Only use explicit approvals gate; do not guess.
        app_pass = None
    app_cnt = ms.get('approved_count')
    req_app = ms.get('required_approvals')
    has_auth = isinstance(res_disc, bool) and (isinstance(app_pass, bool) or (type(app_cnt) is int and type(req_app) is int))
    if app_pass is None and type(app_cnt) is int and type(req_app) is int:
        app_pass = app_cnt >= req_app
    return {
        'has_authoritative_gates': has_auth,
        'resolve_discussion_passed': res_disc if isinstance(res_disc, bool) else None,
        'approvals_passed': app_pass if isinstance(app_pass, bool) else None,
        'approved_count': app_cnt if type(app_cnt) is int else None,
        'required_approvals': req_app if type(req_app) is int else None,
    }


def _analyze_comments(comments, *, head_updated_at=None, authorized_committers=None):
    """Analyze PR comments respecting head timestamps, revocations, distinct discussions, and trusted CI bots."""
    unresolved_ids = set()
    approvers = set()
    latest_ci_pass = None
    committer_set = {c.lower().lstrip('@') for c in (authorized_committers or []) if c}

    # Sort chronologically for deterministic cancel handling.
    sorted_comments = sorted(
        (c for c in (comments or []) if isinstance(c, dict)),
        key=lambda c: str(c.get('created_at') or ''),
    )
    for c in sorted_comments:
        disc_id = c.get('discussion_id') or c.get('in_reply_to_id')
        if disc_id and c.get('resolved') is False:
            unresolved_ids.add(str(disc_id))
        elif disc_id and c.get('resolved') is True:
            unresolved_ids.discard(str(disc_id))

        c_dt = _parse_iso(c.get('created_at'))
        # Ignore approvals/CI pass comments older than the current head commit timestamp.
        if head_updated_at is not None and c_dt is not None and c_dt < head_updated_at:
            continue

        user = c.get('user') or {}
        login = str(user.get('login') or user.get('username') or '').strip().lower()
        body = str(c.get('body') or '')

        if login in TRUSTED_CI_BOTS and CI_PASS_COMMENT_RE.search(body) and c_dt is not None:
            if latest_ci_pass is None or c_dt > latest_ci_pass:
                latest_ci_pass = c_dt

        m = APPROVE_CMD_RE.search(body)
        if m and login and (not committer_set or login in committer_set):
            if m.group(1):  # /approve cancel
                approvers.discard(login)
            else:
                approvers.add(login)

    return {
        'unresolved_discussion_count': len(unresolved_ids),
        'comment_approvers': sorted(approvers),
        'comment_approvals_trusted': bool(committer_set),
        'latest_ci_pass_at': latest_ci_pass,
    }


def triage_prs(
    prs,
    *,
    comments_by_pr=None,
    comments_truncated_by_pr=None,
    authorized_committers=None,
    recompile_hours=68.0,
    now_utc=None,
):
    """Classify open PRs strictly from authoritative mergeable_state gates and verified comments."""
    now = now_utc or datetime.now(timezone.utc)
    buckets = {
        'needs_cla': [],
        'needs_recompile': [],
        'needs_resolve_threads': [],
        'needs_review_ping': [],
        'waiting_auto_merge': [],
        'needs_manual_review': [],
    }
    comments_by_pr = comments_by_pr or {}
    trunc_map = comments_truncated_by_pr or {}

    for pr in prs:
        num = int(pr.get('number') or pr.get('iid') or 0)
        labels = {
            (lbl.get('name') if isinstance(lbl, dict) else str(lbl)).lower()
            for lbl in (pr.get('labels') or [])
        }
        gates = _extract_mergeable_gates(pr)
        head_obj = pr.get('head') if isinstance(pr.get('head'), dict) else {}
        head_dt = _parse_iso(head_obj.get('committed_at') or pr.get('head_committed_at'))

        c_info = _analyze_comments(
            comments_by_pr.get(num, []),
            head_updated_at=head_dt,
            authorized_committers=authorized_committers,
        )
        truncated = bool(trunc_map.get(num, False))

        item = {
            'number': num,
            'title': str(pr.get('title') or ''),
            'html_url': str(pr.get('html_url') or ''),
            'labels': sorted(labels),
            'gates': gates,
            'unresolved_threads': c_info['unresolved_discussion_count'],
            'comments_truncated': truncated,
        }

        if 'cann-cla/no' in labels:
            buckets['needs_cla'].append(item)
            continue

        if truncated:
            item['reason'] = 'PR comments pagination truncated; inspect manually.'
            buckets['needs_manual_review'].append(item)
            continue

        # Check unresolved discussions (authoritative gate first, then comments).
        if gates['resolve_discussion_passed'] is False or c_info['unresolved_discussion_count'] > 0:
            buckets['needs_resolve_threads'].append(item)
            continue

        # Check CI status & 72h expiry using ONLY verified CI bot timestamp (never PR updated_at!).
        has_ci_pass = 'ci-pipeline-passed' in labels
        if not has_ci_pass:
            buckets['needs_recompile'].append(item)
            continue
        ci_ts = _parse_iso(pr.get('ci_passed_at')) or c_info['latest_ci_pass_at']
        if ci_ts is not None:
            age_h = (now - ci_ts).total_seconds() / 3600.0
            if age_h >= recompile_hours:
                item['ci_age_hours'] = round(age_h, 1)
                buckets['needs_recompile'].append(item)
                continue

        # Check authoritative approval gate (fail closed if missing and no authorized committer list).
        if gates['has_authoritative_gates']:
            if gates['approvals_passed'] is True and gates['resolve_discussion_passed'] is True:
                buckets['waiting_auto_merge'].append(item)
            else:
                buckets['needs_review_ping'].append(item)
        elif c_info['comment_approvals_trusted']:
            if len(c_info['comment_approvers']) >= 2 and gates['resolve_discussion_passed'] is True:
                buckets['waiting_auto_merge'].append(item)
            elif gates['resolve_discussion_passed'] is None:
                item['reason'] = 'Missing authoritative resolve_discussion_passed gate; inspect manually.'
                buckets['needs_manual_review'].append(item)
            else:
                buckets['needs_review_ping'].append(item)
        else:
            item['reason'] = 'Missing authoritative mergeable_state gates and no authorized committer allowlist.'
            buckets['needs_manual_review'].append(item)

    return buckets


def watch_live(
    repo_slug,
    *,
    author=None,
    pr_numbers=(),
    authorized_committers=None,
    token=None,
    recompile_hours=68.0,
    opener=None,
):
    """Fetch open PR details + full paginated comments and produce read-only triage buckets."""
    owner, repo = _split_slug(repo_slug)
    tok = token if token is not None else os.environ.get('GITCODE_TOKEN', '')

    target_nums = set(int(n) for n in (pr_numbers or []) if int(n) > 0)
    fetched_prs = []
    if target_nums:
        for num in sorted(target_nums):
            pr = api_request(f'/repos/{owner}/{repo}/pulls/{num}', token=tok, opener=opener)
            if isinstance(pr, dict) and str(pr.get('state') or 'open').lower() == 'open':
                fetched_prs.append(pr)
    else:
        open_prs, _ = paginate_api(f'/repos/{owner}/{repo}/pulls', token=tok, params={'state': 'open'}, opener=opener)
        for pr in open_prs:
            login = str((pr.get('user') or {}).get('login') or '')
            if author and login.lower() != author.lower():
                continue
            num = int(pr.get('number') or pr.get('iid') or 0)
            if num > 0:
                detail = api_request(f'/repos/{owner}/{repo}/pulls/{num}', token=tok, opener=opener)
                if isinstance(detail, dict):
                    fetched_prs.append(detail)

    comments_by_pr = {}
    trunc_by_pr = {}
    for pr in fetched_prs:
        num = int(pr.get('number') or pr.get('iid') or 0)
        if num > 0:
            c_rows, c_trunc = paginate_api(f'/repos/{owner}/{repo}/pulls/{num}/comments', token=tok, opener=opener)
            comments_by_pr[num] = c_rows
            trunc_by_pr[num] = c_trunc

    buckets = triage_prs(
        fetched_prs,
        comments_by_pr=comments_by_pr,
        comments_truncated_by_pr=trunc_by_pr,
        authorized_committers=authorized_committers,
        recompile_hours=recompile_hours,
    )
    return {
        'kind': 'ops-pr-watch-report',
        'schema_version': 2,
        'repository': repo_slug,
        'checked_at_utc': utc_now_iso(),
        'inspected_prs': len(fetched_prs),
        'buckets': buckets,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    p_sub = sub.add_parser('submit', help='Dry-run (default) or execute crash-safe AtomGit Issue+PR submission.')
    p_sub.add_argument('--preflight', required=True, type=Path)
    p_sub.add_argument('--repo', required=True, type=Path)
    p_sub.add_argument('--head-branch', required=True)
    p_sub.add_argument('--fork-repo', help='Fork owner/repo for cross-fork PRs (fork_path)')
    p_sub.add_argument('--base-branch', default='master')
    p_sub.add_argument('--receipt', type=Path, help='Verification receipt JSON (mandatory for --execute)')
    p_sub.add_argument('--sync', type=Path, help='Live sync snapshot JSON (mandatory for --execute)')
    p_sub.add_argument('--max-sync-age-hours', type=float, default=24.0)
    p_sub.add_argument('--journal', type=Path, help='Durable submit journal JSON (mandatory for --execute)')
    mode_grp = p_sub.add_mutually_exclusive_group()
    mode_grp.add_argument('--dry-run', action='store_true', default=True, help='Preview payloads only (default)')
    mode_grp.add_argument('--execute', action='store_true', help='Actually execute AtomGit API writes')
    p_sub.add_argument('--no-create-issue', action='store_true')
    p_sub.add_argument('--output', type=Path)

    p_watch = sub.add_parser('watch', help='Read-only triage of open PRs using authoritative mergeable_state gates.')
    p_watch.add_argument('--repo', required=True)
    p_watch.add_argument('--author')
    p_watch.add_argument('--pr', action='append', type=int, default=[])
    p_watch.add_argument('--committer', action='append', default=[], help='Authorized committer login(s)')
    p_watch.add_argument('--recompile-hours', type=float, default=68.0)
    p_watch.add_argument('--output', type=Path)

    args = parser.parse_args(argv)
    if args.command == 'submit':
        pf = json.loads(args.preflight.read_text(encoding='utf-8'))
        rec = json.loads(args.receipt.read_text(encoding='utf-8')) if args.receipt else None
        sync_snap = json.loads(args.sync.read_text(encoding='utf-8')) if args.sync else None
        res = submit_pr(
            pf,
            repo=args.repo,
            head_branch=args.head_branch,
            base_branch=args.base_branch,
            fork_repo=args.fork_repo,
            receipt=rec,
            sync_snapshot=sync_snap,
            journal_path=args.journal,
            create_issue=not args.no_create_issue,
            execute=bool(args.execute),
            max_sync_age_hours=args.max_sync_age_hours,
        )
        if args.output:
            atomic_write_json(args.output, res)
        print(json.dumps({
            'mode': res['mode'],
            'repository': res['repository'],
            'tx_id': res.get('tx_id'),
            'issue_number': res.get('issue_number'),
            'pr_number': res.get('pr_number'),
            'compile_comment_accepted': res.get('compile_comment_accepted'),
        }, ensure_ascii=False))
        return 0

    res = watch_live(
        args.repo,
        author=args.author,
        pr_numbers=args.pr,
        authorized_committers=args.committer,
        recompile_hours=args.recompile_hours,
    )
    if args.output:
        atomic_write_json(args.output, res)
    print(json.dumps({
        'repository': res['repository'],
        'inspected_prs': res['inspected_prs'],
        'bucket_counts': {k: len(v) for k, v in res['buckets'].items()},
        'output': str(args.output) if args.output else None,
    }, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
