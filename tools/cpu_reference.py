#!/usr/bin/env python3
"""Plan a deterministic CPU reference capture for single-accelerator comparisons (stdlib).
Call: plan_cpu_reference(framework=None, task='inference', param_count=None, checkpoint_bytes=None, host_ram_bytes=None, requested_dtype='auto', profile='nb-default-v1')
Input: Target accelerator framework, task, model size/RAM budget, and requested reference dtype.
Output: Structured CPU reference plan (backend, dtype fp64|fp32, RAM estimate, env, alignment checklist).
Requires: Standard library only; never imports Torch or launches workloads.

Details:
Single-accelerator comparisons (`card-cpu` / `workflow.py init --mode cpu-ref`) need a
reproducible CPU numerical reference without wasting budget porting serving engines
(such as vLLM, vLLM-Ascend, SGLang, TensorRT-LLM, MindIE-LLM, LMDeploy) to CPU.
This helper checks host RAM against FP64/FP32 memory needs, selects the right CPU
reference backend, and emits deterministic environment settings and contract notes.

CLI: python tools/cpu_reference.py plan --framework vLLM --task inference
     [--profile nb-default-v1|nb-diffusion-v1] [--param-count N | --checkpoint-bytes B]
     [--host-ram-bytes B] [--dtype auto|fp64|fp32] [--output NEW.json]
"""

__all__ = ['plan_cpu_reference', 'detect_host_ram_bytes']
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ACCELERATOR_ONLY_FRAMEWORKS = frozenset({
    'vllm', 'vllm-ascend', 'vllm_ascend', 'sglang', 'tensorrt-llm', 'trt-llm',
    'mindie', 'mindie-llm', 'lmdeploy', 'mindspeed', 'mindspeed-llm',
    'flashinfer', 'megatron', 'megatron-lm', 'slime', 'verl', 'openrlhf',
    'sglang-diffusion', 'vllm-omni', 'xdit', 'mindie-sd', 'mindspeed-mm',
})
NATIVE_CPU_FRAMEWORKS = frozenset({
    'pytorch', 'torch', 'transformers', 'diffusers', 'llama.cpp', 'llamacpp',
    'peft', 'trl', 'accelerate',
})
DIFFUSION_FRAMEWORKS = frozenset({
    'diffusers', 'sglang-diffusion', 'vllm-omni', 'xdit', 'mindie-sd',
    'diffsynth-studio', 'kohya-ss', 'mindspeed-mm',
    'comfyui', 'dit', 'wan', 'hunyuanvideo', 'minimax-h3',
})
# Conservative working-set multiplier over raw weight storage (weights + activations + overhead).
_RAM_OVERHEAD = 1.6
_HOST_SAFETY_FRACTION = 0.75


def _norm(value):
    return str(value or '').strip().lower().replace(' ', '-')


def detect_host_ram_bytes():
    """Return total host RAM in bytes on Linux/macOS, or None when unavailable."""
    meminfo = Path('/proc/meminfo')
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding='utf-8').splitlines():
                if line.startswith('MemAvailable:') or line.startswith('MemTotal:'):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        val = int(parts[1]) * 1024
                        if line.startswith('MemAvailable:'):
                            return val
                        total = val
            if 'total' in locals():
                return total
        except OSError:
            pass
    if sys.platform == 'darwin':
        try:
            out = subprocess.check_output(['sysctl', '-n', 'hw.memsize'], text=True).strip()
            if out.isdigit():
                return int(out)
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _estimate_params(param_count, checkpoint_bytes):
    if param_count is not None:
        if type(param_count) is not int or param_count <= 0:
            raise ValueError('param_count must be a positive integer')
        return param_count
    if checkpoint_bytes is not None:
        if type(checkpoint_bytes) is not int or checkpoint_bytes <= 0:
            raise ValueError('checkpoint_bytes must be a positive integer')
        # Standard BF16/FP16 checkpoints store 2 bytes per parameter.
        return max(1, checkpoint_bytes // 2)
    return None


def _choose_backend(framework, profile):
    key = _norm(framework)
    is_diffusion = profile in ('nb-diffusion-v1', 'nb-diffusion-train-v1') or key in DIFFUSION_FRAMEWORKS
    if key in ACCELERATOR_ONLY_FRAMEWORKS:
        backend = 'diffusers-eager-cpu' if is_diffusion else 'pytorch-transformers-eager-cpu'
        return dict(
            backend=backend,
            same_framework_on_cpu=False,
            avoid_cpu_port=True,
            reason=(f'{framework} is an accelerator-focused runtime; use native {backend} '
                    'with identical weights and inputs as the CPU numerical reference instead of '
                    'porting or compiling the serving engine for CPU, unless testing its CPU backend explicitly.'),
        )
    if key in NATIVE_CPU_FRAMEWORKS or not key:
        backend = 'diffusers-eager-cpu' if is_diffusion else (f'{framework}-cpu' if framework else 'pytorch-eager-cpu')
        return dict(
            backend=backend,
            same_framework_on_cpu=bool(framework),
            avoid_cpu_port=False,
            reason='Framework supports native CPU execution; run deterministic eager CPU mode.',
        )
    backend = 'diffusers-eager-cpu' if is_diffusion else 'pytorch-eager-cpu'
    return dict(
        backend=backend,
        same_framework_on_cpu=False,
        avoid_cpu_port=False,
        reason=(f'Verify whether {framework} has a stable CPU eager path; if not, fall back to '
                f'{backend} with identical weights and inputs and record the backend difference.'),
    )


def plan_cpu_reference(*, framework=None, task='inference', param_count=None,
                       checkpoint_bytes=None, host_ram_bytes=None,
                       requested_dtype='auto', profile='nb-default-v1', threads=None):
    if task == 'diffusion':
        task, profile = 'inference', 'nb-diffusion-v1'
    elif task == 'diffusion-train':
        task, profile = 'sft', 'nb-diffusion-train-v1'
    if task not in ('inference', 'sft', 'rl'):
        raise ValueError('task must be inference|sft|rl|diffusion|diffusion-train')
    if requested_dtype not in ('auto', 'fp64', 'fp32'):
        raise ValueError('requested_dtype must be auto|fp64|fp32')
    if profile not in ('nb-default-v1', 'nb-diffusion-v1', 'nb-diffusion-train-v1'):
        raise ValueError('profile must be nb-default-v1|nb-diffusion-v1|nb-diffusion-train-v1')
    params = _estimate_params(param_count, checkpoint_bytes)
    ram = host_ram_bytes if host_ram_bytes is not None else detect_host_ram_bytes()
    if ram is not None and (type(ram) is not int or ram <= 0):
        raise ValueError('host_ram_bytes must be a positive integer')

    fp64_bytes = int(params * 8 * _RAM_OVERHEAD) if params is not None else None
    fp32_bytes = int(params * 4 * _RAM_OVERHEAD) if params is not None else None
    budget_bytes = int(ram * _HOST_SAFETY_FRACTION) if ram is not None else None

    scope_mode = 'full-model'
    if requested_dtype in ('fp64', 'fp32'):
        selected_dtype = requested_dtype
        needed = fp64_bytes if selected_dtype == 'fp64' else fp32_bytes
        if needed is not None and budget_bytes is not None and needed > budget_bytes:
            scope_mode = 'bounded-layer-or-window'
            dtype_reason = (f'Requested CPU {selected_dtype.upper()} estimated working set '
                            f'({needed / (1024 ** 3):.1f} GiB) exceeds safe host RAM budget '
                            f'({budget_bytes / (1024 ** 3):.1f} GiB); use a bounded layer/step '
                            'or isolated-module reference contract.')
        else:
            dtype_reason = f'Using explicitly requested CPU {selected_dtype.upper()} reference.'
    else:
        if fp64_bytes is None or budget_bytes is None:
            selected_dtype = 'fp64'
            dtype_reason = ('Defaulting to CPU FP64 reference (provide --param-count or '
                            '--checkpoint-bytes to pre-check RAM headroom before loading).')
        elif fp64_bytes <= budget_bytes:
            selected_dtype = 'fp64'
            dtype_reason = (f'CPU FP64 fits within safe host RAM budget '
                            f'({fp64_bytes / (1024 ** 3):.1f} GiB <= {budget_bytes / (1024 ** 3):.1f} GiB).')
        elif fp32_bytes <= budget_bytes:
            selected_dtype = 'fp32'
            dtype_reason = (f'CPU FP64 ({fp64_bytes / (1024 ** 3):.1f} GiB) exceeds safe host RAM '
                            f'({budget_bytes / (1024 ** 3):.1f} GiB); falling back to CPU FP32 '
                            'reference (still higher precision than BF16/FP16 accelerator compute).')
        else:
            selected_dtype = 'fp32'
            scope_mode = 'bounded-layer-or-window'
            dtype_reason = (f'Both CPU FP64 ({fp64_bytes / (1024 ** 3):.1f} GiB) and CPU FP32 '
                            f'({fp32_bytes / (1024 ** 3):.1f} GiB) exceed safe host RAM '
                            f'({budget_bytes / (1024 ** 3):.1f} GiB); run a bounded isolated-layer '
                            'or shortened-step CPU reference and record the narrowed scope.')

    backend_info = _choose_backend(framework, profile)
    cpu_count = os.cpu_count() or 4
    n_threads = threads if threads is not None else min(16, max(1, cpu_count // 2))
    if type(n_threads) is not int or n_threads <= 0:
        raise ValueError('threads must be a positive integer')

    alignment = [
        'Verify identical checkpoint file SHA-256 and model config between accelerator and CPU.',
        'Record the CPU reference dtype and any intentional backend difference (e.g. vLLM vs PyTorch eager CPU) in the comparison contract.',
        'Pass the accelerator compute dtype (e.g. --dtype bf16) to acceptance.py, not the CPU reference dtype.',
        'Skip redundant same-side repeat noise capture on the deterministic CPU side; keep repeat capture on the accelerator side.',
    ]
    if profile == 'nb-diffusion-v1':
        alignment += [
            'Freeze and share the exact initial noise tensor (.npy/.npz), timestep schedule, CFG scale, and condition embeddings.',
            'Compare single-step DiT prediction (diffusion-step) first; isolate VAE decode by feeding identical z_0 latents.',
        ]
    elif task == 'inference':
        alignment += [
            'Replay exact token IDs, BOS/chat template, position IDs, and attention mask; capture raw pre-sampling full-vocabulary logprobs.',
            'Keep prompt/continuation lengths bounded so CPU execution finishes within the stage timeout.',
        ]
    else:
        alignment += [
            'Freeze batch order, masks, initial weights, and optimizer state; disable dropout on both sides.',
        ]

    return dict(
        kind='cpu-reference-plan',
        schema_version=1,
        task=task,
        profile=profile,
        side_id=f'cpu-{selected_dtype}',
        cpu_dtype=selected_dtype,
        scope_mode=scope_mode,
        dtype_reason=dtype_reason,
        target_framework=framework,
        backend=backend_info['backend'],
        same_framework_on_cpu=backend_info['same_framework_on_cpu'],
        avoid_cpu_port=backend_info['avoid_cpu_port'],
        backend_reason=backend_info['reason'],
        repeat_capture_required=False,
        memory=dict(
            estimated_params=params,
            host_ram_bytes=ram,
            safe_budget_bytes=budget_bytes,
            estimated_fp64_bytes=fp64_bytes,
            estimated_fp32_bytes=fp32_bytes,
        ),
        deterministic_env=dict(
            OMP_NUM_THREADS=str(n_threads),
            MKL_NUM_THREADS=str(n_threads),
            OPENBLAS_NUM_THREADS=str(n_threads),
            PYTHONHASHSEED='0',
            TOKENIZERS_PARALLELISM='false',
        ),
        alignment_checklist=alignment,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', choices=('plan',))
    parser.add_argument('--framework', help='accelerator-side framework (e.g. vLLM, Transformers, Diffusers)')
    parser.add_argument('--task', default='inference', choices=('inference', 'sft', 'rl', 'diffusion', 'diffusion-train'))
    parser.add_argument('--profile', default='nb-default-v1', choices=('nb-default-v1', 'nb-diffusion-v1', 'nb-diffusion-train-v1'))
    parser.add_argument('--param-count', type=int, help='approximate model parameter count')
    parser.add_argument('--checkpoint-bytes', type=int, help='total checkpoint weight size in bytes (BF16/FP16)')
    parser.add_argument('--host-ram-bytes', type=int, help='override detected host RAM in bytes')
    parser.add_argument('--dtype', default='auto', choices=('auto', 'fp64', 'fp32'))
    parser.add_argument('--threads', type=int, help='CPU thread count for deterministic execution')
    parser.add_argument('--output', help='write JSON plan to this new path')
    args = parser.parse_args(argv)
    try:
        plan = plan_cpu_reference(
            framework=args.framework,
            task=args.task,
            param_count=args.param_count,
            checkpoint_bytes=args.checkpoint_bytes,
            host_ram_bytes=args.host_ram_bytes,
            requested_dtype=args.dtype,
            profile=args.profile,
            threads=args.threads,
        )
        if args.output:
            with Path(args.output).open('x', encoding='utf-8') as stream:
                json.dump(plan, stream, indent=2, ensure_ascii=False)
                stream.write('\n')
            print(json.dumps(dict(status='planned', output=str(Path(args.output).resolve()),
                                  side_id=plan['side_id'], cpu_dtype=plan['cpu_dtype'],
                                  scope_mode=plan['scope_mode'], backend=plan['backend'],
                                  avoid_cpu_port=plan['avoid_cpu_port']), ensure_ascii=False))
        else:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2


if __name__ == '__main__':
    sys.exit(main())
