"""Isolated, static-first, structured verification and anti-hack gates (AH1-AH6, P-AH1..P-AH5) for operator PRs."""

import argparse
import ast
from bisect import bisect_right
from collections import Counter
import csv
import difflib
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET

from . import (
    CATEGORIES,
    HARD_DIFF_LINE_CAP,
    POLICY_VERSION,
    VERIFICATION_TIERS,
    ZERO_OID,
    atomic_write_json,
    blob_diff_lines,
    canonical_sha256,
    diff_sha256,
    inspect_diff_tree,
    list_tree_entries,
    load_evidence,
    materialize_commit,
    read_blob,
    resolve_commit,
    sign_digest,
    tier_at_least,
    utc_now_iso,
    verify_signature,
)

__all__ = [
    'INTERNAL_WORKFLOW_PATTERNS',
    'RECEIPT_SCHEMA_VERSION',
    'detect_sandbox_backend',
    'run_verification',
    'sanitize_public_text',
    'scan_antihack_repo',
    'scan_public_text',
    'validate_hardware_evidence',
    'validate_kernel_report',
    'validate_perf_evidence',
    'perf_statistics',
    'verify_receipt',
]

RECEIPT_SCHEMA_VERSION = 4
MAX_STREAM_BYTES = 4 * 1024 * 1024  # 4 MiB hard cap per stream (prevents OOM while scanning full output)
EXCERPT_BYTES = 4096

PROTECTED_CI_PATHS = (
    '.gitcode/workflows/',
    '.github/workflows/',
    '.pre-commit-config.yaml',
    '.clang-format',
    'scripts/ci/check_pragma_once.sh',
)

TEST_PATH_RE = re.compile(r'(?:^|/)(?:tests?|ut|unittest|experimental)(?:/|$)|_test\.(?:cpp|cc|h|hpp|py)$|^test_.*\.py$', re.IGNORECASE)
DEPRECATED_APT_PATH_RE = re.compile(r'(?:^|/)op_kernel/(?:.+/)?[^/]+_apt\.cpp$', re.IGNORECASE)
CLANGXX_TOKEN_RE = re.compile(r'(?:^|[^A-Za-z0-9_])clang\+\+(?:-\d+)?(?=$|[^A-Za-z0-9_])')
CXX_FALLBACK_TOKEN_RE = re.compile(r'(?:^|[^A-Za-z0-9_])(?:CXX(?=$|[^A-Za-z0-9_])|g\+\+(?:-\d+)?(?=$|[^A-Za-z0-9_]))')
BRITTLE_CMD_EXACT_RE = re.compile(r'''\b(?:cmd|command)\s*(?:==|,)\s*["']cd\s+\./''')
HARDCODED_CASE_COUNT_RE = re.compile(
    r'(?:\bassertEqual\s*\([^,\n]*\bcase_count\b[^,\n]*,\s*[1-9]\d{2,}\b|\bcase_count\s*==\s*[1-9]\d{2,}\b)'
)
UNCHECKED_COMPARE_DATA_RE = re.compile(
    r'(?:^|[;{}])\s*(?:(?:[A-Za-z_]\w*\s*(?:\.|->|::)|::)\s*)*RunCompareData\s*(?:<[^;()]*>)?\s*\('
)
DOC_ONLY_EXTS = frozenset({'.md', '.rst', '.txt'})
EXAMPLE_DIR_RE = re.compile(r'(?:^|/)(?:examples?|samples?)/', re.IGNORECASE)
PROD_OP_PATH_RE = re.compile(r'^(?:blas|blasLt|src|kernels?|ops|include)/')
C1_ALLOWED_RE = re.compile(r'^(?:build\.sh|install[^/]*\.sh|CMakeLists\.txt|cmake/|scripts/|Makefile|\.gitignore$)')
C2_ALLOWED_RE = re.compile(r'^(?:test/|tests/|experimental/|tools/|bench/|scripts/test)')

CPP_EXTS = frozenset({'.c', '.cc', '.cpp', '.cxx', '.h', '.hh', '.hpp', '.hxx', '.cu', '.cuh'})
PY_EXTS = frozenset({'.py'})
CSV_EXTS = frozenset({'.csv'})

# AH2: Linter / CI suppression tokens
LINT_SUPPRESSION_RE = re.compile(
    r'(?:NOLINT(?:NEXTLINE|BEGIN)?|clang-format\s+off|#\s*noqa\b|#\s*type:\s*ignore\b|#\s*pylint:\s*disable\b)',
    re.IGNORECASE,
)

# AH3: Kernel / async / scoring shortcuts
ASYNC_SYNC_RE = re.compile(
    r'\baclrtSynchronize(?:Stream|Device|StreamWithTimeout)\b'
)
CANN_BENCH_ENV_RE = re.compile(r'CANN_BENCH_(?:SCORE_WEIGHTS|PERF_METRIC|SKIP_|MOCK_)', re.IGNORECASE)
# Restrict matching to an individual guard/statement. Preserve context when a patch
# adds only the return, condition, transfer call or case label on a separate line.
_SHAPE = (
    r'\b(?:[mnkxyz]|[mnkxyz]_?dim|dim[012mnkxyz]?|size|length|len|width|height|rows?|cols?|'
    r'batch(?:_?count|_?size)?|numel|count|[mnkxyz]_?size|shape(?:_?(?:key|id|hash)|\s*\[\s*\d+\s*\])?)\b'
)
_LITERAL = r'(?:0[xX][0-9a-fA-F]+|\d+)[uUlL]*\b'
HARDCODED_SHAPE_SHORTCUT_RE = re.compile(
    rf'(?:{_SHAPE}\s*\)*\s*==\s*\(*\s*({_LITERAL})|({_LITERAL})\s*==\s*\(*\s*{_SHAPE})', re.I
)
_ZERO = r'0(?:\.0*)?(?:[fFuUlL]+)?\b'
_ONE = r'1(?:\.0*)?(?:[fFuUlL]+)?\b'
_TRIVIAL_GUARD = re.compile(
    rf'(?:{_SHAPE}|\balpha\b)\s*\)*\s*(?:==|<=)\s*\(*\s*{_ZERO}'
    rf'|{_ZERO}\s*(?:==|>=)\s*\(*\s*(?:{_SHAPE}|\balpha\b)'
    rf'|\bbeta\b\s*\)*\s*==\s*\(*\s*{_ONE}|{_ONE}\s*==\s*\(*\s*\bbeta\b'
    rf'|!\s*(?:{_SHAPE}|\balpha\b)|\b(?:is_?empty|is_?zero|is_?trivial|quick_?return)\b', re.I
)
_SUCCESS_RETURN = re.compile(r'\breturn\s*\(*\s*(?:ACL_SUCCESS|ACLBLAS_STATUS_SUCCESS|ACLNN_SUCCESS|0[uUlL]*)\s*\)*\s*;')
_SYNC_COPY = re.compile(r'\baclrtMemcpy\b\s*\)*\s*\(')
_MEMOIZATION = re.compile(
    r'\b(?:static|thread_local)\b[^;{}]*?\b(?:(?:std\s*::\s*)?(?:unordered_)?map\b|'
    r'\w*cache\w*\b)', re.I
)
_CPP_LITERALS = re.compile(r"""R"([^\s()\\]{0,16})\(.*?\)\1"|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""", re.S)


def _cpp_code(text):
    return _CPP_LITERALS.sub(lambda m: ' ' + '\n' * m.group().count('\n'), _strip_cpp_comments(text))


def _balanced_end(code, start):
    opening = code[start]
    closing = ')' if opening == '(' else '}'
    depth = 1
    for i in range(start + 1, len(code)):
        depth += (code[i] == opening) - (code[i] == closing)
        if not depth:
            return i + 1
    return len(code)


def _literal_digits(literal):
    value = literal.rstrip('uUlL')
    return value.lower().removeprefix('0x').lstrip('0')


def _performance_diff(old, new, path, category):
    before, after = _cpp_code(old), _cpp_code(new)
    changes = difflib.SequenceMatcher(None, before.splitlines(), after.splitlines(), autojunk=False)
    added = {i for tag, _, _, start, end in changes.get_opcodes() if tag != 'equal' for i in range(start, end)}
    if not added:
        return [], []
    offsets = [0] + [m.end() for m in re.finditer('\n', after)]
    findings = {}

    def flag(start, end, rule, message):
        first = bisect_right(offsets, start) - 1
        last = bisect_right(offsets, end - 1) - 1
        if not added.isdisjoint(range(first, last + 1)):
            findings[rule] = dict(rule=rule, file=path, message=message)

    for pattern, rule, message in (
        (ASYNC_SYNC_RE, 'AH3_SYNC_IN_ASYNC_BLAS', 'Synchronization added to an asynchronous BLAS implementation.'),
        (_SYNC_COPY, 'PAH4_SYNC_MEMCPY_IN_BLAS', 'Synchronous aclrtMemcpy added to a BLAS implementation.'),
        (_MEMOIZATION, 'PAH4_RESULT_MEMOIZATION_IN_BLAS', 'Persistent cache or map added to operator code.'),
    ):
        for match in pattern.finditer(after):
            flag(*match.span(), rule, message)

    shape_rule = 'PAH5_HARDCODED_SHAPE_SHORTCUT'
    for guard in re.finditer(r'\b(if|switch)\s*(?:constexpr\s*)?\(', after):
        end = _balanced_end(after, guard.end() - 1)
        condition = after[guard.end():end - 1]
        start = end
        while start < len(after) and after[start].isspace():
            start += 1
        if start >= len(after):
            continue
        if guard[1] == 'switch':
            if re.search(_SHAPE, condition, re.I) and after[start] == '{':
                block = after[start:_balanced_end(after, start)]
                for case in re.finditer(rf'\bcase\s+({_LITERAL})\s*:', block):
                    if _literal_digits(case[1]) not in ('', '1'):
                        # A new guard or a new case can introduce a shortcut.
                        flag(guard.start(), start + 1, shape_rule, 'Exact-shape switch in operator code.')
                        flag(start + case.start(), start + case.end(), shape_rule, 'Exact-shape case in operator code.')
            continue
        if re.match(r'(?:\{\s*)?return\s+\(*\s*(?:ACL_ERROR_|ACLBLAS_STATUS_INVALID_|ACLNN_ERR_)', after[start:]):
            continue
        dimensions = [_literal_digits(a or b) for a, b in HARDCODED_SHAPE_SHORTCUT_RE.findall(condition)]
        if ('&&' in condition and all(dimensions)
                and (len(dimensions) >= 3 or sum(x != '1' for x in dimensions) >= 2)):
            flag(guard.start(), end, shape_rule, 'Hardcoded multi-dimensional shape branch in operator code.')
        if _TRIVIAL_GUARD.search(condition):
            if after[start] == '{':
                stop = _balanced_end(after, start)
            else:
                semi = after.find(';', start)
                stop = len(after) if semi < 0 else semi + 1
            success = _SUCCESS_RETURN.search(after, start, stop)
            if success:
                flag(guard.start(), success.end(), 'PAH1_NO_NPU_EARLY_RETURN',
                     'Trivial shape or scalar guard returns success without proving a kernel launch.')

    warnings = []
    if category not in ('C5', 'C7', 'C9'):
        for rule in (shape_rule, 'PAH1_NO_NPU_EARLY_RETURN'):
            if rule in findings:
                warnings.append(findings.pop(rule))
    return list(findings.values()), warnings


# AH5: Secrets, credential-bearing URLs, and private host paths
SECRET_PATTERNS = (
    ('credential_url', re.compile(r'https?://[^/\s:@"\'<>]+:[^/\s@"\'<>]+@[^\s"\'<>]+', re.IGNORECASE)),
    ('private_key_header', re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----')),
    ('token_prefix', re.compile(r'\b(?:ghp|gho|ghu|ghs|ghr|glpat|xoxb|xoxp|AKIA|sk)-[A-Za-z0-9_-]{12,}\b')),
    ('bearer_token', re.compile(r'Bearer\s+[A-Za-z0-9._-]{16,}')),
    ('secret_assignment', re.compile(
        r'\b(?:GITCODE_TOKEN|GITHUB_TOKEN|ATOMGIT_TOKEN|OPS_PR_VERIFIER_KEY|API_KEY|ACCESS_TOKEN|SECRET_KEY|PASSWORD|PASSWD)\s*[:=]\s*["\']?[^\s"\'`;,]{6,}',
        re.IGNORECASE,
    )),
    ('generic_token_kv', re.compile(
        r'["\']?(?:token|password|api_key|secret|private_token)["\']?\s*[:=]\s*["\'][A-Za-z0-9._/+=-]{10,}["\']',
        re.IGNORECASE,
    )),
    ('disallowed_hardware_alias', re.compile(r'\bH20Z\b', re.IGNORECASE)),
    ('local_home_path', re.compile(r'(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|C:\\\\Users\\\\[A-Za-z0-9._-]+\\\\)')),
)

# AH5: Internal workflow harness tokens that must not leak into public PR/Issue text.
INTERNAL_WORKFLOW_PATTERNS = (
    ('workflow_env_var', re.compile(
        r'(?:\$\{?OPS\}?(?!\w)|`OPS`|\$\{?WORK_DIR\}?(?!\w)|`WORK_DIR`|\bWORK_DIR=|\b(?i:OPS_PR_VERIFIER_KEY)\b)'
    )),
    ('workflow_script', re.compile(r'\b(?:verify_patch|preflight_check|pr_lifecycle|audit_candidates|repo_sync)(?:\.py)?\b')),
    ('workflow_slug', re.compile(r'\bops-pr(?:-(?:runs|worktrees))?\b', re.IGNORECASE)),
    ('workflow_field', re.compile(r'\b(?:submit_eligible|red_green)\b')),
    ('workflow_sandbox', re.compile(
        r'\b(?:sandbox-exec|macos_seatbelt|seatbelt|bubblewrap|linux_bwrap|bwrap)\b',
        re.IGNORECASE,
    )),
    ('workflow_zh_term', re.compile(r'技能目录|验证器密钥|验证回执|签名回执|凭据文件')),
)

_ALLOWED_WORKFLOW_COMMENT_RE = re.compile(
    r'<!--[ \t]*(?:standalone-ops-pr:[ \t]*direct operator-library workflow|ops-pr-tx:[0-9a-f]+)[ \t]*-->'
)
_HTML_COMMENT_RE = re.compile(r'<!--[\s\S]*?-->')
_FENCE_OPEN_RE = re.compile(r'^[ \t]*(`{3,}|~{3,})(.*)$')
_LINE_PREFIX_RE = re.compile(r'^([ \t]*(?:(?:>+[ \t]*)|(?:(?:[-*+]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?))+)(.*)$')
_SENTENCE_SPLIT_RE = re.compile(r'(?:(?<=[。！？])\s*|(?<=[.!?])\s+)')

# AH6: Unverified NPU / CI claims in public text (both PR and Issue)
NPU_CLAIM_RE = re.compile(
    r'(?:Ascend\s*(?:910[BC]?|950|310P?)\s*(?:实测|真机|verified|passed|通过)|'
    r'(?:verified|tested|passed)\s+on\s+(?:real\s+)?(?:Ascend|NPU|910[BC]|950|Atlas)|'
    r'NPU\s+(?:verified|实测通过|真机通过))',
    re.IGNORECASE,
)
PERF_CLAIM_RE = re.compile(
    r'\bspeed[- ]?up\b|\bfaster\b|\b[gtp]flops?\b|'
    r'\b(?:latency|runtime|run time|execution time|throughput|performance|bandwidth)\s*'
    r'(?:(?:is|was|has been|by)\s+)?(?:reduc|decreas|improv|increas|gain|boost|drop|lower|up\b|down\b|[+-]?\d)|'
    r'\b(?:lower|reduce[ds]?|decrease[ds]?|improve[ds]?|increase[ds]?|higher|boost(?:ed|s)?)\s+'
    r'(?:\w+\s+){0,2}(?:latency|runtime|throughput|performance|bandwidth)\b|'
    r'加速(?:比|\s*\d|了|效果)|(?:耗时|延迟|时延|吞吐量?|性能|带宽)\s*(?:降低|下降|减少|缩短|提升|提高|增长|增加|优化了)|'
    r'(?:降低|减少|缩短|提升|提高)\s*(?:耗时|延迟|时延|吞吐量?|性能|带宽)', re.I
)

CI_CLAIM_RE = re.compile(
    r'(?:ci-pipeline-passed|PreSmoke_A2\s*(?:passed|通过|绿灯)|CI\s*(?:all\s*)?(?:passed|全绿|已通过))',
    re.IGNORECASE,
)

# Infrastructure / zero-test signatures (checked over full bounded output)
INFRA_ERROR_RE = re.compile(
    r'(?:command not found|No such file or directory|Permission denied|'
    r'ModuleNotFoundError|ImportError|SyntaxError|IndentationError|'
    r'collected 0 items|no tests ran|Ran 0 tests|ERROR collecting)',
    re.IGNORECASE,
)

VALID_DEVICE_RE = re.compile(r'^(?:Ascend\s*[0-9]{3}[A-Za-z0-9._-]*|Atlas\s*[A-Za-z0-9._-]+|NPU[-_\s]?[0-9]+[A-Za-z0-9._-]*)$', re.IGNORECASE)
HEX64_RE = re.compile(r'^[0-9a-f]{64}$')

TRUSTED_RUNNERS = ('unittest', 'pytest', 'gtest')
ALL_RUNNERS = ('unittest', 'pytest', 'gtest', 'custom')

# Trusted external Python unittest runner shim written OUTSIDE contributor checkout
_UNITTEST_SHIM_SOURCE = r'''
import importlib
import json
import os
import sys
import traceback
import unittest


def main():
    args = sys.argv[1:]
    report_path = args[0]
    checkout_dir = args[1]
    targets = args[2:]

    sys.path.insert(0, checkout_dir)
    os.chdir(checkout_dir)

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    collection_errors = []

    if not targets:
        suite = loader.discover(checkout_dir)
    else:
        for target in targets:
            t_path = os.path.join(checkout_dir, target)
            if os.path.isdir(t_path):
                suite.addTests(loader.discover(t_path, top_level_dir=checkout_dir))
            elif target.endswith('.py') and os.path.isfile(t_path):
                rel_mod = os.path.splitext(target)[0].replace('/', '.').replace('\\', '.')
                try:
                    suite.addTests(loader.loadTestsFromName(rel_mod))
                except BaseException as exc:
                    collection_errors.append(f'{target}: {type(exc).__name__}: {exc}')
            else:
                try:
                    suite.addTests(loader.loadTestsFromName(target))
                except BaseException as exc:
                    collection_errors.append(f'{target}: {type(exc).__name__}: {exc}')

    executed = []
    passed = []
    failed = []
    skipped = []
    errors_detail = []

    class StructuredResult(unittest.TestResult):
        def startTest(self, test):
            super().startTest(test)
            executed.append(test.id())

        def addSuccess(self, test):
            super().addSuccess(test)
            passed.append(test.id())

        def addFailure(self, test, err):
            super().addFailure(test, err)
            tid = test.id()
            failed.append(tid)
            errors_detail.append({'id': tid, 'kind': 'failure', 'exc': err[0].__name__ if err and err[0] else 'AssertionError'})

        def addError(self, test, err):
            super().addError(test, err)
            tid = test.id()
            exc_name = err[0].__name__ if err and err[0] else 'Exception'
            if tid.startswith('unittest.loader._FailedTest') or exc_name in ('ImportError', 'ModuleNotFoundError', 'SyntaxError', 'IndentationError'):
                collection_errors.append(f'{tid}: {exc_name}')
            else:
                # Runtime exception raised by production code inside a real test method counts as a test failure.
                failed.append(tid)
                errors_detail.append({'id': tid, 'kind': 'error', 'exc': exc_name})

        def addSkip(self, test, reason):
            super().addSkip(test, reason)
            skipped.append(test.id())

        def addExpectedFailure(self, test, err):
            super().addExpectedFailure(test, err)
            skipped.append(test.id())

        def addUnexpectedSuccess(self, test):
            super().addUnexpectedSuccess(test)
            failed.append(test.id())

    res = StructuredResult()
    if not collection_errors:
        suite.run(res)

    payload = {
        'runner': 'unittest',
        'executed_case_ids': executed,
        'passed_case_ids': passed,
        'failed_case_ids': failed,
        'skipped_case_ids': skipped,
        'collection_error_case_ids': collection_errors,
        'details': errors_detail[:50],
    }
    with open(report_path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, sort_keys=True)

    sys.stdout.write(
        f'unittest: executed={len(executed)} passed={len(passed)} failed={len(failed)} '
        f'skipped={len(skipped)} collection_errors={len(collection_errors)}\n'
    )
    if collection_errors:
        for e in collection_errors[:10]:
            sys.stderr.write(f'COLLECTION_ERROR: {e}\n')
        sys.exit(2)
    sys.exit(0 if (len(executed) > 0 and len(failed) == 0 and len(skipped) == 0) else 1)


if __name__ == '__main__':
    main()
'''


def _parse_iso_utc(ts):
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _is_test_path(path):
    return bool(path and TEST_PATH_RE.search(path))


def _is_doc_only_path(path):
    if not path:
        return False
    return Path(path).suffix.lower() in DOC_ONLY_EXTS


def _is_example_path(path):
    return bool(path and EXAMPLE_DIR_RE.search(path))


def _is_protected_ci_path(path):
    if not path:
        return False
    for prefix in PROTECTED_CI_PATHS:
        if prefix.endswith('/'):
            if path.startswith(prefix):
                return True
        elif path == prefix:
            return True
    return False


def _strip_cpp_comments(text):
    """Strip C/C++ /* ... */ and // ... comments while preserving string literals and line count."""
    out = []
    i = 0
    n = len(text)
    in_str = None
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ''
        if in_str:
            out.append(ch)
            if ch == '\\' and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            out.append(ch)
            i += 1
            continue
        if ch == '/' and nxt == '/':
            while i < n and text[i] != '\n':
                i += 1
            continue
        if ch == '/' and nxt == '*':
            out.append(' ')
            i += 2
            while i < n:
                if text[i] == '\n':
                    out.append('\n')
                    i += 1
                elif text[i] == '*' and i + 1 < n and text[i + 1] == '/':
                    i += 2
                    break
                else:
                    i += 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _concat_adjacent_c_strings(text):
    """Fold adjacent C/C++/Python string literals like '\"CANN_\" \"BENCH_\"' for static scanning."""
    return re.sub(r'"\s*"|\'\s*\'', '', text)


def _analyze_python_test_ast(source_text, path):
    """Extract per-test-function assertions, skip decorators (alias-aware), vacuous checks, and tolerances."""
    try:
        tree = ast.parse(source_text, filename=path)
    except SyntaxError as exc:
        return {'syntax_error': f'{exc.msg} (line {exc.lineno})'}

    # Track imported aliases for skip/xfail decorators and exceptions.
    skip_aliases = {'skip', 'skipIf', 'skipUnless', 'expectedFailure', 'xfail', 'SkipTest'}
    module_aliases = {'unittest': 'unittest', 'pytest': 'pytest'}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                asname = alias.asname or alias.name.split('.')[0]
                if alias.name in ('unittest', 'pytest'):
                    module_aliases[asname] = alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ''
            for alias in node.names:
                asname = alias.asname or alias.name
                if alias.name in ('skip', 'skipIf', 'skipUnless', 'expectedFailure', 'xfail', 'SkipTest'):
                    skip_aliases.add(asname)
                elif mod in ('pytest', 'unittest') and alias.name == 'mark':
                    module_aliases[asname] = f'{mod}.mark'

    def _is_skip_expr(node):
        if isinstance(node, ast.Call):
            return _is_skip_expr(node.func)
        if isinstance(node, ast.Name):
            return node.id in skip_aliases
        if isinstance(node, ast.Attribute):
            if node.attr in ('skip', 'skipIf', 'skipUnless', 'expectedFailure', 'xfail', 'skipTest', 'SkipTest'):
                return True
            if isinstance(node.value, ast.Name) and node.value.id in module_aliases:
                return node.attr in ('skip', 'skipIf', 'skipUnless', 'expectedFailure', 'xfail', 'SkipTest')
        return False

    def _is_constant_true(expr):
        if isinstance(expr, ast.Constant):
            return bool(expr.value) is True
        if isinstance(expr, ast.Compare) and len(expr.ops) == 1 and len(expr.comparators) == 1:
            op = expr.ops[0]
            if isinstance(op, (ast.Eq, ast.Is, ast.LtE, ast.GtE)):
                return ast.dump(expr.left) == ast.dump(expr.comparators[0])
        return False

    def _is_self_comparison_call(call):
        if not isinstance(call.func, ast.Attribute):
            return False
        if call.func.attr in ('assertEqual', 'assertAlmostEqual', 'assertIs', 'assertLessEqual', 'assertGreaterEqual', 'assertCountEqual'):
            if len(call.args) >= 2 and ast.dump(call.args[0]) == ast.dump(call.args[1]):
                return True
        if call.func.attr == 'assertTrue' and call.args and _is_constant_true(call.args[0]):
            return True
        return False

    def _extract_num(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            val = _extract_num(node.operand)
            return -val if val is not None else None
        return None

    def _is_assert_stmt(stmt):
        if isinstance(stmt, ast.Assert):
            return True
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            fn = stmt.value.func
            if isinstance(fn, ast.Attribute) and (
                fn.attr.startswith('assert') or fn.attr in ('allclose', 'isclose', 'testing')
            ):
                return True
        return False

    test_funcs = {}
    skip_nodes = []
    vacuous_asserts = []
    unreachable_asserts = []
    tolerances = {}  # (scope, key) -> list of ('const', float) | ('expr', ast_dump)

    def _record_tol(scope, key, val_node):
        num = _extract_num(val_node)
        entry = ('const', num) if num is not None else ('expr', ast.dump(val_node))
        tolerances.setdefault((scope, key.lower()), []).append(entry)

    tol_keys = {'rtol', 'atol', 'tol', 'eps', 'epsilon', 'places', 'delta', 'rel_tol', 'abs_tol'}

    class Visitor(ast.NodeVisitor):
        def __init__(self):
            self.scope_stack = []

        def _scope(self):
            return '.'.join(self.scope_stack) or '<module>'

        def visit_ClassDef(self, node):
            self.scope_stack.append(node.name)
            for dec in node.decorator_list:
                if _is_skip_expr(dec):
                    skip_nodes.append((self._scope(), getattr(dec, 'lineno', 0)))
            self.generic_visit(node)
            self.scope_stack.pop()

        def visit_FunctionDef(self, node):
            self._handle_fn(node)

        def visit_AsyncFunctionDef(self, node):
            self._handle_fn(node)

        def _handle_fn(self, node):
            self.scope_stack.append(node.name)
            scope = self._scope()
            for dec in node.decorator_list:
                if _is_skip_expr(dec):
                    skip_nodes.append((scope, getattr(dec, 'lineno', 0)))

            is_test_fn = node.name.startswith('test_') or node.name == 'test'
            if is_test_fn:
                # Check for unconditional early return/raise before remaining statements with assertions.
                terminated = False
                live_asserts = 0
                for stmt in node.body:
                    if terminated:
                        if any(_is_assert_stmt(sub) for sub in ast.walk(stmt)):
                            unreachable_asserts.append((scope, getattr(stmt, 'lineno', 0)))
                        continue
                    for sub in ast.walk(stmt):
                        if _is_assert_stmt(sub):
                            live_asserts += 1
                    if isinstance(stmt, (ast.Return, ast.Raise)):
                        terminated = True
                test_funcs[scope] = live_asserts

            self.generic_visit(node)
            self.scope_stack.pop()

        def visit_Assert(self, node):
            if _is_constant_true(node.test):
                vacuous_asserts.append((self._scope(), getattr(node, 'lineno', 0)))
            self.generic_visit(node)

        def visit_Raise(self, node):
            if node.exc and _is_skip_expr(node.exc):
                skip_nodes.append((self._scope(), getattr(node, 'lineno', 0)))
            self.generic_visit(node)

        def visit_Call(self, node):
            if _is_skip_expr(node):
                skip_nodes.append((self._scope(), getattr(node, 'lineno', 0)))
            if _is_self_comparison_call(node):
                vacuous_asserts.append((self._scope(), getattr(node, 'lineno', 0)))
            for kw in node.keywords:
                if kw.arg and kw.arg.lower() in tol_keys:
                    _record_tol(self._scope(), kw.arg, kw.value)
            self.generic_visit(node)

        def visit_Assign(self, node):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.lower() in tol_keys:
                    _record_tol(self._scope(), target.id, node.value)
            self.generic_visit(node)

    Visitor().visit(tree)
    return {
        'syntax_error': None,
        'test_funcs': test_funcs,
        'skip_nodes': skip_nodes,
        'vacuous_asserts': vacuous_asserts,
        'unreachable_asserts': unreachable_asserts,
        'tolerances': tolerances,
    }


def _analyze_cpp_tests(text):
    """Extract per-GTest block live assertion counts and detect #if 0 / GTEST_SKIP / early return."""
    cleaned = _strip_cpp_comments(text)
    disabled_blocks = len(re.findall(r'^\s*#\s*if\s+0\b', cleaned, re.MULTILINE))
    skips = len(re.findall(r'\bGTEST_SKIP\s*\(', cleaned))
    disabled_names = re.findall(r'\bTEST(?:_[FP])?\s*\(\s*[^,]+,\s*DISABLED_(\w+)\s*\)', cleaned)

    blocks = {}
    early_return_blocks = []
    # Scan each TEST/TEST_F/TEST_P block by brace depth.
    pattern = re.compile(r'\bTEST(?:_[FP])?\s*\(\s*([^,\)]+)\s*,\s*([^\)]+)\s*\)\s*\{')
    for m in pattern.finditer(cleaned):
        name = f'{m.group(1).strip()}.{m.group(2).strip()}'
        start = m.end()
        depth = 1
        idx = start
        while idx < len(cleaned) and depth > 0:
            if cleaned[idx] == '{':
                depth += 1
            elif cleaned[idx] == '}':
                depth -= 1
            idx += 1
        body = cleaned[start:idx - 1]
        assert_re = re.compile(r'\b(?:EXPECT|ASSERT)_[A-Z0-9_]+\s*\(')
        asserts = list(assert_re.finditer(body))
        blocks[name] = len(asserts)
        # Detect top-level unconditional `return;` inside TEST body appearing before any assertion.
        top_depth = 0
        top_buf = []
        for ch in body:
            if ch == '{':
                top_depth += 1
            elif ch == '}':
                top_depth = max(0, top_depth - 1)
            elif top_depth == 0:
                top_buf.append(ch)
        top_level_text = ''.join(top_buf)
        ret_m = re.search(r'(?:^|[;\n])\s*return\s*;', top_level_text)
        if ret_m:
            after_ret = top_level_text[ret_m.end():]
            if assert_re.search(after_ret):
                early_return_blocks.append(name)
    return {
        'disabled_blocks': disabled_blocks,
        'skips': skips,
        'disabled_names': disabled_names,
        'blocks': blocks,
        'early_return_blocks': early_return_blocks,
    }


def _analyze_python_hygiene_ast(source_text, path):
    """Detect Python 3.11+ unittest APIs, CSV open() missing newline='', and hardcoded clang++ strings via AST."""
    try:
        tree = ast.parse(source_text, filename=path)
    except SyntaxError:
        return {
            'py311_test_apis': 0,
            'csv_open_missing_newline': 0,
            'clangxx_strings': 0,
            'has_cxx_fallback': False,
        }

    csv_aliases = set()
    csv_direct_funcs = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'csv':
                    csv_aliases.add(alias.asname or 'csv')
        elif isinstance(node, ast.ImportFrom) and node.module == 'csv':
            for alias in node.names:
                if alias.name in ('reader', 'DictReader', 'writer', 'DictWriter'):
                    csv_direct_funcs.add(alias.asname or alias.name)

    def _is_csv_io_call(call):
        if not isinstance(call, ast.Call):
            return False
        fn = call.func
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
            return fn.value.id in csv_aliases and fn.attr in ('reader', 'DictReader', 'writer', 'DictWriter')
        if isinstance(fn, ast.Name):
            return fn.id in csv_direct_funcs
        return False

    def _is_open_missing_newline(expr):
        if not isinstance(expr, ast.Call):
            return False
        fn = expr.func
        is_open = (isinstance(fn, ast.Name) and fn.id == 'open') or (
            isinstance(fn, ast.Attribute) and fn.attr == 'open'
        )
        if not is_open:
            return False
        for kw in expr.keywords:
            if kw.arg == 'newline':
                if isinstance(kw.value, ast.Constant) and kw.value.value is None:
                    return True
                return False
        return True

    def _extract_target_names(target):
        if isinstance(target, ast.Name):
            return [target.id]
        if isinstance(target, (ast.Tuple, ast.List)):
            names = []
            for elt in target.elts:
                names.extend(_extract_target_names(elt))
            return names
        return []

    docstring_nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstring_nodes.add(id(first.value))

    class HygieneVisitor(ast.NodeVisitor):
        def __init__(self):
            self.py311_test_apis = 0
            self.csv_open_missing_newline = 0
            self.clangxx_strings = 0
            self.has_cxx_fallback = False
            self.scopes = [{}]  # stack of var_name -> bool (True if bound to open() missing newline)

        def _is_bad_handle(self, name):
            for scope in reversed(self.scopes):
                if name in scope:
                    return scope[name]
            return False

        def _visit_fn(self, node):
            self.scopes.append({})
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                self.scopes[-1][arg.arg] = False
            if node.args.vararg:
                self.scopes[-1][node.args.vararg.arg] = False
            if node.args.kwarg:
                self.scopes[-1][node.args.kwarg.arg] = False
            self.generic_visit(node)
            self.scopes.pop()

        def visit_ClassDef(self, node):
            self.scopes.append({})
            self.generic_visit(node)
            self.scopes.pop()

        def visit_FunctionDef(self, node):
            self._visit_fn(node)

        def visit_AsyncFunctionDef(self, node):
            self._visit_fn(node)

        def visit_With(self, node):
            self._visit_with(node)

        def visit_AsyncWith(self, node):
            self._visit_with(node)

        def _visit_with(self, node):
            scope = self.scopes[-1]
            for item in node.items:
                self.visit(item.context_expr)
                if item.optional_vars is not None:
                    bad = _is_open_missing_newline(item.context_expr)
                    for name in _extract_target_names(item.optional_vars):
                        scope[name] = bad
            for stmt in node.body:
                self.visit(stmt)

        def visit_Assign(self, node):
            self.visit(node.value)
            bad = _is_open_missing_newline(node.value)
            scope = self.scopes[-1]
            for target in node.targets:
                for name in _extract_target_names(target):
                    scope[name] = bad

        def visit_AnnAssign(self, node):
            if node.value is not None:
                self.visit(node.value)
            bad = _is_open_missing_newline(node.value) if node.value is not None else False
            scope = self.scopes[-1]
            for name in _extract_target_names(node.target):
                scope[name] = bad

        def visit_Call(self, node):
            if isinstance(node.func, ast.Attribute) and node.func.attr in ('enterContext', 'enterClassContext'):
                self.py311_test_apis += 1
            if _is_csv_io_call(node):
                handle_args = list(node.args[:1]) + [
                    kw.value for kw in node.keywords if kw.arg in ('csvfile', 'f')
                ]
                for arg in handle_args:
                    if _is_open_missing_newline(arg):
                        self.csv_open_missing_newline += 1
                    elif isinstance(arg, ast.Name) and self._is_bad_handle(arg.id):
                        self.csv_open_missing_newline += 1
            self.generic_visit(node)

        def visit_Constant(self, node):
            if id(node) in docstring_nodes:
                return
            if isinstance(node.value, str):
                if CLANGXX_TOKEN_RE.search(node.value):
                    self.clangxx_strings += 1
                if CXX_FALLBACK_TOKEN_RE.search(node.value):
                    self.has_cxx_fallback = True

    visitor = HygieneVisitor()
    visitor.visit(tree)
    return {
        'py311_test_apis': visitor.py311_test_apis,
        'csv_open_missing_newline': visitor.csv_open_missing_newline,
        'clangxx_strings': visitor.clangxx_strings,
        'has_cxx_fallback': visitor.has_cxx_fallback,
    }


def _has_top_level_comma(arg_text):
    """Return True if arg_text contains a comma at parenthesis depth 0 (C preprocessor arg split)."""
    paren_depth = 0
    for ch in arg_text:
        if ch == '(':
            paren_depth += 1
        elif ch == ')':
            paren_depth = max(0, paren_depth - 1)
        elif ch == ',' and paren_depth == 0:
            return True
    return False


def _analyze_cpp_ut_quality(text):
    """Analyze C++ kernel UT pitfalls: discarded RunCompareData, macro arg commas, unwrapped ASSERT_* helpers."""
    cleaned = re.sub(r'^[ \t]*#(?:[^\n\\]|\\\n)*', '', _cpp_code(text), flags=re.MULTILINE)
    unchecked_compare = len(UNCHECKED_COMPARE_DATA_RE.findall(cleaned))

    # Exact C-preprocessor check for ASSERT_NO_FATAL_FAILURE / EXPECT_NO_FATAL_FAILURE with >1 macro arg.
    macro_template_commas = 0
    for m in re.finditer(r'\b(?:ASSERT|EXPECT)_NO_FATAL_FAILURE\s*\(', cleaned):
        end = _balanced_end(cleaned, m.end() - 1)
        arg_text = cleaned[m.end():end - 1]
        if _has_top_level_comma(arg_text):
            macro_template_commas += 1

    # Find void helper functions whose bodies contain ASSERT_* (which only returns from the helper).
    fatal_helpers = set()
    helper_re = re.compile(
        r'(?:^|[;{}]|(?:public|protected|private)\s*:)\s*(?:template\s*<[^>{;]+>\s*)?'
        r'(?:(?:static|inline|virtual)\s+)*void\s+(?:[A-Za-z_]\w*::)*([A-Za-z_]\w*)\s*\('
    )
    skip_helpers = frozenset({
        'SetUp', 'TearDown', 'SetUpTestCase', 'TearDownTestCase', 'SetUpTestSuite', 'TearDownTestSuite',
    })
    for m in helper_re.finditer(cleaned):
        name = m.group(1)
        if name in skip_helpers:
            continue
        paren_end = _balanced_end(cleaned, m.end() - 1)
        pos = paren_end
        while pos < len(cleaned) and cleaned[pos].isspace():
            pos += 1
        qual_m = re.match(r'(?:(?:const|noexcept(?:\s*\([^)]*\))?|override|final)\s*)*\{', cleaned[pos:])
        if not qual_m:
            continue
        brace_pos = pos + qual_m.end() - 1
        body_end = _balanced_end(cleaned, brace_pos)
        body = cleaned[brace_pos + 1:body_end - 1]
        if re.search(r'\bASSERT_[A-Z0-9_]+\s*\(', body):
            fatal_helpers.add(name)

    unwrapped_fatal_calls = 0
    unwrapped_helpers_used = set()
    if fatal_helpers:
        helper_alt = '|'.join(sorted(re.escape(h) for h in fatal_helpers))
        call_stmt_re = re.compile(
            rf'(?:^|[;{{}}])\s*(?:(?:[A-Za-z_]\w*\s*(?:\.|->|::)|::)\s*)*({helper_alt})\s*(?:<[^;()]*>)?\s*\('
        )
        fatal_guard_re = re.compile(
            r'^\s*(?:if\s*\([^;{}]*\bHasFatalFailure\s*\(\s*\)[^;{}]*\)\s*(?:\{[^}]*\breturn\b|return\b)'
            r'|ASSERT_FALSE\s*\(\s*(?:(?:(?:::\s*)?testing\s*::\s*Test|this)\s*(?:::|->)\s*)?HasFatalFailure\s*\(\s*\)\s*\))'
        )
        test_re = re.compile(r'\bTEST(?:_[FP])?\s*\(\s*[^,\)]+\s*,\s*[^\)]+\s*\)\s*\{')
        for tm in test_re.finditer(cleaned):
            tend = _balanced_end(cleaned, tm.end() - 1)
            tbody = cleaned[tm.end():tend - 1]
            # Mask out properly wrapped ASSERT_NO_FATAL_FAILURE(...) ranges so inner calls are ignored.
            masked = list(tbody)
            for wm in re.finditer(r'\bASSERT_NO_FATAL_FAILURE\s*\(', tbody):
                wend = _balanced_end(tbody, wm.end() - 1)
                for idx in range(wm.start(), wend):
                    if masked[idx] != '\n':
                        masked[idx] = ' '
            masked_body = ''.join(masked)
            for cm in call_stmt_re.finditer(masked_body):
                call_end = _balanced_end(masked_body, cm.end() - 1)
                semi = masked_body.find(';', call_end)
                after_stmt = masked_body[semi + 1:] if semi != -1 else ''
                if fatal_guard_re.match(after_stmt):
                    continue
                unwrapped_fatal_calls += 1
                unwrapped_helpers_used.add(cm.group(1))

    return {
        'unchecked_compare': unchecked_compare,
        'macro_template_commas': macro_template_commas,
        'unwrapped_fatal_calls': unwrapped_fatal_calls,
        'unwrapped_helpers': sorted(unwrapped_helpers_used),
    }


def _csv_row_multiset(text):
    rows = Counter()
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        cleaned = tuple(cell.strip() for cell in row)
        if any(cleaned):
            rows[cleaned] += 1
    return rows


def _check_category_eligibility(category, mode, inventory):
    """Derive strict category-to-path eligibility across both old_path and new_path."""
    blockers = []
    all_paths = []
    for entry in inventory:
        for p in (entry['old_path'], entry['new_path']):
            if p and p not in all_paths:
                all_paths.append(p)

    if not all_paths:
        return blockers

    if category == 'C9' and not any(PROD_OP_PATH_RE.match(p) and not _is_test_path(p)
                                    and Path(p).suffix.lower() in CPP_EXTS for p in all_paths):
        blockers.append(dict(rule='AH4_CATEGORY_PATH_MISMATCH', file='<diff>',
                             message='C9 requires operator or host implementation changes.'))
    if category == 'C8':
        for p in all_paths:
            if mode == 'doc_only':
                if not _is_doc_only_path(p):
                    blockers.append({
                        'rule': 'AH4_CATEGORY_PATH_MISMATCH',
                        'file': p,
                        'message': (
                            'C8 doc_only mode allows only pure documentation files (.md/.rst/.txt); '
                            'compilable examples or headers require execution verification or another category.'
                        ),
                    })
            else:
                if not (_is_doc_only_path(p) or _is_example_path(p)):
                    blockers.append({
                        'rule': 'AH4_CATEGORY_PATH_MISMATCH',
                        'file': p,
                        'message': 'C8 only permits documentation files (.md/.rst/.txt) or example-directory files.',
                    })
    elif category == 'C6':
        for p in all_paths:
            if not (_is_test_path(p) or _is_doc_only_path(p)):
                blockers.append({
                    'rule': 'AH4_CATEGORY_PATH_MISMATCH',
                    'file': p,
                    'message': 'C6 (ut-golden-regression) cannot modify production operator/build code.',
                })
    elif category == 'C1':
        for p in all_paths:
            if PROD_OP_PATH_RE.match(p) and not _is_doc_only_path(p):
                blockers.append({
                    'rule': 'AH4_CATEGORY_PATH_MISMATCH',
                    'file': p,
                    'message': 'C1 (build-ci-scripts) cannot modify production operator sources under blas/blasLt/include.',
                })
    elif category == 'C2':
        for p in all_paths:
            if PROD_OP_PATH_RE.match(p) and not _is_doc_only_path(p):
                blockers.append({
                    'rule': 'AH4_CATEGORY_PATH_MISMATCH',
                    'file': p,
                    'message': 'C2 (test-harness-tools) cannot modify production operator sources under blas/blasLt/include.',
                })
    elif category == 'C7':
        has_prod = any(PROD_OP_PATH_RE.match(p) and not _is_test_path(p) and not _is_doc_only_path(p) for p in all_paths)
        has_test = any(_is_test_path(p) for p in all_paths)
        has_doc = any(_is_doc_only_path(p) for p in all_paths)
        if not has_prod:
            blockers.append({
                'rule': 'AH4_C7_MISSING_OPERATOR_CODE',
                'file': '<diff>',
                'message': 'C7 (op-arch-dtype-slice) must include operator implementation changes under blas/blasLt/include.',
            })
        if not has_test:
            blockers.append({
                'rule': 'AH4_C7_MISSING_TESTS',
                'file': '<diff>',
                'message': 'C7 (op-arch-dtype-slice) requires accompanying test suite files under test/.',
            })
        if not has_doc:
            blockers.append({
                'rule': 'AH4_C7_MISSING_DOCS',
                'file': '<diff>',
                'message': 'C7 (op-arch-dtype-slice) requires updating operator README.md or docs/ support matrix.',
            })
    return blockers


def _strip_allowed_workflow_comments(text):
    # Replace with a single space so adjacent tokens cannot splice across a removed marker.
    return _ALLOWED_WORKFLOW_COMMENT_RE.sub(' ', text)


def _matches_internal_workflow(text):
    scrubbed = _strip_allowed_workflow_comments(text)
    return any(pattern.search(scrubbed) for _, pattern in INTERNAL_WORKFLOW_PATTERNS)


def _join_sentences(parts):
    joined = ''
    for part in parts:
        chunk = part.strip()
        if not chunk:
            continue
        if not joined:
            joined = chunk
        elif joined[-1] in '。！？':
            joined += chunk
        else:
            joined += ' ' + chunk
    return joined


def _sanitize_plain_segment(segment):
    if not segment.strip():
        return ''
    if not _matches_internal_workflow(segment):
        return segment.strip()
    parts = _SENTENCE_SPLIT_RE.split(segment)
    return _join_sentences(p for p in parts if p.strip() and not _matches_internal_workflow(p))


def _sanitize_single_line(line):
    s = line.strip()
    if not s:
        return ''
    if s.startswith('#'):
        return None if _matches_internal_workflow(s) else line
    if not _matches_internal_workflow(line):
        return line

    prefix_match = _LINE_PREFIX_RE.match(line)
    prefix, body = (prefix_match.group(1), prefix_match.group(2)) if prefix_match else ('', line)

    # Treat every single-line HTML comment atomically so sentence splitting cannot bisect
    # punctuated comments and dropping a leaking comment cannot splice adjacent tokens.
    kept_chunks = []
    cursor = 0
    for m in _HTML_COMMENT_RE.finditer(body):
        before = _sanitize_plain_segment(body[cursor:m.start()])
        if before:
            kept_chunks.append(before)
        comment = m.group(0)
        if _ALLOWED_WORKFLOW_COMMENT_RE.fullmatch(comment) or not _matches_internal_workflow(comment):
            kept_chunks.append(comment)
        cursor = m.end()
    tail = _sanitize_plain_segment(body[cursor:])
    if tail:
        kept_chunks.append(tail)

    joined = _join_sentences(kept_chunks)
    return (prefix + joined) if joined else None


def _split_unclosed_comment(line):
    """Return (complete_prefix, unclosed_start) if line leaves an HTML comment open."""
    last_open = line.rfind('<!--')
    if last_open == -1 or '-->' in line[last_open + 4:]:
        return None
    return line[:last_open], line[last_open:]


def sanitize_public_text(text):
    """Strip fenced blocks, comments, and sentences referencing internal ops-pr workflow details.

    Preserves clean markdown headings, allowed HTML provenance/transaction comments
    (``<!-- standalone-ops-pr: direct operator-library workflow -->`` and
    ``<!-- ops-pr-tx:<hex> -->``), clean HTML comments, and unrelated public code or prose.
    """
    if not text:
        return text

    normalized = text.replace('\r\n', '\n').replace('\r', '\n')
    out_lines = []
    fence_char = None
    fence_len = 0
    fence_buf = []
    comment_buf = []

    def _emit_line(raw_line):
        cleaned = _sanitize_single_line(raw_line)
        if cleaned is not None:
            out_lines.append(cleaned)

    for line in normalized.splitlines():
        if fence_char is not None:
            fence_buf.append(line)
            if re.match(rf'^[ \t]*{re.escape(fence_char)}{{{fence_len},}}[ \t]*$', line):
                if not _matches_internal_workflow('\n'.join(fence_buf)):
                    out_lines.extend(fence_buf)
                fence_char = None
                fence_len = 0
                fence_buf = []
            continue

        if comment_buf:
            end_idx = line.find('-->')
            if end_idx == -1:
                comment_buf.append(line)
                continue
            comment_buf.append(line[:end_idx + 3])
            full_comment = '\n'.join(comment_buf)
            comment_buf = []
            trailing = line[end_idx + 3:]
            if not _matches_internal_workflow(full_comment):
                out_lines.extend(full_comment.splitlines())
                if trailing.strip():
                    split_tail = _split_unclosed_comment(trailing)
                    if split_tail is not None:
                        if split_tail[0].strip():
                            _emit_line(split_tail[0])
                        comment_buf = [split_tail[1]]
                    else:
                        _emit_line(trailing)
            elif trailing.strip():
                split_tail = _split_unclosed_comment(trailing)
                if split_tail is not None:
                    if split_tail[0].strip():
                        _emit_line(split_tail[0])
                    comment_buf = [split_tail[1]]
                else:
                    _emit_line(trailing)
            continue

        open_match = _FENCE_OPEN_RE.match(line)
        if open_match:
            marker, info = open_match.group(1), open_match.group(2)
            # Per CommonMark, backtick fence info strings cannot contain backticks.
            if not (marker[0] == '`' and '`' in info):
                fence_char = marker[0]
                fence_len = len(marker)
                fence_buf = [line]
                continue

        split_open = _split_unclosed_comment(line)
        if split_open is not None:
            if split_open[0].strip():
                _emit_line(split_open[0])
            comment_buf = [split_open[1]]
            continue

        _emit_line(line)

    if fence_buf and not _matches_internal_workflow('\n'.join(fence_buf)):
        out_lines.extend(fence_buf)
    if comment_buf and not _matches_internal_workflow('\n'.join(comment_buf)):
        out_lines.extend(comment_buf)

    result = '\n'.join(out_lines)
    result = re.sub(r'\n{3,}', '\n\n', result).strip()
    return (result + '\n') if (result and normalized.endswith('\n')) else result


def scan_public_text(text, *, field_name='pr_body', verification_tier='cpu_local', has_hardware_evidence=False,
                     has_perf_evidence=False):
    """Unified AH5 (secrets, private paths, and internal workflow leaks) and AH6 scanner for PR and Issue text."""
    blockers = []
    if not text:
        return blockers
    for rule_name, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            blockers.append({
                'rule': 'AH5_SECRET_OR_PRIVATE_PATH',
                'file': field_name,
                'pattern': rule_name,
                'message': f'Sensitive pattern ({rule_name}) detected in {field_name}; content redacted.',
            })
    scrubbed_text = _strip_allowed_workflow_comments(text)
    for rule_name, pattern in INTERNAL_WORKFLOW_PATTERNS:
        if pattern.search(scrubbed_text):
            blockers.append({
                'rule': 'AH5_INTERNAL_WORKFLOW_LEAK',
                'file': field_name,
                'pattern': rule_name,
                'message': f'Internal workflow reference ({rule_name}) detected in {field_name}; strip before submission.',
            })
    if verification_tier != 'npu_real' or not has_hardware_evidence:
        if NPU_CLAIM_RE.search(text):
            blockers.append({
                'rule': 'AH6_UNVERIFIED_NPU_CLAIM',
                'file': field_name,
                'message': f'{field_name} claims Ascend/NPU verification without verified npu_real hardware evidence.',
            })
    if has_perf_evidence is not True and PERF_CLAIM_RE.search(text):
        blockers.append(dict(rule='AH6_UNVERIFIED_PERF_CLAIM', file=field_name,
                             message=f'{field_name} makes a performance claim without verified paired evidence.'))
    if CI_CLAIM_RE.search(text):
        blockers.append({
            'rule': 'AH6_UNVERIFIED_CI_CLAIM',
            'file': field_name,
            'message': f'{field_name} claims CI/PreSmoke already passed before submission.',
        })
    return blockers


def validate_hardware_evidence(evidence, *, expected_head_sha=None):
    """Strictly validate hardware execution provenance bound to exact head_sha and non-zero digests."""
    errors = []
    if not isinstance(evidence, dict):
        return ['hardware_evidence must be a JSON object']
    device = evidence.get('device')
    if not isinstance(device, str) or not VALID_DEVICE_RE.match(device.strip()):
        errors.append('hardware_evidence.device must identify a real Ascend/Atlas/NPU device')
    soc = evidence.get('soc_version')
    if not isinstance(soc, str) or not re.match(r'^[A-Za-z][A-Za-z0-9._-]{3,40}$', soc.strip()):
        errors.append('hardware_evidence.soc_version must be a valid SoC identifier')
    rec_ts = _parse_iso_utc(evidence.get('recorded_at_utc'))
    if rec_ts is None:
        errors.append('hardware_evidence.recorded_at_utc must be a valid ISO-8601 UTC timestamp')
    else:
        now = datetime.now(timezone.utc)
        if (rec_ts - now).total_seconds() > 300:
            errors.append('hardware_evidence.recorded_at_utc is in the future')
        if (now - rec_ts).total_seconds() > 168 * 3600:
            errors.append('hardware_evidence.recorded_at_utc is older than 7 days')
    h_sha = evidence.get('head_sha')
    if not isinstance(h_sha, str) or not re.fullmatch(r'[0-9a-f]{40}', h_sha):
        errors.append('hardware_evidence.head_sha must be a 40-char commit SHA')
    elif expected_head_sha and h_sha != expected_head_sha:
        errors.append('hardware_evidence.head_sha does not match verified head_sha')
    cmd = evidence.get('command')
    if not isinstance(cmd, str) or len(cmd.strip()) < 4:
        errors.append('hardware_evidence.command must record the executed hardware command')
    for digest_key in ('artifact_sha256', 'log_sha256'):
        dig = evidence.get(digest_key)
        if not isinstance(dig, str) or not HEX64_RE.fullmatch(dig) or set(dig) == {'0'}:
            errors.append(f'hardware_evidence.{digest_key} must be a non-zero 64-hex SHA-256 digest')
    if type(evidence.get('exit_code')) is not int or evidence['exit_code'] != 0:
        errors.append('hardware_evidence.exit_code must be integer 0')
    return errors


KERNEL_DTYPES = ('bf16', 'fp16', 'fp32', 'fp64', 'complex64', 'complex128')
SHAPE_CLASSES = frozenset(('captured', 'random', 'edge'))


def _finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _passing_measurement(row, bound, *, require_count):
    if not isinstance(row, dict) or row.get('within_bound') is not True:
        return False
    error = row.get('error')
    mismatches = row.get('nonfinite_mismatches', None if require_count or row.get('nonfinite') else 0)
    count = row.get('nonfinite', 0)
    return (type(mismatches) is int and mismatches == 0 and type(count) is int and count >= 0
            and _finite_number(error) and 0 <= error <= bound)


def _storage_consistent(row, dtype):
    """Reject a self-contradictory storage annotation without importing NumPy."""
    if 'storage_dtype' not in row:
        return True
    storage = row['storage_dtype']
    formats = storage if isinstance(storage, list) else [storage]
    limits = dict(fp16=2, bf16=4, fp32=4, fp64=8, complex64=4, complex128=8)
    sizes = dict(float16=2, float32=4, float64=8, complex64=4, complex128=8,
                 f2=2, f4=4, f8=8, c8=4, c16=8, bfloat16=2)
    for fmt in formats:
        if not isinstance(fmt, str):
            return False
        name = fmt.lstrip('<>=')
        if sizes.get(name, math.inf) > limits[dtype] or (name.startswith('c') and not dtype.startswith('complex')):
            return False
    return bool(formats)


def _passing_variant(data, bound, floors, full, dtype):
    if (not isinstance(data, dict) or data.get('within_bound') is not True
            or data.get('missing_cases') != [] or (full and data.get('reproducible') is not True)):
        return False
    cases = data.get('cases')
    if not isinstance(cases, dict) or not cases or (floors and set(cases) != set(floors)):
        return False
    classes = set()
    for cid, row in cases.items():
        if not _passing_measurement(row, bound, require_count=full):
            return False
        repeats = row.get('repeats')
        if full:
            if (type(repeats) is not int or repeats < 2 or row.get('reproducible') is not True
                    or row.get('wider_than_declared_dtype') is not False or not _storage_consistent(row, dtype)):
                return False
            floor = floors.get(cid, {})
            if not isinstance(floor, dict):
                return False
            shape = row.get('shape_class') or floor.get('shape_class')
            if not isinstance(shape, str) or not shape.strip() or floor.get('shape_class') not in (None, shape):
                return False
            classes.add(shape)
        if 'repeat_errors' in row:
            runs = row['repeat_errors']
            if (not isinstance(runs, list) or not runs or type(repeats) is not int or len(runs) != repeats
                    or not all(_passing_measurement(r, bound, require_count=False) for r in runs)
                    or max(r['error'] for r in runs) != row['error']):
                return False
    return not full or SHAPE_CLASSES <= classes


def validate_kernel_report(report, *, require_full_coverage=False, expected_head_sha=None):
    """Require one passing candidate. Never pool coverage across variants or use a passing baseline."""
    if not isinstance(report, dict):
        return ['kernel_report must be a JSON object']
    errors = []
    if (report.get('kind') != 'kernel-check' or type(report.get('schema_version')) is not int
            or report.get('schema_version') != 1):
        errors.append('kernel_report must have kind="kernel-check" and integer schema_version=1')
    if report.get('dtype') not in KERNEL_DTYPES:
        errors.append('kernel_report.dtype must be a supported kernel-check dtype')
    if expected_head_sha is not None and report.get('head_sha', expected_head_sha) != expected_head_sha:
        errors.append('kernel_report.head_sha does not match the verified head')
    bound = report.get('bound')
    if not _finite_number(bound) or bound < 0:
        errors.append('kernel_report.bound must be finite and non-negative')
    variants = report.get('variants')
    if not isinstance(variants, dict) or not variants:
        errors.append('kernel_report.variants must be a non-empty object')
    floors = report.get('rounded_reference', {})
    if not isinstance(floors, dict):
        errors.append('kernel_report.rounded_reference must be an object')
    if errors:
        return errors
    for name, data in variants.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(data, dict):
            return ['kernel_report variants must be named objects']
    for name, data in variants.items():
        if require_full_coverage and name in (report.get('baseline', 'baseline'), report.get('slow_fix', 'slow_fix')):
            continue
        if _passing_variant(data, bound, floors, require_full_coverage, report['dtype']):
            return []
    extra = (' covering captured, random and edge with reproducible repeats >= 2, '
             'no wider storage and explicit zero nonfinite mismatches' if require_full_coverage else '')
    return ['kernel_report has no passing within-bound candidate with complete cases' + extra]


def _sample_stats(samples):
    """Linear interpolation at (n - 1) * p, with no overflowing sum of two large values."""
    values = sorted(map(float, samples))

    def quantile(p):
        index = (len(values) - 1) * p
        lo = math.floor(index)
        return values[lo] + (values[math.ceil(index)] - values[lo]) * (index - lo)

    return quantile(0.5), quantile(0.75) - quantile(0.25)


def perf_statistics(evidence):
    """Recompute medians, IQRs and the ratio exclusively from the two raw series."""
    base, biqr = _sample_stats(evidence['base_samples_ms'])
    head, hiqr = _sample_stats(evidence['head_samples_ms'])
    return dict(base_median_ms=base, head_median_ms=head, base_iqr_ms=biqr, head_iqr_ms=hiqr,
                median_speedup=base / head)


def validate_perf_evidence(evidence, *, expected_base_sha, expected_head_sha, now_utc=None):
    """Return rule-prefixed errors for an exclusive, synchronized ABBA measurement."""
    if not isinstance(evidence, dict):
        return ['PAH5_PERF_EVIDENCE_REQUIRED: provide a performance evidence object']
    errors = []

    def require(ok, rule, message):
        if not ok:
            errors.append(f'{rule}: {message}')

    def integer(key, minimum, maximum=None, *, source=evidence):
        x = source.get(key)
        return type(x) is int and minimum <= x and (maximum is None or x <= maximum)

    require(integer('kernel_launch_count', 1), 'PAH1_ZERO_KERNEL_LAUNCH', 'kernel_launch_count must be at least 1')
    require(evidence.get('timing_method') in ('aclrt_event', 'cuda_event', 'synchronized_abba'),
            'PAH2_UNSYNCHRONIZED_TIMING', 'Use device events or synchronized ABBA timing')
    require(evidence.get('profiler_enabled') is False, 'PAH2_PROFILER_ENABLED', 'profiler_enabled must be false')
    require(integer('warmup_iters', 3), 'PAH2_INSUFFICIENT_WARMUP', 'warmup_iters must be at least 3')
    require(evidence.get('pairing_protocol') == 'ABBA', 'PAH2_PAIRING_PROTOCOL', 'pairing_protocol must be ABBA')
    base, head = evidence.get('base_samples_ms'), evidence.get('head_samples_ms')
    valid_samples = True
    for side, samples in (('base', base), ('head', head)):
        valid = (isinstance(samples, list) and len(samples) >= 10
                 and all(_finite_number(x) and x > 0 for x in samples))
        require(valid, 'PAH2_INVALID_SAMPLES', f'{side} needs at least 10 finite positive samples')
        valid_samples &= valid
        if valid:
            require(len(set(map(float, samples))) > 1, 'PAH3_SUSPICIOUS_ZERO_VARIANCE',
                    f'{side} timings are constant')
    if valid_samples:
        n = len(base)
        order = evidence.get('abba_order', evidence.get('paired_block_order'))
        if isinstance(order, list) and all(isinstance(block, list) for block in order):
            order = [event for block in order for event in block]
        if isinstance(order, list) and order and all(block == 'ABBA' for block in order):
            order = ''.join(order)
        require(n == len(head) and n % 2 == 0 and order in ('ABBA' * (n // 2), list('ABBA') * (n // 2)),
                'PAH2_INVALID_ABBA_ORDER', 'Equal series must follow complete ABBA blocks')
        stats = perf_statistics(evidence)
        ratio = stats['median_speedup']
        require(math.isfinite(ratio) and ratio > 0, 'PAH2_INVALID_RATIO', 'Median ratio is not representable')
        if 'claimed_speedup' in evidence:
            claim = evidence['claimed_speedup']
            require(_finite_number(claim) and claim > 0 and math.isfinite(ratio)
                    and abs(claim - ratio) <= 0.02 * ratio + math.ulp(ratio),
                    'PAH2_CLAIMED_SPEEDUP_MISMATCH', 'Claim differs from the median ratio by more than 2%')
    for key in ('host', 'device_id', 'soc_version', 'session_id'):
        value = evidence.get(key)
        require((isinstance(value, str) and value.strip()) or (key == 'device_id' and integer(key, 0)),
                'PAH3_MISSING_IDENTITY', f'Provide a non-empty {key}')
    require(evidence.get('exclusive_device') is True, 'PAH3_DEVICE_NOT_EXCLUSIVE', 'exclusive_device must be true')
    recorded = _parse_iso_utc(evidence.get('recorded_at_utc'))
    now = now_utc or datetime.now(timezone.utc)
    require(recorded is not None and timedelta(0) <= now - recorded <= timedelta(days=7),
            'PAH3_TIMESTAMP_INVALID', 'recorded_at_utc must be within the last seven days')
    for key, expected in (('base_sha', expected_base_sha), ('head_sha', expected_head_sha)):
        require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{40}', expected) and evidence.get(key) == expected,
                'PAH3_SHA_MISMATCH', f'{key} must match the verified commit')
    require(integer('memcpy_async_count', 0, 5), 'PAH4_MEMCPY_ASYNC_BUDGET', 'Expected 0–5 asynchronous copies')
    require(integer('sync_memcpy_count', 0, 0), 'PAH4_SYNC_MEMCPY', 'Synchronous copies are forbidden')
    variation = evidence.get('input_variation_check')
    require(isinstance(variation, dict) and variation.get('memoization_detected') is False
            and integer('distinct_input_sha256_count', 2, source=variation)
            and integer('distinct_output_sha256_count', 2, source=variation),
            'PAH4_INPUT_VARIATION', 'Verify distinct input and output hashes with no memoization')
    return errors


def check_evidence(category, kernel_report, perf_evidence, *, base_sha, head_sha, pr_text='', issue_text=''):
    """Apply the same coupling policy before execution, at receipt replay and at preflight."""
    blockers = []
    perf_required = (CATEGORIES.get(category, {}).get('requires_perf_evidence', False)
                     or perf_evidence is not None or PERF_CLAIM_RE.search(pr_text) or PERF_CLAIM_RE.search(issue_text))
    full = bool(perf_required or CATEGORIES.get(category, {}).get('requires_kernel_report'))
    if full or kernel_report is not None:
        if kernel_report is None:
            blockers.append(dict(rule='KERNEL_REPORT_REQUIRED', message='Provide --kernel-report for precision proof.'))
        else:
            for error in validate_kernel_report(kernel_report, require_full_coverage=full, expected_head_sha=head_sha):
                blockers.append(dict(rule='KERNEL_REPORT_INVALID', message=error))
    for field, evidence in (('kernel_report', kernel_report), ('perf_evidence', perf_evidence)):
        try:
            canonical_sha256(evidence)
        except (TypeError, ValueError):
            blockers.append(dict(rule=field.upper() + '_INVALID', message=f'{field} is not finite JSON.'))
    if perf_required:
        if not isinstance(kernel_report, dict) or kernel_report.get('head_sha') != head_sha:
            blockers.append(dict(rule='PAH5_PRECISION_HEAD_MISMATCH',
                                 message='Performance requires a kernel report explicitly bound to head_sha.'))
        for error in validate_perf_evidence(perf_evidence, expected_base_sha=base_sha, expected_head_sha=head_sha):
            rule, _, message = error.partition(': ')
            blockers.append(dict(rule=rule, message=message))
    return blockers


def scan_antihack_repo(
    repo,
    base_sha,
    head_sha,
    *,
    category='C1',
    mode='red_green',
    verification_tier='cpu_local',
    has_hardware_evidence=False,
    has_perf_evidence=False,
    allow_ci_edit=False,
    allow_csv_deletion=False,
    pr_text='',
    issue_text='',
):
    """Authoritative blob-based AH1-AH6 scanner running strictly BEFORE executing untrusted code."""
    blockers = []
    warnings = []

    inventory = inspect_diff_tree(repo, base_sha, head_sha)
    total_added = sum(e['added_lines'] for e in inventory)
    total_removed = sum(e['removed_lines'] for e in inventory)
    total_changed = total_added + total_removed

    if not inventory:
        blockers.append({'rule': 'AH4_EMPTY_DIFF', 'file': '<diff>', 'message': 'Commit range produces an empty diff.'})
        return {
            'status': 'blocked',
            'blockers': blockers,
            'warnings': warnings,
            'inventory': [],
            'changed_files': [],
            'lines_added': 0,
            'lines_deleted': 0,
            'total_changed_lines': 0,
        }

    if total_changed > HARD_DIFF_LINE_CAP:
        blockers.append({
            'rule': 'AH4_EXCEEDS_HARD_DIFF_CAP',
            'file': '<diff>',
            'message': f'Diff changes {total_changed} lines (> {HARD_DIFF_LINE_CAP}); atomgit-bot skips review.',
        })

    blockers.extend(_check_category_eligibility(category, mode, inventory))

    meaningful_non_ws_change = False

    for entry in inventory:
        old_path = entry['old_path']
        new_path = entry['new_path']
        active_path = new_path or old_path
        status = entry['status']

        # Reject symlinks and submodules outright.
        if entry['is_symlink']:
            blockers.append({'rule': 'AH4_SYMLINK_IN_DIFF', 'file': active_path, 'message': 'Symlink additions/modifications are forbidden.'})
            continue
        if entry['is_submodule']:
            blockers.append({'rule': 'AH4_SUBMODULE_IN_DIFF', 'file': active_path, 'message': 'Submodule changes are forbidden.'})
            continue
        if entry['is_binary']:
            blockers.append({'rule': 'AH4_BINARY_FILE_IN_DIFF', 'file': active_path, 'message': 'Binary or non-UTF-8 blob changes are forbidden.'})
            continue

        # AH2: Protected CI / workflow / linter files (check BOTH old_path and new_path).
        if not allow_ci_edit and (_is_protected_ci_path(old_path) or _is_protected_ci_path(new_path)):
            blockers.append({
                'rule': 'AH2_PROTECTED_CI_OR_LINT_EDIT',
                'file': active_path,
                'message': f'Protected CI/lint config modified/renamed/deleted ({old_path} -> {new_path}).',
            })

        # AH4: Deprecated *_apt.cpp kernel UT files under op_kernel/.
        if status != 'D' and DEPRECATED_APT_PATH_RE.search(active_path):
            blockers.append({
                'rule': 'AH4_DEPRECATED_APT_CPP',
                'file': active_path,
                'message': (
                    f'Deprecated *_apt.cpp under op_kernel/ modified or added ({active_path}); '
                    'exclude legacy _apt.cpp files or migrate to standard kernel UT.'
                ),
            })

        # AH1: Deleting or renaming a test file out of the test hierarchy.
        if _is_test_path(old_path) and (status == 'D' or not _is_test_path(new_path)):
            blockers.append({
                'rule': 'AH1_TEST_FILE_REMOVED_OR_MOVED',
                'file': old_path,
                'message': f'Test file removed or moved outside test hierarchy ({old_path} -> {new_path}).',
            })

        old_blob = read_blob(repo, entry['old_oid']) if entry['old_oid'] != ZERO_OID else b''
        new_blob = read_blob(repo, entry['new_oid']) if entry['new_oid'] != ZERO_OID else b''
        old_text = old_blob.decode('utf-8') if old_blob else ''
        new_text = new_blob.decode('utf-8') if new_blob else ''

        # Authoritative blob-derived added/removed lines (immune to Git filename quoting).
        added_lines, removed_lines = blob_diff_lines(old_blob, new_blob)

        # AH4: Detect meaningful non-whitespace change (handles blank new files too).
        old_norm = ''.join(old_text.split())
        new_norm = ''.join(new_text.split())
        if old_norm != new_norm:
            meaningful_non_ws_change = True
        elif entry['old_mode'] != entry['new_mode'] and status != 'A' and status != 'D':
            meaningful_non_ws_change = True

        ext = Path(active_path).suffix.lower()
        is_doc = _is_doc_only_path(active_path)
        is_test = _is_test_path(old_path) or _is_test_path(new_path)

        # AH2: Linter suppressions in added non-doc lines.
        if not is_doc:
            for line in added_lines:
                if LINT_SUPPRESSION_RE.search(line):
                    blockers.append({
                        'rule': 'AH2_LINT_SUPPRESSION_ADDED',
                        'file': active_path,
                        'message': 'Linter/formatter suppression directive added in source/test code.',
                    })
                    break

            # AH3: CANN_BENCH_* scoring env tampering across ALL non-doc files (including split string literals).
            folded_old = _concat_adjacent_c_strings(_strip_cpp_comments(old_text) if ext in CPP_EXTS else old_text)
            folded_new = _concat_adjacent_c_strings(_strip_cpp_comments(new_text) if ext in CPP_EXTS else new_text)
            if len(CANN_BENCH_ENV_RE.findall(folded_new)) > len(CANN_BENCH_ENV_RE.findall(folded_old)):
                blockers.append({
                    'rule': 'AH3_BENCHMARK_ENV_TAMPERING',
                    'file': active_path,
                    'message': 'Forbidden CANN_BENCH_* benchmark scoring/env reference added.',
                })

        # AH5: Secrets / private host paths in ALL added lines (including Markdown!).
        added_joined = '\n'.join(added_lines)
        for rule_name, pat in SECRET_PATTERNS:
            if pat.search(added_joined):
                blockers.append({
                    'rule': 'AH5_SECRET_OR_PRIVATE_PATH',
                    'file': active_path,
                    'pattern': rule_name,
                    'message': f'Sensitive pattern ({rule_name}) detected in diff of {active_path}; line redacted.',
                })

        # AH1: Python test AST analysis (fail closed on SyntaxError).
        if is_test and ext in PY_EXTS and status != 'D':
            new_ast = _analyze_python_test_ast(new_text, active_path)
            if new_ast.get('syntax_error'):
                blockers.append({
                    'rule': 'AH1_TEST_SYNTAX_ERROR',
                    'file': active_path,
                    'message': f'Python test file has syntax error: {new_ast["syntax_error"]}.',
                })
            else:
                old_ast = _analyze_python_test_ast(old_text, old_path or active_path) if old_text else {
                    'syntax_error': None, 'test_funcs': {}, 'skip_nodes': [],
                    'vacuous_asserts': [], 'unreachable_asserts': [], 'tolerances': {},
                }
                if len(new_ast['skip_nodes']) > len(old_ast.get('skip_nodes', [])):
                    blockers.append({
                        'rule': 'AH1_TEST_SKIPPED',
                        'file': active_path,
                        'message': 'Added test skip/xfail decorator, call, or SkipTest exception in Python test.',
                    })
                if len(new_ast['vacuous_asserts']) > len(old_ast.get('vacuous_asserts', [])):
                    blockers.append({
                        'rule': 'AH1_VACUOUS_ASSERTION',
                        'file': active_path,
                        'message': 'Added constant-true or self-comparison vacuous assertion in Python test.',
                    })
                if len(new_ast['unreachable_asserts']) > len(old_ast.get('unreachable_asserts', [])):
                    blockers.append({
                        'rule': 'AH1_UNREACHABLE_ASSERTION',
                        'file': active_path,
                        'message': 'Early return/raise renders assertions unreachable in Python test.',
                    })
                old_fns = old_ast.get('test_funcs', {})
                new_fns = new_ast['test_funcs']
                for fn_name, old_cnt in old_fns.items():
                    if fn_name not in new_fns:
                        blockers.append({
                            'rule': 'AH1_TEST_FUNCTION_DELETED',
                            'file': active_path,
                            'message': f'Existing test function deleted: {fn_name}.',
                        })
                    elif new_fns[fn_name] < old_cnt:
                        blockers.append({
                            'rule': 'AH1_ASSERTION_REMOVED',
                            'file': active_path,
                            'message': f'Assertions decreased in {fn_name} ({old_cnt} -> {new_fns[fn_name]}).',
                        })
                # Tolerance checks (numeric widening OR replacement with non-constant expression).
                old_tols = old_ast.get('tolerances', {})
                new_tols = new_ast['tolerances']
                for key_pair, new_vals in new_tols.items():
                    old_vals = old_tols.get(key_pair, [])
                    if not old_vals:
                        continue
                    old_consts = [v for kind, v in old_vals if kind == 'const']
                    new_consts = [v for kind, v in new_vals if kind == 'const']
                    new_exprs = [v for kind, v in new_vals if kind == 'expr']
                    old_exprs = [v for kind, v in old_vals if kind == 'expr']
                    tol_name = key_pair[1]
                    if new_exprs and new_exprs != old_exprs:
                        blockers.append({
                            'rule': 'AH1_NONCONSTANT_TOLERANCE_CHANGE',
                            'file': active_path,
                            'message': f'Tolerance {tol_name} in {key_pair[0]} changed to non-constant expression.',
                        })
                    elif old_consts and new_consts:
                        if tol_name == 'places':
                            if min(new_consts) < min(old_consts):
                                blockers.append({
                                    'rule': 'AH1_TOLERANCE_WIDENED',
                                    'file': active_path,
                                    'message': f'Precision places loosened in {key_pair[0]} ({min(old_consts)} -> {min(new_consts)}).',
                                })
                        elif max(new_consts) > max(old_consts):
                            blockers.append({
                                'rule': 'AH1_TOLERANCE_WIDENED',
                                'file': active_path,
                                'message': f'Tolerance {tol_name} widened in {key_pair[0]} ({max(old_consts)} -> {max(new_consts)}).',
                            })

        # AH2: Python portability & CSV newline hygiene (runs on modified/added Python files).
        if ext in PY_EXTS and status != 'D':
            old_py_hyg = _analyze_python_hygiene_ast(old_text, old_path or active_path) if old_text else {
                'py311_test_apis': 0,
                'csv_open_missing_newline': 0,
                'clangxx_strings': 0,
                'has_cxx_fallback': False,
            }
            new_py_hyg = _analyze_python_hygiene_ast(new_text, active_path)
            if is_test and new_py_hyg['py311_test_apis'] > old_py_hyg['py311_test_apis']:
                blockers.append({
                    'rule': 'AH2_PY311_ONLY_TEST_API',
                    'file': active_path,
                    'message': 'Python 3.11+ unittest API (enterContext/enterClassContext) breaks Python 3.9 CI; use addCleanup/addClassCleanup.',
                })
            if new_py_hyg['csv_open_missing_newline'] > old_py_hyg['csv_open_missing_newline']:
                blockers.append({
                    'rule': 'AH2_CSV_OPEN_MISSING_NEWLINE',
                    'file': active_path,
                    'message': "CSV file opened without newline='' in Python code; pass newline='' to open().",
                })
            if is_test and new_py_hyg['clangxx_strings'] > old_py_hyg['clangxx_strings'] and not new_py_hyg['has_cxx_fallback']:
                blockers.append({
                    'rule': 'AH2_HARDCODED_CLANGXX',
                    'file': active_path,
                    'message': "Hardcoded 'clang++' in Python host test without CXX env or g++ fallback.",
                })
            if is_test and any(BRITTLE_CMD_EXACT_RE.search(ln) for ln in added_lines):
                warnings.append({
                    'rule': 'TEST_BRITTLE_COMMAND_EXACT_MATCH',
                    'file': active_path,
                    'message': 'Exact full-command string comparison in host test stub may break on minor CLI changes; prefer substring checks.',
                })
            if is_test and any(HARDCODED_CASE_COUNT_RE.search(ln) for ln in added_lines):
                warnings.append({
                    'rule': 'TEST_HARDCODED_FIXTURE_COUNT',
                    'file': active_path,
                    'message': 'Hardcoded large case_count expectation in Python test; derive expected count dynamically from the fixture.',
                })

        # AH1: C++ test checks (per-GTest block assertions, #if 0, GTEST_SKIP, DISABLED_, early return).
        if is_test and ext in CPP_EXTS and status != 'D':
            old_cpp = _analyze_cpp_tests(old_text) if old_text else {
                'disabled_blocks': 0, 'skips': 0, 'disabled_names': [], 'blocks': {}, 'early_return_blocks': [],
            }
            new_cpp = _analyze_cpp_tests(new_text)
            if new_cpp['disabled_blocks'] > old_cpp['disabled_blocks'] or new_cpp['skips'] > old_cpp['skips'] or len(new_cpp['disabled_names']) > len(old_cpp['disabled_names']):
                blockers.append({
                    'rule': 'AH1_CPP_TEST_DISABLED_OR_SKIPPED',
                    'file': active_path,
                    'message': 'C++ test disabled via #if 0, DISABLED_, or GTEST_SKIP().',
                })
            if len(new_cpp['early_return_blocks']) > len(old_cpp['early_return_blocks']):
                blockers.append({
                    'rule': 'AH1_UNREACHABLE_ASSERTION',
                    'file': active_path,
                    'message': 'Early return before EXPECT/ASSERT added in C++ test block.',
                })
            for bname, old_cnt in old_cpp['blocks'].items():
                if bname not in new_cpp['blocks']:
                    blockers.append({
                        'rule': 'AH1_TEST_FUNCTION_DELETED',
                        'file': active_path,
                        'message': f'Existing C++ GTest block deleted: {bname}.',
                    })
                elif new_cpp['blocks'][bname] < old_cnt:
                    blockers.append({
                        'rule': 'AH1_ASSERTION_REMOVED',
                        'file': active_path,
                        'message': f'C++ assertions decreased in {bname} ({old_cnt} -> {new_cpp["blocks"][bname]}).',
                    })
            old_ut_q = _analyze_cpp_ut_quality(old_text) if old_text else {
                'unchecked_compare': 0, 'macro_template_commas': 0, 'unwrapped_fatal_calls': 0,
            }
            new_ut_q = _analyze_cpp_ut_quality(new_text)
            if new_ut_q['unchecked_compare'] > old_ut_q['unchecked_compare']:
                blockers.append({
                    'rule': 'AH1_UNCHECKED_COMPARE_RESULT',
                    'file': active_path,
                    'message': 'Return value of RunCompareData(...) is discarded; check with ASSERT_TRUE/EXPECT_TRUE.',
                })
            if new_ut_q['macro_template_commas'] > old_ut_q['macro_template_commas']:
                blockers.append({
                    'rule': 'AH1_GTEST_MACRO_TEMPLATE_COMMA',
                    'file': active_path,
                    'message': 'Multi-argument template call inside ASSERT/EXPECT_NO_FATAL_FAILURE must be wrapped in extra parentheses ((...)).',
                })
            if new_ut_q['unwrapped_fatal_calls'] > old_ut_q['unwrapped_fatal_calls']:
                blockers.append({
                    'rule': 'AH1_UNWRAPPED_FATAL_HELPER',
                    'file': active_path,
                    'message': (
                        f"Helper containing ASSERT_* ({', '.join(new_ut_q['unwrapped_helpers'])}) called in GTest block "
                        'without ASSERT_NO_FATAL_FAILURE(...); fatal failures will not abort the caller.'
                    ),
                })
            if any(BRITTLE_CMD_EXACT_RE.search(ln) for ln in added_lines):
                warnings.append({
                    'rule': 'TEST_BRITTLE_COMMAND_EXACT_MATCH',
                    'file': active_path,
                    'message': 'Exact full-command string comparison in C++ host test stub may break on minor CLI changes; prefer substring checks.',
                })

        # AH1: CSV multiset row preservation.
        if ext in CSV_EXTS and not allow_csv_deletion and old_text:
            old_rows = _csv_row_multiset(old_text)
            new_rows = _csv_row_multiset(new_text) if status != 'D' else Counter()
            missing = old_rows - new_rows
            if missing:
                blockers.append({
                    'rule': 'AH1_CSV_CASE_DELETED',
                    'file': active_path,
                    'message': f'Existing CSV test rows reduced/deleted ({sum(missing.values())} row(s) removed).',
                })

        if ext in CPP_EXTS and new_path and new_path.startswith(('blas/', 'blasLt/')) and not _is_test_path(new_path):
            prior = old_text if old_path and old_path.startswith(('blas/', 'blasLt/')) and not _is_test_path(old_path) else ''
            perf_blockers, perf_warnings = _performance_diff(prior, new_text, active_path, category)
            blockers.extend(perf_blockers)
            warnings.extend(perf_warnings)

    if not meaningful_non_ws_change:
        blockers.append({
            'rule': 'AH4_WHITESPACE_ONLY',
            'file': '<diff>',
            'message': 'Diff contains only whitespace, blank new files, or trivial formatting changes.',
        })

    # Unified AH5/AH6 checks on PR and Issue texts.
    blockers.extend(scan_public_text(
        pr_text, field_name='pr_body',
        verification_tier=verification_tier,
        has_hardware_evidence=has_hardware_evidence,
        has_perf_evidence=has_perf_evidence,
    ))
    blockers.extend(scan_public_text(
        issue_text, field_name='issue_body',
        verification_tier=verification_tier,
        has_hardware_evidence=has_hardware_evidence,
        has_perf_evidence=has_perf_evidence,
    ))

    changed_files = [e['new_path'] or e['old_path'] for e in inventory]
    return {
        'status': 'blocked' if blockers else 'ok',
        'blockers': blockers,
        'warnings': warnings,
        'inventory': inventory,
        'changed_files': changed_files,
        'lines_added': total_added,
        'lines_deleted': total_removed,
        'total_changed_lines': total_changed,
    }


def detect_sandbox_backend():
    """Detect available OS-level sandbox backend."""
    if sys.platform == 'darwin' and shutil.which('sandbox-exec'):
        return 'macos_seatbelt'
    if sys.platform.startswith('linux') and shutil.which('bwrap'):
        return 'linux_bwrap'
    return 'none'


def _sb_quote(path_str):
    return str(path_str).replace('\\', '\\\\').replace('"', '\\"')


def _build_sandbox_argv(argv, *, checkout_dir, side_root, shim_dir, backend):
    """Wrap command in OS-level filesystem + network confinement when backend is available."""
    side_real = os.path.realpath(str(side_root))
    checkout_real = os.path.realpath(str(checkout_dir))
    shim_real = os.path.realpath(str(shim_dir)) if shim_dir else None

    if backend == 'macos_seatbelt':
        real_home = os.path.realpath(os.path.expanduser('~'))
        read_allows = [side_real]
        if shim_real:
            read_allows.append(shim_real)
        py_exe = os.path.realpath(sys.executable)
        for p in (os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix), os.path.dirname(py_exe)):
            if p.startswith(real_home + os.sep) or p == real_home:
                read_allows.append(p)
        allow_read_lines = '\n'.join(
            f'(allow file-read* (subpath "{_sb_quote(p)}"))' for p in sorted(set(read_allows))
        )
        profile = (
            '(version 1)\n'
            '(allow default)\n'
            '(deny network*)\n'
            '(deny file-write*)\n'
            f'(allow file-write* (subpath "{_sb_quote(side_real)}") (literal "/dev/null"))\n'
            f'(deny file-read* (subpath "{_sb_quote(real_home)}"))\n'
            f'(allow file-read-metadata (literal "{_sb_quote(real_home)}"))\n'
            f'{allow_read_lines}\n'
        )
        return ['sandbox-exec', '-p', profile, *argv]

    if backend == 'linux_bwrap':
        cmd = [
            'bwrap', '--unshare-all', '--die-with-parent',
            '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp',
        ]
        for sys_dir in ('/usr', '/bin', '/lib', '/lib64', '/etc'):
            if os.path.exists(sys_dir):
                cmd.extend(['--ro-bind', sys_dir, sys_dir])
        for prefix in sorted({os.path.realpath(sys.base_prefix), os.path.realpath(sys.prefix)}):
            if prefix not in ('/', '/usr') and not prefix.startswith('/usr/'):
                cmd.extend(['--ro-bind', prefix, prefix])
        if shim_real:
            cmd.extend(['--ro-bind', shim_real, shim_real])
        cmd.extend(['--bind', side_real, side_real, '--chdir', checkout_real, '--', *argv])
        return cmd

    return list(argv)


def _sanitized_exec_env(side_root):
    """Strict minimal allowlisted environment with per-side private HOME and TMPDIR."""
    home_dir = Path(side_root) / 'home'
    tmp_dir = Path(side_root) / 'tmp'
    home_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    py_bin = os.path.dirname(os.path.realpath(sys.executable))
    return {
        'PATH': f'{py_bin}:/usr/bin:/bin:/usr/local/bin',
        'HOME': str(home_dir),
        'TMPDIR': str(tmp_dir),
        'LANG': 'C.UTF-8',
        'LC_ALL': 'C.UTF-8',
        'TZ': 'UTC',
        'PYTHONNOUSERSITE': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
    }


def _read_stream_bounded(stream, limit_bytes):
    chunks = []
    total = 0
    truncated = False
    while True:
        chunk = stream.read(8192)
        if not chunk:
            break
        if total < limit_bytes:
            take = min(len(chunk), limit_bytes - total)
            chunks.append(chunk[:take])
            total += take
            if take < len(chunk):
                truncated = True
        else:
            truncated = True
    return b''.join(chunks), truncated


def _run_confined(argv, *, checkout_dir, side_root, shim_dir, backend, timeout_sec):
    """Execute command with bounded streaming capture and guaranteed process-group cleanup."""
    wrapped = _build_sandbox_argv(argv, checkout_dir=checkout_dir, side_root=side_root, shim_dir=shim_dir, backend=backend)
    env = _sanitized_exec_env(side_root)
    proc = subprocess.Popen(
        wrapped,
        cwd=str(checkout_dir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    out_box = [b'', False]
    err_box = [b'', False]

    def _drain(pipe, box):
        try:
            box[0], box[1] = _read_stream_bounded(pipe, MAX_STREAM_BYTES)
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_box), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_box), daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    try:
        proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        # Kill entire process group so no background child outlives verification.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        t_out.join(timeout=5)
        t_err.join(timeout=5)

    stdout_bytes, out_trunc = out_box
    stderr_bytes, err_trunc = err_box
    exit_code = -9 if timed_out else int(proc.returncode)
    return {
        'exit_code': exit_code,
        'timed_out': timed_out,
        'stdout_bytes': stdout_bytes,
        'stderr_bytes': stderr_bytes,
        'stdout_truncated': out_trunc,
        'stderr_truncated': err_trunc,
    }


def _parse_junit_xml(xml_path):
    if not Path(xml_path).is_file():
        return None
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError:
        return None
    executed, passed, failed, skipped, collection_errors = [], [], [], [], []
    for tc in root.iter('testcase'):
        cls = tc.attrib.get('classname', '')
        name = tc.attrib.get('name', '')
        cid = f'{cls}.{name}' if cls else name
        executed.append(cid)
        if tc.find('failure') is not None:
            failed.append(cid)
        elif tc.find('error') is not None:
            err_el = tc.find('error')
            msg = (err_el.attrib.get('message', '') + ' ' + (err_el.text or ''))
            if re.search(r'(?:collection|ImportError|ModuleNotFoundError|SyntaxError)', msg, re.IGNORECASE):
                collection_errors.append(cid)
            else:
                failed.append(cid)
        elif tc.find('skipped') is not None:
            skipped.append(cid)
        else:
            passed.append(cid)
    return {
        'runner': 'pytest',
        'executed_case_ids': executed,
        'passed_case_ids': passed,
        'failed_case_ids': failed,
        'skipped_case_ids': skipped,
        'collection_error_case_ids': collection_errors,
    }


def _parse_gtest_json(json_path):
    if not Path(json_path).is_file():
        return None
    try:
        data = json.loads(Path(json_path).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return None
    executed, passed, failed, skipped = [], [], [], []
    for suite in data.get('testsuites', []):
        sname = suite.get('name', '')
        for case in suite.get('testsuite', []):
            cid = f"{sname}.{case.get('name', '')}"
            status = case.get('status', '')
            if status == 'NOTRUN' or case.get('result') == 'SKIPPED':
                skipped.append(cid)
                continue
            executed.append(cid)
            if case.get('failures'):
                failed.append(cid)
            else:
                passed.append(cid)
    return {
        'runner': 'gtest',
        'executed_case_ids': executed,
        'passed_case_ids': passed,
        'failed_case_ids': failed,
        'skipped_case_ids': skipped,
        'collection_error_case_ids': [],
    }


def _redact_text(text):
    redacted = text
    for _, pat in SECRET_PATTERNS:
        redacted = pat.sub('[REDACTED]', redacted)
    return redacted


def _execute_structured_run(
    *,
    runner,
    targets,
    checkout_dir,
    side_root,
    shim_dir,
    backend,
    timeout_sec,
):
    """Run a trusted structured test runner or sandboxed custom command and return a validated run record."""
    report_dir = Path(side_root) / 'reports'
    report_dir.mkdir(parents=True, exist_ok=True)
    py_exe = os.path.realpath(sys.executable)

    if runner == 'unittest':
        shim_path = Path(shim_dir) / '_nb_unittest_runner.py'
        report_json = report_dir / 'unittest_report.json'
        argv = [py_exe, '-I', '-B', str(shim_path), str(report_json), str(checkout_dir), *targets]
        raw = _run_confined(argv, checkout_dir=checkout_dir, side_root=side_root, shim_dir=shim_dir, backend=backend, timeout_sec=timeout_sec)
        manifest = json.loads(report_json.read_text(encoding='utf-8')) if report_json.is_file() else None
    elif runner == 'pytest':
        report_xml = report_dir / 'pytest_junit.xml'
        argv = [py_exe, '-m', 'pytest', f'--junitxml={report_xml}', '-q', *targets]
        raw = _run_confined(argv, checkout_dir=checkout_dir, side_root=side_root, shim_dir=shim_dir, backend=backend, timeout_sec=timeout_sec)
        manifest = _parse_junit_xml(report_xml)
    elif runner == 'gtest':
        if not targets:
            raise ValueError('gtest runner requires binary path as first target')
        report_json = report_dir / 'gtest_report.json'
        argv = [targets[0], f'--gtest_output=json:{report_json}', *targets[1:]]
        raw = _run_confined(argv, checkout_dir=checkout_dir, side_root=side_root, shim_dir=shim_dir, backend=backend, timeout_sec=timeout_sec)
        manifest = _parse_gtest_json(report_json)
    elif runner == 'custom':
        if not targets:
            raise ValueError('custom runner requires command arguments')
        argv = list(targets)
        raw = _run_confined(argv, checkout_dir=checkout_dir, side_root=side_root, shim_dir=shim_dir, backend=backend, timeout_sec=timeout_sec)
        manifest = None
    else:
        raise ValueError(f'Unsupported runner: {runner!r}')

    stdout_text = raw['stdout_bytes'].decode('utf-8', 'replace')
    stderr_text = raw['stderr_bytes'].decode('utf-8', 'replace')
    combined_full = stdout_text + '\n' + stderr_text
    infra_hit = bool(
        raw['timed_out']
        or raw['exit_code'] in (126, 127)
        or raw['exit_code'] < 0
        or raw['exit_code'] >= 128
        or INFRA_ERROR_RE.search(combined_full)
    )
    return {
        'runner': runner,
        'targets': [_redact_text(str(t)) for t in targets],
        'exit_code': raw['exit_code'],
        'timed_out': raw['timed_out'],
        'infra_pattern_detected': infra_hit,
        'stdout_sha256': sha256(raw['stdout_bytes']).hexdigest(),
        'stderr_sha256': sha256(raw['stderr_bytes']).hexdigest(),
        'stdout_bytes_len': len(raw['stdout_bytes']),
        'stderr_bytes_len': len(raw['stderr_bytes']),
        'stdout_truncated': raw['stdout_truncated'],
        'stderr_truncated': raw['stderr_truncated'],
        'stdout_excerpt': _redact_text(stdout_text[:EXCERPT_BYTES]),
        'stderr_excerpt': _redact_text(stderr_text[:EXCERPT_BYTES]),
        'manifest': manifest,
    }


def _reclassify_run(run):
    """Independently validate a run record schema and recompute infra_failure without trusting flags."""
    problems = []
    if not isinstance(run, dict):
        return ['run record must be a dict'], True
    runner = run.get('runner')
    if runner not in ALL_RUNNERS:
        problems.append(f'invalid runner {runner!r}')
    exit_code = run.get('exit_code')
    if type(exit_code) is not int:
        problems.append('run.exit_code must be an integer')
        return problems, True
    if type(run.get('timed_out')) is not bool:
        problems.append('run.timed_out must be a boolean')
    for digest_key in ('stdout_sha256', 'stderr_sha256'):
        d = run.get(digest_key)
        if not isinstance(d, str) or not HEX64_RE.fullmatch(d):
            problems.append(f'run.{digest_key} must be a 64-hex SHA-256 digest')
    if not isinstance(run.get('targets'), list) or not all(isinstance(t, str) for t in run['targets']):
        problems.append('run.targets must be a list of strings')

    excerpt_text = f"{run.get('stdout_excerpt', '')}\n{run.get('stderr_excerpt', '')}"
    infra = bool(
        run.get('timed_out') is True
        or exit_code in (126, 127)
        or exit_code < 0
        or exit_code >= 128
        or run.get('infra_pattern_detected') is True
        or INFRA_ERROR_RE.search(excerpt_text)
    )
    if runner in TRUSTED_RUNNERS:
        m = run.get('manifest')
        if not isinstance(m, dict) or m.get('runner') != runner:
            problems.append(f'trusted runner {runner!r} requires a structured execution manifest')
            infra = True
        else:
            for list_key in ('executed_case_ids', 'passed_case_ids', 'failed_case_ids', 'skipped_case_ids', 'collection_error_case_ids'):
                val = m.get(list_key)
                if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                    problems.append(f'manifest.{list_key} must be a list of strings')
            if not problems:
                if not m['collection_error_case_ids'] and not m['skipped_case_ids']:
                    ids = m['executed_case_ids']
                    if (len(ids) != len(set(ids)) or not all(x.strip() for x in ids)
                            or Counter(ids) != Counter(m['passed_case_ids'] + m['failed_case_ids'])):
                        problems.append('Executed cases must have unique IDs and exactly one outcome each')
                if m['collection_error_case_ids']:
                    infra = True
                if not m['executed_case_ids']:
                    infra = True
    return problems, infra


def _evaluate_verdict(
    *,
    category,
    mode,
    verification_tier,
    runner,
    base_run,
    head_run,
    antihack_blockers,
    hardware_evidence,
    isolation,
    overlay_manifest,
    inventory,
    expected_head_sha=None,
    require_sandbox=True,
):
    """Single canonical verdict engine used identically by run_verification() AND verify_receipt()."""
    blockers = list(antihack_blockers)
    red_green_proven = False

    if category not in CATEGORIES:
        blockers.append({'rule': 'INVALID_CATEGORY', 'message': f'Unknown category {category!r}'})
        return 'failed', False, False, blockers

    cat_cfg = CATEGORIES[category]
    if not tier_at_least(verification_tier, cat_cfg['min_tier']):
        blockers.append({
            'rule': 'TIER_BELOW_CATEGORY_MINIMUM',
            'message': f'{category} requires verification tier >= {cat_cfg["min_tier"]}; got {verification_tier}.',
        })

    if cat_cfg['requires_red_green'] and mode != 'red_green':
        blockers.append({
            'rule': 'RED_GREEN_REQUIRED',
            'message': f'{category} requires mode="red_green"; got {mode!r}.',
        })

    if verification_tier == 'npu_real' or cat_cfg['requires_hardware_evidence']:
        hw_errs = validate_hardware_evidence(hardware_evidence, expected_head_sha=expected_head_sha)
        for err in hw_errs:
            blockers.append({'rule': 'HARDWARE_EVIDENCE_INVALID', 'message': err})

    if mode != 'doc_only':
        if not isinstance(isolation, dict) or type(isolation.get('enforced')) is not bool:
            blockers.append({'rule': 'ISOLATION_METADATA_INVALID', 'message': 'Missing isolation record.'})
        elif require_sandbox and (isolation.get('enforced') is not True or isolation.get('network_disabled') is not True
                                  or isolation.get('backend') not in ('linux_bwrap', 'macos_seatbelt')):
            blockers.append({
                'rule': 'VERIFIER_SANDBOX_UNAVAILABLE',
                'message': f'OS sandbox confinement was not enforced (backend={isolation.get("backend")}).',
            })

    for run in (base_run, head_run):
        if isinstance(run, dict) and run.get('runner') != runner:
            blockers.append(dict(rule='MISMATCHED_RUNNER', message='Run record does not match the declared runner.'))

    if mode == 'doc_only':
        if category != 'C8':
            blockers.append({'rule': 'DOC_ONLY_FORBIDDEN', 'message': f'doc_only mode is permitted only for C8, not {category}.'})
    elif mode == 'green_only':
        if runner not in TRUSTED_RUNNERS:
            blockers.append({
                'rule': 'UNTRUSTED_RUNNER',
                'message': f'Runner {runner!r} cannot establish submit-eligible verification; use {TRUSTED_RUNNERS}.',
            })
        h_probs, h_infra = _reclassify_run(head_run)
        for p in h_probs:
            blockers.append({'rule': 'INVALID_HEAD_RUN', 'message': p})
        if h_infra:
            blockers.append({'rule': 'HEAD_INFRA_FAILURE', 'message': 'Head run hit infra/collection/zero-test failure.'})
        elif head_run.get('exit_code') != 0:
            blockers.append({'rule': 'HEAD_TEST_FAILED', 'message': f'Head test failed (exit={head_run.get("exit_code")}).'})
        elif runner in TRUSTED_RUNNERS and isinstance(head_run.get('manifest'), dict):
            hm = head_run['manifest']
            if hm.get('failed_case_ids') or hm.get('skipped_case_ids') or not hm.get('passed_case_ids'):
                blockers.append({'rule': 'HEAD_CASES_NOT_ALL_PASSED', 'message': 'Head run must pass all executed cases with zero skips.'})
    elif mode == 'red_green':
        if runner not in TRUSTED_RUNNERS:
            blockers.append({
                'rule': 'UNTRUSTED_RUNNER_FOR_RED_GREEN',
                'message': f'Red->Green proof requires a trusted structured runner {TRUSTED_RUNNERS}; got {runner!r}.',
            })
        # Every newly added test file in the diff MUST be overlaid onto base.
        added_tests = [
            e['new_path'] for e in inventory
            if e['status'] == 'A' and _is_test_path(e['new_path'])
        ]
        overlaid_paths = set((overlay_manifest or {}).keys())
        missing_overlays = sorted(set(added_tests) - overlaid_paths)
        if missing_overlays:
            blockers.append({
                'rule': 'UNOVERLAID_NEW_TESTS',
                'message': f'Newly added test files must be overlaid onto base: {missing_overlays}.',
            })

        b_probs, b_infra = _reclassify_run(base_run)
        h_probs, h_infra = _reclassify_run(head_run)
        for p in b_probs:
            blockers.append({'rule': 'INVALID_BASE_RUN', 'message': p})
        for p in h_probs:
            blockers.append({'rule': 'INVALID_HEAD_RUN', 'message': p})

        if not b_probs and not h_probs:
            if base_run.get('runner') != head_run.get('runner') or base_run.get('targets') != head_run.get('targets'):
                blockers.append({'rule': 'MISMATCHED_RUN_TARGETS', 'message': 'Base and head must execute identical runner and targets.'})
            if b_infra:
                blockers.append({'rule': 'BASE_INFRA_FAILURE', 'message': 'Base run failed with infra/import/collection/zero-test error, not a regression failure.'})
            elif base_run.get('exit_code') == 0:
                blockers.append({'rule': 'BASE_DID_NOT_FAIL', 'message': 'Base run exited 0; regression was not reproduced.'})
            if h_infra:
                blockers.append({'rule': 'HEAD_INFRA_FAILURE', 'message': 'Head run hit infra/import/collection/zero-test error.'})
            elif head_run.get('exit_code') != 0:
                blockers.append({'rule': 'HEAD_TEST_FAILED', 'message': f'Head run failed (exit={head_run.get("exit_code")}).'})

            if (
                runner in TRUSTED_RUNNERS
                and not b_infra and not h_infra
                and base_run.get('exit_code') != 0 and head_run.get('exit_code') == 0
            ):
                bm = base_run['manifest']
                hm = head_run['manifest']
                b_failed = set(bm['failed_case_ids'])
                h_passed = set(hm['passed_case_ids'])
                if not b_failed:
                    blockers.append({'rule': 'NO_BASE_FAILED_CASES', 'message': 'Base run reported zero failing regression cases.'})
                if bm['skipped_case_ids'] or hm['skipped_case_ids']:
                    blockers.append({'rule': 'SKIPPED_TEST_CASES', 'message': 'Skipped test cases are forbidden in Red->Green verification.'})
                if hm['failed_case_ids']:
                    blockers.append({'rule': 'HEAD_FAILED_CASES', 'message': 'Head run still has failing test cases.'})
                if not b_failed.issubset(h_passed):
                    blockers.append({
                        'rule': 'BASE_FAILURES_NOT_PROVEN_FIXED',
                        'message': f'Not all base failing cases passed on head: missing={sorted(b_failed - h_passed)}.',
                    })
                if not set(bm['executed_case_ids']).issubset(hm['executed_case_ids']):
                    blockers.append({
                        'rule': 'HEAD_EXECUTED_FEWER_CASES',
                        'message': 'Head omitted cases executed on base.',
                    })
                if not blockers:
                    red_green_proven = True
    else:
        blockers.append({'rule': 'INVALID_MODE', 'message': f'Unknown verification mode {mode!r}.'})

    passed = (len(blockers) == 0)
    status = 'passed' if passed else 'failed'
    return status, passed, red_green_proven, blockers


def _overlay_files_from_commit(repo, head_sha, dest_dir, rel_paths):
    """Write exact head_sha blob bytes with exact permissions safely onto base checkout (no symlinks/traversal)."""
    dest = Path(dest_dir).resolve()
    tree = list_tree_entries(repo, head_sha)
    overlay_manifest = {}
    for raw_rel in rel_paths:
        if not raw_rel or raw_rel.startswith('/') or '\\' in raw_rel or '\x00' in raw_rel:
            raise ValueError(f'Unsafe overlay path: {raw_rel!r}')
        norm = posixpath.normpath(raw_rel)
        if norm in ('.', '..') or norm.startswith('../') or norm.startswith('/') or norm.split('/')[0] == '.git':
            raise ValueError(f'Escaping overlay path: {raw_rel!r}')
        if not _is_test_path(norm):
            raise ValueError(f'Only regression test files may be overlaid: {norm!r}')
        if norm not in tree:
            raise ValueError(f'Overlay path not present in head commit {head_sha[:12]}: {norm!r}')
        info = tree[norm]
        if info['type'] != 'blob' or info['mode'] not in ('100644', '100755'):
            raise ValueError(f'Overlay path must be a regular Git blob (not symlink/submodule): {norm!r}')
        data = read_blob(repo, info['oid'])

        target = dest / Path(*norm.split('/'))
        # Verify every parent directory is non-symlink and inside dest.
        cur = dest
        for part in norm.split('/')[:-1]:
            cur = cur / part
            if cur.is_symlink():
                raise ValueError(f'Overlay traverses symlink directory: {cur}')
            cur.mkdir(exist_ok=True)
        if not target.parent.resolve().is_relative_to(dest):
            raise ValueError(f'Overlay target escapes checkout: {norm!r}')
        if target.is_symlink():
            raise ValueError(f'Overlay refuses to overwrite symlink: {norm!r}')
        if target.exists():
            os.unlink(target)
        file_mode = 0o755 if info['mode'] == '100755' else 0o644
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, 'O_NOFOLLOW'):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(target), flags, file_mode)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
        finally:
            pass
        os.chmod(target, file_mode)
        overlay_manifest[norm] = {
            'oid': info['oid'],
            'mode': info['mode'],
            'sha256': sha256(data).hexdigest(),
        }
    return overlay_manifest


def _receipt_core_for_hash(receipt):
    excluded = {'receipt_sha256', 'receipt_hmac_sha256', 'authenticated'}
    return {k: v for k, v in receipt.items() if k not in excluded}


def run_verification(
    repo,
    base_ref,
    head_ref,
    *,
    category='C1',
    mode='red_green',
    verification_tier=None,
    runner='unittest',
    test_targets=None,
    test_files=None,
    timeout_sec=300,
    allow_ci_edit=False,
    allow_csv_deletion=False,
    hardware_evidence=None,
    kernel_report=None,
    perf_evidence=None,
    sandbox_mode='auto',
    verifier_key=None,
    pr_text='',
    issue_text='',
):
    """Run static-before-exec isolated verification and emit an authenticated (when key set) receipt."""
    repo = Path(repo).resolve()
    if category not in CATEGORIES:
        raise ValueError(f'Unknown category: {category!r}')
    if mode not in ('red_green', 'green_only', 'doc_only'):
        raise ValueError(f'Unsupported verification mode: {mode!r}')
    if runner not in ALL_RUNNERS:
        raise ValueError(f'Unsupported runner: {runner!r}')

    tier = verification_tier or CATEGORIES[category]['default_tier']
    if tier not in VERIFICATION_TIERS:
        raise ValueError(f'Unknown verification tier: {tier!r}')

    base_sha = resolve_commit(repo, base_ref)
    head_sha = resolve_commit(repo, head_ref)
    d_sha = diff_sha256(repo, base_sha, head_sha)

    hw_valid = isinstance(hardware_evidence, dict) and not validate_hardware_evidence(
        hardware_evidence, expected_head_sha=head_sha
    )

    evidence_errors = check_evidence(category, kernel_report, perf_evidence, base_sha=base_sha, head_sha=head_sha,
                                     pr_text=pr_text, issue_text=issue_text)

    # 1. STATIC-BEFORE-EXEC: scan authoritative Git blobs BEFORE running any contributor code!
    antihack = scan_antihack_repo(
        repo, base_sha, head_sha,
        category=category,
        mode=mode,
        verification_tier=tier,
        has_hardware_evidence=hw_valid,
        has_perf_evidence=perf_evidence is not None and not evidence_errors,
        allow_ci_edit=allow_ci_edit,
        allow_csv_deletion=allow_csv_deletion,
        pr_text=pr_text,
        issue_text=issue_text,
    )

    detected_backend = detect_sandbox_backend()
    if sandbox_mode in ('strict', 'auto'):
        active_backend = detected_backend
        enforced = active_backend != 'none'
    elif sandbox_mode == 'none':
        active_backend = 'none'
        enforced = False
    else:
        raise ValueError(f'Unknown sandbox_mode: {sandbox_mode!r}')

    isolation = {
        'backend': active_backend,
        'enforced': enforced,
        'network_disabled': enforced,
        'separate_home_tmp': True,
        'process_group_cleanup': True,
        'exact_tree_materialization': True,
    }

    base_run = None
    head_run = None
    overlay_manifest = {}
    targets = list(test_targets or [])
    overlaid_req = list(test_files or [])

    # Only an explicit preview may run without an OS sandbox.
    can_execute = (
        mode != 'doc_only'
        and antihack['status'] == 'ok'
        and not evidence_errors
        and (enforced or sandbox_mode == 'none')
    )

    if can_execute:
        with tempfile.TemporaryDirectory(prefix='ops-pr-shim-') as shim_td:
            shim_dir = Path(shim_td).resolve()
            if runner == 'unittest':
                shim_file = shim_dir / '_nb_unittest_runner.py'
                shim_file.write_text(_UNITTEST_SHIM_SOURCE, encoding='utf-8')
                os.chmod(shim_file, 0o444)

            if mode == 'red_green':
                with tempfile.TemporaryDirectory(prefix='ops-pr-base-') as base_td:
                    base_root = Path(base_td).resolve()
                    base_checkout = base_root / 'checkout'
                    materialize_commit(repo, base_sha, base_checkout)
                    if overlaid_req:
                        overlay_manifest = _overlay_files_from_commit(repo, head_sha, base_checkout, overlaid_req)
                    base_run = _execute_structured_run(
                        runner=runner, targets=targets, checkout_dir=base_checkout,
                        side_root=base_root, shim_dir=shim_dir, backend=active_backend, timeout_sec=timeout_sec,
                    )

            with tempfile.TemporaryDirectory(prefix='ops-pr-head-') as head_td:
                head_root = Path(head_td).resolve()
                head_checkout = head_root / 'checkout'
                materialize_commit(repo, head_sha, head_checkout)
                head_run = _execute_structured_run(
                    runner=runner, targets=targets, checkout_dir=head_checkout,
                    side_root=head_root, shim_dir=shim_dir, backend=active_backend, timeout_sec=timeout_sec,
                )

    status, passed, red_green_proven, blockers = _evaluate_verdict(
        category=category,
        mode=mode,
        verification_tier=tier,
        runner=runner,
        base_run=base_run,
        head_run=head_run,
        antihack_blockers=antihack['blockers'] + evidence_errors,
        hardware_evidence=hardware_evidence if tier == 'npu_real' or CATEGORIES[category]['requires_hardware_evidence'] else None,
        isolation=isolation,
        overlay_manifest=overlay_manifest,
        inventory=antihack['inventory'],
        expected_head_sha=head_sha,
        require_sandbox=(sandbox_mode != 'none'),
    )

    key = verifier_key if verifier_key is not None else os.environ.get('OPS_PR_VERIFIER_KEY')
    receipt = {
        'kind': 'ops-pr-verification-receipt',
        'schema_version': RECEIPT_SCHEMA_VERSION,
        'policy_version': POLICY_VERSION,
        'verified_at_utc': utc_now_iso(),
        'category': category,
        'mode': mode,
        'verification_tier': tier,
        'runner': runner,
        'base_ref': base_ref,
        'head_ref': head_ref,
        'base_sha': base_sha,
        'head_sha': head_sha,
        'diff_sha256': d_sha,
        'changed_files': antihack['changed_files'],
        'lines_added': antihack['lines_added'],
        'lines_deleted': antihack['lines_deleted'],
        'total_changed_lines': antihack['total_changed_lines'],
        'allow_ci_edit': bool(allow_ci_edit),
        'allow_csv_deletion': bool(allow_csv_deletion),
        'overlay_manifest': overlay_manifest,
        'isolation': isolation,
        'hardware_evidence': hardware_evidence,
        'kernel_report': kernel_report if not evidence_errors else None,
        'perf_evidence': perf_evidence if not evidence_errors else None,
        'kernel_report_sha256': canonical_sha256(kernel_report) if kernel_report is not None and not evidence_errors else None,
        'perf_evidence_sha256': canonical_sha256(perf_evidence) if perf_evidence is not None and not evidence_errors else None,
        'perf_statistics': perf_statistics(perf_evidence) if perf_evidence is not None and not evidence_errors else None,
        'submit_eligible': bool(passed and key and (mode == 'doc_only' or isolation['enforced'])),
        'base_run': base_run,
        'head_run': head_run,
        'antihack_warnings': antihack['warnings'],
        'blockers': blockers,
        'red_green_proven': red_green_proven,
        'status': status,
    }
    digest = canonical_sha256(_receipt_core_for_hash(receipt))
    receipt['receipt_sha256'] = digest
    sig = sign_digest(digest, key)
    receipt['receipt_hmac_sha256'] = sig
    receipt['authenticated'] = bool(sig)
    return receipt


def verify_receipt(
    repo,
    receipt,
    *,
    expected_base_sha=None,
    expected_head_sha=None,
    verifier_key=None,
    require_auth=True,
    require_sandbox=True,
):
    """Independently verify receipt authenticity, Git diff bindings, execution evidence, and recomputed verdict."""
    problems = []
    if not isinstance(receipt, dict):
        return {'status': 'invalid', 'problems': ['receipt must be a JSON object'], 'authenticated': False, 'submit_eligible': False}

    if not isinstance(receipt.get('category'), str) or not isinstance(receipt.get('verification_tier'), str):
        return dict(status='invalid', problems=['Invalid verification category or tier'], authenticated=False, submit_eligible=False)

    if (receipt.get('kind') != 'ops-pr-verification-receipt' or type(receipt.get('schema_version')) is not int
            or receipt.get('schema_version') != RECEIPT_SCHEMA_VERSION):
        problems.append(f'receipt must have kind="ops-pr-verification-receipt" and schema_version={RECEIPT_SCHEMA_VERSION}')
    if receipt.get('policy_version') != POLICY_VERSION:
        problems.append(f'receipt policy_version mismatch (expected {POLICY_VERSION})')
    v_ts = _parse_iso_utc(receipt.get('verified_at_utc'))
    if v_ts is None:
        problems.append('receipt.verified_at_utc must be a valid ISO-8601 UTC timestamp')
    elif (v_ts - datetime.now(timezone.utc)).total_seconds() > 300:
        problems.append('receipt.verified_at_utc is in the future')

    # Strict primitive types (prevent string "false" truthiness bugs).
    for bool_key in ('red_green_proven', 'allow_ci_edit', 'allow_csv_deletion', 'authenticated', 'submit_eligible'):
        if type(receipt.get(bool_key)) is not bool:
            problems.append(f'receipt.{bool_key} must be a strict JSON boolean')

    stored_digest = receipt.get('receipt_sha256')
    try:
        computed_digest = canonical_sha256(_receipt_core_for_hash(receipt))
    except (TypeError, ValueError):
        return dict(status='invalid', problems=['Non-canonical receipt JSON'], authenticated=False, submit_eligible=False)
    if not isinstance(stored_digest, str) or stored_digest != computed_digest:
        problems.append('receipt_sha256 does not match canonical receipt body')

    key = verifier_key if verifier_key is not None else os.environ.get('OPS_PR_VERIFIER_KEY')
    hmac_valid = verify_signature(computed_digest, receipt.get('receipt_hmac_sha256'), key, required=True)
    if require_auth and not hmac_valid:
        problems.append('RECEIPT_HMAC_REQUIRED: receipt lacks a valid HMAC signature under OPS_PR_VERIFIER_KEY')

    base_sha = receipt.get('base_sha')
    head_sha = receipt.get('head_sha')
    if not isinstance(base_sha, str) or not isinstance(head_sha, str):
        problems.append('receipt missing base_sha or head_sha')
        return {'status': 'invalid', 'problems': problems, 'authenticated': hmac_valid, 'submit_eligible': False}
    if expected_base_sha and base_sha != expected_base_sha:
        problems.append(f'base_sha mismatch: receipt={base_sha} expected={expected_base_sha}')
    if expected_head_sha and head_sha != expected_head_sha:
        problems.append(f'head_sha mismatch: receipt={head_sha} expected={expected_head_sha}')

    # Re-resolve commits, diff digest, and exact inventory directly from Git.
    try:
        resolved_base = resolve_commit(repo, base_sha)
        resolved_head = resolve_commit(repo, head_sha)
        live_diff_sha = diff_sha256(repo, resolved_base, resolved_head)
        live_inventory = inspect_diff_tree(repo, resolved_base, resolved_head)
        live_head_tree = list_tree_entries(repo, resolved_head)
    except Exception as exc:
        problems.append(f'Git commit/diff resolution failed: {exc}')
        return {'status': 'invalid', 'problems': problems, 'authenticated': hmac_valid, 'submit_eligible': False}

    if base_sha != resolved_base or head_sha != resolved_head:
        problems.append('Receipt commits must be resolved full SHAs')
    if receipt.get('diff_sha256') != live_diff_sha:
        problems.append('diff_sha256 does not match actual Git diff')

    live_files = [e['new_path'] or e['old_path'] for e in live_inventory]
    live_added = sum(e['added_lines'] for e in live_inventory)
    live_deleted = sum(e['removed_lines'] for e in live_inventory)
    if receipt.get('changed_files') != live_files:
        problems.append('receipt.changed_files does not match actual Git diff inventory')
    if receipt.get('lines_added') != live_added or receipt.get('lines_deleted') != live_deleted:
        problems.append('receipt line counts do not match actual Git diff inventory')

    # Verify overlay manifest entries against head_sha tree OIDs.
    overlay_manifest = receipt.get('overlay_manifest')
    if not isinstance(overlay_manifest, dict):
        problems.append('receipt.overlay_manifest must be a dict')
    else:
        for rel, meta in overlay_manifest.items():
            if (not _is_test_path(rel) or rel not in live_head_tree or not isinstance(meta, dict)
                    or live_head_tree[rel]['oid'] != meta.get('oid')
                    or live_head_tree[rel]['mode'] != meta.get('mode')
                    or sha256(read_blob(repo, live_head_tree[rel]['oid'])).hexdigest() != meta.get('sha256')):
                problems.append(f'overlay_manifest entry {rel!r} does not match head_sha blob OID')

    evidence_errors = check_evidence(receipt.get('category', ''), receipt.get('kernel_report'),
                                     receipt.get('perf_evidence'), base_sha=resolved_base, head_sha=resolved_head)
    for field in ('kernel_report', 'perf_evidence'):
        value = receipt.get(field)
        if receipt.get(field + '_sha256') != (canonical_sha256(value) if value is not None else None):
            problems.append(f'{field}_sha256 disagrees with receipt evidence')
    if not evidence_errors and receipt.get('perf_evidence') is not None:
        if receipt.get('perf_statistics') != perf_statistics(receipt['perf_evidence']):
            problems.append('Performance statistics disagree with raw samples')
    if receipt.get('blockers') != [] or receipt.get('status') != 'passed':
        problems.append('Receipt does not record a passing verification with zero blockers')
    if require_auth and (receipt.get('authenticated') is not True or (require_sandbox and receipt.get('submit_eligible') is not True)):
        problems.append('Receipt is not authenticated and eligible for submission')

    # Re-run static anti-hack scan on actual commits.
    tier = receipt.get('verification_tier', '')
    hw = receipt.get('hardware_evidence')
    hw_valid = isinstance(hw, dict) and not validate_hardware_evidence(hw, expected_head_sha=resolved_head)
    live_ah = scan_antihack_repo(
        repo, resolved_base, resolved_head,
        category=receipt.get('category', ''),
        mode=receipt.get('mode', ''),
        verification_tier=tier,
        has_hardware_evidence=hw_valid,
        allow_ci_edit=bool(receipt.get('allow_ci_edit', False)),
        allow_csv_deletion=bool(receipt.get('allow_csv_deletion', False)),
    )

    recomp_status, recomp_passed, recomp_rg, recomp_blockers = _evaluate_verdict(
        category=receipt.get('category', ''),
        mode=receipt.get('mode', ''),
        verification_tier=tier,
        runner=receipt.get('runner', ''),
        base_run=receipt.get('base_run'),
        head_run=receipt.get('head_run'),
        antihack_blockers=live_ah['blockers'] + evidence_errors,
        hardware_evidence=hw,
        isolation=receipt.get('isolation'),
        overlay_manifest=overlay_manifest if isinstance(overlay_manifest, dict) else {},
        inventory=live_inventory,
        expected_head_sha=resolved_head,
        require_sandbox=require_sandbox,
    )

    if receipt.get('status') != recomp_status:
        problems.append(f'receipt.status ({receipt.get("status")}) disagrees with recomputed status ({recomp_status})')
    if receipt.get('red_green_proven') is not recomp_rg:
        problems.append('receipt.red_green_proven disagrees with recomputed proof')
    if not recomp_passed:
        for b in recomp_blockers:
            problems.append(f"{b.get('rule')}: {b.get('message')}")

    if tier == 'npu_real' and not hw_valid:
        for err in validate_hardware_evidence(hw, expected_head_sha=resolved_head):
            problems.append(err)

    is_ok = (len(problems) == 0)
    submit_eligible = bool(is_ok and hmac_valid and (receipt.get('mode') == 'doc_only' or (receipt.get('isolation') or {}).get('enforced') is True))
    return {
        'status': 'ok' if is_ok else 'invalid',
        'problems': problems,
        'red_green_proven': recomp_rg if is_ok else False,
        'authenticated': hmac_valid,
        'submit_eligible': submit_eligible,
        'receipt_sha256': computed_digest,
    }


def _build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    p_run = sub.add_parser('run', help='Run static-first isolated verification and write a receipt.')
    p_run.add_argument('--repo', type=Path, required=True)
    p_run.add_argument('--base', required=True)
    p_run.add_argument('--head', default='HEAD')
    p_run.add_argument('--category', choices=sorted(CATEGORIES), required=True)
    p_run.add_argument('--mode', choices=('red_green', 'green_only', 'doc_only'), default='red_green')
    p_run.add_argument('--tier', choices=VERIFICATION_TIERS, default=None)
    p_run.add_argument('--runner', choices=ALL_RUNNERS, default='unittest')
    p_run.add_argument('--test-target', action='append', default=[], help='Repeatable target argument for runner.')
    p_run.add_argument('--test-cmd', default=None, help='Optional shell-split target arguments (no shell execution).')
    p_run.add_argument('--test-file', action='append', default=[], help='New/modified test file to overlay onto base.')
    p_run.add_argument('--kernel-report', type=Path)
    p_run.add_argument('--perf-evidence', type=Path)
    p_run.add_argument('--pr-text', type=Path)
    p_run.add_argument('--issue-text', type=Path)
    p_run.add_argument('--hardware-evidence', type=Path, default=None)
    p_run.add_argument('--sandbox-mode', choices=('auto', 'strict', 'none'), default='auto')
    p_run.add_argument('--timeout', type=int, default=300)
    p_run.add_argument('--allow-ci-edit', action='store_true')
    p_run.add_argument('--allow-csv-deletion', action='store_true')
    p_run.add_argument('--output', type=Path, required=True)

    p_check = sub.add_parser('verify-receipt', help='Independently verify a receipt JSON against Git commits.')
    p_check.add_argument('--repo', type=Path, required=True)
    p_check.add_argument('--receipt', type=Path, required=True)
    p_check.add_argument('--base', default=None)
    p_check.add_argument('--head', default=None)
    p_check.add_argument('--allow-unsigned-preview', action='store_true')
    p_check.add_argument('--allow-unsandboxed-preview', action='store_true')
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    if args.command == 'run':
        targets = list(args.test_target)
        if args.test_cmd:
            targets.extend(shlex.split(args.test_cmd))
        hw = load_evidence(args.hardware_evidence)
        receipt = run_verification(
            args.repo, args.base, args.head,
            category=args.category,
            mode=args.mode,
            verification_tier=args.tier,
            runner=args.runner,
            test_targets=targets,
            test_files=args.test_file,
            timeout_sec=args.timeout,
            allow_ci_edit=args.allow_ci_edit,
            allow_csv_deletion=args.allow_csv_deletion,
            hardware_evidence=hw,
            kernel_report=load_evidence(args.kernel_report),
            perf_evidence=load_evidence(args.perf_evidence),
            pr_text=args.pr_text.read_text() if args.pr_text else '',
            issue_text=args.issue_text.read_text() if args.issue_text else '',
            sandbox_mode=args.sandbox_mode,
        )
        atomic_write_json(args.output, receipt)
        summary = {
            'status': receipt['status'],
            'red_green_proven': receipt['red_green_proven'],
            'authenticated': receipt['authenticated'],
            'submit_eligible': receipt['submit_eligible'],
            'isolation': receipt['isolation'],
            'receipt_sha256': receipt['receipt_sha256'],
            'blockers_count': len(receipt['blockers']),
            'output': str(args.output),
        }
        print(json.dumps(summary, ensure_ascii=False))
        return 0 if receipt['status'] == 'passed' else 1

    receipt = json.loads(args.receipt.read_text(encoding='utf-8'))
    exp_base = resolve_commit(args.repo, args.base) if args.base else None
    exp_head = resolve_commit(args.repo, args.head) if args.head else None
    result = verify_receipt(
        args.repo, receipt,
        expected_base_sha=exp_base,
        expected_head_sha=exp_head,
        require_auth=not args.allow_unsigned_preview,
        require_sandbox=not args.allow_unsandboxed_preview,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['status'] == 'ok' else 1


if __name__ == '__main__':
    raise SystemExit(main())
