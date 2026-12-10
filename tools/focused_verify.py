#!/usr/bin/env python3
"""Run or assemble red/green focused regression verification for a repair candidate (stdlib).
Call: run_focused(...), from_runs(...); CLI: python -B -m tools.focused_verify run|from-runs ...
Input: defect_id, base_sha256, change_sha256, and either before/after literal argv lists or two distinct record_run directories.
Output: kind="focused-verification" v1 JSON consumable by case_state.py, with distinct before=fail and after=pass receipts.
Requires: Standard library; before must exit non-zero (fail) and after must exit 0 (pass).

Details:
run: executes --before-argv and --after-argv via record_run under --runs-dir, verifies
  before failed (status='failed', returncode != 0) and after passed (status='completed', returncode == 0),
  and writes a fresh focused-verification JSON to --output.
from-runs: reads two existing distinct record_run directories (--before-run and --after-run),
  verifies before/command.json failed and after/command.json completed, and writes --output.
CLI exit: 0=verified red/green written, 1=red/green expectation not met, 2=input error.
"""

__all__ = ['run_focused', 'from_runs', 'validate_focused']
import argparse
import json
from pathlib import Path
import re
import sys

from .record_run import record_run

_DIGEST = re.compile(r'[0-9a-f]{64}')


def _check_digest(value, name):
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ValueError(f'{name} must be a lowercase 64-char SHA-256')
    return value


def _check_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{name} must be non-empty text')
    return value.strip()


def _rel_path(path, base_dir):
    resolved = Path(path).resolve()
    if base_dir is not None:
        base = Path(base_dir).resolve()
        try:
            return str(resolved.relative_to(base))
        except ValueError:
            pass
    return str(resolved)


def _read_command(run_dir, label):
    folder = Path(run_dir).resolve()
    receipt = folder / 'command.json'
    if not receipt.is_file() or receipt.stat().st_size == 0:
        raise ValueError(f'{label}: missing or empty command.json in {folder}')
    data = json.loads(receipt.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or 'status' not in data or 'returncode' not in data:
        raise ValueError(f'{label}: invalid command.json in {folder}')
    return receipt, data


def validate_focused(report):
    if (not isinstance(report, dict) or report.get('kind') != 'focused-verification'
            or type(report.get('schema_version')) is not int or report['schema_version'] != 1):
        raise ValueError('focused-verification requires kind="focused-verification" and schema_version=1')
    _check_text(report.get('defect_id'), 'defect_id')
    _check_digest(report.get('base_sha256'), 'base_sha256')
    _check_digest(report.get('change_sha256'), 'change_sha256')
    for key, expected in (('before', 'fail'), ('after', 'pass')):
        row = report.get(key)
        if not isinstance(row, dict) or row.get('verdict') != expected:
            raise ValueError(f'focused-verification.{key} requires verdict={expected!r}')
        _check_text(row.get('evidence'), f'{key}.evidence')
    if report['before']['evidence'] == report['after']['evidence']:
        raise ValueError('before and after evidence must be distinct')
    return report


def from_runs(defect_id, base_sha256, change_sha256, before_run, after_run, *, case_dir=None):
    defect_id = _check_text(defect_id, 'defect_id')
    base_sha256 = _check_digest(base_sha256, 'base_sha256')
    change_sha256 = _check_digest(change_sha256, 'change_sha256')
    before_receipt, before_cmd = _read_command(before_run, 'before_run')
    after_receipt, after_cmd = _read_command(after_run, 'after_run')
    if before_receipt.samefile(after_receipt):
        raise ValueError('before_run and after_run must be distinct run directories')
    before_ok = before_cmd.get('status') == 'failed' and before_cmd.get('returncode') not in (None, 0)
    after_ok = after_cmd.get('status') == 'completed' and after_cmd.get('returncode') == 0
    report = dict(
        kind='focused-verification',
        schema_version=1,
        defect_id=defect_id,
        base_sha256=base_sha256,
        change_sha256=change_sha256,
        before=dict(
            verdict='fail' if before_ok else ('pass' if before_cmd.get('status') == 'completed' else before_cmd.get('status')),
            evidence=_rel_path(before_receipt, case_dir),
            returncode=before_cmd.get('returncode'),
            wall_seconds=before_cmd.get('wall_seconds'),
        ),
        after=dict(
            verdict='pass' if after_ok else ('fail' if after_cmd.get('status') == 'failed' else after_cmd.get('status')),
            evidence=_rel_path(after_receipt, case_dir),
            returncode=after_cmd.get('returncode'),
            wall_seconds=after_cmd.get('wall_seconds'),
        ),
        verified=bool(before_ok and after_ok),
    )
    return report


def run_focused(defect_id, base_sha256, change_sha256, runs_dir, before_argv, after_argv, *,
                side='repair', timeout=300, cwd=None, before_execution=None, after_execution=None, case_dir=None):
    defect_id = _check_text(defect_id, 'defect_id')
    base_sha256 = _check_digest(base_sha256, 'base_sha256')
    change_sha256 = _check_digest(change_sha256, 'change_sha256')
    before_dir, _ = record_run(runs_dir, side, 'focused-before', timeout, before_argv,
                               cwd=cwd, execution=before_execution)
    after_dir, _ = record_run(runs_dir, side, 'focused-after', timeout, after_argv,
                              cwd=cwd, execution=after_execution)
    return from_runs(defect_id, base_sha256, change_sha256, before_dir, after_dir, case_dir=case_dir)


def _parse_argv_json(raw, name):
    value = json.loads(raw)
    if not isinstance(value, list) or not value or any(not isinstance(x, str) or not x for x in value):
        raise ValueError(f'{name} must be a JSON list of non-empty strings')
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('run', 'from-runs'):
        p = sub.add_parser(name)
        p.add_argument('--defect-id', required=True)
        p.add_argument('--base-sha256', required=True)
        p.add_argument('--change-sha256', required=True)
        p.add_argument('--case-dir', type=Path, help='base directory for relative evidence paths')
        p.add_argument('--output', required=True, type=Path)
        if name == 'run':
            p.add_argument('--runs-dir', required=True, type=Path)
            p.add_argument('--before-argv', required=True, help='JSON list of literal argv for failing pre-fix check')
            p.add_argument('--after-argv', required=True, help='JSON list of literal argv for passing post-fix check')
            p.add_argument('--side', default='repair')
            p.add_argument('--timeout', type=float, default=300)
            p.add_argument('--cwd', type=Path)
            p.add_argument('--before-execution', type=Path)
            p.add_argument('--after-execution', type=Path)
        else:
            p.add_argument('--before-run', required=True, type=Path)
            p.add_argument('--after-run', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        base_dir = args.case_dir if args.case_dir is not None else args.output.resolve().parent
        if args.command == 'run':
            report = run_focused(
                args.defect_id, args.base_sha256, args.change_sha256, args.runs_dir,
                _parse_argv_json(args.before_argv, '--before-argv'),
                _parse_argv_json(args.after_argv, '--after-argv'),
                side=args.side, timeout=args.timeout, cwd=args.cwd,
                before_execution=args.before_execution, after_execution=args.after_execution,
                case_dir=base_dir,
            )
        else:
            report = from_runs(args.defect_id, args.base_sha256, args.change_sha256,
                               args.before_run, args.after_run, case_dir=base_dir)
        text = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(text)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2
    print(json.dumps(dict(verified=report['verified'], before=report['before']['verdict'],
                          after=report['after']['verdict'], output=str(args.output))))
    return 0 if report['verified'] else 1


if __name__ == '__main__':
    sys.exit(main())
