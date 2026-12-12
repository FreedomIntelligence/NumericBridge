#!/usr/bin/env python3
"""Condense large msProf CSV, PyTorch Profiler JSON, or nsys CSV profiles into Top-N hotspots (stdlib).
Call: summarize_profile_text(text, fmt='auto', top_k=10, min_share_pct=0.0);
      summarize_profile_file(path, fmt='auto', top_k=10, min_share_pct=0.0)
CLI: python -B -m tools.summarize_profile --input FILE [--format auto|msprof-csv|torch-trace|nsys-csv]
       [--top-k 10] [--min-share-pct 0.0] [--output NEW.json]
Input: msProf op_summary CSV, PyTorch Profiler Chrome trace JSON, or nsys stats CSV.
Output: Compact JSON digest with total_us, category_breakdown_pct, and top_hotspots (name, calls, total_us, mean_us, share_pct, category).
Requires: Standard library only.

Details:
Raw profiler traces often span tens of megabytes and would blow up an agent context window.
This helper summarizes the top hotspot operators and compute/communication/memory breakdown
into <2 KB JSON so agents (and optional CANNBot / TrainBridge handoffs) can pick exact targets.
CLI exit: 0=ok, 2=input/IO error.
"""

from __future__ import annotations

__all__ = ['summarize_profile_text', 'summarize_profile_file']

import argparse
import csv
import io
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

FORMATS = ('auto', 'msprof-csv', 'torch-trace', 'nsys-csv')

_COMM_RE = re.compile(r'\b(?:hccl|nccl|allreduce|allgather|reducescatter|alltoall|broadcast|send|recv|comm)\b', re.I)
_ATTN_RE = re.compile(r'(?:flash_?attn|attention|sdpa|fmha|paged_?attn|flashinfer)', re.I)
_CUBE_RE = re.compile(r'(?:matmul|gemm|mm\b|bmm|linear|conv\d?d|grouped_?matmul|cublas|ai_core|mix_aic)', re.I)
_MEM_RE = re.compile(r'(?:memcpy|memset|transpose|contiguous|reshape|copy_|cat\b|concat|slice|gather|scatter|index|d2h|h2d|d2d)', re.I)
_VECTOR_RE = re.compile(r'(?:rmsnorm|layernorm|softmax|silu|gelu|swiglu|rope|rotary|mul|add|sub|div|cast|elemwise|reduce|ai_vector)', re.I)


def _classify(name: str, task_type: str = '') -> str:
    combined = f'{name} {task_type}'.strip()
    tt = task_type.upper()
    if 'HCCL' in tt or _COMM_RE.search(combined):
        return 'communication'
    if _ATTN_RE.search(combined):
        return 'attention'
    if 'AI_VECTOR' in tt or 'VECTOR' in tt:
        return 'compute_vector'
    if 'AI_CORE' in tt or 'MIX_AIC' in tt or _CUBE_RE.search(combined):
        return 'compute_cube'
    if _MEM_RE.search(combined):
        return 'memory'
    if _VECTOR_RE.search(combined):
        return 'compute_vector'
    if 'AI_CPU' in tt or 'AICPU' in tt:
        return 'cpu_fallback'
    return 'other'


def _to_float(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val >= 0 else None
    text = str(raw).strip().replace(',', '')
    if not text or text.upper() in ('N/A', 'NA', 'NONE', '-'):
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    return val if math.isfinite(val) and val >= 0 else None


def _to_int(raw: Any, default: int = 1) -> int:
    val = _to_float(raw)
    return max(1, int(round(val))) if val is not None else default


def _detect_format(text: str) -> str:
    stripped = text.lstrip()
    if stripped.startswith('{') or stripped.startswith('['):
        return 'torch-trace'
    first_line = stripped.splitlines()[0].lower() if stripped else ''
    if any(k in first_line for k in ('task duration', 'op name', 'op type', 'aicore_time', 'task type')):
        return 'msprof-csv'
    if any(k in first_line for k in ('total time (ns)', 'total time (us)', 'total time (ms)', 'instances')):
        return 'nsys-csv'
    return 'msprof-csv'


def _pick_col(headers: list[str], candidates: tuple[str, ...]) -> str | None:
    norm_map = {h.strip().lower(): h for h in headers if h}
    for cand in candidates:
        if cand in norm_map:
            return norm_map[cand]
    for cand in candidates:
        for norm, orig in norm_map.items():
            if cand in norm:
                return orig
    return None


def _parse_msprof_csv(text: str) -> list[tuple[str, float, int, str]]:
    reader = csv.DictReader(io.StringIO(text))
    headers = list(reader.fieldnames or [])
    if not headers:
        raise ValueError('empty CSV profile')
    name_col = _pick_col(headers, ('op name', 'name', 'op type', 'kernel name'))
    type_col = _pick_col(headers, ('task type', 'op type', 'accelerator core'))
    dur_col = _pick_col(headers, ('task duration(us)', 'task duration (us)', 'duration(us)', 'duration (us)',
                                  'aicore_time(us)', 'task duration(ns)', 'duration(ms)'))
    count_col = _pick_col(headers, ('count', 'calls', 'instances'))
    if not name_col or not dur_col:
        raise ValueError('msprof CSV missing operator name or duration column')
    dur_low = dur_col.lower()
    scale = 1e-3 if '(ns)' in dur_low else (1e3 if '(ms)' in dur_low else 1.0)
    rows: list[tuple[str, float, int, str]] = []
    for row in reader:
        op = (row.get(name_col) or '').strip()
        dur = _to_float(row.get(dur_col))
        if not op or dur is None:
            continue
        tt = (row.get(type_col) or '').strip() if type_col else ''
        cnt = _to_int(row.get(count_col), 1) if count_col else 1
        rows.append((op, dur * scale, cnt, tt))
    return rows


def _parse_nsys_csv(text: str) -> list[tuple[str, float, int, str]]:
    reader = csv.DictReader(io.StringIO(text))
    headers = list(reader.fieldnames or [])
    if not headers:
        raise ValueError('empty nsys CSV profile')
    name_col = _pick_col(headers, ('name', 'kernel name', 'operation'))
    dur_col = _pick_col(headers, ('total time (ns)', 'total time (us)', 'total time (ms)', 'duration (ns)', 'duration (us)'))
    count_col = _pick_col(headers, ('instances', 'calls', 'count'))
    if not name_col or not dur_col:
        raise ValueError('nsys CSV missing Name or Total Time column')
    dur_low = dur_col.lower()
    scale = 1e-3 if '(ns)' in dur_low else (1e3 if '(ms)' in dur_low else 1.0)
    rows: list[tuple[str, float, int, str]] = []
    for row in reader:
        op = (row.get(name_col) or '').strip()
        dur = _to_float(row.get(dur_col))
        if not op or dur is None:
            continue
        cnt = _to_int(row.get(count_col), 1) if count_col else 1
        rows.append((op, dur * scale, cnt, 'CUDA_KERNEL'))
    return rows


def _parse_torch_trace(text: str) -> list[tuple[str, float, int, str]]:
    doc = json.loads(text)
    if isinstance(doc, dict):
        events = doc.get('traceEvents')
    elif isinstance(doc, list):
        events = doc
    else:
        events = None
    if not isinstance(events, list):
        raise ValueError('PyTorch trace JSON must contain a traceEvents list')

    device_rows: list[tuple[str, float, int, str]] = []
    fallback_rows: list[tuple[str, float, int, str]] = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get('ph') != 'X':
            continue
        name = str(ev.get('name') or '').strip()
        dur = _to_float(ev.get('dur'))
        if not name or dur is None or dur <= 0:
            continue
        cat = str(ev.get('cat') or '').strip().lower()
        if any(k in cat for k in ('kernel', 'gpu', 'npu', 'aclnn', 'hccl', 'nccl')):
            device_rows.append((name, dur, 1, cat))
        elif cat in ('cpu_op', 'operator', 'user_annotation'):
            fallback_rows.append((name, dur, 1, cat))
    return device_rows if device_rows else fallback_rows


def summarize_profile_text(
    text: str,
    *,
    fmt: str = 'auto',
    top_k: int = 10,
    min_share_pct: float = 0.0,
) -> dict[str, Any]:
    """Summarize raw profiler text into a compact hotspot & category JSON digest."""
    if fmt not in FORMATS:
        raise ValueError('fmt must be one of ' + '|'.join(FORMATS))
    if type(top_k) is not int or top_k < 1 or top_k > 50:
        raise ValueError('top_k must be an int in [1, 50]')
    if not isinstance(min_share_pct, (int, float)) or not math.isfinite(min_share_pct) or min_share_pct < 0:
        raise ValueError('min_share_pct must be a non-negative finite number')

    resolved = _detect_format(text) if fmt == 'auto' else fmt
    if resolved == 'msprof-csv':
        records = _parse_msprof_csv(text)
    elif resolved == 'nsys-csv':
        records = _parse_nsys_csv(text)
    else:
        records = _parse_torch_trace(text)

    if not records:
        raise ValueError(f'no valid operator timing events found in {resolved} profile')

    agg: dict[str, dict[str, Any]] = {}
    cat_us: dict[str, float] = {}
    total_us = 0.0
    total_events = 0

    for op_name, dur_us, calls, task_type in records:
        total_us += dur_us
        total_events += calls
        cat = _classify(op_name, task_type)
        cat_us[cat] = cat_us.get(cat, 0.0) + dur_us
        entry = agg.get(op_name)
        if entry is None:
            agg[op_name] = {
                'name': op_name[:160],
                'category': cat,
                'task_type': task_type or None,
                'calls': calls,
                'total_us': dur_us,
            }
        else:
            entry['calls'] += calls
            entry['total_us'] += dur_us

    ranked = sorted(agg.values(), key=lambda x: x['total_us'], reverse=True)
    hotspots = []
    for item in ranked:
        share = (100.0 * item['total_us'] / total_us) if total_us > 0 else 0.0
        if share < min_share_pct:
            continue
        hotspots.append({
            'name': item['name'],
            'category': item['category'],
            'task_type': item['task_type'],
            'calls': item['calls'],
            'total_us': round(item['total_us'], 3),
            'mean_us': round(item['total_us'] / item['calls'], 3),
            'share_pct': round(share, 2),
        })
        if len(hotspots) >= top_k:
            break

    breakdown = {
        k: round((100.0 * v / total_us) if total_us > 0 else 0.0, 2)
        for k, v in sorted(cat_us.items(), key=lambda kv: kv[1], reverse=True)
    }
    top_share = round(sum(h['share_pct'] for h in hotspots), 2)

    return {
        'kind': 'profile-summary',
        'schema_version': 1,
        'format': resolved,
        'total_events': total_events,
        'unique_operators': len(agg),
        'total_us': round(total_us, 3),
        'total_ms': round(total_us / 1000.0, 3),
        'top_k_share_pct': min(100.0, top_share),
        'category_breakdown_pct': breakdown,
        'top_hotspots': hotspots,
    }


def summarize_profile_file(
    path: str | Path,
    *,
    fmt: str = 'auto',
    top_k: int = 10,
    min_share_pct: float = 0.0,
) -> dict[str, Any]:
    """Read a profiler CSV or Chrome trace JSON file and return its compact hotspot summary."""
    target = Path(path)
    text = target.read_text(encoding='utf-8', errors='replace')
    summary = summarize_profile_text(text, fmt=fmt, top_k=top_k, min_share_pct=min_share_pct)
    summary['source'] = str(target.resolve())
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Summarize msProf CSV, PyTorch Profiler JSON, or nsys CSV into Top-N hotspots.')
    parser.add_argument('--input', required=True, type=Path, help='input profile file (CSV or Chrome trace JSON)')
    parser.add_argument('--format', default='auto', choices=FORMATS, help='profile format (default: auto)')
    parser.add_argument('--top-k', default=10, type=int, help='number of hotspot operators to report (default: 10)')
    parser.add_argument('--min-share-pct', default=0.0, type=float, help='minimum share percentage to include')
    parser.add_argument('--output', type=Path, help='write compact summary JSON to this new path')
    args = parser.parse_args(argv)
    try:
        summary = summarize_profile_file(args.input, fmt=args.format, top_k=args.top_k, min_share_pct=args.min_share_pct)
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open('x', encoding='utf-8') as stream:
                json.dump(summary, stream, indent=2, ensure_ascii=False)
                stream.write('\n')
            print(json.dumps({
                'kind': summary['kind'],
                'format': summary['format'],
                'output': str(args.output.resolve()),
                'total_ms': summary['total_ms'],
                'top_hotspot': summary['top_hotspots'][0]['name'] if summary['top_hotspots'] else None,
            }, ensure_ascii=False))
        else:
            print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({'status': 'error', 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
