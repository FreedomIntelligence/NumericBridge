#!/usr/bin/env python3
"""Scaffold and validate the decoupled operator_optimization wire payload for evidence/submissions/*.json.
Call: scaffold(handoff, open_state=None, kernel_report=None, end_to_end=None, variants=()),
      check(document, *, entities=None, historical=False);
CLI: python scripts/operator_optimization.py scaffold --handoff HANDOFF.json [--open OPEN.json]
       [--kernel-report REPORT.json] [--end-to-end E2E.json] [--variants VARIANTS.json] --output NEW.json
     python scripts/operator_optimization.py check --payload PAYLOAD.json
Input: operator-optimize artifacts (handoff.json, open.json, kernel-report.json, end-to-end summary).
Output: the `operator_optimization` block for evidence/submissions/*.json and a structural check report.
Requires: Standard library.

Details:
Client/server decoupling:
- The client packages and validates only factual measurements, handoff context, open-round state,
  and explicit `not_measured` markers with reasons.
- Precision tiers and user-facing recommendations are NOT assigned here; the server computes them
  independently from the validated payload.
- `round_status`:
  - `"handoff_open"`: optimization entered or handed off, full round not yet finished; allows
    missing `kernel_report` or missing `random`/`edge` shapes or `timing` without full-round
    `variants` claims.
  - `"round_delivered"`: kept variants include the baseline and at least one change.
    Each has matched captured/random/edge cases with real repeats and paired timing;
    each change has end-to-end `{status: "measured", evidence: REF, metrics: {...}}`
    in its variant row. The top-level end_to_end describes the round. A measured
    failure is valid evidence; missing checks keep the round open. If entities
    are supplied, candidate_id references must match them. Historical v1
    evidence is readable without promoting incomplete rounds or rewriting bytes.
CLI exit: 0=written or check ok, 1=check found problems, 2=input error.
"""

__all__ = ['scaffold', 'check']
import argparse
import json
import math
from pathlib import Path
import re
import sys

ROUND_STATUSES = ('handoff_open', 'round_delivered')
ENTRIES = ('required', 'optional')
READINGS = ('a_deviates', 'b_deviates', 'shared_policy', 'not_the_source')
REQUIRED_FIELDS = ('kind', 'schema_version', 'issue', 'operator', 'entry', 'reading', 'round_status')
OPTIONAL_FIELDS = (
    'shapes', 'reference_semantics', 'slow_fix', 'kernel_check',
    'end_to_end', 'variants', 'open_items', 'reproduce',
)
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')


def _require_text(value, field, problems):
    if not isinstance(value, str) or not value.strip():
        problems.append(f'{field} must be a non-empty string')


def _check_finite(value, field, problems):
    if not _finite(value):
        problems.append(f'{field} must be a finite number')


def _check_kernel_check(report, problems):
    if not isinstance(report, dict):
        problems.append('kernel_check must be an object')
        return
    if report.get('kind') != 'kernel-check' or type(report.get('schema_version')) is not int or report.get('schema_version') != 1:
        problems.append('kernel_check must have kind="kernel-check" and schema_version=1')
    for key in ('dtype', 'baseline'):
        _require_text(report.get(key), f'kernel_check.{key}', problems)
    _check_finite(report.get('bound'), 'kernel_check.bound', problems)
    variants = report.get('variants')
    if not isinstance(variants, dict) or not variants:
        problems.append('kernel_check.variants must be a non-empty object')
    else:
        baseline = report.get('baseline')
        if isinstance(baseline, str) and baseline and baseline not in variants:
            problems.append(f'kernel_check.variants missing baseline {baseline!r}')
        for name, row in variants.items():
            if not isinstance(row, dict) or not isinstance(row.get('cases'), dict) or not row['cases']:
                problems.append(f'kernel_check.variants.{name}.cases must be a non-empty object')
                continue
            if 'within_bound' not in row or not isinstance(row['within_bound'], bool):
                problems.append(f'kernel_check.variants.{name}.within_bound must be a boolean')
            for cid, case in row['cases'].items():
                if not isinstance(case, dict):
                    problems.append(f'kernel_check.variants.{name}.cases.{cid} must be an object')
                    continue
                repeats = case.get('repeat_errors', [])
                if not isinstance(repeats, list) or any(
                    not isinstance(r, dict) or ('nonfinite_mismatches' in r and not _measured_error(r))
                    or (row.get('within_bound') is True and r.get('nonfinite_mismatches', 0) != 0)
                    for r in [case, *repeats]
                ):
                    problems.append(f'kernel_check.variants.{name}.cases.{cid} has contradictory nonfinite evidence')
                elif (row.get('within_bound') is True and ('within_bound' in case or 'repeat_errors' in case)
                      and not passing_kernel_case(case, report.get('bound'))):
                    problems.append(f'kernel_check.variants.{name}.cases.{cid} contradicts the passing verdict')
    perf = report.get('performance')
    if not isinstance(perf, dict) or perf.get('status') not in ('measured', 'not_measured'):
        problems.append('kernel_check.performance.status must be "measured" or "not_measured"')
    elif perf['status'] == 'not_measured':
        _require_text(perf.get('reason'), 'kernel_check.performance.reason', problems)
    else:
        if not isinstance(perf.get('variants'), dict) or not perf['variants']:
            problems.append('kernel_check.performance.variants must be a non-empty object when measured')


def _check_variant(item, index, round_status, candidate_ids, problems):
    prefix = f'variants[{index}]'
    if not isinstance(item, dict):
        problems.append(f'{prefix} must be an object')
        return
    _require_text(item.get('name'), f'{prefix}.name', problems)
    if 'candidate_id' in item and item['candidate_id'] is not None:
        cid = item['candidate_id']
        if not isinstance(cid, str) or not SLUG.fullmatch(cid):
            problems.append(f'{prefix}.candidate_id must be a valid slug')
        elif candidate_ids is not None and cid not in candidate_ids:
            problems.append(f'{prefix}.candidate_id {cid!r} missing from relations.entities')
    elif round_status == 'round_delivered':
        problems.append(f'{prefix}.candidate_id is required for round_delivered')
    if 'within_bound' in item and not isinstance(item['within_bound'], bool):
        problems.append(f'{prefix}.within_bound must be a boolean')
    if 'end_to_end' in item and item['end_to_end'] is not None:
        e2e = item['end_to_end']
        if not isinstance(e2e, dict):
            problems.append(f'{prefix}.end_to_end must be an object')
        elif e2e.get('status') == 'not_measured':
            _require_text(e2e.get('reason'), f'{prefix}.end_to_end.reason', problems)
        elif not e2e:
            problems.append(f'{prefix}.end_to_end must not be empty')


def _object(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _measured_error(case):
    case = _object(case)
    error = case.get('error')
    count = case.get('nonfinite', 0)
    mismatches = case.get('nonfinite_mismatches')
    if type(count) is not int or count < 0:
        return False
    if 'nonfinite_mismatches' in case:
        if type(mismatches) is not int or mismatches < 0:
            return False
        if mismatches > 0:
            return error in (None, math.inf) and case.get('within_bound') is False
    if _finite(error) and error >= 0:
        if count == 0:
            return True
        # Matched nonfinite contract: explicit nonfinite_mismatches == 0 allows valid finite errors.
        return mismatches == 0
    return (error in (None, math.inf)
            and (count > 0 or (mismatches is not None and mismatches > 0))
            and case.get('within_bound') is False)


def passing_kernel_case(case, bound):
    """Check a passing summary against every provided measurement, including the worst error."""
    if not isinstance(case, dict) or not _finite(bound) or bound < 0:
        return False
    runs = case.get('repeat_errors', [])
    if not isinstance(runs, list) or ('repeat_errors' in case and not runs):
        return False
    for sample in (case, *runs):
        if (not isinstance(sample, dict) or sample.get('within_bound') is not True
                or not _measured_error(sample) or not _finite(sample.get('error')) or sample['error'] > bound):
            return False
    return not runs or case['error'] == max(run['error'] for run in runs)


def _wire_report(report):
    """Retain observed nonfinite outputs without non-JSON Infinity sentinels."""
    from copy import deepcopy

    report = deepcopy(report)
    cases = [*_object(_object(report).get('rounded_reference')).values()]
    for row in _object(_object(report).get('variants')).values():
        cases.extend(_object(_object(row).get('cases')).values())
    runs = [run for case in cases if isinstance(case, dict) and isinstance(case.get('repeat_errors'), list)
            for run in case['repeat_errors']]
    for case in cases + runs:
        if isinstance(case, dict):
            for key in ('error', 'max_error', 'to_floor'):
                val = case.get(key)
                if isinstance(val, float) and not math.isfinite(val):
                    case[key] = None
    return report


def _measured_repeats(case, bound):
    runs = _object(case).get('repeat_errors')
    count = _object(case).get('repeats')
    if (type(count) is not int or count < 2 or not isinstance(runs, list) or len(runs) != count
            or type(case.get('reproducible')) is not bool or not _finite(bound) or bound < 0
            or not _measured_error(case)
            or not all(_measured_error(run) for run in runs)):
        return False
    run_mismatches = [run.get('nonfinite_mismatches', 0) for run in runs]
    if any(type(m) is not int or m < 0 for m in run_mismatches):
        return False
    case_mm = case.get('nonfinite_mismatches')
    if case_mm is not None and case_mm != max(run_mismatches):
        return False
    if case_mm is None and any(m > 0 for m in run_mismatches):
        return False
    errors = [
        run['error'] if (_finite(run.get('error')) and run.get('nonfinite_mismatches', 0) == 0) else math.inf
        for run in runs
    ]
    worst = max(errors)
    return (case.get('error') in (None, math.inf) if worst == math.inf else case.get('error') == worst) and (
        case.get('within_bound') is (worst <= bound)
        and all(run.get('within_bound') is (error <= bound) for run, error in zip(runs, errors)))


def _round_gaps(document):
    """Describe unmeasured checks without claiming evidence bytes were verified."""
    report = _object(document.get('kernel_check'))
    if not report:
        return ['kernel_check report']
    measured = _object(report.get('variants'))
    baseline = report.get('baseline')
    variant_rows = document.get('variants')
    kept = {row['name']: row for row in (variant_rows if isinstance(variant_rows, list) else [])
            if isinstance(row, dict) and _text(row.get('name'))}
    gaps = []
    if not isinstance(baseline, str) or baseline not in kept:
        gaps.append('kept baseline')
    if not any(name != baseline for name in kept):
        gaps.append('kept non-baseline variant')
    if not _object(document.get('end_to_end')) or document['end_to_end'].get('status') == 'not_measured':
        gaps.append('original-workload round summary')
    floors = _object(report.get('rounded_reference'))
    classes = {row.get('shape_class') for row in floors.values()
               if isinstance(row, dict) and isinstance(row.get('shape_class'), str)}
    absent = {'captured', 'random', 'edge'} - classes
    if absent:
        gaps.append('target shape classes: ' + ', '.join(sorted(absent)))
    perf = _object(report.get('performance'))
    timings = _object(perf.get('variants')) if perf.get('status') == 'measured' else {}
    conditions = _object(perf.get('conditions'))
    if not all(_text(conditions.get(field)) for field in ('host', 'session')):
        gaps.append('paired timing host and session')
    warmup = conditions.get('warmup')
    if type(warmup) is not int or warmup < 0:
        gaps.append('paired timing warmup count')
    slow_fix = report.get('slow_fix')
    slow_cases = _object(_object(measured.get(slow_fix)).get('cases')) if _text(slow_fix) else {}
    for name, variant in kept.items():
        row = _object(measured.get(name))
        cases = _object(row.get('cases'))
        if (not cases or set(cases) != set(floors) or row.get('missing_cases') != []
                or not all(_measured_error(case) for case in cases.values())):
            gaps.append(f'{name}: matched kernel cases with FP64 error')
        if not cases or not all(_measured_repeats(case, report.get('bound')) for case in cases.values()):
            gaps.append(f'{name}: repeated kernel executions')
        if name not in (baseline, slow_fix) and (_text(slow_fix) or document.get('slow_fix')):
            if (type(row.get('vs_slow_fix')) is not bool or row.get('missing_slow_fix_cases') != []
                    or not cases or not all(_measured_error(slow_cases.get(key)) for key in cases)):
                gaps.append(f'{name}: matched slow-fix cases')
        timing = _object(timings.get(name))
        base_timing = _object(timings.get(baseline)) if isinstance(baseline, str) else {}
        median = timing.get('median')
        if (type(timing.get('samples')) is not int or timing['samples'] < 1
                or timing['samples'] != base_timing.get('samples')
                or not _finite(median) or median <= 0):
            gaps.append(f'{name}: paired timing samples')
        if name != baseline:
            e2e = _object(variant.get('end_to_end'))
            metrics = _object(e2e.get('metrics'))
            if (e2e.get('status') != 'measured' or not _text(e2e.get('evidence'))
                    or e2e.get('verdict') not in ('pass', 'gap', 'fail', 'noise_limited', 'incomplete')
                    or not metrics or not all(_finite(value) for value in metrics.values())):
                gaps.append(f'{name}: measured original-workload result')
    return gaps


def validate_verdict_report(report):
    """Validate an operator_verdict.py report before trusting handoff reading/entry."""
    if not isinstance(report, dict) or report.get('kind') != 'operator-verdict' or type(report.get('schema_version')) is not int or report.get('schema_version') != 1:
        raise ValueError('verdict report must have kind="operator-verdict" and schema_version=1')
    reading = report.get('reading')
    if reading not in READINGS:
        raise ValueError('verdict report has invalid reading')
    sides = report.get('sides')
    if not isinstance(sides, dict) or not {'A', 'B'} <= set(sides):
        raise ValueError('verdict report requires measured sides A and B')
    return report


def scaffold(handoff, open_state=None, kernel_report=None, end_to_end=None, variants=(), *, verdict_report=None):
    """Build an operator_optimization wire document from local operator-optimize artifacts."""
    if not isinstance(handoff, dict):
        raise ValueError('handoff must be an object')
    for key in ('issue', 'operator', 'entry', 'reading'):
        if not handoff.get(key):
            raise ValueError(f'handoff missing {key}')
    if verdict_report is not None:
        verdict = validate_verdict_report(verdict_report)
        if handoff['reading'] != verdict['reading']:
            raise ValueError(f"handoff reading {handoff['reading']!r} does not match operator_verdict {verdict['reading']!r}")
        expected_entry = 'optional' if verdict['reading'] == 'not_the_source' else 'required'
        if handoff['entry'] != expected_entry:
            raise ValueError(f"handoff entry {handoff['entry']!r} must be {expected_entry!r} for reading {verdict['reading']!r}")
    if open_state is not None and not isinstance(open_state, dict):
        raise ValueError('open state must be an object')
    round_status = (open_state or {}).get('round_status')
    if round_status is not None and round_status not in ROUND_STATUSES:
        raise ValueError('round_status must be handoff_open or round_delivered')
    if not isinstance(variants, (list, tuple)):
        raise ValueError('variants must be a list')
    payload = {
        'kind': 'operator-optimization',
        'schema_version': 1,
        'issue': handoff['issue'],
        'operator': handoff['operator'],
        'entry': handoff['entry'],
        'reading': handoff['reading'],
    }
    if handoff.get('shapes') is not None:
        payload['shapes'] = handoff['shapes']
    if handoff.get('reference_semantics') is not None:
        payload['reference_semantics'] = handoff['reference_semantics']
    if 'slow_fix' in handoff:
        payload['slow_fix'] = handoff['slow_fix']
    if kernel_report is not None:
        payload['kernel_check'] = _wire_report(kernel_report)
    e2e_value = end_to_end if end_to_end is not None else handoff.get('end_to_end')
    if e2e_value is not None:
        if e2e_value == 'not_measured':
            e2e_value = {'status': 'not_measured', 'reason': 'end-to-end run not measured'}
        payload['end_to_end'] = e2e_value
    if variants:
        payload['variants'] = list(variants)
    gaps = _round_gaps(payload)
    payload['round_status'] = 'handoff_open' if gaps or round_status == 'handoff_open' else 'round_delivered'
    if open_state is not None or payload['round_status'] == 'handoff_open':
        source = open_state or {}
        items = {k: source[k] for k in ('remaining_distance', 'variants_not_yet_tried', 'next_step') if k in source}
        if gaps:
            items['missing_checks'] = gaps
            if not _text(items.get('next_step')):
                items['next_step'] = 'Collect missing evidence: ' + gaps[0]
        payload['open_items'] = items
    if handoff.get('reproduce') is not None:
        payload['reproduce'] = handoff['reproduce']
    return payload


def check(document, *, entities=None, historical=False):
    """Validate an operator_optimization wire document without computing tiers or recommendations."""
    problems = []
    if not isinstance(document, dict):
        return {'status': 'problems', 'problems': ['operator_optimization must be an object']}
    unknown = set(document) - (set(REQUIRED_FIELDS) | set(OPTIONAL_FIELDS))
    if unknown:
        problems.append('unknown fields: ' + ', '.join(sorted(unknown)))
    for key in REQUIRED_FIELDS:
        if key not in document:
            problems.append('missing field: ' + key)
    if document.get('kind') != 'operator-optimization':
        problems.append('kind must be "operator-optimization"')
    if type(document.get('schema_version')) is not int or document.get('schema_version') != 1:
        problems.append('schema_version must be 1')
    if 'issue' in document:
        _require_text(document.get('issue'), 'issue', problems)
    operator = document.get('operator')
    if isinstance(operator, dict):
        _require_text(operator.get('name'), 'operator.name', problems)
    elif operator is not None:
        _require_text(operator, 'operator', problems)
    if document.get('entry') not in ENTRIES:
        problems.append('entry must be "required" or "optional"')
    if document.get('reading') not in READINGS:
        problems.append('reading must be one of ' + ', '.join(READINGS))
    elif not historical and document.get('entry') != ('optional' if document['reading'] == 'not_the_source' else 'required'):
        problems.append('entry must match the local FP64 reading')
    round_status = document.get('round_status')
    if round_status not in ROUND_STATUSES:
        problems.append('round_status must be "handoff_open" or "round_delivered"')
    if 'tier' in document or 'recommendation' in document:
        problems.append('precision tiers and recommendations are assigned on the community side')

    if 'kernel_check' in document and document['kernel_check'] is not None:
        _check_kernel_check(document['kernel_check'], problems)
    elif round_status == 'round_delivered':
        problems.append('round_delivered requires kernel_check')

    if 'end_to_end' in document and document['end_to_end'] is not None:
        e2e = document['end_to_end']
        if isinstance(e2e, str):
            if e2e == 'not_measured':
                problems.append('end_to_end "not_measured" must be an object with status and reason')
            else:
                problems.append('end_to_end must be an object')
        elif not isinstance(e2e, dict):
            problems.append('end_to_end must be an object')
        elif e2e.get('status') == 'not_measured':
            _require_text(e2e.get('reason'), 'end_to_end.reason', problems)
        elif not e2e:
            problems.append('end_to_end must not be empty')
    elif round_status == 'round_delivered':
        problems.append('round_delivered requires an end_to_end summary')

    candidate_ids = None
    if entities is not None:
        candidate_ids = {
            e.get('id') for e in entities
            if isinstance(e, dict) and e.get('kind') == 'candidate' and isinstance(e.get('id'), str)
        }

    variants = document.get('variants')
    if variants is not None:
        if not isinstance(variants, list):
            problems.append('variants must be a list')
        else:
            if round_status == 'round_delivered' and not variants:
                problems.append('round_delivered requires non-empty variants')
            for idx, item in enumerate(variants):
                _check_variant(item, idx, round_status, candidate_ids, problems)
    elif round_status == 'round_delivered':
        problems.append('round_delivered requires variants')

    if 'open_items' in document and document['open_items'] is not None:
        open_items = document['open_items']
        if not isinstance(open_items, dict):
            problems.append('open_items must be an object')
        else:
            if 'variants_not_yet_tried' in open_items and not isinstance(open_items['variants_not_yet_tried'], list):
                problems.append('open_items.variants_not_yet_tried must be a list')
    elif round_status == 'handoff_open':
        problems.append('handoff_open requires open_items')

    gaps = _round_gaps(document)
    if round_status == 'round_delivered' and not historical:
        problems.extend('round_delivered missing: ' + gap for gap in gaps)
    if round_status == 'handoff_open' and not historical:
        _require_text(_object(document.get('open_items')).get('next_step'), 'open_items.next_step', problems)
    if isinstance(variants, list):
        names = [row['name'] for row in variants if isinstance(row, dict) and _text(row.get('name'))]
        if not historical and len(names) != len(set(names)):
            problems.append('kept variant names must be unique')

    return {
        'status': 'ok' if not problems else 'problems',
        'problems': problems,
        'round_status': round_status,
        'missing_checks': gaps,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    make = commands.add_parser('scaffold')
    make.add_argument('--handoff', required=True, type=Path)
    make.add_argument('--verdict', type=Path, help='operator_verdict.py JSON report to cross-check handoff reading/entry')
    make.add_argument('--open', dest='open_state', type=Path)
    make.add_argument('--kernel-report', type=Path)
    make.add_argument('--end-to-end', type=Path)
    make.add_argument('--variants', type=Path)
    make.add_argument('--output', required=True, type=Path)
    review = commands.add_parser('check')
    review.add_argument('--payload', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'check':
            result = check(json.loads(args.payload.read_text(encoding='utf-8')))
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result['status'] == 'ok' else 1
        handoff = json.loads(args.handoff.read_text(encoding='utf-8'))
        verdict_report = None
        if args.verdict:
            verdict_report = json.loads(args.verdict.read_text(encoding='utf-8'))
        elif isinstance(handoff.get('verdict'), str) and handoff['verdict'].strip():
            for candidate in (args.handoff.resolve().parent / handoff['verdict'], Path(handoff['verdict'])):
                if candidate.is_file():
                    verdict_report = json.loads(candidate.read_text(encoding='utf-8'))
                    break
        open_state = json.loads(args.open_state.read_text(encoding='utf-8')) if args.open_state else None
        kernel_report = json.loads(args.kernel_report.read_text(encoding='utf-8')) if args.kernel_report else None
        end_to_end = json.loads(args.end_to_end.read_text(encoding='utf-8')) if args.end_to_end else None
        variants = json.loads(args.variants.read_text(encoding='utf-8')) if args.variants else ()
        document = scaffold(handoff, open_state=open_state, kernel_report=kernel_report,
                            end_to_end=end_to_end, variants=variants, verdict_report=verdict_report)
        result = check(document)
        if result['status'] != 'ok':
            print(json.dumps(result, ensure_ascii=False))
            return 1
        encoded = json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(encoded)
        print(json.dumps({'status': 'written', 'output': str(args.output),
                          'round_status': document['round_status'], 'review': result['status'],
                          'missing_checks': result['missing_checks']}, ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({'status': 'error', 'reason': str(exc)}))
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
