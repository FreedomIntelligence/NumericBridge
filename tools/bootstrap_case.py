#!/usr/bin/env python3
"""One-shot case bootstrapper: creates request.json, case-state.json, plan.json, contracts, and recipe lookup (stdlib).
Call: bootstrap_case(case_dir, model=..., framework=..., task='inference', sides=..., ...)
Input: Core task parameters (model, framework, task, sides, dtype, mode, profile, optional model_source/limits/custom).
Output: Initialized case directory with validated case-state.json, plan.json, recipe-lookup.json, optional cpu-reference-plan.json, and standard contracts/.
Requires: Standard library only; never launches remote jobs or modifies existing files unless clean.

CLI:
  python tools/bootstrap_case.py --case-dir ./my-case --model Qwen/Qwen3-0.6B --framework vLLM \
    --task inference --sides ascend-910c,nvidia-h200 --dtype bf16
  python tools/bootstrap_case.py --case-dir ./h3-case --model MiniMax-H3 --framework Diffusers \
    --task inference --profile nb-diffusion-v1 --mode cpu-ref --cpu-dtype fp32 --sides ascend-910c --dtype bf16
"""

__all__ = ['bootstrap_case']
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.case_state import template as state_template, validate as validate_state
from tools.cpu_reference import plan_cpu_reference
from tools.recipe_lookup import lookup_recipe
from tools.workflow import init_plan

_ADAPTER_DIR = ROOT / 'skills' / 'precision-compare' / 'scripts' / 'adapters'


def _write_new_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(doc, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write('\n')


def _default_contracts(profile, task, sides):
    a, b = sides
    exact_required = ['checkpoint-sha256', 'nan-inf-free']
    if profile == 'nb-diffusion-v1':
        exact_required += ['noise-sha256', 'timestep-schedule']
    elif profile == 'nb-diffusion-train-v1':
        exact_required += ['noise-sha256', 'timestep-schedule', 'batch-sample-ids']
    else:
        exact_required += ['token-ids', 'attention-mask']
    contracts = {
        'exact-checks.json': dict(
            schema_version=1,
            sides=dict(side_a=a, side_b=b),
            required_checks=exact_required,
        ),
    }
    if profile == 'nb-diffusion-v1':
        contracts['diffusion-step.json'] = dict(schema_version=1, stage='diffusion-step', sides=dict(side_a=a, side_b=b))
        contracts['diffusion-latent.json'] = dict(schema_version=1, stage='diffusion-latent', sides=dict(side_a=a, side_b=b))
    elif profile == 'nb-diffusion-train-v1':
        contracts['diffusion-step.json'] = dict(schema_version=1, stage='diffusion-step', sides=dict(side_a=a, side_b=b))
        contracts['gradients.json'] = dict(schema_version=1, stage='gradients', sides=dict(side_a=a, side_b=b))
        contracts['updates.json'] = dict(schema_version=1, stage='updates', sides=dict(side_a=a, side_b=b))
    else:
        contracts['scores.json'] = dict(schema_version=1, sides=dict(side_a=a, side_b=b))
        if task == 'inference':
            contracts['distributions.json'] = dict(schema_version=1, sides=dict(side_a=a, side_b=b))
        else:
            contracts['gradients.json'] = dict(schema_version=1, stage='gradients', sides=dict(side_a=a, side_b=b))
    return contracts


def _adapter_hint(framework, profile, is_cpu_ref=False):
    if profile in ('nb-diffusion-v1', 'nb-diffusion-train-v1'):
        return str(_ADAPTER_DIR / 'diffusion_capture.py')
    fw = str(framework or '').strip().lower()
    if not is_cpu_ref and fw in ('vllm', 'vllm-ascend', 'vllm_ascend'):
        return str(_ADAPTER_DIR / 'vllm_capture.py')
    if is_cpu_ref or fw in ('transformers', 'pytorch', 'torch', 'peft', 'accelerate'):
        return str(_ADAPTER_DIR / 'transformers_capture.py')
    return None


def bootstrap_case(case_dir, *, model, framework, task='inference', sides,
                   dtype='bf16', mode='paired', profile='nb-default-v1',
                   cpu_dtype='fp64', hardware_a=None, hardware_b=None,
                   model_source=None, limits=None, custom_requirements=None,
                   param_count=None, checkpoint_bytes=None, host_ram_bytes=None):
    """Initialize a complete case workspace in one command."""
    recipe_task = task
    if task == 'diffusion':
        task, profile = 'inference', 'nb-diffusion-v1'
    elif task == 'diffusion-train':
        task, profile = 'sft', 'nb-diffusion-train-v1'
    elif profile == 'nb-diffusion-v1' and task == 'inference':
        recipe_task = 'diffusion'
    elif profile == 'nb-diffusion-train-v1' and task == 'sft':
        recipe_task = 'diffusion-train'
    root = Path(case_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    for sub in ('inputs', 'contracts', 'environments', 'result'):
        (root / sub).mkdir(exist_ok=True)

    plan = init_plan(task, list(sides), dtype=dtype, mode=mode, profile=profile, cpu_dtype=cpu_dtype)
    resolved_sides = plan['workload']['sides']
    a, b = resolved_sides

    # Lookup standard collection recipes for both sides.
    hw_a = hardware_a or a
    hw_b = hardware_b or ('CPU' if mode in ('cpu-fp64', 'cpu-ref') else b)
    recipes = dict(
        side_a=lookup_recipe(hardware=hw_a, task=recipe_task, framework=framework),
        side_b=lookup_recipe(hardware=hw_b, task=recipe_task, framework=framework),
    )
    _write_new_json(root / 'recipe-lookup.json', recipes)

    cpu_plan = None
    if mode in ('cpu-fp64', 'cpu-ref'):
        cpu_plan = plan_cpu_reference(
            framework=framework, task=task, profile=profile,
            param_count=param_count, checkpoint_bytes=checkpoint_bytes,
            host_ram_bytes=host_ram_bytes,
            requested_dtype='fp64' if mode == 'cpu-fp64' else ('auto' if param_count or checkpoint_bytes else cpu_dtype),
        )
        _write_new_json(root / 'cpu-reference-plan.json', cpu_plan)

    now = datetime.now(timezone.utc).isoformat()
    request_doc = dict(
        schema_version=1,
        created_at=now,
        model=model,
        framework=framework,
        task=task,
        mode=mode,
        profile=profile,
        dtype=dtype,
        sides=resolved_sides,
        hardware=dict(side_a=hw_a, side_b=hw_b),
        model_source=model_source,
        limits=limits or 'No additional constraints',
        custom_requirements=custom_requirements,
        failure_policy='diagnose',
        completion_goal='restore_original_acceptance',
        recommended_adapters=dict(
            side_a=_adapter_hint(framework, profile, is_cpu_ref=False),
            side_b=_adapter_hint(framework, profile, is_cpu_ref=(mode in ('cpu-fp64', 'cpu-ref'))),
        ),
    )
    _write_new_json(root / 'request.json', request_doc)

    state = state_template()
    state.update(
        stage='community_lookup',
        next_action='Run community search, collect side environment receipts, run check_env_parity.py, then launch workflow.py run --jobs 2',
        failure_policy='diagnose',
        completion_goal='restore_original_acceptance',
        stage_telemetry=dict(stages=[dict(stage='request', entered_at=now, exited_at=now, attempts=1, command_wall_seconds=0.0)]),
    )
    check = validate_state(state, request=request_doc, case_dir=root)
    if check['status'] != 'ok':
        raise ValueError('bootstrapped case-state failed validation: ' + '; '.join(check['problems']))
    _write_new_json(root / 'case-state.json', state)

    _write_new_json(root / 'plan.json', plan)
    for name, doc in _default_contracts(profile, task, resolved_sides).items():
        _write_new_json(root / 'contracts' / name, doc)
    for side in resolved_sides:
        _write_new_json(root / 'environments' / f'{side}.json', dict(env={}, path_prepend=[], argv_prefix=[]))

    return dict(
        status='bootstrapped',
        case_dir=str(root),
        sides=resolved_sides,
        profile=profile,
        mode=mode,
        recipes=dict(
            side_a=[r['id'] for r in recipes['side_a']['recipes']],
            side_b=[r['id'] for r in recipes['side_b']['recipes']],
        ),
        cpu_dtype=cpu_plan['cpu_dtype'] if cpu_plan else None,
        cpu_backend=cpu_plan['backend'] if cpu_plan else None,
        adapters=request_doc['recommended_adapters'],
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\nCLI:')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--case-dir', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--framework', required=True)
    parser.add_argument('--task', default='inference', choices=('inference', 'sft', 'rl', 'diffusion', 'diffusion-train'))
    parser.add_argument('--sides', required=True, help='A,B for paired or A for cpu-ref/cpu-fp64')
    parser.add_argument('--dtype', default='bf16', choices=('bf16', 'fp16', 'fp32'))
    parser.add_argument('--mode', default='paired', choices=('paired', 'cpu-fp64', 'cpu-ref'))
    parser.add_argument('--profile', default='nb-default-v1', choices=('nb-default-v1', 'nb-diffusion-v1', 'nb-diffusion-train-v1'))
    parser.add_argument('--cpu-dtype', default='fp64', choices=('fp64', 'fp32'))
    parser.add_argument('--hardware-a')
    parser.add_argument('--hardware-b')
    parser.add_argument('--model-source')
    parser.add_argument('--limits')
    parser.add_argument('--custom-requirements')
    parser.add_argument('--param-count', type=int)
    parser.add_argument('--checkpoint-bytes', type=int)
    parser.add_argument('--host-ram-bytes', type=int)
    args = parser.parse_args(argv)
    try:
        summary = bootstrap_case(
            args.case_dir,
            model=args.model,
            framework=args.framework,
            task=args.task,
            sides=[s.strip() for s in args.sides.split(',') if s.strip()],
            dtype=args.dtype,
            mode=args.mode,
            profile=args.profile,
            cpu_dtype=args.cpu_dtype,
            hardware_a=args.hardware_a,
            hardware_b=args.hardware_b,
            model_source=args.model_source,
            limits=args.limits,
            custom_requirements=args.custom_requirements,
            param_count=args.param_count,
            checkpoint_bytes=args.checkpoint_bytes,
            host_ram_bytes=args.host_ram_bytes,
        )
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2


if __name__ == '__main__':
    sys.exit(main())
