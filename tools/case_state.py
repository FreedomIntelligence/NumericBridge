#!/usr/bin/env python3
"""Validate a case checkpoint (case-state.json) against the fixed status and field set.
Call: validate(state, request=None, case_dir=None); CLI: python scripts/case_state.py check|template --state case-state.json
Use check --request request.json to verify the confirmed goal and sharing decision.
Local completion reads the report and evidence relative to the checkpoint directory (case_dir).
Use a confirmed request for file-backed completion. Without case_dir, validation is structural only.
Input: case-state.json written at each stage change.
Output: {"status":"ok"|"invalid", "problems":[...]} (check) or a new template (template).
Requires: Standard library.

Details:
status: in_progress|needs_human|done|partial. Required fields: status, stage, next_action,
running_jobs (list of {host, job_or_pid, check_command}), sessions (int >= 1), delivery_summary.
needs_human requires access_blocker (what the user must provide); done and partial require
delivery (report path); partial also requires open_items (non-empty list). Every in_progress
checkpoint needs a concrete next_action. Job entries need a host, a job ID or positive PID,
and a status-check command. Done requires next_action=null. When the request records share
consent, resolve community_contribution before closing. Pending review does not block completion.
Other fields may not replace these names (e.g. completed, active_jobs, waiting_jobs are rejected).
delivery_summary schema_version 1:
- original: {verdict, verification, evidence}. Verdicts follow acceptance.py
  (pass|gap|fail|noise_limited|incomplete), plus not_run. Verification is
  supported_native for an observed original-workload verdict, not_run otherwise.
  evidence is a list of report references. An incomplete verdict can cite partial
  native evidence; not_run cannot claim verification or acceptance evidence.
  With not_run, original.native_failure may carry the diagnosis trigger
  {kind: "native_failure", evidence: REF, reproduction: DISTINCT_REF}.
- delivery: {outcome, evidence}. Outcomes are acceptance_passed,
  acceptance_restored, acceptance_retested, bounded_attribution and partial.
  Pass and gap both meet acceptance. Restored and retested require original.baseline
  with an earlier nonpassing supported-native verdict and separate evidence.
- candidates: [{id, focused, original_relation, evidence, ...}]. Focused status
  pass|fail|not_run concerns only the candidate's targeted regression. The
  relationship to the original is independent|unproven|contributing_cause|
  verified_fix. Independent means assessed apart from the original, not proof
  of absence of causation. Contributing cause needs relationship_evidence;
  verified_fix needs focused pass and candidate-specific supported-native
  original_workload evidence of pass or gap, not reused focused evidence.
  target_commit and patch_sha256 are optional together but required for receipts.
- community (optional): [{receipt_binding, review_state}] for current candidate
  versions only. A binding must match its receipt digest and every listed
  candidate's target commit and patch SHA-256. An empty candidates list binds
  only the draft, not a patch. Receipts do not change any numerical verdict.
  End the contribution stage with a receipt matching community_draft_sha256,
  or community_local_only={draft_sha256, reason}. Use a null digest only if no
  draft was prepared. This check does not contact intake or wait for review.
- completion_goal (top level, optional): restore_original_acceptance or
  repair_defect_and_restore_acceptance. For a changed result set delivery.candidate_id
  to the exact verified_fix with matching original_workload evidence. Its base_sha256
  and patch_sha256 (or change_sha256) must match the tested_identity in the acceptance
  report and request.original_contract. A changed result needs focused_report
  for the exact change, with distinct fail-before and pass-after artifacts and
  the requested defect_id if specified. For restore_original_acceptance only,
  an unchanged accepted run can close; use acceptance_retested after a failure.

New requests record failure_policy (diagnose by default, or explicit
measure_only) in both request and checkpoint. A diagnosed fail delivered as
bounded attribution requires delivery_summary.delivery.diagnosis_evidence.
Older records without a policy keep their original validation contract.

Done or partial delivery requires reconciled jobs. Done cannot claim
outcome=partial or carry required open_items. Partial names the resume condition.
`template` initializes the delivery summary.
CLI exit: 0=ok, 1=invalid, 2=input error.
"""

__all__ = ['validate', 'template', 'summarize_telemetry']
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys

from tools.community_search import validate_search_receipt as _validate_search_receipt
from tools.contribution_contract import COMMIT as _COMMIT, DIGEST as _DIGEST, SLUG as _SLUG, intake_mode
from tools.environment_receipt import validate_receipt as _validate_env_receipt
from tools.operator_optimization import check as _check_operator_opt

STATUSES = ('in_progress', 'needs_human', 'done', 'partial')
STAGES = ('request', 'community_lookup', 'environment', 'comparison', 'diagnosis', 'repair',
          'operator_optimization', 'delivery', 'community_contribution')
REQUIRED = ('status', 'stage', 'next_action', 'running_jobs', 'sessions', 'delivery_summary')
REJECTED = {'active_jobs': 'running_jobs', 'waiting_jobs': 'running_jobs', 'native_jobs': 'running_jobs',
            'completed': 'status=done', 'finished': 'status=done'}


_RESTORE_ACCEPTANCE = 'restore_original_acceptance'
_REPAIR_DEFECT = 'repair_defect_and_restore_acceptance'
_COMPLETION_GOALS = (_RESTORE_ACCEPTANCE, _REPAIR_DEFECT)
_FAILURE_POLICIES = ('diagnose', 'measure_only')
_ACCEPTED = ('pass', 'gap')
_NONPASSING = ('fail', 'noise_limited')
_ACCEPTED_OUTCOMES = ('acceptance_passed', 'acceptance_restored', 'acceptance_retested')
_OUTCOMES = _ACCEPTED_OUTCOMES + ('bounded_attribution', 'partial')
_FOCUSED = ('pass', 'fail', 'not_run')
_RELATIONS = ('independent', 'unproven', 'contributing_cause', 'verified_fix')
_REVIEW_STATES = ('pending_review', 'needs_information', 'accepted', 'declined', 'published')
_PATCH_PR_DRAFT_POLICIES = ('required_on_library_defect',)
_CONTRIBUTION_DECISION_POLICIES = ('required_on_diagnosis',)
_UPSTREAM_FILING_POLICIES = ('maintainers_only',)
_DRAFT_DECISIONS = ('pr_draft_main', 'backport_draft')
_EXECUTION_MODES = ('stock', 'patched', 'operator_policy')


def _matches(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _checkable_job(row):
    if not isinstance(row, dict):
        return False
    job = row.get('job_or_pid')
    return (_nonblank(row.get('host')) and _nonblank(row.get('check_command'))
            and (_nonblank(job) or (type(job) is int and job > 0)))


def _evidence(row, key, path, problems, *, required=False):
    refs = row.get(key, [])
    if not isinstance(refs, list) or not all(isinstance(ref, str) and ref.strip() == ref and ref for ref in refs):
        problems.append(f'{path}.{key} must be a list of non-empty evidence references')
        return []
    if required and not refs:
        problems.append(f'{path}.{key} must include evidence')
    return refs


def _workload(row, path, problems):
    if not isinstance(row, dict):
        problems.append(f'{path} must be an object')
        return None, []
    verdict = row.get('verdict')
    if verdict not in _ACCEPTED + _NONPASSING + ('incomplete', 'not_run'):
        problems.append(f'{path}.verdict must be an acceptance verdict or not_run')
    verification = row.get('verification')
    if verification not in ('supported_native', 'not_run'):
        problems.append(f'{path}.verification must be supported_native or not_run')
    observed = verdict in _ACCEPTED + _NONPASSING
    refs = _evidence(row, 'evidence', path, problems, required=observed or verification == 'supported_native')
    if observed and verification != 'supported_native':
        problems.append(f'{path} observed verdict requires supported_native verification')
    if verdict == 'not_run' and (verification != 'not_run' or refs):
        problems.append(f'{path} not_run cannot claim verification or acceptance evidence')
    if verification == 'not_run' and refs and verdict != 'not_run':
        problems.append(f'{path} cannot cite acceptance evidence with not_run verification')
    return verdict, refs


def _version(row, path, problems, *, required=False):
    target, patch = row.get('target_commit'), row.get('patch_sha256')
    if required or 'target_commit' in row or 'patch_sha256' in row:
        if not _matches(_COMMIT, target) or not _matches(_DIGEST, patch):
            problems.append(f'{path} requires a full target_commit and patch_sha256 together')
            return None
        return target, patch
    return None


def _candidates(rows, path, problems):
    if not isinstance(rows, list):
        problems.append(f'{path} must be a list')
        return {}
    current = {}
    for i, candidate in enumerate(rows):
        name = f'{path}[{i}]'
        if not isinstance(candidate, dict):
            problems.append(f'{name} must be an object')
            continue
        cid = candidate.get('id')
        version = _version(candidate, name, problems)
        if not _matches(_SLUG, cid) or len(cid) > 120 or cid in current:
            problems.append(f'{name}.id must be a unique candidate slug')
        else:
            current[cid] = version
        focused = candidate.get('focused')
        if focused not in _FOCUSED:
            problems.append(f'{name}.focused must be one of ' + '|'.join(_FOCUSED))
        refs = _evidence(candidate, 'evidence', name, problems, required=focused in ('pass', 'fail'))
        if focused == 'not_run' and refs:
            problems.append(f'{name} focused not_run cannot claim focused test evidence')
        relation = candidate.get('original_relation')
        if relation not in _RELATIONS:
            problems.append(f'{name}.original_relation must be one of ' + '|'.join(_RELATIONS))
        causal_refs = _evidence(candidate, 'relationship_evidence', name, problems,
                                required=relation == 'contributing_cause')
        if relation == 'contributing_cause' and set(causal_refs) & set(refs):
            problems.append(f'{name}.relationship_evidence must not reuse focused regression evidence')
        end_to_end = None
        if 'original_workload' in candidate:
            end_to_end, original_refs = _workload(candidate['original_workload'], name + '.original_workload', problems)
            if set(original_refs) & set(refs):
                problems.append(f'{name}.original_workload must not reuse focused regression evidence')
        if relation == 'verified_fix' and (focused != 'pass' or end_to_end not in _ACCEPTED):
            problems.append(f'{name} verified_fix requires focused pass and candidate-specific original_workload pass or gap')
        if relation in ('independent', 'unproven') and end_to_end in _ACCEPTED:
            problems.append(f'{name} focused-only relationship cannot claim an original_workload pass or gap')
    return current


def _is_intake(destination):
    try:
        return intake_mode(destination) != 'local_only'
    except ValueError:
        return False


def _community(rows, current, path, problems):
    if not isinstance(rows, list):
        problems.append(f'{path} must be a list')
        return
    receipts = set()
    for i, receipt in enumerate(rows):
        name = f'{path}[{i}]'
        if not isinstance(receipt, dict) or not isinstance(receipt.get('receipt_binding'), dict):
            problems.append(f'{name} needs a receipt_binding object')
            continue
        if receipt.get('review_state') not in _REVIEW_STATES:
            problems.append(f'{name}.review_state must be one of ' + '|'.join(_REVIEW_STATES))
        binding = receipt['receipt_binding']
        name += '.receipt_binding'
        if type(binding.get('schema_version')) is not int or binding['schema_version'] != 1:
            problems.append(f'{name}.schema_version must be 1')
        if not _is_intake(binding.get('destination')):
            problems.append(f'{name}.destination must be a NumericBridge intake URL')
        digest, receipt_id = binding.get('draft_sha256'), binding.get('receipt_id')
        if not _matches(_DIGEST, digest) or receipt_id != f'submission-{digest}':
            problems.append(f'{name}.receipt_id must match draft_sha256')
        elif receipt_id in receipts:
            problems.append(f'{name}.receipt_id must be unique')
        else:
            receipts.add(receipt_id)
        bound = binding.get('candidates')
        if not isinstance(bound, list):
            problems.append(f'{name}.candidates must be a list (empty for a draft-only receipt)')
            continue
        ids = set()
        for j, row in enumerate(bound):
            item = f'{name}.candidates[{j}]'
            if not isinstance(row, dict):
                problems.append(f'{item} must be an object')
                continue
            cid = row.get('candidate_id')
            version = _version(row, item, problems, required=True)
            if not _matches(_SLUG, cid) or len(cid) > 120:
                problems.append(f'{item}.candidate_id must be a candidate slug')
            elif cid in ids:
                problems.append(f'{item}.candidate_id must be unique within the receipt')
            elif cid not in current:
                problems.append(f'{item}.candidate_id must identify a current candidate')
            elif version is not None and current[cid] != version:
                problems.append(f'{item} target_commit and patch_sha256 must match the current candidate')
            if isinstance(cid, str):
                ids.add(cid)
            tested, tested_patch = row.get('tested_commit'), row.get('tested_patch_sha256')
            if (tested is not None or tested_patch is not None) and (
                    not _matches(_COMMIT, tested) or not _matches(_DIGEST, tested_patch)):
                problems.append(f'{item} requires both tested_commit and tested_patch_sha256, or neither')


def _native_failure(trigger, path, problems):
    if not isinstance(trigger, dict) or trigger.get('kind') != 'native_failure' or 'verdict' in trigger:
        problems.append(f'{path} must be a native_failure trigger without an acceptance verdict')
        return False
    refs = (trigger.get('evidence'), trigger.get('reproduction'))
    if not all(isinstance(ref, str) and ref.strip() for ref in refs) or refs[0].strip() == refs[1].strip():
        problems.append(f'{path} requires separate first-failure and reproduction evidence')
        return False
    return True


def _local_file(case_dir, ref, path, problems):
    if not _nonblank(ref):
        problems.append(f'{path} must name a local evidence file')
        return None
    try:
        saved = Path(case_dir) / ref
        if not saved.is_file() or not saved.stat().st_size:
            raise ValueError('file is missing or empty')
    except (OSError, ValueError):
        problems.append(f'{path}: missing or empty local file {ref!r}')
        return None
    return saved


def _acceptance_report(case_dir, ref, verdict, path, problems):
    try:
        report = json.loads((Path(case_dir) / ref).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        problems.append(f'{path} cannot read acceptance report {ref!r}: {exc}')
        return None
    if (not isinstance(report, dict) or report.get('kind') != 'acceptance'
            or type(report.get('schema_version')) is not int or report['schema_version'] != 1
            or report.get('verdict') != verdict or report.get('passed') is not (verdict in _ACCEPTED)):
        problems.append(f'{path} {ref!r} must be an acceptance report matching the recorded verdict')
        return None
    return report


def _tested_acceptance(refs, verdict, case_dir, path, problems):
    """Read the measured report, not an identity copied into the checkpoint."""
    if not refs:
        return None
    if case_dir is None:
        problems.append(f'{path} needs a case directory to read acceptance reports')
        return None
    contexts = set()
    for ref in refs:
        report = _acceptance_report(case_dir, ref, verdict, path, problems)
        if report is None:
            continue
        identity = report.get('tested_identity')
        if (not isinstance(identity, dict) or set(identity) != {'workload_sha256', 'base_sha256', 'change_sha256'}
                or not all(_matches(_DIGEST, identity[key]) for key in ('workload_sha256', 'base_sha256'))
                or (identity['change_sha256'] is not None and not _matches(_DIGEST, identity['change_sha256']))):
            problems.append(f'{path} {ref!r} lacks a tested workload, base and change identity')
            continue
        criterion = report.get('criterion_sha256')
        if not _matches(_DIGEST, criterion):
            problems.append(f'{path} {ref!r} lacks the measured acceptance criterion')
            continue
        contexts.add((identity['workload_sha256'], identity['base_sha256'], criterion, identity['change_sha256']))
    if len(contexts) > 1:
        problems.append(f'{path} acceptance reports disagree on measured identity or criterion')
        return None
    return next(iter(contexts), None)


_CONTRACT_KEYS = ('workload_sha256', 'base_sha256', 'criterion_sha256')


def _original_contract(request):
    contract = request.get('original_contract') if isinstance(request, dict) else None
    if isinstance(contract, dict) and all(_matches(_DIGEST, contract.get(key)) for key in _CONTRACT_KEYS):
        return tuple(contract[key] for key in _CONTRACT_KEYS)
    return None


def _focused_report(final, base, change, defect_id, case_dir, path, problems):
    ref = final.get('focused_report')
    if not isinstance(final.get('evidence'), list) or ref not in final['evidence']:
        problems.append(f'{path}.focused_report must cite focused regression evidence')
        return
    receipt = _local_file(case_dir, ref, path + '.focused_report', problems)
    if receipt is None:
        return
    try:
        report = json.loads(receipt.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        problems.append(f'{path}.focused_report cannot be read: {exc}')
        return
    if (not isinstance(report, dict) or report.get('kind') != 'focused-verification'
            or type(report.get('schema_version')) is not int or report['schema_version'] != 1
            or (base is not None and report.get('base_sha256') != base)
            or (change is not None and report.get('change_sha256') != change)
            or not _nonblank(report.get('defect_id')) or (defect_id is not None and report['defect_id'] != defect_id)):
        problems.append(f'{path}.focused_report must match the requested defect (if any) and final tested base and change')
        return
    refs = []
    for key, verdict in (('before', 'fail'), ('after', 'pass')):
        finding = report.get(key)
        if not isinstance(finding, dict) or finding.get('verdict') != verdict:
            problems.append(f'{path}.focused_report needs a {key} {verdict} result')
        elif artifact := _local_file(case_dir, finding.get('evidence'), f'{path}.focused_report.{key}', problems):
            refs.append(artifact)
    if len(refs) == 2 and (refs[0].samefile(refs[1]) or any(artifact.samefile(receipt) for artifact in refs)):
        problems.append(f'{path}.focused_report needs distinct before and after execution artifacts')


def _operator_optimization_report(delivery, problems, *, case_dir):
    ref = delivery.get('operator_optimization') if isinstance(delivery, dict) else None
    path = 'delivery_summary.delivery.operator_optimization'
    if not _nonblank(ref):
        problems.append(f'{path}: operator_policy delivery requires an operator_optimization.py payload (at least handoff_open)')
        return
    if case_dir is None:
        return
    saved = _local_file(case_dir, ref, path, problems)
    if saved is None:
        return
    try:
        payload = json.loads(saved.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        problems.append(f'{path}: cannot read operator_optimization payload: {exc}')
        return
    checked = _check_operator_opt(payload)
    if checked.get('status') != 'ok':
        problems.append(f"{path}: invalid operator_optimization payload: {'; '.join(checked.get('problems', []))}")


def _verify_restored_dual_track(delivery, candidates, current, acceptance_modes, case_dir, path, problems):
    declared = delivery.get('execution_mode') if isinstance(delivery, dict) else None
    if declared is not None and acceptance_modes and any(mode != declared for mode in acceptance_modes):
        problems.append(f'{path}.delivery.execution_mode must match the measured acceptance report execution_mode')
    mode = declared or (next(iter(acceptance_modes)) if len(acceptance_modes) == 1 else None)
    if mode == 'stock':
        problems.append(f'{path}.delivery acceptance_restored cannot use execution_mode="stock"')
        return
    if mode == 'operator_policy':
        _operator_optimization_report(delivery, problems, case_dir=case_dir)
        return
    if mode == 'patched':
        cid = delivery.get('candidate_id') if isinstance(delivery, dict) else None
        if not isinstance(cid, str) or cid not in current:
            problems.append(f'{path}.delivery patched acceptance_restored requires delivery.candidate_id')
            return
        final = next(row for row in candidates if isinstance(row, dict) and row.get('id') == cid)
        if final.get('original_relation') != 'verified_fix' or final.get('focused') != 'pass':
            problems.append(f'{path}.delivery patched acceptance_restored requires a verified_fix candidate with focused pass')
            return
        if not _nonblank(final.get('focused_report')):
            problems.append(f'{path}.delivery patched acceptance_restored requires candidate.focused_report')
            return
        if case_dir is not None:
            _focused_report(final, final.get('base_sha256'),
                            final.get('patch_sha256', final.get('change_sha256')),
                            None, case_dir, path + '.delivery', problems)


def _community_lookup(state, request, problems, *, case_dir):
    lookup = state.get('community_lookup')
    required = isinstance(request, dict) and request.get('community_lookup') == 'required'
    if lookup is None:
        if required and state.get('stage') not in ('request', 'community_lookup'):
            problems.append('community_lookup receipt is required once past the community_lookup stage')
        return
    if not isinstance(lookup, dict):
        problems.append('community_lookup must be an object')
        return
    status = lookup.get('status')
    if status not in ('completed', 'skipped'):
        problems.append('community_lookup.status must be completed or skipped')
        return
    if status == 'skipped':
        if not _nonblank(lookup.get('reason')):
            problems.append('community_lookup skipped requires a non-empty reason')
        return
    ref = lookup.get('receipt')
    if not _nonblank(ref):
        problems.append('community_lookup completed requires a receipt file path')
        return
    if case_dir is not None:
        saved = _local_file(case_dir, ref, 'community_lookup.receipt', problems)
        if saved is not None:
            try:
                _validate_search_receipt(json.loads(saved.read_text(encoding='utf-8')))
            except (OSError, ValueError) as exc:
                problems.append(f'community_lookup.receipt invalid: {exc}')


def _environment_receipts(state, problems, *, case_dir):
    receipts = state.get('environment_receipts')
    if receipts is None:
        return
    if not isinstance(receipts, dict) or not receipts:
        problems.append('environment_receipts must be a non-empty object mapping side IDs to receipt files')
        return
    for side, ref in receipts.items():
        if not _nonblank(side) or not _nonblank(ref):
            problems.append('environment_receipts entries require non-empty side ID and file path')
            continue
        if case_dir is not None:
            saved = _local_file(case_dir, ref, f'environment_receipts.{side}', problems)
            if saved is not None:
                try:
                    _validate_env_receipt(json.loads(saved.read_text(encoding='utf-8')))
                except (OSError, ValueError) as exc:
                    problems.append(f'environment_receipts.{side} invalid: {exc}')


def _iso_utc(value):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
        return True
    except ValueError:
        return False


def _stage_telemetry(state, problems, *, case_dir):
    telemetry = state.get('stage_telemetry')
    if telemetry is None:
        return
    if not isinstance(telemetry, dict):
        problems.append('stage_telemetry must be an object')
        return
    rows = telemetry.get('stages')
    if not isinstance(rows, list) or not rows:
        problems.append('stage_telemetry.stages must be a non-empty list')
    else:
        for idx, row in enumerate(rows):
            prefix = f'stage_telemetry.stages[{idx}]'
            if not isinstance(row, dict):
                problems.append(f'{prefix} must be an object')
                continue
            if row.get('stage') not in STAGES:
                problems.append(f'{prefix}.stage must be one of the nine workflow stages')
            if not _iso_utc(row.get('entered_at')):
                problems.append(f'{prefix}.entered_at must be an ISO-8601 timestamp')
            if 'exited_at' in row and row['exited_at'] is not None and not _iso_utc(row['exited_at']):
                problems.append(f'{prefix}.exited_at must be an ISO-8601 timestamp or null')
            attempts = row.get('attempts')
            if type(attempts) is not int or attempts < 1:
                problems.append(f'{prefix}.attempts must be a positive integer')
            if 'command_wall_seconds' in row:
                wall = row['command_wall_seconds']
                if type(wall) not in (int, float) or not math.isfinite(wall) or wall < 0:
                    problems.append(f'{prefix}.command_wall_seconds must be a finite number >= 0')
            if 'agent_turns' in row:
                turns = row['agent_turns']
                if type(turns) is not int or turns < 0:
                    problems.append(f'{prefix}.agent_turns must be a non-negative integer')
            if 'token_usage' in row and row['token_usage'] is not None:
                tu = row['token_usage']
                if not isinstance(tu, dict) or any(
                        k not in ('input_tokens', 'output_tokens', 'cached_tokens')
                        or type(v) is not int or v < 0 for k, v in tu.items()):
                    problems.append(f'{prefix}.token_usage must map input_tokens/output_tokens/cached_tokens to non-negative ints')
            if 'agent_tokens' in row and row['agent_tokens'] is not None:
                tokens = row['agent_tokens']
                if (not isinstance(tokens, dict) or not tokens
                        or set(tokens) - {'input', 'output', 'total'}
                        or any(type(v) is not int or v < 0 for v in tokens.values())):
                    problems.append(f'{prefix}.agent_tokens must map input/output/total to integers >= 0')
    wf = telemetry.get('workflow_state')
    if wf is not None:
        if not _nonblank(wf):
            problems.append('stage_telemetry.workflow_state must be a file path')
        elif case_dir is not None:
            saved = _local_file(case_dir, wf, 'stage_telemetry.workflow_state', problems)
            if saved is not None:
                try:
                    data = json.loads(saved.read_text(encoding='utf-8'))
                    if not isinstance(data, dict) or not isinstance(data.get('history'), list):
                        problems.append('stage_telemetry.workflow_state must be a workflow.py state.json')
                except (OSError, ValueError) as exc:
                    problems.append(f'stage_telemetry.workflow_state invalid: {exc}')


def summarize_telemetry(state, *, workspace=None):
    """Aggregate per-stage wall time, retries, failure classes, turns, and optional token usage."""
    by_stage = {}
    total_wall = 0.0
    total_attempts = 0
    total_turns = 0
    tokens = dict(input_tokens=0, output_tokens=0, cached_tokens=0)
    has_tokens = False
    for row in (state.get('stage_telemetry') or {}).get('stages') or []:
        if not isinstance(row, dict):
            continue
        stage = row.get('stage', 'unknown')
        wall = float(row.get('command_wall_seconds') or 0.0)
        attempts = int(row.get('attempts') or 0)
        turns = int(row.get('agent_turns') or 0)
        entry = by_stage.setdefault(stage, dict(wall_seconds=0.0, attempts=0, retries=0, agent_turns=0))
        entry['wall_seconds'] = round(entry['wall_seconds'] + wall, 3)
        entry['attempts'] += attempts
        entry['retries'] += max(0, attempts - 1)
        entry['agent_turns'] += turns
        total_wall += wall
        total_attempts += attempts
        total_turns += turns
        tu = row.get('token_usage')
        if isinstance(tu, dict):
            has_tokens = True
            for k in tokens:
                tokens[k] += int(tu.get(k) or 0)
        at = row.get('agent_tokens')
        if isinstance(at, dict):
            has_tokens = True
            tokens['input_tokens'] += int(at.get('input') or 0)
            tokens['output_tokens'] += int(at.get('output') or 0)
    run_wall = 0.0
    run_count = 0
    failed_runs = 0
    failure_classes = {}
    if workspace is not None and Path(workspace).is_dir():
        for cmd_file in sorted(Path(workspace).rglob('command.json')):
            try:
                rec = json.loads(cmd_file.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            run_count += 1
            if isinstance(rec.get('wall_seconds'), (int, float)):
                run_wall += float(rec['wall_seconds'])
            if rec.get('status') and rec.get('status') != 'completed':
                failed_runs += 1
                fc = rec.get('failure_class') or rec.get('status')
                failure_classes[fc] = failure_classes.get(fc, 0) + 1
    return dict(
        kind='case-telemetry-summary',
        schema_version=1,
        status=state.get('status'),
        stage=state.get('stage'),
        sessions=state.get('sessions', 1),
        total_stage_wall_seconds=round(total_wall, 3),
        total_workspace_wall_seconds=round(run_wall, 3),
        total_attempts=total_attempts,
        total_retries=sum(v['retries'] for v in by_stage.values()),
        total_agent_turns=total_turns,
        token_usage=tokens if has_tokens else None,
        workspace_runs=dict(total=run_count, failed=failed_runs, failure_classes=failure_classes),
        stages=by_stage,
    )


def _verify_repair_delivery(original, verdict, refs, delivery, candidates, current, goal, request, case_dir, path, problems):
    outcome = delivery.get('outcome') if isinstance(delivery, dict) else None
    cid = delivery.get('candidate_id') if isinstance(delivery, dict) else None
    if outcome not in _ACCEPTED_OUTCOMES:
        problems.append('repair done requires an accepted original outcome, not a bounded finding')
    locked = _original_contract(request)
    if locked is None:
        problems.append('repair done requires the confirmed request.original_contract workload, base and criterion digests')
    defect_id = request.get('defect_id') if isinstance(request, dict) else None
    if goal == _REPAIR_DEFECT and not _nonblank(defect_id):
        problems.append('specified defect repair requires request.defect_id')
    baseline = original.get('baseline') if isinstance(original, dict) else None
    if cid is None and outcome in ('acceptance_passed', 'acceptance_retested') and goal == _RESTORE_ACCEPTANCE:
        if outcome == 'acceptance_passed' and isinstance(baseline, dict) and baseline.get('verdict') in _NONPASSING:
            problems.append('use acceptance_retested to record an unchanged result after a failed baseline')
        measured = _tested_acceptance(refs, verdict, case_dir, path + '.original', problems)
        if measured is not None and measured[-1] is not None:
            problems.append('unchanged acceptance requires a measured report with no change_sha256')
    elif not isinstance(cid, str) or cid not in current:
        problems.append('repair done requires delivery_summary.delivery.candidate_id for the final candidate')
        return
    else:
        final = next(row for row in candidates if isinstance(row, dict) and row.get('id') == cid)
        workload = final.get('original_workload')
        if final.get('original_relation') != 'verified_fix' or final.get('focused') != 'pass':
            problems.append('repair done requires the final candidate to be a verified_fix with focused pass')
        if not isinstance(workload, dict) or workload.get('verdict') != verdict or verdict not in _ACCEPTED or not refs:
            problems.append('repair done requires the final candidate to match the accepted original verdict')
            return
        candidate_refs = _evidence(workload, 'evidence', path + '.delivery candidate original_workload', problems)
        if set(candidate_refs) != set(refs):
            problems.append('repair done requires the same original-workload evidence for the final candidate and original verdict')
            return
        measured = _tested_acceptance(refs, verdict, case_dir, path + '.original', problems)
        base = final.get('base_sha256')
        change = final.get('patch_sha256', final.get('change_sha256'))
        if not _matches(_DIGEST, base) or not _matches(_DIGEST, change):
            problems.append('final candidate requires base_sha256 and patch_sha256 or change_sha256')
        else:
            if measured is not None and (measured[1], measured[-1]) != (base, change):
                problems.append('final candidate does not match the base and change measured in the original acceptance report')
            if case_dir is not None:
                _focused_report(final, base, change, defect_id, case_dir, path + '.delivery', problems)
        if outcome != 'acceptance_restored' and not (isinstance(baseline, dict)
                and (baseline.get('native_failure') or baseline.get('verdict') in _ACCEPTED)):
            problems.append('changed repair requires an explicit acceptance or reproduced native failure baseline')
    if measured is not None and locked is not None and measured[:-1] != locked:
        problems.append('measured acceptance does not match the confirmed original workload, base and criterion')
    if isinstance(baseline, dict) and baseline.get('verdict') in _NONPASSING + _ACCEPTED:
        previous_refs = _evidence(baseline, 'evidence', path + '.original.baseline', problems, required=True)
        previous = _tested_acceptance(previous_refs, baseline['verdict'], case_dir, path + '.original.baseline', problems)
        if previous is not None and (previous[-1] is not None or (measured is not None and previous[:-1] != measured[:-1])):
            problems.append('baseline acceptance must be unchanged and match the current workload, base and criterion')
    elif isinstance(baseline, dict) and baseline.get('native_failure') and case_dir is not None:
        trigger = baseline['native_failure']
        if isinstance(trigger, dict):
            for key in ('evidence', 'reproduction'):
                _local_file(case_dir, trigger.get(key), path + f'.original.baseline.native_failure.{key}', problems)


def _diagnosis_delivery(delivery, problems, *, case_dir):
    ref = delivery.get('diagnosis_evidence')
    path = 'delivery_summary.delivery.diagnosis_evidence'
    refs = delivery.get('evidence')
    if not _nonblank(ref) or not isinstance(refs, list) or ref not in refs:
        problems.append(f'{path}: fail requires evidence of completed diagnosis, listed in delivery.evidence')
        return
    if case_dir is None:
        return
    try:
        root = Path(case_dir).resolve()
        relative = Path(ref)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('use a case-relative diagnosis file')
        saved = (root / relative).resolve()
        if not saved.is_relative_to(root):
            raise ValueError('diagnosis file must stay in the case directory')
        report = json.loads(saved.read_text(encoding='utf-8'))
    except (OSError, ValueError, RuntimeError) as exc:
        problems.append(f'{path}: cannot read diagnosis evidence: {exc}')
        return
    trigger = report.get('trigger') if isinstance(report, dict) else None
    conclusion = report.get('conclusion') if isinstance(report, dict) else None
    checks = report.get('checks') if isinstance(report, dict) else None
    if (not isinstance(report, dict) or report.get('kind') != 'diagnosis' or report.get('schema_version') != 1
            or not isinstance(trigger, dict) or trigger.get('verdict') != 'fail'
            or not isinstance(conclusion, dict) or not _nonblank(conclusion.get('summary'))
            or conclusion.get('classification') not in ('expected_policy', 'inherent_difference', 'supported_defect')
            or not isinstance(checks, list) or not any(isinstance(check, dict) and _nonblank(check.get('finding'))
                and isinstance(check.get('evidence'), list) and any(_nonblank(item) for item in check['evidence'])
                for check in checks)):
        problems.append(f'{path}: fail requires a concluded diagnosis with supporting checks; unresolved cases stay partial')


def _delivery_summary(summary, problems, *, done, goal, failure_policy, request, case_dir):
    path = 'delivery_summary'
    if not isinstance(summary, dict):
        problems.append(f'{path} must be an object')
        return
    if type(summary.get('schema_version')) is not int or summary['schema_version'] != 1:
        problems.append(f'{path}.schema_version must be 1')
        return
    original = summary.get('original')
    verdict, refs = _workload(original, path + '.original', problems)
    native_failure = False
    if isinstance(original, dict) and 'native_failure' in original:
        native_failure = _native_failure(original['native_failure'], path + '.original.native_failure', problems)
        if verdict != 'not_run':
            problems.append(f'{path}.original.native_failure requires acceptance verdict not_run')
    baseline_verdict = None
    if isinstance(original, dict) and 'baseline' in original:
        baseline = original['baseline']
        baseline_verdict, baseline_refs = _workload(baseline, path + '.original.baseline', problems)
        if isinstance(baseline, dict) and 'native_failure' in baseline:
            _native_failure(baseline['native_failure'], path + '.original.baseline.native_failure', problems)
            if baseline_verdict != 'not_run':
                problems.append(f'{path}.original.baseline.native_failure requires acceptance verdict not_run')
        if set(refs) & set(baseline_refs):
            problems.append(f'{path}.original.baseline and current verdict need separate evidence')
    delivery = summary.get('delivery')
    if not isinstance(delivery, dict):
        problems.append(f'{path}.delivery must be an object')
    else:
        outcome = delivery.get('outcome')
        if outcome not in _OUTCOMES:
            problems.append(f'{path}.delivery.outcome must be one of ' + '|'.join(_OUTCOMES))
        if 'execution_mode' in delivery and delivery['execution_mode'] not in _EXECUTION_MODES:
            problems.append(f'{path}.delivery.execution_mode must be one of ' + '|'.join(_EXECUTION_MODES))
        _evidence(delivery, 'evidence', path + '.delivery', problems, required=outcome in _OUTCOMES[:-1])
        if outcome in _ACCEPTED_OUTCOMES and verdict not in _ACCEPTED:
            problems.append(f'{path}.delivery {outcome} requires original pass or gap')
        if outcome in ('acceptance_restored', 'acceptance_retested') and baseline_verdict not in _NONPASSING:
            problems.append(f'{path}.delivery {outcome} requires an earlier nonpassing original.baseline')
        if outcome == 'acceptance_retested' and (goal != _RESTORE_ACCEPTANCE or delivery.get('candidate_id') is not None):
            problems.append('acceptance_retested is for the unchanged workload and an acceptance-only goal')
        if outcome == 'bounded_attribution' and not (verdict in _NONPASSING or (verdict == 'not_run' and native_failure)):
            problems.append(f'{path}.delivery bounded_attribution requires original fail or noise_limited, '
                            'or not_run with reproduced native failure')
        if done and outcome == 'partial':
            problems.append(f'{path}.delivery outcome partial is not a done delivery')
        if done and verdict == 'fail' and failure_policy == 'diagnose' and outcome == 'bounded_attribution':
            _diagnosis_delivery(delivery, problems, case_dir=case_dir)
    candidates = summary.get('candidates')
    current = _candidates(candidates, path + '.candidates', problems)
    acceptance_modes = set()
    if done and case_dir is not None:
        if isinstance(delivery, dict):
            for ref in _evidence(delivery, 'evidence', path + '.delivery', problems):
                _local_file(case_dir, ref, path + '.delivery.evidence', problems)
        if verdict == 'not_run' and native_failure:
            for key, ref in original['native_failure'].items():
                if key in ('evidence', 'reproduction'):
                    _local_file(case_dir, ref, path + f'.original.native_failure.{key}', problems)
        if goal not in _COMPLETION_GOALS and verdict != 'not_run':
            for ref in refs:
                report = _acceptance_report(case_dir, ref, verdict, path + '.original', problems)
                if isinstance(report, dict) and report.get('execution_mode') in _EXECUTION_MODES:
                    acceptance_modes.add(report['execution_mode'])
        elif verdict != 'not_run':
            for ref in refs:
                try:
                    report = json.loads((Path(case_dir) / ref).read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    report = None
                if isinstance(report, dict) and report.get('execution_mode') in _EXECUTION_MODES:
                    acceptance_modes.add(report['execution_mode'])
    if done and isinstance(delivery, dict):
        declared_mode = delivery.get('execution_mode')
        if declared_mode == 'stock' and acceptance_modes and any(m != 'stock' for m in acceptance_modes):
            problems.append(f'{path}.delivery.execution_mode="stock" contradicts non-stock acceptance report')
        if delivery.get('outcome') == 'acceptance_restored' and goal not in _COMPLETION_GOALS:
            _verify_restored_dual_track(delivery, candidates or [], current, acceptance_modes, case_dir, path, problems)
        elif declared_mode == 'operator_policy':
            _operator_optimization_report(delivery, problems, case_dir=case_dir)
    if done and goal in _COMPLETION_GOALS:
        _verify_repair_delivery(original, verdict, refs, delivery, candidates, current, goal, request, case_dir, path, problems)
    if 'community' in summary:
        _community(summary['community'], current, path + '.community', problems)


def _contribution_decisions_report(delivery, problems, *, case_dir):
    path = 'delivery_summary.delivery.contribution_decisions'
    ref = delivery.get('contribution_decisions') if isinstance(delivery, dict) else None
    if not _nonblank(ref):
        if case_dir is not None and (Path(case_dir) / 'result' / 'contribution-decisions.json').is_file():
            ref = 'result/contribution-decisions.json'
        else:
            problems.append(f'{path}: diagnosed or restored repair requires audited contribution-decisions.json')
            return None
    if case_dir is None:
        return None
    saved = _local_file(case_dir, ref, path, problems)
    if saved is None:
        return None
    try:
        report = json.loads(saved.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        problems.append(f'{path}: cannot read contribution decisions: {exc}')
        return None
    audit_obj = report.get('audit') if isinstance(report, dict) else None
    decisions = report.get('decisions') if isinstance(report, dict) else None
    if (not isinstance(report, dict) or report.get('kind') != 'contribution-decisions'
            or report.get('schema_version') != 1 or not isinstance(decisions, list)
            or not isinstance(audit_obj, dict) or audit_obj.get('status') != 'ok'):
        problems.append(f'{path}: contribution-decisions.json must pass diagnosis_state.py audit (audit.status=ok)')
        return None
    for idx, item in enumerate(decisions):
        if not isinstance(item, dict):
            continue
        if (item.get('ownership') == 'library_defect' and item.get('decision') not in _DRAFT_DECISIONS
                and (item.get('reason') == 'still_present' or (item.get('upstream') or {}).get('main') == 'present')):
            problems.append(
                f"{path}.decisions[{idx}]: library_defect still present upstream requires pr_draft_main or backport_draft")
        if item.get('decision') in _DRAFT_DECISIONS and _nonblank(item.get('draft')):
            _local_file(case_dir, item['draft'], f'{path}.decisions[{idx}].draft', problems)
    return report


def _community_completion(state, summary, problems, *, sharing=None, decisions_report=None):
    digest = state.get('community_draft_sha256')
    if digest is not None and not _matches(_DIGEST, digest):
        problems.append('community_draft_sha256 must identify the exact reviewed draft')
    if not isinstance(summary, dict):
        return
    rows = summary.get('community')
    matched_rows = [row for row in (rows if isinstance(rows, list) else [])
                    if isinstance(row, dict) and isinstance(row.get('receipt_binding'), dict)
                    and _matches(_DIGEST, digest) and row['receipt_binding'].get('draft_sha256') == digest]
    matched = bool(matched_rows)
    local = summary.get('community_local_only')
    local_ok = (isinstance(local, dict) and 'draft_sha256' in local
                and local['draft_sha256'] == digest and _nonblank(local.get('reason')))
    if local is not None and not local_ok:
        problems.append('community_local_only must record a reason for the current draft (null digest if none was prepared)')
    if state.get('status') == 'done' and not (matched or local_ok):
        problems.append('community completion requires a receipt for the current draft or a matching community_local_only reason')
    if matched and local_ok:
        problems.append('the current draft cannot be both received and local-only')
    if (state.get('status') == 'done' and matched and isinstance(sharing, dict)
            and sharing.get('patch_pr_draft') == 'required_on_library_defect'):
        needs_pr = isinstance(decisions_report, dict) and any(
            isinstance(d, dict) and d.get('decision') in _DRAFT_DECISIONS
            for d in decisions_report.get('decisions', []))
        bound_ids = {cand.get('candidate_id') for row in matched_rows
                     for cand in row['receipt_binding'].get('candidates', [])
                     if isinstance(cand, dict) and isinstance(cand.get('candidate_id'), str)}
        if needs_pr and not bound_ids:
            problems.append('patch_pr_draft=required_on_library_defect requires at least one bound PatchCandidate in the receipt '
                            'when contribution-decisions.json declares pr_draft_main or backport_draft')
        delivery = summary.get('delivery')
        cid = delivery.get('candidate_id') if isinstance(delivery, dict) else None
        candidates = summary.get('candidates') if isinstance(summary.get('candidates'), list) else []
        final = next((c for c in candidates if isinstance(c, dict) and c.get('id') == cid), None)
        if needs_pr and final is not None and _matches(_DIGEST, final.get('patch_sha256')) and cid not in bound_ids:
            problems.append(f'final patched candidate {cid} must be bound in the community receipt')
    if state.get('stage') == 'community_contribution':
        delivery = summary.get('delivery')
        if state.get('status') == 'partial' or (isinstance(delivery, dict) and delivery.get('outcome') == 'partial'):
            problems.append('finish required local work before entering community contribution')


def validate(state, *, request=None, case_dir=None):
    problems = []
    if not isinstance(state, dict):
        return dict(status='invalid', problems=['case state must be a JSON object'])
    for key in REQUIRED:
        if key not in state:
            problems.append('missing field: ' + key)
    for key, replacement in REJECTED.items():
        if key in state:
            problems.append(f'use {replacement} instead of {key}')
    status = state.get('status')
    if status not in STATUSES:
        problems.append('status must be one of ' + '|'.join(STATUSES) + f', got {status!r}')
    if state.get('stage') not in STAGES:
        problems.append('stage must name one of the nine workflow stages')
    jobs = state.get('running_jobs', [])
    if not isinstance(jobs, list) or not all(_checkable_job(job) for job in jobs):
        problems.append('running_jobs entries need a non-empty host and check_command and a job ID or positive PID')
    sessions = state.get('sessions')
    if 'sessions' in state and not (type(sessions) is int and sessions >= 1):
        problems.append('sessions must be a positive integer')
    if status == 'needs_human' and not state.get('access_blocker'):
        problems.append('needs_human requires access_blocker naming what the user must provide')
    community_stage = state.get('stage') == 'community_contribution'
    local_complete = status == 'done' or community_stage
    if local_complete or status == 'partial':
        if not _nonblank(state.get('delivery')):
            problems.append(f'{status} requires delivery (report path)')
        elif case_dir is not None:
            _local_file(case_dir, state['delivery'], 'delivery', problems)
    if local_complete and case_dir is not None and request is None:
        problems.append('local completion must be validated against the confirmed request')
    if status == 'partial' and not (isinstance(state.get('open_items'), list) and state['open_items']):
        problems.append('partial requires open_items with the missing evidence or input')
    next_action = state.get('next_action')
    if status == 'in_progress' and not _nonblank(next_action):
        problems.append('in_progress requires a concrete next_action even with running jobs')
    if status == 'done':
        if state.get('stage') not in ('delivery', 'community_contribution'):
            problems.append('done requires the delivery or community_contribution stage')
        if next_action is not None:
            problems.append('done requires next_action=null; finish or resolve the pending action first')
    completion_goal = state.get('completion_goal')
    valid_goals = '|'.join(_COMPLETION_GOALS)
    if 'completion_goal' in state and completion_goal not in _COMPLETION_GOALS:
        problems.append(f'completion_goal must be {valid_goals} when supplied')
    if request is not None:
        if not isinstance(request, dict):
            problems.append('request must be a JSON object')
        elif 'completion_goal' in request and request['completion_goal'] not in _COMPLETION_GOALS:
            problems.append(f'request.completion_goal must be {valid_goals} when supplied')
        elif completion_goal != request.get('completion_goal'):
            problems.append('checkpoint completion_goal must match the confirmed request')
    failure_policy = state.get('failure_policy')
    if 'failure_policy' in state and failure_policy not in _FAILURE_POLICIES:
        problems.append('failure_policy must be diagnose or measure_only')
    if isinstance(request, dict):
        requested_policy = request.get('failure_policy')
        if 'failure_policy' in request and requested_policy not in _FAILURE_POLICIES:
            problems.append('request.failure_policy must be diagnose or measure_only')
        if failure_policy != requested_policy:
            problems.append('checkpoint failure_policy must match the confirmed request')
    if failure_policy == 'measure_only' and completion_goal in _COMPLETION_GOALS:
        problems.append('measure_only is not compatible with a repair completion_goal')
    if (state.get('stage') == 'comparison' and status == 'in_progress' and failure_policy == 'diagnose'
            and completion_goal in _COMPLETION_GOALS and _original_contract(request) is None):
        problems.append('formal comparison requires the confirmed original_contract workload, base and criterion digests')
    sharing = request.get('community_contribution') if isinstance(request, dict) else None
    if isinstance(sharing, dict):
        if 'patch_pr_draft' in sharing and sharing['patch_pr_draft'] not in _PATCH_PR_DRAFT_POLICIES:
            problems.append('request.community_contribution.patch_pr_draft must be required_on_library_defect when supplied')
        if 'contribution_decisions' in sharing and sharing['contribution_decisions'] not in _CONTRIBUTION_DECISION_POLICIES:
            problems.append('request.community_contribution.contribution_decisions must be required_on_diagnosis when supplied')
        if 'upstream_filing' in sharing and sharing['upstream_filing'] not in _UPSTREAM_FILING_POLICIES:
            problems.append('request.community_contribution.upstream_filing must be maintainers_only when supplied')
    summary = state.get('delivery_summary')
    share_requested = isinstance(sharing, dict) and sharing.get('consent') == 'share'
    review_requested = isinstance(sharing, dict) and sharing.get('review_requested') is True
    if status == 'done' and share_requested and not community_stage:
        problems.append('done with recorded share consent requires resolving the community_contribution stage')
    elif status == 'done' and review_requested and not community_stage:
        problems.append('done with community review_requested requires resolving the community_contribution stage')
    if community_stage and failure_policy in _FAILURE_POLICIES and isinstance(request, dict) and not (
        share_requested or review_requested
    ):
        problems.append('community contribution requires an explicit community review request or recorded share consent')
    decisions_report = None
    if local_complete and isinstance(sharing, dict) and sharing.get('contribution_decisions') == 'required_on_diagnosis':
        delivery = summary.get('delivery') if isinstance(summary, dict) else None
        outcome = delivery.get('outcome') if isinstance(delivery, dict) else None
        diagnosis_exists = case_dir is not None and (Path(case_dir) / 'diagnosis.json').is_file()
        if outcome == 'acceptance_restored' or diagnosis_exists or (isinstance(delivery, dict) and delivery.get('diagnosis_evidence')):
            decisions_report = _contribution_decisions_report(delivery, problems, case_dir=case_dir)
    if community_stage or (status == 'done' and (share_requested or review_requested)):
        _community_completion(state, summary, problems, sharing=sharing, decisions_report=decisions_report)
    repair = completion_goal in _COMPLETION_GOALS
    label = 'repair' if repair else 'case'
    if (local_complete or status == 'partial') and jobs:
        problems.append(f'{label} cannot be delivered with running jobs; reconcile them first')
    if local_complete and state.get('open_items'):
        problems.append('local completion cannot have required open_items')
    if status == 'partial' and not _nonblank(state.get('resume_when')):
        problems.append(f'partial {label} requires resume_when')
    _community_lookup(state, request, problems, case_dir=case_dir)
    _environment_receipts(state, problems, case_dir=case_dir)
    _stage_telemetry(state, problems, case_dir=case_dir)
    if 'delivery_summary' in state:
        _delivery_summary(summary, problems, done=local_complete, goal=completion_goal, failure_policy=failure_policy,
                          request=request, case_dir=case_dir)
    return dict(status='ok' if not problems else 'invalid', problems=problems)


def template():
    summary = dict(schema_version=1, original=dict(verdict='not_run', verification='not_run', evidence=[]),
                   delivery=dict(outcome='partial', evidence=[]), candidates=[])
    return dict(status='in_progress', stage='request', next_action='Confirm scope, grants and requested outcome', running_jobs=[],
                sessions=1, delivery_summary=summary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('check', 'template', 'telemetry'))
    parser.add_argument('--state', required=True, type=Path)
    parser.add_argument('--request', type=Path, help='check against the confirmed request (check only)')
    parser.add_argument('--workspace', type=Path, help='optional workflow workspace directory (telemetry only)')
    args = parser.parse_args(argv)
    if args.request and args.command != 'check':
        parser.error('--request is only valid with check')
    if args.workspace and args.command != 'telemetry':
        parser.error('--workspace is only valid with telemetry')
    try:
        if args.command == 'template':
            with args.state.open('x') as stream:
                json.dump(template(), stream, indent=2)
                stream.write('\n')
            return 0
        if args.command == 'telemetry':
            summary = summarize_telemetry(json.loads(args.state.read_text()), workspace=args.workspace)
            print(json.dumps(summary, ensure_ascii=False))
            return 0
        request = json.loads(args.request.read_text()) if args.request else None
        if args.request and not isinstance(request, dict):
            raise ValueError('request must be a JSON object')
        result = validate(json.loads(args.state.read_text()), request=request, case_dir=args.state.resolve().parent)
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] == 'ok' else 1


if __name__ == '__main__':
    sys.exit(main())
