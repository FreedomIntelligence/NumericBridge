#!/usr/bin/env python3
"""Check library/version parity across two side environment receipts before capture (stdlib).
Call: check_parity(side_a, side_b, *, allow_diff=(), allow_framework_diff=False, libraries_a=None, libraries_b=None)
Input: Two environment_receipt.py JSON docs (or dicts with framework/torch/python/libraries) and optional allowlisted intentional differences.
Output: Structured parity report (status='ok'|'mismatch', mismatches, intentional_diffs, recommendations).
Requires: Standard library only.

CLI:
  python tools/check_env_parity.py --side-a env-a.json --side-b env-b.json
    [--allow-diff torch] [--allow-framework-diff] [--output parity.json]
Exit: 0 when parity passes, 1 when unintended version mismatches are detected, 2 on invalid input.
"""

__all__ = ['check_parity', 'normalize_version']
import argparse
import json
from pathlib import Path
import re
import sys

# Libraries whose minor/major skew across A/B sides frequently invalidates cross-hardware comparisons.
SHARED_CORE_LIBS = frozenset({
    'transformers', 'peft', 'accelerate', 'trl', 'diffusers', 'vllm', 'sglang',
    'axolotl', 'llamafactory', 'llama-factory', 'ms-swift', 'openrlhf', 'slime',
    'verl', 'mindspeed', 'mindspeed-llm', 'torch',
})
# Backend-specific packages that legitimately exist on only one side.
BACKEND_ONLY_LIBS = frozenset({
    'torch-npu', 'torch_npu', 'vllm-ascend', 'vllm_ascend', 'cann', 'triton-ascend',
    'cuda', 'cudnn', 'nccl', 'hccl', 'flash-attn', 'flash_attn', 'flashinfer', 'xformers',
})


def _norm_lib(name):
    return str(name or '').strip().lower().replace('_', '-')


def normalize_version(version):
    """Strip local build suffixes (+cu124, +cpu, +empty) for core release comparison."""
    raw = str(version or '').strip()
    if not raw:
        return ''
    core = raw.split('+', 1)[0].strip()
    core = re.sub(r'^v(?=\d)', '', core, flags=re.I)
    return core


def _extract_libs(receipt, extra_libs=None):
    """Extract {canonical_lib: raw_version} from an environment_receipt.py document or library dict/list."""
    out = {}
    if isinstance(receipt, dict):
        fw = receipt.get('framework')
        if isinstance(fw, dict) and fw.get('status') == 'observed' and fw.get('name') and fw.get('value'):
            out[_norm_lib(fw['name'])] = str(fw['value'])
        torch_entry = receipt.get('torch')
        if isinstance(torch_entry, dict) and torch_entry.get('status') == 'observed' and torch_entry.get('value'):
            out['torch'] = str(torch_entry['value'])
        libs = receipt.get('libraries')
        if isinstance(libs, dict):
            for k, v in libs.items():
                if v:
                    out[_norm_lib(k)] = str(v)
        elif isinstance(libs, list):
            for item in libs:
                if isinstance(item, dict) and item.get('name') and item.get('version'):
                    out[_norm_lib(item['name'])] = str(item['version'])
        # Also accept runtime_probe.py `distributions` mapping ({pkg: {version: ...} | str}).
        dists = receipt.get('distributions')
        if isinstance(dists, dict):
            for k, v in dists.items():
                if isinstance(v, dict) and v.get('version'):
                    out[_norm_lib(k)] = str(v['version'])
                elif isinstance(v, str) and v.strip():
                    out[_norm_lib(k)] = v.strip()
    if isinstance(extra_libs, dict):
        for k, v in extra_libs.items():
            if v:
                out[_norm_lib(k)] = str(v)
    elif isinstance(extra_libs, list):
        for item in extra_libs:
            if isinstance(item, dict) and item.get('name') and item.get('version'):
                out[_norm_lib(item['name'])] = str(item['version'])
    return out


def check_parity(side_a, side_b, *, allow_diff=(), allow_framework_diff=False,
                 libraries_a=None, libraries_b=None):
    """Compare core library versions and model/framework parity between side A and side B."""
    if not isinstance(side_a, dict) or not isinstance(side_b, dict):
        raise ValueError('side_a and side_b must be JSON objects')
    allowed = {_norm_lib(name) for name in allow_diff}
    libs_a = _extract_libs(side_a, libraries_a)
    libs_b = _extract_libs(side_b, libraries_b)

    mismatches = []
    intentional = []
    matched = []

    # Check framework identity parity first (important for card-card; intentionally differs on vLLM vs CPU PyTorch).
    fw_a = _norm_lib((side_a.get('framework') or {}).get('name'))
    fw_b = _norm_lib((side_b.get('framework') or {}).get('name'))
    if fw_a and fw_b and fw_a != fw_b:
        row = dict(kind='framework', library=f'{fw_a} vs {fw_b}', side_a=fw_a, side_b=fw_b)
        if allow_framework_diff or side_a.get('backend') == 'cpu' or side_b.get('backend') == 'cpu':
            row['reason'] = 'intentional cross-backend or CPU reference difference'
            intentional.append(row)
        else:
            row['reason'] = 'different frameworks across accelerator sides; align or pass --allow-framework-diff'
            mismatches.append(row)

    # Check every library present on both sides (excluding backend-only packages).
    shared = sorted((set(libs_a) & set(libs_b)) - BACKEND_ONLY_LIBS)
    for lib in shared:
        va, vb = libs_a[lib], libs_b[lib]
        na, nb = normalize_version(va), normalize_version(vb)
        if na == nb:
            matched.append(dict(library=lib, side_a=va, side_b=vb))
            continue
        row = dict(kind='library_version', library=lib, side_a=va, side_b=vb,
                   normalized_a=na, normalized_b=nb, core=lib in SHARED_CORE_LIBS)
        if lib in allowed:
            row['reason'] = 'explicitly allowlisted via --allow-diff'
            intentional.append(row)
        else:
            row['reason'] = (f'version skew on {lib} ({va} vs {vb}); align versions before capture '
                             'to avoid attributing software drift to hardware')
            mismatches.append(row)

    # Check source cleanliness (dirty editable checkout on one side only).
    for label, doc in (('side_a', side_a), ('side_b', side_b)):
        src = doc.get('source_state') or {}
        if isinstance(src, dict):
            for comp, state in src.items():
                if isinstance(state, dict) and state.get('dirty') is True:
                    mismatches.append(dict(
                        kind='dirty_checkout',
                        library=f'{label}:{comp}',
                        side_a=state.get('commit') if label == 'side_a' else None,
                        side_b=state.get('commit') if label == 'side_b' else None,
                        reason=f'{label} {comp} has uncommitted edits; record execution_mode=patched or clean checkout',
                    ))

    # Check optional checkpoint SHA-256 parity if declared in receipts.
    sha_a = side_a.get('checkpoint_sha256')
    sha_b = side_b.get('checkpoint_sha256')
    if sha_a and sha_b and sha_a != sha_b:
        mismatches.append(dict(
            kind='checkpoint_sha256', library='checkpoint', side_a=sha_a, side_b=sha_b,
            reason='checkpoint SHA-256 differs between sides; verify weights before comparing',
        ))

    status = 'ok' if not mismatches else 'mismatch'
    return dict(
        kind='environment-parity',
        schema_version=1,
        status=status,
        passed=status == 'ok',
        matched=matched,
        intentional_diffs=intentional,
        mismatches=mismatches,
    )


def _load(path):
    with Path(path).open(encoding='utf-8') as stream:
        return json.load(stream)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\nCLI:')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--side-a', required=True, type=Path)
    parser.add_argument('--side-b', required=True, type=Path)
    parser.add_argument('--allow-diff', action='append', default=[],
                        help='library name whose version difference is intentional (repeatable)')
    parser.add_argument('--allow-framework-diff', action='store_true',
                        help='allow different primary frameworks across sides')
    parser.add_argument('--output', type=Path, help='write full parity JSON to this new path and print compact summary')
    args = parser.parse_args(argv)
    try:
        report = check_parity(_load(args.side_a), _load(args.side_b),
                              allow_diff=args.allow_diff,
                              allow_framework_diff=args.allow_framework_diff)
        text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
        if args.output:
            with args.output.open('x', encoding='utf-8') as stream:
                stream.write(text)
            print(json.dumps(dict(
                status=report['status'],
                output=str(args.output.resolve()),
                matched=len(report['matched']),
                mismatches=[m['library'] for m in report['mismatches']],
                intentional_diffs=[d['library'] for d in report['intentional_diffs']],
            ), ensure_ascii=False))
        else:
            print(text, end='')
        return 0 if report['passed'] else 1
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2


if __name__ == '__main__':
    sys.exit(main())
