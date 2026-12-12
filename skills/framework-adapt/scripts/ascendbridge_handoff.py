#!/usr/bin/env python3
"""Plan an optional AscendBridge NPU adaptation handoff and ingest results (stdlib).
Call: plan_ascendbridge_task(model=..., framework=..., task=..., output_dir=..., ...);
      ingest_ascendbridge_result(request_doc, result_doc)
Input: Adaptation request context (for plan), or AscendBridge result.json (for ingest).
Output: Bounded ascendbridge-request.json (for plan), or validated NumericBridge preflight handoff (for ingest).
Requires: Standard library only; never imports torch_npu, clones repositories, or executes external tools.

Details:
Optional efficiency plugin interface for SLAI-AscendBridge (PyTorch-to-Ascend NPU adaptation,
Diffusers/LoRA migration, and launch self-healing). The agent decides freely whether to solve
adaptation directly or delegate to AscendBridge after >=2 failed attempts. Any self-reported
precision or benchmark claim from AscendBridge is stripped and must be independently verified
by NumericBridge environment_receipt.py, check_env_parity.py, and formal cross-stack capture.

CLI:
  python scripts/ascendbridge_handoff.py plan --model MODEL --framework FW --task inference|sft|rl|diffusion|diffusion-train \
    --output-dir DIR [--revision SHA] [--target-device "Ascend 910C"] [--error-log-json DIGEST.json] \
    [--max-attempts 4] --output ascendbridge-request.json
  python scripts/ascendbridge_handoff.py ingest --request ascendbridge-request.json \
    --result ascendbridge/result.json --output adapted-handoff.json
"""

from __future__ import annotations

__all__ = ['plan_ascendbridge_task', 'ingest_ascendbridge_result']

import argparse
import copy
import json
from pathlib import Path
import sys
from typing import Any

TASKS = ('inference', 'sft', 'rl', 'diffusion', 'diffusion-train')
RESULT_STATUSES = ('adapted', 'blocked', 'failed')


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _recommend_skill(task: str, framework: str) -> str:
    fw = str(framework or '').strip().lower()
    if task in ('diffusion', 'diffusion-train') or fw in ('diffusers', 'comfyui', 'diffsynth-studio', 'mindie-sd'):
        return 'ascend-diffusers-adaptation'
    if task == 'sft' or fw in ('peft', 'trl', 'axolotl', 'llamafactory', 'llama-factory', 'ms-swift'):
        return 'ascend-torch-lora'
    return 'ascend-adaptation'


def plan_ascendbridge_task(
    *,
    model: str,
    framework: str,
    task: str,
    output_dir: str | Path,
    revision: str | None = None,
    target_device: str = 'Ascend 910C',
    error_summary: dict[str, Any] | str | None = None,
    prior_attempts: int = 0,
    max_attempts: int = 4,
    cann_version: str | None = None,
) -> dict[str, Any]:
    """Build a bounded optional AscendBridge adaptation request."""
    _require(_nonempty_str(model), 'model must be non-empty')
    _require(_nonempty_str(framework), 'framework must be non-empty')
    _require(task in TASKS, 'task must be one of ' + '|'.join(TASKS))
    _require(_nonempty_str(str(output_dir)), 'output_dir must be a non-empty path')
    _require(_nonempty_str(target_device), 'target_device must be non-empty')
    _require(type(prior_attempts) is int and prior_attempts >= 0, 'prior_attempts must be a non-negative int')
    _require(type(max_attempts) is int and 1 <= max_attempts <= 16, 'max_attempts must be an int in [1, 16]')

    out_dir = Path(output_dir)
    summary_payload: Any = None
    if isinstance(error_summary, dict):
        summary_payload = copy.deepcopy(error_summary)
    elif _nonempty_str(error_summary):
        summary_payload = {'note': str(error_summary).strip()[:1000]}

    return {
        'kind': 'ascendbridge-adapt-request',
        'schema_version': 1,
        'optional_backend': 'ascendbridge',
        'decision_policy': 'agent_choice_with_fail_fast_fallback',
        'recommended_skill': _recommend_skill(task, framework),
        'workload': {
            'model': model.strip(),
            'revision': revision.strip() if _nonempty_str(revision) else None,
            'framework': framework.strip(),
            'task': task,
        },
        'target': {
            'device': target_device.strip(),
            'cann_version': cann_version.strip() if _nonempty_str(cann_version) else None,
            'case_private_only': True,
        },
        'prior_attempts': prior_attempts,
        'error_summary': summary_payload,
        'guardrails': {
            'preserve_peer_core_packages': True,
            'no_shared_image_mutation': True,
            'no_silent_cpu_fallback': True,
            'fail_fast_fallback': 'If AscendBridge fails or cannot install cleanly in case_dir/plugins, immediately fall back to NumericBridge default adaptation.',
        },
        'budget': {
            'max_attempts': max_attempts,
            'output_dir': str(out_dir),
            'result_manifest': str(out_dir / 'result.json'),
        },
        'verification': {
            'required_after_ingest': [
                'tools/environment_receipt.py --include-source-state --parity-output parity-npu.json',
                'tools/check_env_parity.py',
                'skills/precision-compare/scripts/runtime_probe.py',
            ],
            'trust_external_precision_claims': False,
        },
    }


def ingest_ascendbridge_result(request_doc: dict[str, Any], result_doc: dict[str, Any]) -> dict[str, Any]:
    """Validate an AscendBridge result manifest and strip unverified external precision claims."""
    _require(isinstance(request_doc, dict) and request_doc.get('kind') == 'ascendbridge-adapt-request',
             'request_doc must be an ascendbridge-adapt-request')
    _require(isinstance(result_doc, dict), 'result_doc must be a JSON object')

    status = result_doc.get('status')
    _require(status in RESULT_STATUSES, 'result.status must be adapted|blocked|failed')

    launch_cmd = result_doc.get('launch_command')
    if status == 'adapted':
        _require(isinstance(launch_cmd, list) and len(launch_cmd) > 0 and all(_nonempty_str(a) for a in launch_cmd),
                 'adapted result requires non-empty launch_command argv list')
    elif launch_cmd is not None:
        _require(isinstance(launch_cmd, list) and all(_nonempty_str(a) for a in launch_cmd),
                 'launch_command must be a list of non-empty strings')

    modified_files = result_doc.get('modified_files') or []
    _require(isinstance(modified_files, list) and all(_nonempty_str(p) for p in modified_files),
             'modified_files must be a list of non-empty paths')

    env_overrides = result_doc.get('env_overrides') or {}
    _require(isinstance(env_overrides, dict) and all(_nonempty_str(k) and isinstance(v, str) for k, v in env_overrides.items()),
             'env_overrides must be a string-to-string mapping')

    stripped_claims = [k for k in ('precision_passed', 'benchmark_passed', 'verdict', 'passed') if k in result_doc]
    next_action = (
        'Run environment_receipt.py + check_env_parity.py + native preflight capture to independently verify readiness.'
        if status == 'adapted'
        else 'Fall back to NumericBridge default framework-adapt path or record documented blocker.'
    )

    return {
        'kind': 'ascendbridge-adapt-ingest',
        'schema_version': 1,
        'producer': 'ascendbridge',
        'status': status,
        'ready_for_numericbridge_preflight': status == 'adapted',
        'workload': copy.deepcopy(request_doc['workload']),
        'launch_command': list(launch_cmd) if launch_cmd else None,
        'modified_files': list(modified_files),
        'env_overrides': dict(env_overrides),
        'notes': str(result_doc.get('notes') or '').strip() or None,
        'stripped_unverified_claims': stripped_claims,
        'next_action': next_action,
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
    parser = argparse.ArgumentParser(description='Optional AscendBridge NPU adaptation handoff (plan / ingest).')
    sub = parser.add_subparsers(dest='command', required=True)

    p_plan = sub.add_parser('plan', help='export a bounded AscendBridge adaptation request')
    p_plan.add_argument('--model', required=True)
    p_plan.add_argument('--framework', required=True)
    p_plan.add_argument('--task', required=True, choices=TASKS)
    p_plan.add_argument('--output-dir', required=True)
    p_plan.add_argument('--revision')
    p_plan.add_argument('--target-device', default='Ascend 910C')
    p_plan.add_argument('--cann-version')
    p_plan.add_argument('--error-log-json', type=Path, help='optional summarize_log.py JSON output')
    p_plan.add_argument('--prior-attempts', type=int, default=0)
    p_plan.add_argument('--max-attempts', type=int, default=4)
    p_plan.add_argument('--output', required=True, type=Path)

    p_ing = sub.add_parser('ingest', help='ingest and validate an AscendBridge result manifest')
    p_ing.add_argument('--request', required=True, type=Path)
    p_ing.add_argument('--result', required=True, type=Path)
    p_ing.add_argument('--output', required=True, type=Path)

    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            err_doc = _load_json(args.error_log_json) if args.error_log_json else None
            doc = plan_ascendbridge_task(
                model=args.model,
                framework=args.framework,
                task=args.task,
                output_dir=args.output_dir,
                revision=args.revision,
                target_device=args.target_device,
                cann_version=args.cann_version,
                error_summary=err_doc,
                prior_attempts=args.prior_attempts,
                max_attempts=args.max_attempts,
            )
            _write_new_json(args.output, doc)
            print(json.dumps({
                'status': 'planned',
                'output': str(args.output.resolve()),
                'recommended_skill': doc['recommended_skill'],
            }, ensure_ascii=False))
            return 0

        doc = ingest_ascendbridge_result(_load_json(args.request), _load_json(args.result))
        _write_new_json(args.output, doc)
        print(json.dumps({
            'status': doc['status'],
            'output': str(args.output.resolve()),
            'ready_for_numericbridge_preflight': doc['ready_for_numericbridge_preflight'],
            'stripped_unverified_claims': doc['stripped_unverified_claims'],
        }, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({'status': 'error', 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
