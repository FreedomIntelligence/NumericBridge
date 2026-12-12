#!/usr/bin/env python3
"""Plan an optional TrainBridge GPU-guided NPU training optimization handoff and ingest candidates (stdlib).
Call: plan_trainbridge_task(model=..., task=..., framework=..., output_dir=..., gpu_compile_evidence=..., ...);
      ingest_trainbridge_result(request_doc, result_doc)
Input: Training optimization context + GPU compile/IR evidence + optional summarize_profile.py JSON (for plan),
       or TrainBridge candidates.json (for ingest).
Output: Bounded trainbridge-request.json (for plan), or validated candidate patch queue with independent verification rules (for ingest).
Requires: Standard library only; never imports torch, torch_npu, or launches external tools.

Details:
Optional efficiency plugin interface for YChen-zzz/TrainBridge (Stage 1 GPU torch.compile
supernode rewriting + Stage 2 profiling-driven NPU residual optimization). Complements
cannbot_handoff.py (single-operator microkernels) by targeting whole-graph training fusions
after accuracy alignment. Self-reported speedups and accuracy claims are never trusted;
every ingested candidate must pass NumericBridge acceptance.py and fresh ABBA step timing.

CLI:
  python scripts/trainbridge_handoff.py plan --model MODEL --task sft|rl|diffusion-train --framework FW \
    --output-dir DIR --gpu-evidence-json GPU_IR.json [--profile-summary-json PROF.json] \
    [--acceptance-profile nb-default-v1|nb-diffusion-train-v1] [--dtype bf16|fp16|fp32] \
    [--baseline-step-ms MS] [--max-attempts 4] --output trainbridge-request.json
  python scripts/trainbridge_handoff.py ingest --request trainbridge-request.json \
    --result trainbridge/candidates.json --output trainbridge-ingest.json
"""

from __future__ import annotations

__all__ = ['plan_trainbridge_task', 'ingest_trainbridge_result']

import argparse
import copy
import json
import math
from pathlib import Path
import sys
from typing import Any

TRAIN_TASKS = ('sft', 'rl', 'diffusion-train')
ACCEPTANCE_PROFILES = ('nb-default-v1', 'nb-diffusion-train-v1')
DTYPES = ('bf16', 'fp16', 'fp32')
CANDIDATE_STAGES = ('supernode-rewrite', 'profile-residual', 'combined')
_RESERVED_NAMES = frozenset({'baseline', 'slow_fix', 'rounded_reference'})


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def plan_trainbridge_task(
    *,
    model: str,
    task: str,
    framework: str,
    output_dir: str | Path,
    gpu_compile_evidence: dict[str, Any],
    profile_summary: dict[str, Any] | None = None,
    target_device: str = 'Ascend 910C',
    acceptance_profile: str | None = None,
    dtype: str = 'bf16',
    baseline_step_ms: float | None = None,
    max_attempts: int = 4,
    cann_version: str | None = None,
) -> dict[str, Any]:
    """Build a bounded optional TrainBridge whole-graph NPU training optimization request."""
    _require(_nonempty_str(model), 'model must be non-empty')
    _require(task in TRAIN_TASKS, 'task must be one of ' + '|'.join(TRAIN_TASKS))
    _require(_nonempty_str(framework), 'framework must be non-empty')
    _require(_nonempty_str(str(output_dir)), 'output_dir must be a non-empty path')
    _require(_nonempty_str(target_device), 'target_device must be non-empty')
    _require(dtype in DTYPES, 'dtype must be bf16|fp16|fp32')
    _require(isinstance(gpu_compile_evidence, dict) and bool(gpu_compile_evidence),
             'gpu_compile_evidence must be a non-empty JSON object describing GPU compile/IR teacher signals')
    _require(type(max_attempts) is int and 1 <= max_attempts <= 16, 'max_attempts must be an int in [1, 16]')

    resolved_profile = acceptance_profile or ('nb-diffusion-train-v1' if task == 'diffusion-train' else 'nb-default-v1')
    _require(resolved_profile in ACCEPTANCE_PROFILES, 'acceptance_profile must be ' + '|'.join(ACCEPTANCE_PROFILES))

    if baseline_step_ms is not None:
        _require(isinstance(baseline_step_ms, (int, float)) and not isinstance(baseline_step_ms, bool)
                 and math.isfinite(baseline_step_ms) and baseline_step_ms > 0,
                 'baseline_step_ms must be a positive finite number')

    hotspots = []
    if profile_summary is not None:
        _require(isinstance(profile_summary, dict) and profile_summary.get('kind') == 'profile-summary',
                 'profile_summary must be a summarize_profile.py profile-summary JSON object')
        hotspots = copy.deepcopy(profile_summary.get('top_hotspots') or [])[:10]

    out_dir = Path(output_dir)
    return {
        'kind': 'trainbridge-optimize-request',
        'schema_version': 1,
        'optional_backend': 'trainbridge',
        'decision_policy': 'agent_choice_with_fail_fast_fallback',
        'workload': {
            'model': model.strip(),
            'task': task,
            'framework': framework.strip(),
            'dtype': dtype,
        },
        'target': {
            'device': target_device.strip(),
            'cann_version': cann_version.strip() if _nonempty_str(cann_version) else None,
            'case_private_only': True,
        },
        'gpu_compile_evidence': copy.deepcopy(gpu_compile_evidence),
        'profile_hotspots': hotspots,
        'baseline_step_ms': float(baseline_step_ms) if baseline_step_ms is not None else None,
        'precision_contract': {
            'acceptance_profile': resolved_profile,
            'dtype': dtype,
            'precision_first': True,
            'rule': 'Never relax precision or skip original acceptance checks for training speedup; every candidate must re-pass acceptance.py on frozen batch/seed/noise.',
        },
        'budget': {
            'max_attempts': max_attempts,
            'output_dir': str(out_dir),
            'candidates_manifest': str(out_dir / 'candidates.json'),
        },
        'verification': {
            'precision_verifier': f'skills/precision-compare/scripts/acceptance.py --profile {resolved_profile}',
            'timing_protocol': 'interleaved_same_session_abba',
            'trust_external_speedup_claims': False,
        },
    }


def ingest_trainbridge_result(request_doc: dict[str, Any], result_doc: dict[str, Any]) -> dict[str, Any]:
    """Validate TrainBridge optimization candidates and mark external speedups as unverified."""
    _require(isinstance(request_doc, dict) and request_doc.get('kind') == 'trainbridge-optimize-request',
             'request_doc must be a trainbridge-optimize-request')
    _require(isinstance(result_doc, dict), 'result_doc must be a JSON object')
    candidates = result_doc.get('candidates')
    _require(isinstance(candidates, list) and len(candidates) > 0,
             'result_doc.candidates must be a non-empty list')

    seen: set[str] = set()
    validated: list[dict[str, Any]] = []
    for cand in candidates:
        _require(isinstance(cand, dict), 'each candidate must be an object')
        name = cand.get('name')
        _require(_nonempty_str(name), 'candidate.name required')
        _require(name not in _RESERVED_NAMES and name not in seen, f'invalid or duplicate candidate name: {name}')
        seen.add(name)
        stage = cand.get('stage')
        _require(stage in CANDIDATE_STAGES, f'candidate {name}: stage must be one of ' + '|'.join(CANDIDATE_STAGES))
        patch_files = cand.get('patch_files')
        _require(isinstance(patch_files, list) and len(patch_files) > 0 and all(_nonempty_str(p) for p in patch_files),
                 f'candidate {name}: non-empty patch_files required')
        override_env = cand.get('override_env') or {}
        _require(isinstance(override_env, dict) and all(_nonempty_str(k) and isinstance(v, str) for k, v in override_env.items()),
                 f'candidate {name}: override_env must be a string-to-string mapping')
        reported_ms = cand.get('reported_step_ms')
        if reported_ms is not None:
            _require(isinstance(reported_ms, (int, float)) and not isinstance(reported_ms, bool)
                     and math.isfinite(reported_ms) and reported_ms > 0,
                     f'candidate {name}: reported_step_ms must be a positive finite number')

        validated.append({
            'name': name.strip(),
            'producer': 'trainbridge',
            'stage': stage,
            'patch_files': list(patch_files),
            'override_env': dict(override_env),
            'summary': str(cand.get('summary') or '').strip() or None,
            'unverified_reported_step_ms': float(reported_ms) if reported_ms is not None else None,
            'verification_status': 'pending_independent_verification',
        })

    profile = request_doc['precision_contract']['acceptance_profile']
    return {
        'kind': 'trainbridge-optimize-ingest',
        'schema_version': 1,
        'producer': 'trainbridge',
        'workload': copy.deepcopy(request_doc['workload']),
        'acceptance_profile': profile,
        'candidates': validated,
        'required_verification': [
            f'Re-run native end-to-end training capture and judge with acceptance.py --profile {profile}.',
            'Replace any unverified_reported_step_ms with fresh interleaved ABBA step timing on the target NPU.',
            'Reject any candidate that regresses precision or violates frozen batch/seed/noise checks.',
        ],
    }


def _load_json(path: Path) -> Any:
    with path.open(encoding='utf-8') as stream:
        return json.load(stream)


def _write_new_json(path: Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(doc, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write('\n')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Optional TrainBridge NPU training graph optimization handoff (plan / ingest).')
    sub = parser.add_subparsers(dest='command', required=True)

    p_plan = sub.add_parser('plan', help='export a bounded TrainBridge optimization request')
    p_plan.add_argument('--model', required=True)
    p_plan.add_argument('--task', required=True, choices=TRAIN_TASKS)
    p_plan.add_argument('--framework', required=True)
    p_plan.add_argument('--output-dir', required=True)
    p_plan.add_argument('--gpu-evidence-json', required=True, type=Path)
    p_plan.add_argument('--profile-summary-json', type=Path)
    p_plan.add_argument('--target-device', default='Ascend 910C')
    p_plan.add_argument('--cann-version')
    p_plan.add_argument('--acceptance-profile', choices=ACCEPTANCE_PROFILES)
    p_plan.add_argument('--dtype', default='bf16', choices=DTYPES)
    p_plan.add_argument('--baseline-step-ms', type=float)
    p_plan.add_argument('--max-attempts', type=int, default=4)
    p_plan.add_argument('--output', required=True, type=Path)

    p_ing = sub.add_parser('ingest', help='ingest TrainBridge candidates for independent NumericBridge verification')
    p_ing.add_argument('--request', required=True, type=Path)
    p_ing.add_argument('--result', required=True, type=Path)
    p_ing.add_argument('--output', required=True, type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            prof = _load_json(args.profile_summary_json) if args.profile_summary_json else None
            doc = plan_trainbridge_task(
                model=args.model,
                task=args.task,
                framework=args.framework,
                output_dir=args.output_dir,
                gpu_compile_evidence=_load_json(args.gpu_evidence_json),
                profile_summary=prof,
                target_device=args.target_device,
                cann_version=args.cann_version,
                acceptance_profile=args.acceptance_profile,
                dtype=args.dtype,
                baseline_step_ms=args.baseline_step_ms,
                max_attempts=args.max_attempts,
            )
            _write_new_json(args.output, doc)
            print(json.dumps({
                'status': 'planned',
                'output': str(args.output.resolve()),
                'acceptance_profile': doc['precision_contract']['acceptance_profile'],
                'hotspots_attached': len(doc['profile_hotspots']),
            }, ensure_ascii=False))
            return 0

        doc = ingest_trainbridge_result(_load_json(args.request), _load_json(args.result))
        _write_new_json(args.output, doc)
        print(json.dumps({
            'status': 'ingested',
            'output': str(args.output.resolve()),
            'candidates': [c['name'] for c in doc['candidates']],
        }, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({'status': 'error', 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
