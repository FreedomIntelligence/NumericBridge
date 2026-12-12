#!/usr/bin/env python3
"""Condense verbose test, build, or training logs into a compact structured digest.
Call: summarize_log_text(text, tail=15, max_errors=10); summarize_log_file(path, tail=15, max_errors=10)
CLI: python -m tools.summarize_log [--input FILE] [--save-raw NEW.log] [--tail N] [--max-errors N] [--output NEW.json]
Input: raw text from --input or stdin (e.g. pytest, unittest, PyTorch/vLLM/Ascend run logs).
Output: {"kind": "pytest"|"unittest"|"traceback"|"generic", "total_lines": int, "total_chars": int,
         "test_summary": [...], "error_highlights": [...], "tail_lines": [...], "raw_saved": str|null}.
Requires: Standard library only.

Details:
Use this tool to keep large test or training stdout/stderr logs on disk (--save-raw)
while returning only test totals, deduplicated error/exception signatures, and the last
N lines into an agent context window.
CLI exit: 0=ok, 2=input/IO error.
"""

from __future__ import annotations

__all__ = ['summarize_log_text', 'summarize_log_file']

import argparse
import json
from pathlib import Path
import re
import sys

_TEST_SUMMARY_RE = re.compile(
    r'(?:^={2,}.*(?:passed|failed|error|skipped|xfailed|deselected).*={2,}$'
    r'|^\d+\s+(?:passed|failed|error|errors|skipped|xfailed)(?:,\s*\d+\s+(?:passed|failed|error|errors|skipped|xfailed))*\s+in\s+[0-9.]+s\b'
    r'|^FAILED\s+\S+'
    r'|^ERROR\s+\S+'
    r'|^Ran\s+\d+\s+tests?\s+in\s+'
    r'|^OK(?:\s*\(.*\))?$'
    r'|^FAILED\s*\(.*\)$)',
    re.IGNORECASE,
)

_ERROR_LINE_RE = re.compile(
    r'(?:\b(?:Traceback \(most recent call last\)|AssertionError|RuntimeError|ValueError|TypeError|KeyError|AttributeError|ImportError|ModuleNotFoundError|FileNotFoundError|IndexError|ZeroDivisionError|MemoryError|CUDA out of memory|NPU out of memory|OutOfMemoryError|Segmentation fault|NCCL|HCCL|FATAL|CRITICAL)\b'
    r'|^E\s+\S+'
    r'|^ERROR[:\s])',
)


def _detect_kind(lines: list[str]) -> str:
    joined = '\n'.join(lines[-200:])
    if '=== test session starts ===' in joined or re.search(r'={2,}\s*\d+\s+(?:passed|failed)', joined):
        return 'pytest'
    if re.search(r'^Ran\s+\d+\s+tests?\s+in\s+', joined, re.MULTILINE):
        return 'unittest'
    if 'Traceback (most recent call last):' in joined:
        return 'traceback'
    return 'generic'


def summarize_log_text(text: str, *, tail: int = 15, max_errors: int = 10) -> dict:
    """Summarize raw log text into test totals, unique error lines, and bounded tail."""
    if tail < 0 or max_errors < 0:
        raise ValueError('tail and max_errors must be non-negative')
    lines = text.splitlines()
    kind = _detect_kind(lines)

    test_summary: list[str] = []
    seen_summary: set[str] = set()
    error_highlights: list[str] = []
    seen_errors: set[str] = set()

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        clipped = stripped[:240]
        if _TEST_SUMMARY_RE.search(stripped) and clipped not in seen_summary:
            seen_summary.add(clipped)
            test_summary.append(clipped)
        if _ERROR_LINE_RE.search(stripped) and clipped not in seen_errors:
            seen_errors.add(clipped)
            error_highlights.append(clipped)

    if len(test_summary) > 12:
        test_summary = test_summary[-12:]
    if max_errors == 0:
        error_highlights = []
    elif len(error_highlights) > max_errors:
        error_highlights = error_highlights[-max_errors:]

    tail_lines = [line[:240] for line in lines[-tail:]] if tail > 0 else []
    return {
        'kind': kind,
        'total_lines': len(lines),
        'total_chars': len(text),
        'test_summary': test_summary,
        'error_highlights': error_highlights,
        'tail_lines': tail_lines,
    }


def summarize_log_file(path: str | Path, *, tail: int = 15, max_errors: int = 10) -> dict:
    """Read a UTF-8 log file (replacing invalid bytes) and summarize it."""
    target = Path(path)
    text = target.read_text(encoding='utf-8', errors='replace')
    summary = summarize_log_text(text, tail=tail, max_errors=max_errors)
    summary['source'] = str(target.resolve())
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Condense verbose test/training logs into a compact digest.')
    parser.add_argument('--input', type=Path, help='read log text from this file instead of stdin')
    parser.add_argument('--save-raw', type=Path, help='save raw stdin/input text to this file')
    parser.add_argument('--tail', type=int, default=15, help='number of trailing lines to keep (default: 15)')
    parser.add_argument('--max-errors', type=int, default=10, help='max deduplicated error highlights (default: 10)')
    parser.add_argument('--output', type=Path, help='write digest JSON to this new file')
    args = parser.parse_args(argv)
    try:
        if args.input is not None:
            text = args.input.read_text(encoding='utf-8', errors='replace')
            summary = summarize_log_text(text, tail=args.tail, max_errors=args.max_errors)
            summary['source'] = str(args.input.resolve())
        else:
            text = sys.stdin.read()
            summary = summarize_log_text(text, tail=args.tail, max_errors=args.max_errors)
        raw_saved = None
        if args.save_raw is not None:
            args.save_raw.parent.mkdir(parents=True, exist_ok=True)
            args.save_raw.write_text(text, encoding='utf-8')
            raw_saved = str(args.save_raw.resolve())
        summary['raw_saved'] = raw_saved
        encoded = json.dumps(summary, ensure_ascii=False, indent=2) + '\n'
        if args.output is not None:
            with args.output.open('x', encoding='utf-8') as stream:
                stream.write(encoded)
            compact = {
                'kind': summary['kind'],
                'total_lines': summary['total_lines'],
                'errors': len(summary['error_highlights']),
                'output': str(args.output.resolve()),
                'raw_saved': raw_saved,
            }
            print(json.dumps(compact, ensure_ascii=False))
        else:
            print(encoded, end='')
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'status': 'error', 'reason': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
