#!/usr/bin/env python3
"""Discover optional efficiency plugins available in the current environment (stdlib).
Call: discover_plugins(stage=None, case_dir=None, extra_dirs=(), env=None, which_fn=None, dist_version_fn=None)
CLI: python -B -m tools.discover_plugins [--stage framework-adapt|precision-compare|operator-optimize]
       [--case-dir DIR] [--plugin-dir DIR ...] [--output NEW.json]
Input: Optional stage filter and extra local search directories.
Output: Compact JSON listing each plugin's availability, version/path, install_policy, and use_when heuristic.
Requires: Standard library only; never installs packages, mutates environments, or executes external tools.

Details:
NumericBridge always lets the agent choose freely between the built-in default workflow and
optional efficiency plugins. Simple issues should take the default path directly. Plugins
are strictly optional accelerators with fail-fast fallback (after 1 failed attempt or failed
install, fall back immediately to the default path). All external plugin outputs must still
pass independent NumericBridge verification (acceptance.py / kernel_check.py).
CLI exit: 0=ok, 2=input/IO error.
"""

from __future__ import annotations

__all__ = ['discover_plugins', 'PLUGIN_SPECS']

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Callable, Iterable, Mapping

STAGES = ('framework-adapt', 'precision-compare', 'operator-optimize')

PLUGIN_SPECS: tuple[dict[str, Any], ...] = (
    {
        'id': 'ascendbridge',
        'stage': 'framework-adapt',
        'role': 'Ascend NPU adaptation, Diffusers/LoRA migration, and launch self-healing',
        'default_when_available': False,
        'footprint': 'light_clone_mb',
        'install_policy': 'clone_private_only',
        'install_hint': 'Shallow-clone AI4Science/SLAI-AscendBridge into <case_dir>/plugins/SLAI-AscendBridge (~10-30 MB; requires routine-setup grant; never touch shared images).',
        'handoff_tool': 'skills/framework-adapt/scripts/ascendbridge_handoff.py',
        'use_when': 'Ascend NPU adaptation or Diffusers/LoRA launch fails after >=2 direct attempts.',
        'cli_names': ('ascendbridge',),
        'dist_names': ('ascendbridge', 'slai-ascendbridge'),
        'env_vars': ('ASCENDBRIDGE_HOME',),
        'dir_names': ('SLAI-AscendBridge', 'AscendBridge', 'ascendbridge'),
    },
    {
        'id': 'msprobe',
        'stage': 'precision-compare',
        'role': 'Graph-mode (ACLGraph/CUDA Graph/torch.compile) and distributed layerwise tensor dump',
        'default_when_available': True,
        'footprint': 'medium_pip_pkg',
        'install_policy': 'pip_no_deps_guarded',
        'install_hint': 'Use directly if preinstalled. Otherwise install mindstudio-probe only when graph-mode hooks fail, with routine-setup grant, sufficient free disk, and without upgrading torch/torch_npu/transformers/vllm; re-run check_env_parity.py afterward.',
        'handoff_tool': 'skills/precision-compare/scripts/msprobe_capture.py',
        'use_when': 'PyTorch eager hooks are bypassed by CUDA Graph, ACLGraph, or torch.compile.',
        'cli_names': ('msprobe',),
        'dist_names': ('mindstudio-probe', 'msprobe'),
        'env_vars': (),
        'dir_names': (),
    },
    {
        'id': 'msprof',
        'stage': 'operator-optimize',
        'role': 'Ascend CANN hardware profiler (Cube/Vector/HCCL/AICPU op timing)',
        'default_when_available': True,
        'footprint': 'zero_preinstalled',
        'install_policy': 'preinstalled_only',
        'install_hint': 'Bundled with Ascend CANN Toolkit; default-active when preinstalled, never auto-install.',
        'handoff_tool': 'tools/summarize_profile.py',
        'use_when': 'Need Ascend NPU op-level hotspot breakdown; digest CSV via summarize_profile.py.',
        'cli_names': ('msprof',),
        'dist_names': (),
        'env_vars': (),
        'dir_names': (),
    },
    {
        'id': 'nsys',
        'stage': 'operator-optimize',
        'role': 'NVIDIA Nsight Systems GPU timeline and kernel profiler',
        'default_when_available': True,
        'footprint': 'zero_preinstalled',
        'install_policy': 'preinstalled_only',
        'install_hint': 'Bundled with NVIDIA CUDA/Nsight toolchain; default-active when preinstalled, never auto-install.',
        'handoff_tool': 'tools/summarize_profile.py',
        'use_when': 'Need NVIDIA GPU kernel-level hotspot breakdown; digest CSV via summarize_profile.py.',
        'cli_names': ('nsys',),
        'dist_names': (),
        'env_vars': (),
        'dir_names': (),
    },
    {
        'id': 'flaggems',
        'stage': 'operator-optimize',
        'role': 'Ready-made cross-chip Triton operator library (GPU + Ascend NPU)',
        'default_when_available': True,
        'footprint': 'medium_pip_pkg',
        'install_policy': 'pip_no_deps_guarded',
        'install_hint': 'Check drop-in op by default if preinstalled. Otherwise install flag-gems with --no-deps only with routine-setup grant and sufficient disk after confirming core torch/triton compatibility; re-run check_env_parity.py afterward.',
        'handoff_tool': 'skills/operator-optimize/references/backends.md',
        'use_when': 'Check for a drop-in high-precision Triton op before hand-writing a new kernel.',
        'cli_names': (),
        'dist_names': ('flag-gems', 'flag_gems', 'flaggems'),
        'env_vars': (),
        'dir_names': (),
    },
    {
        'id': 'triton-ascend',
        'stage': 'operator-optimize',
        'role': 'Triton compiler backend targeting Ascend NPU',
        'default_when_available': False,
        'footprint': 'heavy_toolchain_or_service',
        'install_policy': 'preinstalled_only',
        'install_hint': 'Tightly coupled to CANN and torch_npu builds with large compile caches; use selectively only if preinstalled in image.',
        'handoff_tool': 'skills/operator-optimize/references/backends.md',
        'use_when': 'Writing or running Triton kernels (including FlagGems) on Ascend NPU.',
        'cli_names': (),
        'dist_names': ('triton-ascend', 'triton_ascend'),
        'env_vars': (),
        'dir_names': (),
    },
    {
        'id': 'cannbot',
        'stage': 'operator-optimize',
        'role': 'Automated Ascend single-operator kernel generator (Ascend C / Triton-Ascend)',
        'default_when_available': False,
        'footprint': 'heavy_toolchain_or_service',
        'install_policy': 'preinstalled_only',
        'install_hint': 'External service/CLI; opt in selectively only when already available in the authorized environment.',
        'handoff_tool': 'skills/operator-optimize/scripts/cannbot_handoff.py',
        'use_when': 'Single slow or inaccurate Ascend op needs automated Ascend C / Triton-Ascend generation.',
        'cli_names': ('cannbot',),
        'dist_names': ('cannbot',),
        'env_vars': ('CANNBOT_HOME', 'CANNBOT_BIN'),
        'dir_names': ('cannbot',),
    },
    {
        'id': 'trainbridge',
        'stage': 'operator-optimize',
        'role': 'GPU torch.compile-guided NPU training graph fusion and residual profiling optimization',
        'default_when_available': False,
        'footprint': 'light_clone_mb',
        'install_policy': 'clone_private_only',
        'install_hint': 'Shallow-clone YChen-zzz/TrainBridge into <case_dir>/plugins/TrainBridge (~10-30 MB; requires routine-setup grant; never touch shared images).',
        'handoff_tool': 'skills/operator-optimize/scripts/trainbridge_handoff.py',
        'use_when': 'NPU training throughput lags GPU after accuracy alignment and GPU compile/IR evidence is available.',
        'cli_names': ('trainbridge',),
        'dist_names': ('trainbridge',),
        'env_vars': ('TRAINBRIDGE_HOME',),
        'dir_names': ('TrainBridge', 'trainbridge'),
    },
)


def _default_dist_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _probe_one(
    spec: Mapping[str, Any],
    *,
    search_dirs: list[Path],
    env: Mapping[str, str],
    which_fn: Callable[[str], str | None],
    dist_version_fn: Callable[[str], str | None],
) -> dict[str, Any]:
    detected_via: list[str] = []
    version: str | None = None
    location: str | None = None

    for cli in spec['cli_names']:
        found = which_fn(cli)
        if found:
            detected_via.append(f'cli:{cli}')
            location = location or found

    for dist in spec['dist_names']:
        ver = dist_version_fn(dist)
        if ver:
            detected_via.append(f'python:{dist}')
            version = version or ver

    for var in spec['env_vars']:
        val = (env.get(var) or '').strip()
        if val and Path(val).exists():
            detected_via.append(f'env:{var}')
            location = location or val

    for base in search_dirs:
        for dirname in spec['dir_names']:
            cand = base / dirname
            if cand.is_dir():
                detected_via.append(f'dir:{cand.name}')
                location = location or str(cand)

    available = bool(detected_via)
    activation_mode = 'default_on' if (available and spec['default_when_available']) else 'opt_in'
    return {
        'id': spec['id'],
        'stage': spec['stage'],
        'available': available,
        'activation_mode': activation_mode,
        'footprint': spec['footprint'],
        'detected_via': detected_via,
        'version': version,
        'location': location,
        'install_policy': spec['install_policy'],
        'install_hint': spec['install_hint'],
        'handoff_tool': spec['handoff_tool'],
        'use_when': spec['use_when'],
        'role': spec['role'],
    }


def discover_plugins(
    *,
    stage: str | None = None,
    case_dir: str | Path | None = None,
    extra_dirs: Iterable[str | Path] = (),
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] | None = None,
    dist_version_fn: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """Probe optional efficiency plugins without installing or executing anything."""
    if stage is not None and stage not in STAGES:
        raise ValueError('stage must be one of ' + '|'.join(STAGES))
    env_map = os.environ if env is None else env
    which = shutil.which if which_fn is None else which_fn
    dist_ver = _default_dist_version if dist_version_fn is None else dist_version_fn

    search_dirs: list[Path] = []
    if case_dir is not None:
        cdir = Path(case_dir)
        search_dirs.extend((cdir / 'plugins', cdir))
    for item in extra_dirs:
        search_dirs.append(Path(item))

    plugins = []
    for spec in PLUGIN_SPECS:
        if stage is not None and spec['stage'] != stage:
            continue
        plugins.append(
            _probe_one(spec, search_dirs=search_dirs, env=env_map, which_fn=which, dist_version_fn=dist_ver)
        )

    return {
        'kind': 'plugin-discovery',
        'schema_version': 1,
        'stage_filter': stage,
        'decision_policy': 'agent_choice_with_fail_fast_fallback',
        'builtin_default_on': ['tools/summarize_log.py', 'tools/summarize_profile.py'],
        'rules': [
            'Use builtin_default_on and default_active_ids (already-installed zero/low-overhead tools) directly when helpful.',
            'Activate selective_opt_in_ids (heavy toolchains, external services, or plugins requiring clone/install) only when the stage hits a matching bottleneck and disk/time budget justifies the overhead.',
            'Simple issues should take the NumericBridge default path directly without spinning up heavy orchestration plugins.',
            'Never mutate core framework/torch/torch_npu versions; re-check check_env_parity.py after any package install.',
            'On a single plugin error or install failure, immediately fall back to the NumericBridge default path.',
            'All external plugin outputs must pass independent NumericBridge verification (acceptance.py / kernel_check.py).',
        ],
        'default_active_ids': [p['id'] for p in plugins if p['activation_mode'] == 'default_on'],
        'selective_opt_in_ids': [p['id'] for p in plugins if p['activation_mode'] == 'opt_in'],
        'available_ids': [p['id'] for p in plugins if p['available']],
        'installable_ids': [
            p['id'] for p in plugins
            if not p['available'] and p['install_policy'] in ('clone_private_only', 'pip_no_deps_guarded')
        ],
        'plugins': plugins,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Discover optional NumericBridge efficiency plugins.')
    parser.add_argument('--stage', choices=STAGES, help='filter plugins by workflow stage')
    parser.add_argument('--case-dir', type=Path, help='case workspace directory (checks <case-dir>/plugins)')
    parser.add_argument('--plugin-dir', action='append', default=[], type=Path,
                        help='additional local directory to scan for cloned plugin repos (repeatable)')
    parser.add_argument('--output', type=Path, help='write full JSON report to this new file')
    args = parser.parse_args(argv)
    try:
        report = discover_plugins(stage=args.stage, case_dir=args.case_dir, extra_dirs=args.plugin_dir)
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open('x', encoding='utf-8') as stream:
                json.dump(report, stream, indent=2, ensure_ascii=False)
                stream.write('\n')
            print(json.dumps({
                'kind': report['kind'],
                'output': str(args.output.resolve()),
                'default_active_ids': report['default_active_ids'],
                'selective_opt_in_ids': report['selective_opt_in_ids'],
                'available_ids': report['available_ids'],
                'installable_ids': report['installable_ids'],
            }, ensure_ascii=False))
        else:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'status': 'error', 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
