#!/usr/bin/env python3
"""Plan an optional cannbot Ascend operator optimization handoff and ingest candidates (stdlib).
Call: plan_cannbot_task(handoff, output_dir=..., target_device='Ascend 910C', ...);
      ingest_cannbot_candidates(request_doc, candidates_doc, base_spec=...)
Input: Diagnosis handoff.json (for plan), or cannbot candidates.json + base kernel_check spec (for ingest).
Output: Bounded cannbot-request.json (for plan), or merged kernel_check.py spec + variant metadata (for ingest).
Requires: Standard library only; never imports cannbot, torch_npu, or launches external tools.

Details:
Follows the same optional-interface pattern as msprobe_capture.py: NumericBridge stays
independent of whether cannbot is installed. When an Ascend NPU environment provides
cannbot (via CLI, MCP, or skill), this helper packages a validated handoff into a bounded
request and converts returned candidate outputs back into a kernel_check.py spec so all
precision and timing measurements go through NumericBridge's own verifier.

CLI:
  python scripts/cannbot_handoff.py plan --handoff handoff.json --output-dir result/optimize/op/cannbot \
    [--target-device "Ascend 910C"] [--backend auto|triton-ascend|ascend-c|torch-npu-custom-op] \
    [--cann-version V] [--max-attempts 8] [--bound X] --output cannbot-request.json
  python scripts/cannbot_handoff.py ingest --request cannbot-request.json \
    --candidates cannbot/candidates.json --base-spec kernel-spec.json --output merged-kernel-spec.json
"""

__all__ = ['plan_cannbot_task', 'ingest_cannbot_candidates', 'BACKENDS']
import argparse
import copy
import json
import math
from pathlib import Path
import re
import sys

BACKENDS = ('auto', 'triton-ascend', 'ascend-c', 'torch-npu-custom-op')
_SHA256 = re.compile(r'^[0-9a-f]{64}$')
_RESERVED_VARIANTS = frozenset({'baseline', 'slow_fix', 'rounded_reference'})


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _load(path):
    with Path(path).open(encoding='utf-8') as stream:
        return json.load(stream)


def _nonempty_str(value):
    return isinstance(value, str) and bool(value.strip())


def plan_cannbot_task(handoff, *, output_dir, target_device='Ascend 910C',
                      preferred_backend='auto', max_attempts=8, bound=None,
                      cann_version=None):
    """Build a bounded optional cannbot request from diagnosis handoff.json."""
    _require(isinstance(handoff, dict), 'handoff must be a JSON object')
    _require(_nonempty_str(output_dir), 'output_dir must be a non-empty path')
    _require(_nonempty_str(target_device), 'target_device must be non-empty')
    _require(preferred_backend in BACKENDS, 'preferred_backend must be one of ' + '|'.join(BACKENDS))
    _require(type(max_attempts) is int and 1 <= max_attempts <= 32, 'max_attempts must be an int in [1, 32]')
    if bound is not None:
        _require(type(bound) in (int, float) and math.isfinite(bound) and bound > 0, 'bound must be a positive finite number')

    issue = handoff.get('issue')
    operator = handoff.get('operator')
    shapes = handoff.get('shapes')
    ref_sem = handoff.get('reference_semantics')
    operands = handoff.get('operands')
    entry = handoff.get('entry', 'required')

    _require(_nonempty_str(issue), 'handoff.issue must be non-empty')
    _require(isinstance(operator, dict) and _nonempty_str(operator.get('name')), 'handoff.operator.name required')
    _require(isinstance(shapes, list) and len(shapes) > 0 and all(isinstance(s, dict) for s in shapes),
             'handoff.shapes must be a non-empty list of shape objects')
    _require(isinstance(ref_sem, dict) and bool(ref_sem), 'handoff.reference_semantics must be a non-empty object')
    _require(isinstance(operands, list) and len(operands) > 0, 'handoff.operands must be a non-empty list')
    validated_operands = []
    for row in operands:
        _require(isinstance(row, dict) and _nonempty_str(row.get('file')), 'each operand needs a file path')
        digest = row.get('sha256')
        _require(isinstance(digest, str) and _SHA256.fullmatch(digest), 'each operand requires a 64-hex sha256')
        validated_operands.append(dict(file=row['file'], sha256=digest))
    _require(entry in ('required', 'optional'), 'handoff.entry must be required|optional')

    out_dir = Path(output_dir)
    return dict(
        kind='cannbot-operator-request',
        schema_version=1,
        optional_backend='cannbot',
        issue=issue,
        entry=entry,
        target=dict(
            device=target_device.strip(),
            cann_version=cann_version.strip() if _nonempty_str(cann_version) else None,
            preferred_backend=preferred_backend,
            case_private_install_only=True,
        ),
        operator=copy.deepcopy(operator),
        shapes=copy.deepcopy(shapes),
        reference_semantics=copy.deepcopy(ref_sem),
        operands=validated_operands,
        precision_contract=dict(
            target_reference='fp64',
            precision_first=True,
            bound=float(bound) if bound is not None else None,
            rule='Match FP64 reference semantics; never tune against the peer stack or relax precision for speed.',
        ),
        budget=dict(
            max_attempts=max_attempts,
            output_dir=str(out_dir),
            candidates_manifest=str(out_dir / 'candidates.json'),
        ),
        verification=dict(
            verifier='skills/operator-optimize/scripts/kernel_check.py',
            require_native_end_to_end=True,
            handoff_reproduce=copy.deepcopy(handoff.get('reproduce') or {}),
        ),
    )


def _valid_output_ref(value):
    if _nonempty_str(value):
        return True
    return isinstance(value, list) and len(value) > 0 and all(_nonempty_str(item) for item in value)


def ingest_cannbot_candidates(request_doc, candidates_doc, *, base_spec):
    """Merge validated cannbot candidates into a kernel_check.py spec without trusting self-scores."""
    _require(isinstance(request_doc, dict) and request_doc.get('kind') == 'cannbot-operator-request',
             'request_doc must be a cannbot-operator-request')
    _require(isinstance(candidates_doc, dict) and isinstance(candidates_doc.get('candidates'), list)
             and len(candidates_doc['candidates']) > 0,
             'candidates_doc.candidates must be a non-empty list')
    _require(isinstance(base_spec, dict) and isinstance(base_spec.get('cases'), list) and len(base_spec['cases']) > 0,
             'base_spec must be a valid kernel_check spec with non-empty cases')

    spec = copy.deepcopy(base_spec)
    case_ids = [case['id'] for case in spec['cases']]
    existing = set()
    for case in spec['cases']:
        existing.update((case.get('variants') or {}).keys())

    seen_names = set()
    variant_records = []
    timing_variants = {}
    for cand in candidates_doc['candidates']:
        _require(isinstance(cand, dict), 'each candidate must be an object')
        name = cand.get('name')
        _require(_nonempty_str(name), 'candidate.name required')
        _require(name not in _RESERVED_VARIANTS and name not in existing and name not in seen_names,
                 f'invalid or duplicate candidate variant name: {name}')
        backend = cand.get('backend')
        _require(backend in BACKENDS and backend != 'auto', f'candidate {name}: concrete backend required')
        sources = cand.get('source_files')
        _require(isinstance(sources, list) and len(sources) > 0 and all(_nonempty_str(p) for p in sources),
                 f'candidate {name}: non-empty source_files required')
        override_entry = cand.get('override_entry')
        _require(_nonempty_str(override_entry), f'candidate {name}: override_entry required')
        outputs = cand.get('outputs')
        _require(isinstance(outputs, dict) and set(case_ids) <= set(outputs),
                 f'candidate {name}: outputs must cover all base_spec cases {case_ids}')
        for cid in case_ids:
            _require(_valid_output_ref(outputs[cid]), f'candidate {name}: invalid output path for case {cid}')
        seen_names.add(name)
        for case in spec['cases']:
            case.setdefault('variants', {})[name] = copy.deepcopy(outputs[case['id']])
        if 'timing_ms' in cand and cand['timing_ms'] is not None:
            samples = cand['timing_ms']
            _require(isinstance(samples, list) and len(samples) > 0
                     and all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in samples),
                     f'candidate {name}: timing_ms must be a non-empty list of finite non-negative numbers')
            timing_variants[name] = list(samples)
        variant_records.append(dict(
            name=name,
            producer='cannbot',
            backend=backend,
            source_files=list(sources),
            override_entry=override_entry,
            notes=cand.get('notes'),
        ))

    if timing_variants and isinstance(spec.get('timing'), dict):
        spec['timing'].setdefault('variants', {}).update(timing_variants)

    return dict(
        kind='cannbot-ingested-spec',
        schema_version=1,
        issue=request_doc['issue'],
        operator=request_doc['operator']['name'],
        kernel_spec=spec,
        variants=variant_records,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)

    p_plan = sub.add_parser('plan', help='Create a bounded cannbot request from handoff.json')
    p_plan.add_argument('--handoff', required=True)
    p_plan.add_argument('--output-dir', required=True)
    p_plan.add_argument('--target-device', default='Ascend 910C')
    p_plan.add_argument('--backend', default='auto', choices=BACKENDS)
    p_plan.add_argument('--cann-version')
    p_plan.add_argument('--max-attempts', type=int, default=8)
    p_plan.add_argument('--bound', type=float)
    p_plan.add_argument('--output', required=True)

    p_ing = sub.add_parser('ingest', help='Merge cannbot candidates into a kernel_check.py spec')
    p_ing.add_argument('--request', required=True)
    p_ing.add_argument('--candidates', required=True)
    p_ing.add_argument('--base-spec', required=True)
    p_ing.add_argument('--output', required=True, help='write merged kernel_check spec JSON')
    p_ing.add_argument('--variants-output', help='optional path to write variant provenance metadata')

    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            doc = plan_cannbot_task(
                _load(args.handoff),
                output_dir=args.output_dir,
                target_device=args.target_device,
                preferred_backend=args.backend,
                max_attempts=args.max_attempts,
                bound=args.bound,
                cann_version=args.cann_version,
            )
            with Path(args.output).open('x', encoding='utf-8') as stream:
                json.dump(doc, stream, indent=2, ensure_ascii=False)
                stream.write('\n')
            print(json.dumps(dict(status='planned', output=str(Path(args.output).resolve()),
                                  operator=doc['operator']['name'], backend=doc['target']['preferred_backend'])))
            return 0
        merged = ingest_cannbot_candidates(
            _load(args.request),
            _load(args.candidates),
            base_spec=_load(args.base_spec),
        )
        with Path(args.output).open('x', encoding='utf-8') as stream:
            json.dump(merged['kernel_spec'], stream, indent=2, ensure_ascii=False)
            stream.write('\n')
        if args.variants_output:
            with Path(args.variants_output).open('x', encoding='utf-8') as stream:
                json.dump(dict(issue=merged['issue'], operator=merged['operator'], variants=merged['variants']),
                          stream, indent=2, ensure_ascii=False)
                stream.write('\n')
        print(json.dumps(dict(status='ingested', output=str(Path(args.output).resolve()),
                              variants=[v['name'] for v in merged['variants']])))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2


if __name__ == '__main__':
    sys.exit(main())
