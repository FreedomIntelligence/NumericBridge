#!/usr/bin/env python3
"""Track diagnosis hypotheses, checks and stop conditions in diagnosis.json; render issues.md.
Call: python scripts/diagnosis_state.py init|add|next|record|conclude|decide|audit|decisions|render --state diagnosis.json ...
Input: acceptance or native-failure evidence, triage reports, hypotheses and check results.
Output: Durable state, the next diagnosis action, and an issues.md rendering.
Requires: Standard library; atomic rewrites; ruled-out hypotheses are never proposed again.

Details:
init --state S (--acceptance A.json | --native-failure N.json) [--triage T.json] [--case NAME] [--max-checks N]
  Native trigger: {"kind":"native_failure", "evidence":REF, "reproduction":REF}.
  Creates S (refuses to overwrite). Triage candidates become hypotheses H1..Hn in
  triage order with their check, cost and evidence.
add --state S --statement TEXT --check TEXT [--cost cpu|replay|native]
  [--source manual|community|localize|replay] [--parent H]  -> prints the new ID.
next --state S -> {"action":"recompare",hypotheses:[IDs]} for an active supported
  or confirmed config mismatch. Correct setup and rerun a comparable comparison.
  Otherwise return {"action":"check",hypothesis} for the first actionable hypothesis,
  or {"action":"refine",supported:[...]} for supported hypotheses without registered
  children. These actions can include confirmed_primary IDs alongside residual work.
  With no eligible diagnostic check, return {"action":"repair",hypotheses:[IDs]}
  for confirmed primary causes (handoff only if authorized), or {"action":"stop",reason}.
  None of these actions changes acceptance or grants resources.
record --state S --hypothesis H --label LABEL --finding TEXT [--evidence P ...]
  [--control TEXT] [--run-command TEXT] [--status STATUS] [--blocker access|budget|no_actionable_check]
  Label -> status: not_reproduced/ruled_out -> ruled_out; primary_cause_confirmed,
  secondary_factor_confirmed/config_corrected -> confirmed; unresolved -> blocked;
  replay_invalid -> open; other labels -> supported. --status overrides except for
  config_corrected: record it against the active config_mismatch with evidence of
  a comparable rerun (which can still fail); the original finding stays in checks.
  A blocked hypothesis needs --blocker; next still reports one without a blocker
  as a check when within the check budget.
conclude --state S --classification setup_capture|unsupported|expected_policy|
  inherent_difference|supported_defect|unresolved --summary TEXT [--next-check TEXT]
  [--root-cause RC1..RC6] [--error-propagation EP1..EP6]
  [--intervention INT1..INT6] [--hw-divergence-specific true|false]
decide --state S --hypothesis H --ownership OWNER --decision DECISION --reason REASON
  [--repository R] [--component C] [--target-branch B] [--upstream-main ST]
  [--upstream-release ST] [--upstream-pinned ST] [--pinned-ref REF] [--fixed-in VERSION]
  [--fixed-commit SHA] [--upgrade-blocker TEXT] [--draft PATH] [--check-item NAME=STATE ...]
  One contribution decision per confirmed or blocked hypothesis (replaces an earlier one).
  OWNER: library_defect|numerical_policy|environment|adapter|unlocalized.
  DECISION: pr_draft_main|backport_draft|record_only|no_action.
  REASON: still_present|fixed_upstream_backport|fixed_upstream_no_target|reference_semantics|
  benefit_measured|no_measured_benefit|matches_reference|environment_only|adapter_only|
  not_reproduced|unlocalized. ST: present|fixed|absent|unknown.
  PR-draft checks (NAME=pass|fail|na): applies_cleanly, repo_style_test,
  native_on_target, performance, template_body; a missing or failed check makes
  the draft incomplete.
audit --state S -> {"status":"ok"|"incomplete", problems:[...], drafts:"complete"|"incomplete"|"none",
  incomplete_drafts:[...]}; status is incomplete only for problems: a confirmed/blocked
  hypothesis without a decision, a blocked one without a blocker, a draft decision without
  repository/branch/draft, or no conclusion. A draft with missing checks does not fail
  the audit: it is listed in incomplete_drafts and submitted marked incomplete.
decisions --state S --output result/contribution-decisions.json  (derived; overwritten)
render --state S [--output issues.md]  (derived file; overwritten)
Labels: config_mismatch, config_corrected, replay_invalid, local_source_candidate, propagation_candidate,
amplification_supported, local_source_confirmed, primary_cause_confirmed,
secondary_factor_confirmed, not_reproduced, ruled_out, unresolved.
Exit: 0=ok (including next returning stop; read "action"), 1=audit found problems, 2=input error.
"""

__all__ = ['init', 'add', 'next_action', 'record', 'conclude', 'decide', 'audit', 'render']
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

LABELS = ('config_mismatch', 'config_corrected', 'replay_invalid', 'local_source_candidate',
          'propagation_candidate', 'amplification_supported', 'local_source_confirmed', 'primary_cause_confirmed',
          'secondary_factor_confirmed', 'not_reproduced', 'ruled_out', 'unresolved')
STATUS = {'not_reproduced': 'ruled_out', 'ruled_out': 'ruled_out', 'primary_cause_confirmed': 'confirmed',
          'secondary_factor_confirmed': 'confirmed', 'config_corrected': 'confirmed', 'unresolved': 'blocked',
          'replay_invalid': 'open'}
STATUSES = ('open', 'supported', 'confirmed', 'ruled_out', 'blocked')
CLASSES = ('setup_capture', 'unsupported', 'expected_policy', 'inherent_difference', 'supported_defect', 'unresolved')
COSTS = ('cpu', 'replay', 'native')
BLOCKERS = ('access', 'budget', 'no_actionable_check')
OWNERS = ('library_defect', 'numerical_policy', 'environment', 'adapter', 'unlocalized')
DECISIONS = ('pr_draft_main', 'backport_draft', 'record_only', 'no_action')
REASONS = ('still_present', 'existing_upstream_pr', 'fixed_upstream_backport', 'fixed_upstream_no_target',
           'reference_semantics', 'benefit_measured', 'no_measured_benefit', 'matches_reference',
           'environment_only', 'adapter_only', 'not_reproduced', 'unlocalized')
_UPSTREAM_PR_URL = re.compile(
    r'^https://(?:github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*'
    r'|gitcode\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/merge_requests/[1-9][0-9]*)$'
)
UPSTREAM = ('present', 'fixed', 'absent', 'unknown')
DRAFT_CHECKS = ('applies_cleanly', 'repo_style_test', 'native_on_target', 'performance', 'template_body')
DRAFT_DECISIONS = ('pr_draft_main', 'backport_draft')
ROOT_CAUSES = (
    'RC1_SEMANTICS_STATE', 'RC2_IMPL_LAYOUT', 'RC3_OP_ALGO',
    'RC4_PRECISION_SCALE', 'RC5_PARALLEL_NONDET', 'RC6_BACKEND_HW_ADAPT',
)
ERROR_PROPAGATIONS = (
    'EP1_SCALAR_MASKING', 'EP2_SILENT_LOGIT_OUTPUT', 'EP3_NAN_INF_EXPLOSION',
    'EP4_NONDET_EXEC_DRIFT', 'EP5_RL_SCORE_TRAIN_INSTAB', 'EP6_GUARDED_CORRUPTION',
)
INTERVENTIONS = (
    'INT1_BUG_FIX', 'INT2_PRECISION_SCALE_ALIGN', 'INT3_PARALLEL_CONFIG_ALIGN',
    'INT4_DETERMINISM_CTRL', 'INT5_FAIL_FAST_GUARD_FALLBACK', 'INT6_KERNEL_LOWERING_REWRITE',
)
DISALLOWED_UPSTREAM_REPOSITORIES = frozenset({
    'freedomintelligence/numericbridge',
    'freedomintelligence/numericbridge-admin',
    'freedomintelligence/numericbridge-site',
})
_TAG_LIKE_BRANCH = re.compile(r'^v?\d+\.\d+\.\d+(?:[.-][A-Za-z0-9.]+)?$', re.I)
_DISALLOWED_BASE_BRANCH = re.compile(
    r'(?:^|/)(?:tags|refs)/|^(?:community-|local-|numericbridge-|fix/|feat/|pr-)|backport',
    re.I,
)


def _is_disallowed_upstream_repository(repository):
    if not isinstance(repository, str):
        return False
    cleaned = repository.strip()
    for prefix in ('https://github.com/', 'http://github.com/', 'git@github.com:'):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    cleaned = cleaned.strip('/')
    if cleaned.lower().endswith('.git'):
        cleaned = cleaned[:-4]
    return cleaned.casefold() in DISALLOWED_UPSTREAM_REPOSITORIES


def _is_disallowed_base_branch(base_branch):
    if not isinstance(base_branch, str) or not base_branch.strip():
        return False
    cleaned = base_branch.strip()
    return bool(_TAG_LIKE_BRANCH.fullmatch(cleaned) or _DISALLOWED_BASE_BRANCH.search(cleaned))


def _now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _read(path):
    with open(path) as stream:
        state = json.load(stream)
    if state.get('kind') != 'diagnosis' or state.get('schema_version') != 1:
        raise ValueError('not a diagnosis state file')
    return state


def _write(path, state):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False, allow_nan=False) + '\n')
    tmp.replace(path)


def _hypothesis(state, hid):
    for h in state['hypotheses']:
        if h['id'] == hid:
            return h
    raise ValueError('unknown hypothesis: ' + hid)


def init(path, acceptance=None, triage=None, case=None, max_checks=None, *, native_failure=None):
    if Path(path).exists():
        raise ValueError('state exists: ' + str(path))
    if (acceptance is None) == (native_failure is None):
        raise ValueError('provide exactly one of acceptance or native_failure')
    if native_failure is not None:
        if not isinstance(native_failure, dict) or native_failure.get('kind') != 'native_failure':
            raise ValueError('expected a native_failure trigger')
        evidence, reproduction = (native_failure.get(key) for key in ('evidence', 'reproduction'))
        if ('verdict' in native_failure or not all(isinstance(ref, str) and ref.strip()
                                                   for ref in (evidence, reproduction))
                or evidence.strip() == reproduction.strip()):
            raise ValueError('native_failure needs original and separate reproduction evidence, with no acceptance verdict')
        trigger = dict(kind='native_failure', evidence=evidence, reproduction=reproduction)
    else:
        trigger = dict(verdict=acceptance.get('verdict'), profile=acceptance.get('profile'),
                       failing=acceptance.get('failing', []), route=acceptance.get('route'))
    state = dict(kind='diagnosis', schema_version=1, case=case, created=_now(), max_checks=max_checks,
                 trigger=trigger, hypotheses=[], checks=[], conclusion=None)
    for c in (triage or {}).get('candidates', []):
        add(state, c['cause'], c['check'], c.get('cost', 'native'), 'triage', evidence=c.get('evidence'))
    _write(path, state)
    return state


def add(state, statement, check, cost='native', source='manual', parent=None, evidence=None):
    if cost not in COSTS:
        raise ValueError('cost must be cpu|replay|native')
    if parent is not None:
        _hypothesis(state, parent)
    hid = f"H{len(state['hypotheses']) + 1}"
    state['hypotheses'].append(dict(id=hid, statement=statement, check=check, cost=cost, source=source,
                                    parent=parent, status='open', label=None,
                                    **({'evidence': evidence} if evidence is not None else {})))
    return hid


def _active_config(hypothesis):
    return hypothesis['label'] == 'config_mismatch' and hypothesis['status'] in ('supported', 'confirmed')


def next_action(state):
    hyps = state['hypotheses']
    config = [h['id'] for h in hyps if _active_config(h)]
    if config:
        return dict(action='recompare', reason='correct setup or capture, then rerun the comparison', hypotheses=config)
    primary = [h['id'] for h in hyps if h['status'] == 'confirmed' and h['label'] == 'primary_cause_confirmed']
    residual_context = dict(confirmed_primary=primary) if primary else {}
    limit = state.get('max_checks')
    budget_spent = limit is not None and len(state['checks']) >= limit
    if not budget_spent:
        open_ = [h for h in hyps if h['status'] == 'open']
        if open_:
            return dict(action='check', hypothesis=open_[0], **residual_context)
        unblocked = [h for h in hyps if h['status'] == 'blocked' and not h.get('blocker')]
        if unblocked:
            return dict(action='check', hypothesis=unblocked[0],
                        reason='blocked without a recorded blocker: run its next check, or record access, budget '
                               'or no_actionable_check', **residual_context)
        children = {h['parent'] for h in hyps if h['parent']}
        supported = [h for h in hyps if h['status'] == 'supported' and h['id'] not in children]
        if supported:
            return dict(action='refine', supported=supported,
                        reason='add a narrower child hypothesis or run interventions for a supported hypothesis',
                        **residual_context)
    if primary:
        reason = 'primary cause confirmed; hand off within grant and verify the original workload'
        if budget_spent:
            reason = 'diagnostic check budget spent; ' + reason
        return dict(action='repair', reason=reason, hypotheses=primary)
    if budget_spent:
        return dict(action='stop', reason='check budget spent')
    secondary = [h['id'] for h in hyps if h['status'] == 'confirmed' and h['label'] == 'secondary_factor_confirmed']
    return dict(action='stop', reason=('secondary factors confirmed; unless acceptance is restored, open a child '
                                       'hypothesis for the remaining difference before delivering')
                if secondary else 'no actionable hypothesis remains', hypotheses=secondary)


def record(state, hid, label, finding, evidence=(), control=None, command=None, status=None, blocker=None):
    if label not in LABELS:
        raise ValueError('unknown label: ' + label)
    h = _hypothesis(state, hid)
    evidence = list(evidence)
    if label == 'config_corrected':
        if not _active_config(h):
            raise ValueError('config_corrected requires an active config_mismatch hypothesis')
        if status not in (None, 'confirmed') or blocker is not None:
            raise ValueError('config_corrected must be confirmed and unblocked')
        if not evidence or not all(isinstance(ref, str) and ref.strip() for ref in evidence):
            raise ValueError('config_corrected requires comparable rerun evidence')
    status = status or STATUS.get(label, 'supported')
    if status not in STATUSES:
        raise ValueError('unknown status: ' + status)
    if blocker is not None and blocker not in BLOCKERS:
        raise ValueError('blocker must be one of ' + '|'.join(BLOCKERS))
    if status == 'blocked':
        h['blocker'] = blocker
    else:
        h.pop('blocker', None)
    cid = f"C{len(state['checks']) + 1}"
    state['checks'].append(dict(id=cid, hypothesis=hid, at=_now(), label=label, finding=finding,
                                evidence=evidence, control=control, command=command))
    h.update(status=status, label=label)
    return cid


def _normalize_taxonomy(root_cause=None, error_propagation=None, intervention=None, hw_divergence_specific=None):
    if root_cause is None and error_propagation is None and intervention is None and hw_divergence_specific is None:
        return None
    tax = {}
    for value, allowed, field in (
        (root_cause, ROOT_CAUSES, 'root_cause'),
        (error_propagation, ERROR_PROPAGATIONS, 'error_propagation'),
        (intervention, INTERVENTIONS, 'intervention'),
    ):
        if value is not None:
            if value not in allowed:
                raise ValueError(f'{field} must be one of ' + '|'.join(allowed))
            tax[field] = value
    if hw_divergence_specific is not None:
        if isinstance(hw_divergence_specific, bool):
            tax['hw_divergence_specific'] = hw_divergence_specific
        elif isinstance(hw_divergence_specific, str) and hw_divergence_specific.strip().lower() in ('true', 'false'):
            tax['hw_divergence_specific'] = hw_divergence_specific.strip().lower() == 'true'
        else:
            raise ValueError('hw_divergence_specific must be true or false')
    return tax


def conclude(state, classification, summary, next_check=None, *,
             root_cause=None, error_propagation=None, intervention=None, hw_divergence_specific=None):
    if classification not in CLASSES:
        raise ValueError('classification must be one of ' + '|'.join(CLASSES))
    entry = dict(classification=classification, summary=summary, next_check=next_check, at=_now())
    tax = _normalize_taxonomy(root_cause, error_propagation, intervention, hw_divergence_specific)
    if tax is not None:
        entry['taxonomy'] = tax
    state['conclusion'] = entry


def decide(state, hid, ownership, decision, reason, repository=None, component=None, target_branch=None,
           upstream=None, pinned_ref=None, fixed_in=None, fixed_commit=None, upgrade_blocker=None,
           draft=None, checks=None, *, operator_verdict=None, existing_pr=None, existing_case=None):
    h = _hypothesis(state, hid)
    for value, allowed, name in ((ownership, OWNERS, 'ownership'), (decision, DECISIONS, 'decision'),
                                 (reason, REASONS, 'reason')):
        if value not in allowed:
            raise ValueError(f'{name} must be one of ' + '|'.join(allowed))
    upstream = dict(upstream or {})
    if set(upstream) - {'main', 'latest_release', 'pinned'} or not set(upstream.values()) <= set(UPSTREAM):
        raise ValueError('upstream states use main, latest_release, pinned with ' + '|'.join(UPSTREAM))
    checks = dict(checks or {})
    if set(checks) - set(DRAFT_CHECKS) or not set(checks.values()) <= {'pass', 'fail', 'na'}:
        raise ValueError('draft checks use ' + ', '.join(DRAFT_CHECKS) + ' with pass|fail|na')
    if fixed_commit is not None and not (len(fixed_commit) == 40 and all(c in '0123456789abcdef' for c in fixed_commit)):
        raise ValueError('fixed commit must be a full lowercase SHA-1')
    if existing_pr is not None:
        if not isinstance(existing_pr, str) or not _UPSTREAM_PR_URL.fullmatch(existing_pr.strip()):
            raise ValueError('existing_pr must be a canonical GitHub pull request or GitCode merge request URL')
        existing_pr = existing_pr.strip()
    if existing_case is not None:
        if not isinstance(existing_case, str) or not existing_case.strip():
            raise ValueError('existing_case must be a non-empty case identifier')
        existing_case = existing_case.strip()
    if ((decision in DRAFT_DECISIONS or ownership in ('library_defect', 'numerical_policy'))
            and _is_disallowed_upstream_repository(repository)):
        raise ValueError(
            f'{repository!r} is a NumericBridge repository, not an upstream repair target; '
            'record case-local operator policies in the evaluation instead of targeting NumericBridge')
    if decision in DRAFT_DECISIONS and _is_disallowed_base_branch(target_branch):
        raise ValueError(
            f'{target_branch!r} looks like a version tag or invented backport branch, not a real upstream PR base branch; '
            'use decision=record_only with reason=fixed_upstream_no_target when upstream main is already fixed and no '
            'maintained release branch exists')
    entry = dict(hypothesis=hid, statement=h['statement'], status=h['status'], ownership=ownership,
                 decision=decision, reason=reason, repository=repository, component=component,
                 target_branch=target_branch, upstream=upstream, pinned_ref=pinned_ref, fixed_in=fixed_in,
                 fixed_commit=fixed_commit, upgrade_blocker=upgrade_blocker, draft=draft, checks=checks, at=_now())
    if operator_verdict is not None:
        if not isinstance(operator_verdict, str) or not operator_verdict.strip():
            raise ValueError('operator_verdict must be a non-empty file path')
        entry['operator_verdict'] = operator_verdict.strip()
    if existing_pr is not None:
        entry['existing_pr'] = existing_pr
    if existing_case is not None:
        entry['existing_case'] = existing_case
    if decision in DRAFT_DECISIONS:
        entry['draft_status'] = 'complete' if all(checks.get(k) in ('pass', 'na') for k in DRAFT_CHECKS) else 'incomplete'
    state.setdefault('decisions', {})[hid] = entry
    return entry


def _resolve_file(case_dir, ref):
    path = Path(ref)
    if not path.is_absolute():
        path = Path(case_dir) / path
    return path if path.is_file() and path.stat().st_size > 0 else None


def audit(state, *, case_dir=None):
    problems, incomplete = [], []
    decisions = state.get('decisions', {})
    confirmed_ids = set()
    for h in state['hypotheses']:
        if h['status'] == 'confirmed':
            confirmed_ids.add(h['id'])
        if h['status'] == 'blocked' and not h.get('blocker'):
            problems.append(f"{h['id']}: blocked without a blocker; run its next check or record why none is possible")
        if h['status'] in ('confirmed', 'blocked') and h['id'] not in decisions:
            problems.append(f"{h['id']}: no contribution decision")
    for hid, d in decisions.items():
        if d['decision'] in DRAFT_DECISIONS:
            missing = [k for k in ('repository', 'target_branch', 'draft') if not d.get(k)]
            if missing:
                problems.append(f"{hid}: {d['decision']} needs " + ', '.join(missing))
            elif _is_disallowed_base_branch(d.get('target_branch')):
                problems.append(
                    f"{hid}: {d.get('target_branch')!r} looks like a version tag or invented backport branch, "
                    'not a real upstream PR base branch')
            elif case_dir is not None and _resolve_file(case_dir, d['draft']) is None:
                problems.append(f"{hid}: draft file missing or empty: {d['draft']!r}")
            if d['decision'] == 'backport_draft' and not d.get('upgrade_blocker'):
                problems.append(f'{hid}: backport_draft requires an explicit upgrade_blocker')
            if d.get('draft_status') != 'complete':
                incomplete.append(dict(hypothesis=hid, missing=[k for k in DRAFT_CHECKS
                                                                if d['checks'].get(k) not in ('pass', 'na')]))
        if d['ownership'] in ('library_defect', 'numerical_policy') and not d.get('repository'):
            problems.append(f'{hid}: library ownership needs a repository')
        if ((d['decision'] in DRAFT_DECISIONS or d['ownership'] in ('library_defect', 'numerical_policy'))
                and _is_disallowed_upstream_repository(d.get('repository'))):
            problems.append(
                f"{hid}: {d.get('repository')!r} is a NumericBridge repository, not an upstream repair target")
        if d['reason'] == 'existing_upstream_pr':
            pr_ref = d.get('existing_pr')
            if not isinstance(pr_ref, str) or not _UPSTREAM_PR_URL.fullmatch(pr_ref.strip()):
                problems.append(f'{hid}: existing_upstream_pr requires a canonical --existing-pr URL')
        if d['ownership'] == 'library_defect' and d['decision'] not in DRAFT_DECISIONS:
            if d['reason'] == 'existing_upstream_pr':
                pass
            elif d['reason'] == 'still_present' or (d.get('upstream') or {}).get('main') == 'present':
                problems.append(
                    f"{hid}: library_defect still present upstream requires pr_draft_main or backport_draft "
                    f"(or record_only with reason=existing_upstream_pr and --existing-pr URL), not {d['decision']}")
            elif d['reason'] == 'fixed_upstream_backport' and not d.get('upgrade_blocker'):
                problems.append(
                    f"{hid}: fixed_upstream_backport requires backport_draft or an explicit upgrade_blocker")
        if d['ownership'] == 'numerical_policy' and d.get('status') == 'confirmed' and d['reason'] not in ('not_reproduced', 'unlocalized'):
            verdict_ref = d.get('operator_verdict')
            if not isinstance(verdict_ref, str) or not verdict_ref.strip():
                problems.append(f'{hid}: confirmed numerical_policy requires --operator-verdict citing an operator_verdict.py report')
            elif case_dir is not None:
                saved = _resolve_file(case_dir, verdict_ref)
                if saved is None:
                    problems.append(f"{hid}: operator_verdict file missing or empty: {verdict_ref!r}")
                else:
                    try:
                        report = json.loads(saved.read_text(encoding='utf-8'))
                        if (not isinstance(report, dict) or report.get('kind') != 'operator-verdict'
                                or report.get('schema_version') != 1
                                or report.get('reading') not in ('a_deviates', 'b_deviates', 'shared_policy', 'not_the_source')):
                            problems.append(f"{hid}: operator_verdict {verdict_ref!r} is not a valid operator_verdict.py report")
                    except (OSError, ValueError) as exc:
                        problems.append(f"{hid}: cannot read operator_verdict {verdict_ref!r}: {exc}")
        if d['reason'] in ('fixed_upstream_backport', 'fixed_upstream_no_target') and not (d.get('fixed_in') or d.get('fixed_commit')):
            problems.append(f'{hid}: fixed upstream needs fixed_in or fixed_commit')
    if case_dir is not None:
        for check in state.get('checks', []):
            if check.get('hypothesis') not in confirmed_ids:
                continue
            for ref in check.get('evidence', []):
                if _resolve_file(case_dir, ref) is None:
                    problems.append(f"{check['id']}: evidence file missing or empty: {ref!r}")
    if not state.get('conclusion'):
        problems.append('no conclusion recorded')
    drafts = [d for d in decisions.values() if d['decision'] in DRAFT_DECISIONS]
    return dict(status='ok' if not problems else 'incomplete', problems=problems,
                drafts='none' if not drafts else 'incomplete' if incomplete else 'complete',
                incomplete_drafts=incomplete)


def export_decisions(state, *, case_dir=None):
    return dict(kind='contribution-decisions', schema_version=1, case=state.get('case'),
                decisions=[state.get('decisions', {})[h['id']] for h in state['hypotheses']
                           if h['id'] in state.get('decisions', {})],
                audit=audit(state, case_dir=case_dir))


def render(state):
    t = state['trigger']
    lines = [f"# Issue: {state.get('case') or 'diagnosis'}", '']
    if t.get('kind') == 'native_failure':
        lines.append(f"- Trigger: native failure (not an acceptance verdict). "
                     f"[Original evidence]({t['evidence']}), [reproduction]({t['reproduction']}).")
    else:
        lines.append(f"- Trigger: acceptance `{t.get('verdict')}` ({t.get('profile')}), "
                     f"failing: {', '.join(t.get('failing') or []) or 'none'}")
    c = state.get('conclusion')
    if c:
        lines += [f"- Conclusion: **{c['classification']}** — {c['summary']}"]
        if isinstance(c.get('taxonomy'), dict) and c['taxonomy']:
            t_map = c['taxonomy']
            parts = [f"{k}={t_map[k]}" for k in ('root_cause', 'error_propagation', 'intervention', 'hw_divergence_specific') if k in t_map]
            if parts:
                lines.append(f"- Taxonomy: {', '.join(parts)}")
        if c.get('next_check'):
            lines.append(f"- Next check: {c['next_check']}")
    nxt = next_action(state)
    lines += [f"- Workflow state: {nxt['action']}" + (f" ({nxt.get('reason')})" if nxt.get('reason') else ''), '',
              '## Hypotheses', '', '| ID | Status | Label | Statement | Check | Cost |', '|---|---|---|---|---|---|']
    for h in state['hypotheses']:
        statement = h['statement'] + (f" (child of {h['parent']})" if h['parent'] else '')
        status = h['status'] + (f" ({h['blocker']})" if h.get('blocker') else '')
        lines.append(f"| {h['id']} | {status} | {h['label'] or ''} | {statement} | {h['check']} | {h['cost']} |")
    lines += ['', '## Checks', '']
    for k in state['checks']:
        ev = ', '.join(f'[{Path(p).name}]({p})' for p in k['evidence'])
        lines.append(f"- {k['id']} ({k['at']}) {k['hypothesis']} → `{k['label']}`: {k['finding']}"
                     + (f" Control: {k['control']}." if k.get('control') else '') + (f" Evidence: {ev}" if ev else ''))
    decisions = state.get('decisions', {})
    if decisions:
        lines += ['', '## Contribution decisions', '', '| ID | Ownership | Decision | Reason | Target | Draft |',
                  '|---|---|---|---|---|---|']
        for hid, d in decisions.items():
            target = ' '.join(x for x in (d.get('repository'), d.get('target_branch')) if x)
            lines.append(f"| {hid} | {d['ownership']} | {d['decision']} | {d['reason']} | {target} | "
                         f"{d.get('draft_status', '')} |")
    ruled = [h for h in state['hypotheses'] if h['status'] == 'ruled_out']
    if ruled:
        lines += ['', '## Ruled out', ''] + [f"- {h['id']}: {h['statement']}" for h in ruled]
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('init', 'add', 'next', 'record', 'conclude', 'decide', 'audit',
                                             'decisions', 'render'))
    parser.add_argument('--state', required=True)
    entry = parser.add_mutually_exclusive_group()
    entry.add_argument('--acceptance')
    entry.add_argument('--native-failure')
    for name in ('triage', 'case', 'statement', 'check', 'source', 'parent', 'hypothesis',
                 'label', 'finding', 'control', 'status', 'classification', 'summary', 'next-check', 'output',
                 'blocker', 'ownership', 'decision', 'reason', 'repository', 'component', 'target-branch',
                 'upstream-main', 'upstream-release', 'upstream-pinned', 'pinned-ref', 'fixed-in', 'fixed-commit',
                 'upgrade-blocker', 'draft', 'operator-verdict', 'existing-pr', 'existing-case', 'case-dir',
                 'root-cause', 'error-propagation', 'intervention', 'hw-divergence-specific'):
        parser.add_argument('--' + name)
    parser.add_argument('--run-command', dest='run_command')
    parser.add_argument('--cost', default='native')
    parser.add_argument('--max-checks', type=int)
    parser.add_argument('--evidence', action='append', default=[])
    parser.add_argument('--check-item', '--check-state', dest='check_items', action='append', default=[],
                        help='PR-draft check NAME=pass|fail|na (decide)')
    args = parser.parse_args(argv)
    try:
        if args.command == 'init':
            load = lambda p: json.loads(Path(p).read_text())
            init(args.state, load(args.acceptance) if args.acceptance else None,
                 load(args.triage) if args.triage else None, args.case, args.max_checks,
                 native_failure=load(args.native_failure) if args.native_failure else None)
            print(json.dumps(next_action(_read(args.state)), ensure_ascii=False))
            return 0
        state = _read(args.state)
        if args.command == 'add':
            print(add(state, args.statement, args.check, args.cost, args.source or 'manual', args.parent))
        elif args.command == 'record':
            print(record(state, args.hypothesis, args.label, args.finding, args.evidence, args.control,
                         args.run_command, args.status, args.blocker))
        elif args.command == 'decide':
            upstream = {k: v for k, v in (('main', args.upstream_main), ('latest_release', args.upstream_release),
                                          ('pinned', args.upstream_pinned)) if v}
            checks = dict(item.split('=', 1) for item in args.check_items)
            print(json.dumps(decide(state, args.hypothesis, args.ownership, args.decision, args.reason,
                                    args.repository, args.component, args.target_branch, upstream, args.pinned_ref,
                                    args.fixed_in, args.fixed_commit, args.upgrade_blocker, args.draft, checks,
                                    operator_verdict=args.operator_verdict, existing_pr=args.existing_pr,
                                    existing_case=args.existing_case),
                             ensure_ascii=False))
        elif args.command == 'audit':
            result = audit(state, case_dir=args.case_dir)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result['status'] == 'ok' else 1
        elif args.command == 'decisions':
            text = json.dumps(export_decisions(state, case_dir=args.case_dir), indent=2, ensure_ascii=False) + '\n'
            if args.output:
                Path(args.output).write_text(text)
            else:
                sys.stdout.write(text)
            return 0
        elif args.command == 'conclude':
            conclude(state, args.classification, args.summary, args.next_check,
                     root_cause=args.root_cause, error_propagation=args.error_propagation,
                     intervention=args.intervention, hw_divergence_specific=args.hw_divergence_specific)
        elif args.command == 'next':
            result = next_action(state)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        elif args.command == 'render':
            text = render(state)
            if args.output:
                Path(args.output).write_text(text)
            else:
                sys.stdout.write(text)
            return 0
        _write(args.state, state)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
