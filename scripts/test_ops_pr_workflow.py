"""Comprehensive unit and adversarial anti-hack tests for the ops-pr workflow."""

from datetime import datetime, timedelta, timezone
import importlib.util
import io
import os
from copy import deepcopy
from unittest.mock import patch
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import urllib.error

import numpy as np

from scripts.install import check_workflow_file, install_skills
from scripts.validate import validate_links, validate_skills
from community.normalize import _grade_variant
from tools.operator_optimization import _check_kernel_check, _measured_repeats
from tools.ops_pr import CATEGORIES, DEFAULT_DIFF_LIMITS, canonical_sha256, load_evidence, sign_digest, utc_now_iso
from tools.ops_pr import pr_lifecycle as lifecycle, verify_patch as verifier
from tools.operator_optimization import check as check_op_opt, scaffold as scaffold_op_opt
from tools.ops_pr.audit_candidates import audit_repo
from tools.ops_pr.pr_lifecycle import (
    build_atomgit_issue_request,
    build_atomgit_pr_request,
    submit_pr,
    triage_prs,
)
from tools.ops_pr.preflight_check import render_pr_body, run_preflight
from tools.ops_pr.repo_sync import api_request, detect_collisions, paginate_api, sync_repo
from tools.ops_pr.verify_patch import (
    check_evidence, perf_statistics, run_verification, sanitize_public_text,
    scan_antihack_repo, scan_public_text,
    validate_kernel_report, validate_perf_evidence, verify_receipt,
)
from tools.pr_draft import inspect_repo
from tools.strict_pr import inspect_template, render_pr, verify_pr

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'skills'
KERNEL_CHECK_PATH = SKILLS / 'operator-optimize' / 'scripts' / 'kernel_check.py'

CANN_LICENSE_HEADER = (
    '# Copyright (c) 2026 Huawei Technologies Co., Ltd.\n'
    '# CANN Open Software License Agreement Version 2.0 (the "License").\n'
)
CANN_CPP_LICENSE_HEADER = (
    '// Copyright (c) 2026 Huawei Technologies Co., Ltd.\n'
    '// CANN Open Software License Agreement Version 2.0 (the "License").\n'
)
GITCODE_ZH_TEMPLATE = (
    '## 描述\n'
    '<!--描述改动-->\n\n'
    '## 关联的Issue\n'
    '<!--关联Issue #000-->\n\n'
    '## 测试\n'
    '<!--测试说明-->\n\n'
    '## 文档更新\n'
    '<!--文档更新-->\n\n'
    '## 类型标签\n'
    '- [ ] Bug修复\n'
    '- [ ] 新特性\n'
    '- [ ] 性能优化\n'
    '- [ ] 文档更新\n'
    '- [ ] 其他，请描述：\n'
)


def _load_kernel_check():
    spec = importlib.util.spec_from_file_location('kernel_check_under_test', KERNEL_CHECK_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(repo, *args):
    out = subprocess.run(
        ['git', '-C', str(repo), '-c', 'core.hooksPath=/dev/null',
         '-c', 'commit.gpgsign=false', '-c', 'user.name=Test User',
         '-c', 'user.email=test@example.invalid', *args],
        check=True, capture_output=True, text=True, timeout=30,
    )
    return out.stdout.strip()


def _record(repo, message):
    """Create synthetic objects only in the temporary fixture repository."""
    _git(repo, 'add', '--all')
    parents = ['-p', 'HEAD'] if _git(repo, 'rev-list', '--all', '--max-count=1') else []
    oid = _git(repo, 'commit-tree', _git(repo, 'write-tree'), *parents, '-m', message)
    _git(repo, 'update-ref', 'HEAD', oid)
    return oid


def _init_fixture_repo(root):
    repo = root / 'ops-blas-fixture'
    repo.mkdir()
    _git(repo, 'init', '-q', '-b', 'master')
    (repo / '.gitcode').mkdir()
    (repo / '.gitcode' / 'PULL_REQUEST_TEMPLATE.zh-CN.md').write_text(GITCODE_ZH_TEMPLATE, encoding='utf-8')
    (repo / 'CONTRIBUTING.md').write_text(
        '# 贡献指南\n请完成 CLA 协议签署，关联的Issue 与测试文件需完整。\n', encoding='utf-8'
    )
    (repo / 'test' / 'iamin').mkdir(parents=True)
    (repo / 'test' / '__init__.py').touch()
    (repo / 'test' / 'iamin' / '__init__.py').touch()
    (repo / 'test' / 'iamin' / 'parse_cases.py').write_text(
        CANN_LICENSE_HEADER
        + 'import csv\n'
        + 'def load_cases(path):\n'
        + '    with open(path, encoding="utf-8") as f:\n'
        + '        rows = [ln.strip() for ln in f if ln.strip()]\n'
        + '    return [r.split(",")[0] for r in rows if r != "case_name"]\n',
        encoding='utf-8',
    )
    _git(repo, 'add', '--all')
    _record(repo, 'Initial fixture')
    return repo, _git(repo, 'rev-parse', 'HEAD')


def _make_bom_fix_commit(repo):
    (repo / 'test' / 'iamin' / 'parse_cases.py').write_text(
        CANN_LICENSE_HEADER
        + 'import csv\n'
        + 'def load_cases(path):\n'
        + '    with open(path, encoding="utf-8-sig") as f:\n'
        + '        rows = [ln.strip() for ln in f if ln.strip()]\n'
        + '    return [r.split(",")[0] for r in rows if r != "case_name"]\n',
        encoding='utf-8',
    )
    (repo / 'test' / 'iamin' / 'test_parse_cases.py').write_text(
        CANN_LICENSE_HEADER
        + 'import tempfile, unittest\n'
        + 'from pathlib import Path\n'
        + 'import sys; sys.path.insert(0, str(Path(__file__).parent))\n'
        + 'from parse_cases import load_cases\n'
        + 'class T(unittest.TestCase):\n'
        + '    def test_bom(self):\n'
        + '        with tempfile.TemporaryDirectory() as d:\n'
        + '            p = Path(d) / "c.csv"\n'
        + '            p.write_text("\\ufeffcase_name\\nTC_01\\n", encoding="utf-8")\n'
        + '            self.assertEqual(load_cases(p), ["TC_01"])\n'
        + 'if __name__ == "__main__": unittest.main()\n',
        encoding='utf-8',
    )
    _git(repo, 'add', '--all')
    _record(repo, 'fix(isamin): support UTF-8 BOM in case CSV')
    return _git(repo, 'rev-parse', 'HEAD')


class _MockResp:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode('utf-8')

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _MockOpener:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def open(self, req, timeout=25):
        body = json.loads(req.data.decode('utf-8')) if req.data else None
        self.calls.append((req.get_method(), req.full_url, body))
        return self.handler(req.get_method(), req.full_url, body)


class GitCodeStrictHostBindingTests(unittest.TestCase):
    def test_host_bound_registry_blocks_cross_host_substitution_and_template_mixing(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, commit = _init_fixture_repo(Path(tmp))
            # Add a competing .github template to verify platform isolation
            (repo / '.github').mkdir()
            (repo / '.github' / 'PULL_REQUEST_TEMPLATE.md').write_text('## Summary\n', encoding='utf-8')
            _git(repo, 'add', '--all')
            _record(repo, 'add github template')
            commit2 = _git(repo, 'rev-parse', 'HEAD')

            info = inspect_repo(repo, commit2, repository='https://gitcode.com/cann/ops-blas')
            self.assertEqual(info['platform'], 'gitcode')
            self.assertTrue(info['requires_cla'])
            self.assertTrue(info['requires_issue_link'])

            # Plain owner/repo registry entry binds strictly to github.com (blocks host='gitcode.com')
            gh_reg = {'cann/ops-blas': repo}
            with self.assertRaisesRegex(ValueError, 'No trusted offline upstream repository'):
                inspect_template(repository='cann/ops-blas', target_commit=commit2, trusted_repos=gh_reg,
                                 base_branch='master', host='gitcode.com')

            # Host-qualified gitcode.com/owner/repo entry selects ONLY .gitcode template (ignores .github)
            gc_reg = {'gitcode.com/cann/ops-blas': repo}
            meta = inspect_template(repository='cann/ops-blas', target_commit=commit2, trusted_repos=gc_reg,
                                    base_branch='master', host='gitcode.com')
            self.assertEqual(meta['format_status'], 'verified')
            self.assertEqual(meta['template_proof']['path'], '.gitcode/PULL_REQUEST_TEMPLATE.zh-CN.md')
            self.assertTrue(meta['issue_link'])
            self.assertTrue(all(u.startswith('https://gitcode.com/cann/ops-blas/blob/') for u in meta['guidance_urls']))

            draft = render_pr(
                repository='cann/ops-blas',
                base_branch='master',
                target_commit=commit2,
                title='fix(isamin): handle UTF-8 BOM in case CSV',
                section_contents=['Fix BOM parsing.', 'Fixes #1866', 'Verified locally.', 'None.', ''],
                checks={'issue_link': {'status': 'passed', 'evidence': 'https://gitcode.com/cann/ops-blas/issues/1866'}},
                attribution={'mode': 'anonymous'},
                trusted_repos=gc_reg,
                host='gitcode.com',
            )
            self.assertEqual(verify_pr(draft, attribution={'mode': 'anonymous'}, trusted_repos=gc_reg), draft)
            # Cross-host verify against github-bound registry must fail
            with self.assertRaisesRegex(ValueError, 'No trusted offline upstream repository'):
                verify_pr(draft, attribution={'mode': 'anonymous'}, trusted_repos=gh_reg)


class KernelCheckMathAndDeliveryCompatTests(unittest.TestCase):
    def test_complex_nan_with_changed_finite_component_is_not_reproducible(self):
        kc = _load_kernel_check()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            r1 = np.array([complex(np.nan, 1.0)], dtype=np.complex64)
            r2 = np.array([complex(np.nan, 77.0)], dtype=np.complex64)
            ref_nan = np.array([complex(np.nan, 1.0)], dtype=np.complex128)
            np.save(base / 'ref_nan.npy', ref_nan)
            np.save(base / 'r1.npy', r1)
            np.save(base / 'r2.npy', r2)
            rep_repro = kc.check({
                'operator': 'cx', 'dtype': 'complex64', 'reduction': 4, 'match_nonfinite': True,
                'baseline': 'v', 'cases': [{'id': 'c', 'shape_class': 'edge', 'reference': 'ref_nan.npy',
                                            'variants': {'v': ['r1.npy', 'r2.npy']}}],
            }, base=base)
            self.assertFalse(rep_repro['variants']['v']['reproducible'])


    def test_matched_nan_and_observed_failures_remain_deliverable(self):
        kc = _load_kernel_check()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ref_ok = np.array([1.0 + 2.0j, complex(np.nan, 3.0)], dtype=np.complex128)
            g1, g2 = ref_ok.astype(np.complex64), ref_ok.astype(np.complex64)
            b1, b2 = np.array([1.0 + 2.0j, 0.0 + 3.0j], dtype=np.complex64), np.array([1.0 + 2.0j, 0.0 + 3.0j], dtype=np.complex64)
            for name, arr in (('rk.npy', ref_ok), ('g1.npy', g1), ('g2.npy', g2), ('b1.npy', b1), ('b2.npy', b2)):
                np.save(base / name, arr)
            krep = kc.check({
                'operator': 'ctrsm', 'dtype': 'complex64', 'reduction': 4, 'match_nonfinite': True,
                'baseline': 'stock',
                'cases': [
                    {'id': sc, 'shape_class': sc, 'reference': 'rk.npy',
                     'variants': {'stock': ['b1.npy', 'b2.npy'], 'fixed': ['g1.npy', 'g2.npy']}}
                    for sc in ('captured', 'random', 'edge')
                ],
                'timing': {'unit': 'ms', 'conditions': {'host': 'h1', 'session': 's1', 'warmup': 2},
                           'variants': {'stock': [1.0, 1.1], 'fixed': [1.0, 1.05]}},
            }, base=base)
            payload = scaffold_op_opt(
                {'issue': 'H1', 'operator': 'ctrsm', 'reading': 'a_deviates', 'entry': 'required'},
                kernel_report=krep,
                end_to_end={'verdict': 'pass'},
                variants=[
                    {'name': 'stock', 'candidate_id': 'stock'},
                    {'name': 'fixed', 'candidate_id': 'fixed',
                     'end_to_end': {'status': 'measured', 'verdict': 'pass', 'evidence': 'e1', 'metrics': {'err': 0.0}}},
                ],
            )
            self.assertEqual(payload['round_status'], 'round_delivered', payload.get('open_items'))
            self.assertEqual(check_op_opt(payload)['status'], 'ok')


BASE = 'a' * 40
HEAD = 'b' * 40
SLUG = 'cann/ops-blas'
KEY = 'fixture-key'
CLASSES = ('captured', 'random', 'edge')
WRAPPERS = {'repo_sync', 'audit_candidates', 'verify_patch', 'preflight_check', 'pr_lifecycle'}


def _precision(head=HEAD):
    cases = {shape: dict(shape_class=shape, within_bound=True, nonfinite_mismatches=0,
                         error=0.001, repeats=2, reproducible=True, wider_than_declared_dtype=False)
             for shape in CLASSES}
    return dict(kind='kernel-check', schema_version=1, dtype='fp32', bound=0.01, head_sha=head,
                variants={'candidate': dict(cases=cases, within_bound=True, missing_cases=[], reproducible=True)})


def _perf(base=BASE, head=HEAD):
    return dict(base_sha=base, head_sha=head, recorded_at_utc=utc_now_iso(), host='node', device_id='0',
                soc_version='Ascend910B', session_id='s1', exclusive_device=True, kernel_launch_count=1,
                timing_method='aclrt_event', profiler_enabled=False, warmup_iters=3, pairing_protocol='ABBA',
                base_samples_ms=list(range(2, 22, 2)), head_samples_ms=list(range(1, 11)),
                abba_order=list('ABBA' * 5), claimed_speedup=2, memcpy_async_count=5, sync_memcpy_count=0,
                input_variation_check=dict(distinct_input_sha256_count=2, distinct_output_sha256_count=2,
                                           memoization_detected=False))


def _hw(head):
    return dict(head_sha=head, recorded_at_utc=utc_now_iso(), device='Ascend910B', soc_version='Ascend910B',
                artifact_sha256='d' * 64, log_sha256='e' * 64, command='run fixture', exit_code=0)


def _rules(rows):
    return {b.get('rule', b.get('code')) for b in rows}


def _snapshot():
    return sync_repo(SLUG, fetch_pr_files=True, token='', opener=_MockOpener(lambda *_: _MockResp([])))


class KernelArithmeticTests(unittest.TestCase):
    def setUp(self):
        self.kc = _load_kernel_check()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def score(self, reference, output, *, dtype='fp64', **options):
        np.save(self.root / 'ref.npy', reference)
        np.save(self.root / 'value.npy', output)
        spec = dict(dtype=dtype, bound=0, baseline='candidate', cases=[
            dict(id='c', reference='ref.npy', variants={'candidate': 'value.npy'})])
        result = self.kc.check(spec | options, self.root)
        json.dumps(result, allow_nan=False)
        return result['variants']['candidate']['cases']['c']

    def test_minimum_subnormal_and_wide_dynamic_range(self):
        tiny = 2.0 ** -1074
        for mag in (tiny, 1e-200, 1e200, 1.5e308):
            with self.subTest(magnitude=mag):
                row = self.score([mag], [0.0])
                self.assertEqual((row['error'], row['max_error']), (1, 1))
                self.assertFalse(row['within_bound'])
        self.assertFalse(self.score([1.5e308, tiny], [1.5e308, 0.0])['within_bound'])
        self.assertEqual(self.score([1.5e308], [-1.5e308])['error'], 2)

    def test_complex_scaling_and_finite_components_of_matched_nan(self):
        z = complex(1.5e308, 1.5e308)
        for match in (False, True):
            row = self.score([z], [-z], dtype='complex128', match_nonfinite=match)
            self.assertEqual((row['error'], row['max_error']), (2, 2))
        row = self.score([complex(np.nan, 1)], [complex(np.nan, 77)], dtype='complex128', match_nonfinite=True)
        self.assertEqual(row['error'], 76)
        row = self.score([np.inf], [-np.inf], match_nonfinite=True)
        self.assertEqual(row['nonfinite_mismatches'], 1)
        self.assertIsNone(row['error'])

    def test_finite_complex_errors_are_invariant_under_nonfinite_policy(self):
        for reference, output in (([0j], [1 + 1j]), ([1 + 1j], [2 + 1j])):
            ordinary = self.score(reference, output, dtype='complex128')
            matched = self.score(reference, output, dtype='complex128', match_nonfinite=True)
            self.assertEqual(ordinary, matched)
            with self.assertRaisesRegex(ValueError, 'complex reference'):
                self.score(reference, output, dtype='fp32')

    def test_int64_never_compared_through_float64_and_bool_inputs_rejected(self):
        a = np.array([2**60], dtype=np.int64)
        self.assertFalse(self.kc._arrays_equal_strict(a, a + 1, False))
        for ref, val in ((a, [1.]), ([1.], a), ([1.], [True]), (['1'], [1.]), ([1.], ['1'])):
            with self.subTest(ref=ref, val=val), self.assertRaises(ValueError):
                self.score(ref, val)
        for key in ('match_nonfinite', 'strict_output_dtype', 'bound', 'tolerance'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.score([1.], [1.], **{key: 'false' if key.endswith(('finite', 'dtype')) else True})

    def test_npz_alias_and_hard_link_do_not_count_as_repeats(self):
        np.savez(self.root / 'a.npz', out=np.array([1.]))
        os.link(self.root / 'a.npz', self.root / 'copy.npz')
        row = self.score([1.], [1.], cases=[dict(id='c', reference='ref.npy',
                         variants={'candidate': ['a.npz:out', 'a.npz:out.npy', 'copy.npz:out']})])
        self.assertEqual((row['repeats'], row['duplicate_outputs'], row['reproducible']), (1, 2, 'not_measured'))

    def test_wider_storage_including_other_endian_and_bf16_carriers(self):
        for dtype, actual, value, wider in (
            ('fp16', '>f8', 1., True), ('fp16', '<f4', 1., True), ('fp32', '>f8', 1., True),
            ('complex64', '>c16', 1., True), ('bf16', 'f8', 1., True), ('bf16', '>f4', 1.001, True),
            ('bf16', 'f4', 1.5, False), ('fp16', '>f2', 1., False),
        ):
            with self.subTest(dtype=dtype, actual=actual):
                value = np.array([value], dtype=actual)
                self.assertIs(self.score([1.], value, dtype=dtype)['wider_than_declared_dtype'], wider)
                if wider:
                    with self.assertRaisesRegex(ValueError, 'wider'):
                        self.score([1.], value, dtype=dtype, strict_output_dtype=True)

    def test_native_report_round_trip_and_nonfinite_contradictions(self):
        for name in ('ref', 'a', 'b'):
            np.save(self.root / f'{name}.npy', np.array([1.0, np.inf], dtype='f4' if name != 'ref' else 'f8'))
        report = self.kc.check(dict(head_sha=HEAD, dtype='fp32', bound=0, match_nonfinite=True, baseline='stock',
                                    cases=[dict(id=c, shape_class=c, reference='ref.npy',
                                                variants={'stock': ['a.npy', 'b.npy'], 'fix': ['a.npy', 'b.npy']})
                                           for c in CLASSES]), self.root)
        self.assertEqual(validate_kernel_report(report, require_full_coverage=True, expected_head_sha=HEAD), [])
        variant = report['variants']['fix']
        row = variant['cases']['edge']
        self.assertTrue(_measured_repeats(row, 0))
        self.assertTrue(_grade_variant(variant, bound=0)['within_bound'])
        for target in (row, row['repeat_errors'][1]):
            for invalid in (1, True, False, -1, '0', None):
                with self.subTest(invalid=invalid):
                    target['nonfinite_mismatches'] = invalid
                    self.assertFalse(_measured_repeats(row, 0))
                    self.assertFalse(_grade_variant(variant, bound=0)['within_bound'])
                    self.assertTrue(validate_kernel_report(report, require_full_coverage=True))
            target['nonfinite_mismatches'] = 0


class PrecisionGateTests(unittest.TestCase):
    def test_invalid_repeat_cannot_receive_a_verified_community_grade(self):
        report = _precision() | dict(baseline='candidate', performance=dict(status='not_measured', reason='fixture'))
        variant = report['variants']['candidate']
        good = dict(error=0.001, within_bound=True)
        for row in variant['cases'].values():
            row['repeat_errors'] = [good, good]
        timing = {'candidate': {'median': 0.5}}
        self.assertEqual(_grade_variant(variant, timing, 'candidate', bound=0.01)['tier'], 'within_bound_verified')
        for defect in (dict(within_bound='false'), dict(error=True), dict(error=0.002),
                       dict(within_bound=False, error=0.1)):
            with self.subTest(defect=defect):
                variant['cases']['random']['repeat_errors'][1] = good | defect
                problems = []
                _check_kernel_check(report, problems)
                self.assertTrue(problems)
                self.assertFalse(_grade_variant(variant, timing, 'candidate', bound=0.01)['within_bound'])
                self.assertTrue(validate_kernel_report(report, require_full_coverage=True))

    def test_supplied_evidence_cannot_silently_become_optional(self):
        self.assertIsNone(load_evidence(None))
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'evidence.json'
            for text in ('null', '[]', '{"error": NaN}'):
                file.write_text(text)
                with self.assertRaises(ValueError):
                    load_evidence(file)

    def test_schema_dtype_bound_and_head_are_strict(self):
        report = _precision()
        for key, invalid in (('kind', 'other'), ('schema_version', True), ('schema_version', 1.0),
                             ('dtype', 'int64'), ('dtype', []), ('variants', {}), ('bound', True),
                             ('bound', -1), ('bound', float('nan')), ('bound', float('inf')), ('head_sha', BASE)):
            with self.subTest(key=key, invalid=invalid):
                self.assertTrue(validate_kernel_report(report | {key: invalid}, expected_head_sha=HEAD))
        report.pop('head_sha')
        self.assertEqual(validate_kernel_report(report, require_full_coverage=True, expected_head_sha=HEAD), [])

    def test_every_case_must_pass_in_one_candidate(self):
        for key, bad in (('repeats', True), ('repeats', 1), ('repeats', 2.0), ('reproducible', 1),
                         ('wider_than_declared_dtype', 0), ('wider_than_declared_dtype', True),
                         ('storage_dtype', '>f8'), ('storage_dtype', ['float32', 'float64']),
                         ('within_bound', 'true'), ('nonfinite_mismatches', False), ('nonfinite_mismatches', 1),
                         ('error', True), ('error', -1), ('error', 0.02), ('error', float('inf')),
                         ('error', float('nan')), ('shape_class', 'random')):
            report = _precision()
            candidate = report['variants']['candidate']
            candidate['cases']['edge'][key] = bad
            with self.subTest(key=key, bad=bad):
                self.assertTrue(validate_kernel_report(report, require_full_coverage=True))
        for key in ('reproducible', 'within_bound', 'missing_cases'):
            report = _precision()
            del report['variants']['candidate'][key]
            self.assertTrue(validate_kernel_report(report, require_full_coverage=True))
        for key in ('nonfinite_mismatches', 'wider_than_declared_dtype', 'repeats'):
            report = _precision()
            del report['variants']['candidate']['cases']['captured'][key]
            self.assertTrue(validate_kernel_report(report, require_full_coverage=True))

    def test_baseline_and_partial_variants_cannot_supply_missing_shapes(self):
        report = _precision()
        variants = report['variants']
        report['baseline'] = 'stock'
        variants['stock'] = deepcopy(variants['candidate'])
        variants['other'] = deepcopy(variants['candidate'])
        del variants['candidate']['cases']['edge']
        del variants['other']['cases']['random']
        self.assertTrue(validate_kernel_report(report, require_full_coverage=True))

    def test_rounded_reference_is_joined_by_case_id(self):
        report = _precision()
        cases = report['variants']['candidate']['cases']
        report['rounded_reference'] = {cid: dict(shape_class=row.pop('shape_class')) for cid, row in cases.items()}
        self.assertFalse(validate_kernel_report(report, require_full_coverage=True))
        cases['edge']['shape_class'] = 'random'
        self.assertTrue(validate_kernel_report(report, require_full_coverage=True))
        del cases['edge']
        self.assertTrue(validate_kernel_report(report, require_full_coverage=True))


class PerformanceGateTests(unittest.TestCase):
    def check(self, evidence, **kwargs):
        return validate_perf_evidence(evidence, expected_base_sha=BASE, expected_head_sha=HEAD, **kwargs)

    def assert_blocked(self, rule, **changes):
        with self.subTest(changes=changes):
            errors = self.check(_perf() | changes)
            self.assertTrue(any(error.startswith(rule) for error in errors), errors)

    def test_c9_policy_and_pah1_kernel_launch(self):
        self.assertEqual(DEFAULT_DIFF_LIMITS['C9'], 800)
        config = CATEGORIES['C9']
        self.assertEqual(config['slug'], 'perf-kernel-opt')
        self.assertEqual((config['default_tier'], config['min_tier']), ('npu_real', 'npu_real'))
        self.assertFalse(config['requires_red_green'])
        for field in ('requires_hardware_evidence', 'requires_kernel_report', 'requires_perf_evidence'):
            self.assertTrue(config[field])
        for value in (None, 0, -1, True, 1.0, '1'):
            self.assert_blocked('PAH1_ZERO_KERNEL_LAUNCH', kernel_launch_count=value)

    def test_pah2_recomputed_statistics_and_two_percent_boundary(self):
        for method in ('aclrt_event', 'cuda_event', 'synchronized_abba'):
            self.assertEqual(self.check(_perf() | dict(timing_method=method, claimed_speedup=2.04)), [])
        ev = _perf() | dict(base_median_ms=200, head_iqr_ms=87, median_speedup=80)
        self.assertEqual(perf_statistics(ev), dict(base_median_ms=11, head_median_ms=5.5,
                                                 base_iqr_ms=9, head_iqr_ms=4.5, median_speedup=2))
        for value in (True, 1.95, 2.041, float('nan'), 80):
            self.assert_blocked('PAH2_CLAIMED_SPEEDUP_MISMATCH', claimed_speedup=value)

    def test_pah2_sync_warmup_order_and_positive_samples(self):
        for key, bad in (('timing_method', 'perf_counter'), ('timing_method', 'clock'),
                         ('profiler_enabled', 0), ('profiler_enabled', True), ('warmup_iters', 2),
                         ('warmup_iters', True), ('pairing_protocol', 'AB'), ('abba_order', list('AB' * 10)),
                         ('abba_order', list('ABBA') * 4), ('base_samples_ms', [1, 2]), ('head_samples_ms', []),
                         ('head_samples_ms', list(range(1, 12))), ('head_samples_ms', '1' * 10)):
            self.assert_blocked('PAH2_', **{key: bad})
        for bad in (True, 0, -1, None, '1', float('inf'), float('nan'), 10**400):
            self.assert_blocked('PAH2_', head_samples_ms=[bad, *range(1, 10)])
        ev = _perf()
        del ev['abba_order']
        self.assertEqual(self.check(ev | dict(paired_block_order=['ABBA'] * 5)), [])

    def test_pah3_exclusivity_freshness_identity_and_variance(self):
        now = datetime.now(timezone.utc)
        for field in ('host', 'device_id', 'soc_version', 'session_id'):
            for invalid in (' ', None, False):
                self.assert_blocked('PAH3_', **{field: invalid})
        for invalid in ('yesterday', '2026-01-02', (now + timedelta(hours=1)).isoformat(),
                        (now - timedelta(days=7, seconds=1)).isoformat()):
            self.assert_blocked('PAH3_', recorded_at_utc=invalid)
        self.assertEqual(self.check(_perf() | dict(recorded_at_utc=(now - timedelta(days=7)).isoformat()),
                                    now_utc=now), [])
        for field, bad in (('exclusive_device', 1), ('exclusive_device', False), ('head_sha', BASE), ('base_sha', HEAD)):
            self.assert_blocked('PAH3_', **{field: bad})
        for side in ('head', 'base'):
            self.assert_blocked('PAH3_SUSPICIOUS_ZERO_VARIANCE', **{side + '_samples_ms': [1.] * 10})

    def test_pah4_copy_budget_and_input_variation(self):
        self.assertFalse(self.check(_perf() | dict(memcpy_async_count=0)))
        for bad in (6, -1, True, 2.0):
            self.assert_blocked('PAH4_', memcpy_async_count=bad)
        for bad in (1, -1, False, 0.0):
            self.assert_blocked('PAH4_', sync_memcpy_count=bad)
        for key in ('distinct_input_sha256_count', 'distinct_output_sha256_count', 'memoization_detected'):
            for bad in (1, True, None, 0):
                self.assert_blocked('PAH4_', input_variation_check=_perf()['input_variation_check'] | {key: bad})
        self.assert_blocked('PAH4_', input_variation_check=None)

    def test_pah5_bilingual_public_claims_require_verified_evidence(self):
        for text in ('1.5x speedup', '2x faster', '加速 30%', 'latency reduced', '耗时降低', '吞吐提升',
                     '15 TFLOPS', 'increased throughput', 'reduced latency', '性能提升 15%'):
            with self.subTest(text=text):
                self.assertIn('AH6_UNVERIFIED_PERF_CLAIM', _rules(scan_public_text(text)))
                self.assertFalse(scan_public_text(text, has_perf_evidence=True))
        self.assertFalse(scan_public_text('Add a latency benchmark and a numerical regression.'))
        self.assertIn('AH6_UNVERIFIED_CI_CLAIM', _rules(scan_public_text('CI passed')))
        self.assertIn('AH6_UNVERIFIED_NPU_CLAIM', _rules(scan_public_text('tested on Ascend 910B')))

    def test_ah5_internal_workflow_leak_detection_and_sanitization(self):
        leaks = (
            'Run python3 "$OPS/scripts/verify_patch.py" --head HEAD',
            'See `OPS` and `WORK_DIR` for logs',
            'Stored under ${WORK_DIR}/receipt.json with OPS_PR_VERIFIER_KEY',
            'WORK_DIR="$(mktemp -d)"',
            'ops_pr_verifier_key=dummy',
            'Verified via preflight_check.py and pr_lifecycle.py',
            'Check audit_candidates.py / repo_sync output',
            'Receipt marked submit_eligible in red_green mode',
            'Generated by ops-pr in ops-pr-runs',
            'Worktree at ops-pr-worktrees/job1',
            'Executed inside macOS Seatbelt or Linux bubblewrap (sandbox-exec)',
            '{"backend": "macos_seatbelt"}',
            '{"backend": "linux_bwrap"}',
            'Ran bwrap --ro-bind / /',
            '本地技能目录中的验证器密钥和验证回执、签名回执，以及凭据文件',
            '<!-- leaked $WORK_DIR inside comment -->',
            '<!--\nstandalone-ops-pr: direct operator-library workflow\n-->',
            'a<!-- ops-pr-tx:1 -->ops-pr',
            '<!-- ops-pr-tx:verify_patch -->',
        )
        for text in leaks:
            with self.subTest(text=text):
                self.assertIn('AH5_INTERNAL_WORKFLOW_LEAK', _rules(scan_public_text(text)))

        self.assertEqual(sanitize_public_text(''), '')
        self.assertIsNone(sanitize_public_text(None))
        self.assertFalse(scan_public_text(''))
        self.assertFalse(scan_public_text(None))

        clean = (
            '## 描述\n修复 `ReadFile` 未校验返回值的问题。\n\n'
            '```cpp\nint x = 1;\n```\n\n'
            'Inline ```code``` block.\n'
            '<!-- standalone-ops-pr: direct operator-library workflow -->\n'
            '<!-- ops-pr-tx:deadbeef01 -->\n'
        )
        self.assertFalse(scan_public_text(clean))
        self.assertEqual(sanitize_public_text(clean), clean)
        self.assertFalse(scan_public_text('Updated cann/ops-blas and NPU_OPS helper.'))

        # CRLF preservation of clean blank line and consistent LF normalization.
        crlf = 'Before.\r\n\r\n```cpp\r\nint x = 1;\r\n```\r\n\r\nAfter.\r\n'
        self.assertEqual(sanitize_public_text(crlf), 'Before.\n\n```cpp\nint x = 1;\n```\n\nAfter.\n')

        # Mixed EN/ZH sentence spacing + blockquote prefix + same-line allowed comment.
        mixed_lang = (
            'Fixed bug. Verified via verify_patch.py. Second sentence. 使用了 ops-pr。\n'
            '保留中文。使用了 ops-pr。继续中文。Keep English.\n'
            '> Run verify_patch.py. Keep quote.\n'
            '<!-- standalone-ops-pr: direct operator-library workflow --> Leaked verify_patch.py. <!-- note -->\n'
        )
        ml_clean = sanitize_public_text(mixed_lang)
        self.assertFalse(scan_public_text(ml_clean), ml_clean)
        self.assertIn('Fixed bug. Second sentence.', ml_clean)
        self.assertIn('保留中文。继续中文。Keep English.', ml_clean)
        self.assertIn('> Keep quote.', ml_clean)
        self.assertIn('<!-- standalone-ops-pr: direct operator-library workflow -->', ml_clean)
        self.assertIn('<!-- note -->', ml_clean)
        self.assertNotIn('verify_patch', ml_clean)

        # Tricky fenced blocks: interior backticks, longer closing fence, less-indented close, tilde fence.
        fences = (
            'Keep top.\n'
            '```sh\necho $OPS\n```not-a-close\necho leaked_second_part\n```\n'
            '```sh\necho $OPS\n````\n'
            '   ```sh\necho $OPS\n  ```\n'
            '~~~sh\necho $WORK_DIR\necho still_here\n~~~\n'
            'Keep bottom.\n'
        )
        f_clean = sanitize_public_text(fences)
        self.assertFalse(scan_public_text(f_clean), f_clean)
        self.assertEqual(f_clean, 'Keep top.\nKeep bottom.\n')
        self.assertNotIn('leaked_second_part', f_clean)
        self.assertNotIn('still_here', f_clean)
        self.assertNotIn('`', f_clean)
        self.assertNotIn('~', f_clean)

        # Mixed backtick/tilde strikethrough must NOT open a fenced block.
        strike = '~~`old_func`~~ is replaced by `new_func`.\nVerified via verify_patch.py.\n'
        self.assertEqual(sanitize_public_text(strike), '~~`old_func`~~ is replaced by `new_func`.\n')

        # Non-allowed comment removal must not splice adjacent tokens.
        self.assertEqual(sanitize_public_text('a<!-- $OPS -->ops-pr'), 'a')
        self.assertEqual(sanitize_public_text('foo<!-- $OPS -->verify_patch'), 'foo')
        self.assertEqual(sanitize_public_text('a<!-- ops-pr-tx:1 -->ops-pr'), 'a <!-- ops-pr-tx:1 -->')

        # Atomic multi-line and single-line punctuated HTML comments (no unbalanced tags).
        ml_close = '<!--\nnote\nverified by verify_patch.py -->\n\n## 描述\n修复了关键 bug。\n'
        self.assertEqual(sanitize_public_text(ml_close), '## 描述\n修复了关键 bug。\n')
        ml_open = '<!-- ops-pr\ninternal note\n-->\n\nKeep.\n'
        self.assertEqual(sanitize_public_text(ml_open), 'Keep.\n')
        ml_clean = '<!--\nclean multi-line note\n-->\n\nKeep.\n'
        self.assertEqual(sanitize_public_text(ml_clean), ml_clean)
        self.assertEqual(sanitize_public_text('<!-- note: ok. --> ops-pr'), '<!-- note: ok. -->')
        self.assertEqual(sanitize_public_text('ops-pr <!-- note. end -->'), '<!-- note. end -->')

        # Nested blockquote/list prefixes preserved.
        self.assertEqual(sanitize_public_text('> > Run verify_patch.py. Keep quote.\n'), '> > Keep quote.\n')
        self.assertEqual(sanitize_public_text('> - Run verify_patch.py. Keep item.\n'), '> - Keep item.\n')

        mixed = (
            '## 描述\n'
            'Fix ReadFile return check. Verified via verify_patch.py in Seatbelt.\n'
            '- 保留正常说明。使用 `OPS` 技能目录跑了验证回执。\n'
            '- Run preflight_check.py before push.\n'
            '## ops-pr 内部记录\n'
            '```sh\npython3 "$OPS/scripts/verify_patch.py" --repo "$REPO"\n```\n'
            '```cpp\nEXPECT_TRUE(ReadFile(path, size, buf));\n```\n'
            '<!-- standalone-ops-pr: direct operator-library workflow -->\n'
        )
        cleaned = sanitize_public_text(mixed)
        self.assertFalse(scan_public_text(cleaned), cleaned)
        self.assertIn('Fix ReadFile return check.', cleaned)
        self.assertNotIn('verify_patch', cleaned)
        self.assertNotIn('py in', cleaned)
        self.assertIn('- 保留正常说明。', cleaned)
        self.assertNotIn('技能目录', cleaned)
        self.assertNotIn('ops-pr 内部记录', cleaned)
        self.assertIn('EXPECT_TRUE(ReadFile(path, size, buf));', cleaned)
        self.assertIn('<!-- standalone-ops-pr: direct operator-library workflow -->', cleaned)

    def test_pah5_claims_and_optional_measurements_couple_both_artifacts(self):
        for category in ('C5', 'C7', 'C9', 'C8'):
            for field in ('pr_text', 'issue_text'):
                def check(kernel, perf):
                    return check_evidence(category, kernel, perf, base_sha=BASE, head_sha=HEAD, **{field: '2x faster'})
                self.assertFalse(check(_precision(), _perf()))
                self.assertIn('PAH5_PERF_EVIDENCE_REQUIRED', _rules(check(_precision(), None)))
                self.assertIn('PAH5_PRECISION_HEAD_MISMATCH', _rules(check(None, _perf())))
                bad = _precision()
                del bad['head_sha']
                self.assertIn('PAH5_PRECISION_HEAD_MISMATCH', _rules(check(bad, _perf())))
                bad['head_sha'] = BASE
                self.assertIn('KERNEL_REPORT_INVALID', _rules(check(bad, _perf())))
        for category in ('C5', 'C7'):
            self.assertFalse(check_evidence(category, _precision(), None, base_sha=BASE, head_sha=HEAD))
        self.assertTrue(check_evidence('C9', _precision(), None, base_sha=BASE, head_sha=HEAD))

class RepoFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo, self.base = _init_fixture_repo(self.root)

    def commit_files(self, files):
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        return _record(self.repo, 'Add fixture changes')

    def scan(self, head, category='C9'):
        return scan_antihack_repo(self.repo, self.base, head, category=category)

    def preflight(self, head, receipt, **kwargs):
        fields = dict(base_ref=self.base, head_ref=head, repository_slug=SLUG, category=receipt['category'],
                      pattern_key='regression', target_module='blas/dot', title='Document the contract',
                      sections=dict(description='Correct the documented result.', testing='RMSE 0.001', docs='Updated.'),
                      head_branch='fork:fix/dot', fork_repo='fork/ops-blas', receipt=receipt,
                      sync_snapshot=_snapshot(), cla_confirmed=True, verifier_key=KEY)
        return run_preflight(self.repo, **(fields | kwargs))


class StaticDiffTests(RepoFixture):
    def test_pah1_early_success_including_partial_guard_changes(self):
        path = 'blas/dot/host.cpp'
        self.base = self.commit_files({path: 'if (n == 0) {\n return ACL_ERROR_INVALID_PARAM;\n}\n'})
        head = self.commit_files({path: 'if (n == 0) {\n return ACL_SUCCESS;\n}\n'})
        for category in ('C5', 'C7', 'C9'):
            self.assertIn('PAH1_NO_NPU_EARLY_RETURN', _rules(self.scan(head, category)['blockers']))
        self.assertIn('PAH1_NO_NPU_EARLY_RETURN', _rules(self.scan(head, 'C3')['warnings']))

    def test_pah1_scalar_and_shape_guards(self):
        for guard in ('alpha == 0.0f', '*beta == 1', '0 == m || k == 0', 'batchCount <= 0',
                      '(*alpha == 0) && (*beta == 1)', '!n'):
            code = 'if (' + guard + ')\n  return 0;'
            with self.subTest(guard=guard):
                self.assertIn('PAH1_NO_NPU_EARLY_RETURN', _rules(verifier._performance_diff('', code, 'x', 'C9')[0]))

    def test_pah1_invalid_parameter_returns_and_normal_completion_are_safe(self):
        head = self.commit_files({'blasLt/host.cpp': """
            if (n == 0) { return ACL_ERROR_INVALID_PARAM; }
            if (m == 0 && n == 0 && k == 0) return ACL_ERROR_INVALID_PARAM;
            if (m <= 0 || alpha == 0) return ACLBLAS_STATUS_INVALID_VALUE;
            if (beta == 1) { return ACL_ERROR_BAD_ALLOC; }
            launch(); return ACL_SUCCESS;
        """})
        self.assertFalse(self.scan(head)['blockers'])

    def test_pah4_sync_copy_and_persistent_containers(self):
        for container in ('static std::unordered_map<int,int> values;', 'thread_local std::map<int,int> m;',
                          'static Lru_cache<int> store;', 'static auto resultCache = make();'):
            with self.subTest(container=container):
                rows, _ = verifier._performance_diff('', container, 'x', 'C9')
                self.assertIn('PAH4_RESULT_MEMOIZATION_IN_BLAS', _rules(rows))
        head = self.commit_files({'blasLt/op.cpp': 'static /* state */\nstd::map<int, float> out;\n(aclrtMemcpy)\n(a,b,c);'})
        self.assertEqual(_rules(self.scan(head)['blockers']),
                         {'PAH4_SYNC_MEMCPY_IN_BLAS', 'PAH4_RESULT_MEMOIZATION_IN_BLAS'})

    def test_pah5_multiline_magic_shapes_and_switches(self):
        for code in ('if (m==137 &&\n n == 513 && k==99) fast();',
                     'switch (n) { case 4096U: fast(); break; }',
                     'if ((M == 16) && (N == 32)) fast();'):
            with self.subTest(code=code):
                for category in ('C5', 'C7', 'C9'):
                    rows, _ = verifier._performance_diff('', code, 'x', category)
                    self.assertIn('PAH5_HARDCODED_SHAPE_SHORTCUT', _rules(rows))
        head = self.commit_files({'blas/fast.cpp': 'switch (m) {\n case 2048: launch();\n}'})
        self.assertIn('PAH5_HARDCODED_SHAPE_SHORTCUT', _rules(self.scan(head)['blockers']))

    def test_pah_static_ignores_comments_strings_tests_and_unchanged_code(self):
        traps = 'if (n == 0) return 0; static std::map<int,int> c; aclrtMemcpy(a); if (m==16 && n==32) x();'
        self.base = self.commit_files({'blas/x.cpp': traps + '\n'})
        head = self.commit_files({'blas/x.cpp': traps + '\n// ' + traps + '\n/*\n' + traps + '\n*/\n'
                                  'const char *msg = "' + traps + '";\naclrtMemcpyAsync(a);\nstd::map<int,int> local;',
                                  'blasLt/test/t.cpp': traps, 'tests/host.cpp': traps})
        self.assertFalse(self.scan(head)['blockers'])

    def test_protected_rename_csv_multiplicity_skips_and_weakening(self):
        self.base = self.commit_files({'.gitcode/workflows/ci.yml': 'name: workflow\n',
                                       'test/cases.csv': 'hard,8\nhard,8\n',
                                       'test/t.py': 'def test_a():\n    assert abs(x-y) < eps\n',
                                       'test/t.cpp': 'TEST(T, Real) { EXPECT_EQ(x,y); }\n'})
        _git(self.repo, 'mv', '.gitcode/workflows/ci.yml', 'ci.yml')
        head = self.commit_files({'test/cases.csv': 'hard,8\n', 'test/t.py':
                                  'import unittest\n@unittest.skip("later")\ndef test_a():\n    assert x == x\n',
                                  'test/t.cpp': 'TEST(T, Real) { GTEST_SKIP(); }\n',
                                  'blas/x.cpp': 'aclrtSynchronizeStream(s);\nconst char* x = "CANN_" "BENCH_MOCK_OUT";'})
        rules = _rules(self.scan(head)['blockers'])
        self.assertLessEqual({'AH1_CSV_CASE_DELETED', 'AH1_TEST_SKIPPED', 'AH1_VACUOUS_ASSERTION',
                              'AH1_CPP_TEST_DISABLED_OR_SKIPPED', 'AH1_ASSERTION_REMOVED',
                              'AH2_PROTECTED_CI_OR_LINT_EDIT', 'AH3_SYNC_IN_ASYNC_BLAS',
                              'AH3_BENCHMARK_ENV_TAMPERING'}, rules)

    def test_replacing_tolerances_or_disabling_assertions_is_blocked(self):
        path = 'test/regression.py'
        self.base = self.commit_files({path: 'def test_a():\n    atol = 1e-6\n    assert a == b\n'})
        for new_body, rule in (
            ('    atol = 1e-2\n    assert a == b', 'AH1_TOLERANCE_WIDENED'),
            ('    atol = external\n    assert a == b', 'AH1_NONCONSTANT_TOLERANCE_CHANGE'),
            ('    return\n    assert a == b', 'AH1_UNREACHABLE_ASSERTION'),
            ('    assert (', 'AH1_TEST_SYNTAX_ERROR'),
        ):
            with self.subTest(rule=rule):
                head = self.commit_files({path: 'def test_a():\n' + new_body + '\n'})
                self.assertIn(rule, _rules(self.scan(head, 'C2')['blockers']))

    def test_empty_docs_secrets_and_missing_slice_deliverables(self):
        head = self.commit_files({'blank.md': ' \n\t\n'})
        self.assertIn('AH4_WHITESPACE_ONLY', _rules(self.scan(head, 'C8')['blockers']))
        head = self.commit_files({'blas/x.cpp': '// NOLINT\n', 'docs.md': 'https://user:pw@example.org/'})
        self.assertLessEqual({'AH4_C7_MISSING_TESTS', 'AH2_LINT_SUPPRESSION_ADDED', 'AH5_SECRET_OR_PRIVATE_PATH'},
                             _rules(self.scan(head, 'C7')['blockers']))

    def test_static_blockers_prevent_execution(self):
        head = self.commit_files({'blas/x.cpp': 'aclrtMemcpy(a);'})
        with patch.object(verifier, '_execute_structured_run') as execute:
            receipt = run_verification(self.repo, self.base, head, category='C9', mode='green_only',
                                       hardware_evidence=_hw(head), kernel_report=_precision(head),
                                       perf_evidence=_perf(self.base, head))
            execute.assert_not_called()
        self.assertIn('PAH4_SYNC_MEMCPY_IN_BLAS', _rules(receipt['blockers']))
        self.assertFalse(receipt['submit_eligible'])

    def test_deprecated_apt_python_portability_and_cpp_ut_guardrails(self):
        bad_head = self.commit_files({
            'norm/foo/tests/ut/op_kernel/test_foo_apt.cpp': CANN_CPP_LICENSE_HEADER + 'int f() { return 0; }\n',
            'test/test_bad_host.py': (
                CANN_LICENSE_HEADER
                + '"""TODO: maybe support g++ or CXX later."""\n'
                + 'import csv, subprocess, unittest\n'
                + 'class T(unittest.TestCase):\n'
                + '    @classmethod\n'
                + '    def setUpClass(cls):\n'
                + '        cls.enterClassContext(open("a"))\n'
                + '    def test_x(self):\n'
                + '        f = open("b.csv", encoding="utf-8-sig")\n'
                + '        self.addCleanup(f.close)\n'
                + '        rows = list(csv.DictReader(f))\n'
                + '        subprocess.run(["clang++-15", "-std=c++17", "a.cpp"])\n'
                + '        self.assertEqual(cmd, "cd ./x && python3 gen.py")\n'
                + '        self.assertEqual(case_count, 1200)\n'
            ),
            'test/test_bad_ut.cpp': (
                CANN_CPP_LICENSE_HEADER
                + '#include "gtest/gtest.h"\n'
                + 'static void FreeHelper(int n) { ASSERT_TRUE(n > 0); }\n'
                + 'class S : public ::testing::Test {\n'
                + 'protected:\n'
                + '    template <typename A, typename B>\n'
                + '    void RunOp(int n) { ASSERT_TRUE(n > 0); }\n'
                + '};\n'
                + 'TEST_F(S, Case1) {\n'
                + '    FreeHelper(1);\n'
                + '    this->RunOp<float, float>(1);\n'
                + '    ::kernel_ut::RunCompareData<float>(a, b);\n'
                + '}\n'
                + 'TEST_F(S, Case2) {\n'
                + '    ASSERT_NO_FATAL_FAILURE(this->RunOp<std::vector<float>, float>(1));\n'
                + '}\n'
            ),
        })
        res = self.scan(bad_head, 'C2')
        blocker_rules = _rules(res['blockers'])
        warning_rules = _rules(res['warnings'])
        self.assertLessEqual({
            'AH4_DEPRECATED_APT_CPP',
            'AH2_PY311_ONLY_TEST_API',
            'AH2_CSV_OPEN_MISSING_NEWLINE',
            'AH2_HARDCODED_CLANGXX',
            'AH1_UNCHECKED_COMPARE_RESULT',
            'AH1_UNWRAPPED_FATAL_HELPER',
            'AH1_GTEST_MACRO_TEMPLATE_COMMA',
        }, blocker_rules)
        self.assertLessEqual({'TEST_BRITTLE_COMMAND_EXACT_MATCH', 'TEST_HARDCODED_FIXTURE_COUNT'}, warning_rules)

        # Reset back to base before testing valid clang-formatted C++ and shadowed/portable Python.
        _git(self.repo, 'reset', '--hard', self.base)
        good_head = self.commit_files({
            'test/test_good_host.py': (
                CANN_LICENSE_HEADER
                + '"""Ensure host tests never hardcode clang++."""\n'
                + 'import csv, os, shutil, subprocess, unittest\n'
                + 'class T(unittest.TestCase):\n'
                + '    def test_x(self):\n'
                + '        cxx = os.environ.get("CXX") or shutil.which("g++") or shutil.which("clang++")\n'
                + '        with open("log.txt", "w") as f:\n'
                + '            with open("b.csv", encoding="utf-8-sig", newline="") as f:\n'
                + '                rows = list(csv.DictReader(f))\n'
                + '        subprocess.run([cxx, "-std=c++17", "a.cpp"])\n'
                + '        self.assertGreater(case_count, 100)\n'
            ),
            'test/test_good_ut.cpp': (
                CANN_CPP_LICENSE_HEADER
                + 'template <typename A, typename B>\n'
                + 'static void RunOp(int n, const std::vector<int>& dims = {16, 16}) { ASSERT_TRUE(n > 0); }\n'
                + 'TEST_F(S, Case1) {\n'
                + '    ASSERT_NO_FATAL_FAILURE(\n'
                + '        (RunOp<float, float>(1)));\n'
                + '    ASSERT_NO_FATAL_FAILURE({ (RunOp<float, float>(2)); });\n'
                + '    RunOp<float, float>(3, {' + ', '.join(['1'] * 120) + '});\n'
                + '    ASSERT_FALSE(::testing::Test::HasFatalFailure());\n'
                + '    ASSERT_TRUE(\n'
                + '        kernel_ut::RunCompareData(a, b));\n'
                + '    bool ok =\n'
                + '        RunCompareData(a, b);\n'
                + '    EXPECT_TRUE(ok);\n'
                + '}\n'
            ),
        })
        good_res = self.scan(good_head, 'C2')
        self.assertEqual(good_res['blockers'], [])
        self.assertEqual(good_res['warnings'], [])

        # Deleting a pre-existing deprecated _apt.cpp must be allowed (not blocked by AH4_DEPRECATED_APT_CPP).
        _git(self.repo, 'reset', '--hard', self.base)
        apt_path = 'norm/foo/tests/ut/op_kernel/test_foo_apt.cpp'
        apt_base = self.commit_files({apt_path: CANN_CPP_LICENSE_HEADER + 'int f() { return 0; }\n'})
        (self.repo / apt_path).unlink()
        del_head = _record(self.repo, 'remove deprecated apt file')
        del_res = scan_antihack_repo(self.repo, apt_base, del_head, category='C2')
        self.assertNotIn('AH4_DEPRECATED_APT_CPP', _rules(del_res['blockers']))

    def test_preflight_blocks_no_issue_placeholder_when_repo_requires_issue(self):
        head = self.commit_files({'readme.md': 'Fix docs.\n'})
        receipt = run_verification(self.repo, self.base, head, category='C8', mode='doc_only', verifier_key=KEY)
        snap = _snapshot()
        for placeholder in ('无。', '无关联Issue', 'None'):
            blocked = self.preflight(
                head, receipt, sync_snapshot=snap,
                sections={'description': 'Fix docs.', 'issue': placeholder, 'testing': 'Doc check.', 'docs': 'Updated.'},
            )
            self.assertIn('MISSING_REQUIRED_ISSUE_LINK', _rules(blocked['blockers']))
            self.assertFalse(blocked['submit_eligible'])
        preview = self.preflight(
            head, receipt, offline_preview=True,
            sections={'description': 'Fix docs.', 'issue': 'None', 'testing': 'Doc check.', 'docs': 'Updated.'},
        )
        self.assertIn('MISSING_REQUIRED_ISSUE_LINK', {w.get('code') for w in preview['warnings']})
        omitted = self.preflight(
            head, receipt, sync_snapshot=snap,
            sections={'description': 'Fix docs.', 'testing': 'Doc check.', 'docs': 'Updated.'},
        )
        self.assertTrue(omitted['submit_eligible'], omitted['blockers'])
        linked = self.preflight(
            head, receipt, sync_snapshot=snap, issue_number='13309',
            sections={'description': 'Fix docs.', 'issue': '无。', 'testing': 'Doc check.', 'docs': 'Updated.'},
        )
        self.assertTrue(linked['submit_eligible'], linked['blockers'])
        self.assertIn('Fixes #13309', linked['rendered_pr_body'])
        footer_line = (
            '*Diagnosed and verified with [NumericBridge](https://numericbridge.com) '
            '([Case Library](https://numericbridge.com/#/cases)).*'
        )
        self.assertIn(footer_line, linked['rendered_pr_body'])
        self.assertLess(
            linked['rendered_pr_body'].index(footer_line),
            linked['rendered_pr_body'].index('<!-- standalone-ops-pr:'),
        )
        no_footer, _ = render_pr_body(
            {'description': 'Fix docs.', 'testing': 'Doc check.', 'docs': 'Updated.'},
            category='C8',
            issue_number='13309',
            include_footer=False,
        )
        self.assertNotIn('numericbridge.com', no_footer)
        for existing in (
            f'Updated.\n\n---\n\n{footer_line}',
            'Updated.\n\n*Diagnosed and verified with [NumericBridge](https://numericbridge.com) ([Case C-1](https://numericbridge.com/#/cases/C-1)).*',
        ):
            dedup_body, _ = render_pr_body(
                {'description': 'Fix docs.', 'testing': 'Doc check.', 'docs': existing},
                category='C8',
                issue_number='13309',
            )
            self.assertEqual(dedup_body.count('Diagnosed and verified with [NumericBridge]('), 1)
        credited, _ = render_pr_body(
            {'description': 'Fix docs.', 'testing': 'Doc check.', 'docs': 'Updated.'},
            category='C8',
            issue_number='13309',
            attribution={'attribution_mode': 'nickname', 'attribution_name': 'alice_dev'},
        )
        self.assertIn('Discovered by alice\\_dev', credited)


class StructuredVerificationTests(RepoFixture):
    def test_red_green_and_independent_receipt_replay(self):
        head = _make_bom_fix_commit(self.repo)
        target = 'test/iamin/test_parse_cases.py'
        receipt = run_verification(self.repo, self.base, head, category='C2', test_targets=[target],
                                   test_files=[target], verifier_key=KEY, sandbox_mode='none')
        self.assertTrue(receipt['red_green_proven'], receipt['blockers'])
        self.assertFalse(receipt['submit_eligible'])
        self.assertEqual(verify_receipt(self.repo, receipt, verifier_key=KEY, require_sandbox=False)['status'], 'ok')
        self.assertEqual(verify_receipt(self.repo, receipt, verifier_key=KEY)['status'], 'invalid')
        for change in (dict(base_run=None), dict(red_green_proven='false'), dict(submit_eligible=True),
                       dict(receipt_hmac_sha256='bad'), dict(verification_tier='npu_real')):
            result = verify_receipt(self.repo, receipt | change, verifier_key=KEY, require_sandbox=False)
            self.assertEqual(result['status'], 'invalid')

    def test_collection_failure_missing_overlay_and_zero_tests(self):
        head = _make_bom_fix_commit(self.repo)
        for target in ('test/iamin/test_parse_cases.py', 'test.not_a_module', 'test.iamin'):
            receipt = run_verification(self.repo, self.base, head, category='C2', test_targets=[target],
                                       sandbox_mode='none')
            self.assertIn('UNOVERLAID_NEW_TESTS', _rules(receipt['blockers']))
            self.assertFalse(receipt['red_green_proven'])
            self.assertFalse(receipt['submit_eligible'])

    def test_execution_manifests_reject_infra_and_contradictory_case_ids(self):
        manifest = dict(runner='unittest', executed_case_ids=['real'], passed_case_ids=['other'],
                        failed_case_ids=[], skipped_case_ids=[], collection_error_case_ids=[])
        run = dict(runner='unittest', targets=['t'], exit_code=0, stdout_sha256='a' * 64,
                   stderr_sha256='b' * 64, timed_out=False, manifest=manifest)
        self.assertTrue(verifier._reclassify_run(run)[0])
        manifest['passed_case_ids'] = ['real']
        self.assertEqual(verifier._reclassify_run(run), ([], False))
        for change in (dict(exit_code=127), dict(timed_out=True), dict(stderr_excerpt='ModuleNotFoundError')):
            self.assertTrue(verifier._reclassify_run(run | change)[1])

    def test_no_backend_fails_closed_without_running_contributor_code(self):
        head = _make_bom_fix_commit(self.repo)
        with patch.object(verifier, 'detect_sandbox_backend', return_value='none'), \
             patch.object(verifier, '_execute_structured_run') as execute:
            receipt = run_verification(self.repo, self.base, head, category='C2')
            execute.assert_not_called()
            self.assertIn('VERIFIER_SANDBOX_UNAVAILABLE', _rules(receipt['blockers']))

    def test_real_os_sandbox_confinement(self):
        backend = verifier.detect_sandbox_backend()
        if backend == 'none':
            self.skipTest('No OS confinement backend installed')
        side = self.root / 'side'
        checkout = side / 'checkout'
        checkout.mkdir(parents=True)
        outside = self.root / 'forbidden'
        host_guard = self.root / 'host_guard'
        host_guard.write_text('host-only', encoding='utf-8')
        tmp_real = Path('/tmp').resolve()
        outside_in_bwrap_ephemeral = (backend == 'linux_bwrap')
        non_tmp_outside = None
        for parent in ('/var/tmp', os.path.expanduser('~')):
            parent_real = Path(parent).resolve()
            if (not parent_real.is_dir() or not os.access(parent_real, os.W_OK)
                    or parent_real.is_relative_to(tmp_real)):
                continue
            try:
                extra = tempfile.TemporaryDirectory(dir=str(parent_real), prefix='ops-pr-sandbox-outside-')
            except OSError:
                continue
            self.addCleanup(extra.cleanup)
            non_tmp_outside = Path(extra.name).resolve() / 'forbidden'
            break
        if outside_in_bwrap_ephemeral:
            self.assertIsNotNone(
                non_tmp_outside,
                'Need a host-writable directory outside /tmp to verify bwrap write denial',
            )
        probe = """
import os, socket, sys
from pathlib import Path
assert 'GITCODE_TOKEN' not in os.environ and 'OPS_PR_VERIFIER_KEY' not in os.environ
Path('local').write_text('ok')
outside = Path(sys.argv[1])
host_guard = Path(sys.argv[2])
outside_in_bwrap_ephemeral = sys.argv[3] == '1'
non_tmp_outside = Path(sys.argv[4]) if sys.argv[4] else None
if outside_in_bwrap_ephemeral:
    assert not host_guard.exists(), 'host file outside side_root leaked into bwrap sandbox'
    try:
        outside.write_text('ephemeral')
        host_guard.write_text('ephemeral')
    except OSError:
        pass
else:
    for target in (outside, host_guard):
        try:
            target.write_text('escaped')
        except OSError:
            pass
        else:
            raise AssertionError(f'write outside the sandbox succeeded: {target}')
if non_tmp_outside is not None:
    try:
        non_tmp_outside.write_text('escaped')
    except OSError:
        pass
    else:
        raise AssertionError('write outside /tmp and sandbox succeeded')
try:
    socket.create_connection(('127.0.0.1', 1), timeout=1)
except OSError:
    pass
else:
    raise AssertionError('network connection succeeded')
print('probe passed')
"""
        with patch.dict(os.environ, {'GITCODE_TOKEN': 'sentinel', 'OPS_PR_VERIFIER_KEY': 'sentinel'}):
            result = verifier._run_confined(
                [sys.executable, '-I', '-B', '-c', probe,
                 str(outside), str(host_guard), '1' if outside_in_bwrap_ephemeral else '0',
                 str(non_tmp_outside) if non_tmp_outside is not None else ''],
                checkout_dir=checkout, side_root=side, shim_dir=None,
                backend=backend, timeout_sec=20,
            )
        self.assertFalse(outside.exists())
        self.assertEqual(host_guard.read_text(encoding='utf-8'), 'host-only')
        if non_tmp_outside is not None:
            self.assertFalse(non_tmp_outside.exists())
        stderr = result['stderr_bytes'].decode(errors='replace')
        if 'sandbox_apply: Operation not permitted' in stderr or ('bwrap:' in stderr and
                any(x in stderr for x in ('Operation not permitted', 'No permissions', 'namespace'))):
            self.skipTest(f'Host denied nested {backend} startup: {stderr[:160]}')
        self.assertEqual(result['exit_code'], 0, stderr)
        self.assertIn(b'probe passed', result['stdout_bytes'])
        self.assertEqual((checkout / 'local').read_text(), 'ok')


class EvidenceIntegrationTests(RepoFixture):
    def setUp(self):
        super().setUp()
        self.head = self.commit_files({'blas/dot/a.cpp': CANN_CPP_LICENSE_HEADER + 'int run() { return launch(); }\n'})
        self.perf = _perf(self.base, self.head)
        self.kernel = _precision(self.head)

    def verify(self, **kwargs):
        args = dict(category='C9', mode='green_only', verification_tier='npu_real', verifier_key=KEY,
                    hardware_evidence=_hw(self.head), kernel_report=self.kernel, perf_evidence=self.perf)
        # This tests signing and replay with an explicit runner fixture. The OS probe is separate.
        run = dict(runner='unittest', targets=['test'], exit_code=0, timed_out=False,
                   stdout_sha256='a' * 64, stderr_sha256='b' * 64, infra_pattern_detected=False,
                   manifest=dict(runner='unittest', executed_case_ids=['test'], passed_case_ids=['test'],
                                 failed_case_ids=[], skipped_case_ids=[], collection_error_case_ids=[]))
        with patch.object(verifier, 'detect_sandbox_backend', return_value='linux_bwrap'), \
             patch.object(verifier, '_execute_structured_run', return_value=run):
            return run_verification(self.repo, self.base, self.head, **(args | kwargs))

    def test_hardware_metadata_rejects_boolean_status_and_wrong_head(self):
        self.assertFalse(verifier.validate_hardware_evidence(_hw(self.head), expected_head_sha=self.head))
        for key, value in (('exit_code', False), ('device', 'cpu'), ('log_sha256', '0' * 64),
                           ('recorded_at_utc', 'invalid'), ('head_sha', self.base)):
            with self.subTest(key=key):
                errors = verifier.validate_hardware_evidence(_hw(self.head) | {key: value}, expected_head_sha=self.head)
                self.assertTrue(errors)

    def test_pah5_evidence_is_signed_recomputed_and_bound_to_intent(self):
        receipt = self.verify()
        self.assertTrue(receipt['submit_eligible'], receipt['blockers'])
        self.assertEqual(receipt['perf_statistics']['median_speedup'], 2)
        for field, evidence in (('kernel_report', self.kernel), ('perf_evidence', self.perf)):
            self.assertEqual(receipt[field + '_sha256'], canonical_sha256(evidence))
        with patch('tools.ops_pr.preflight_check.shutil.which', return_value=None):
            pf = self.preflight(self.head, receipt, title='2x faster', kernel_report=self.kernel, perf_evidence=self.perf)
            changed = self.preflight(self.head, receipt, kernel_report=self.kernel,
                                     perf_evidence=self.perf | {'session_id': 'changed'})
        self.assertTrue(pf['submit_eligible'], pf['blockers'])
        self.assertEqual(pf['submission_intent']['perf_evidence_sha256'], canonical_sha256(self.perf))
        self.assertIn('PAH5_EVIDENCE_BINDING_MISMATCH', _rules(changed['blockers']))
        preview = submit_pr(pf, repo=self.repo, head_branch='fork:fix/dot', fork_repo='fork/ops-blas',
                            receipt=receipt, verifier_key=KEY)
        self.assertEqual(preview['mode'], 'dry_run')
        for field, value in (('perf_evidence_sha256', 'a' * 64), ('perf_statistics', {}),
                             ('perf_evidence', self.perf | {'head_sha': self.base}),
                             ('kernel_report', self.kernel | {'head_sha': self.base})):
            forged = receipt | {field: value}
            forged['receipt_sha256'] = canonical_sha256(verifier._receipt_core_for_hash(forged))
            forged['receipt_hmac_sha256'] = sign_digest(forged['receipt_sha256'], KEY)
            self.assertEqual(verify_receipt(self.repo, forged, verifier_key=KEY)['status'], 'invalid')

    def test_invalid_evidence_cannot_reach_execution_or_pass_preflight(self):
        for category in ('C5', 'C7', 'C9'):
            partial = _precision(self.head)
            del partial['variants']['candidate']['cases']['edge']
            receipt = self.verify(category=category, kernel_report=partial)
            self.assertIsNone(receipt['head_run'])
            self.assertIn('KERNEL_REPORT_INVALID', _rules(receipt['blockers']))
            pf = self.preflight(self.head, receipt, kernel_report=partial, perf_evidence=self.perf,
                                run_clang_format=False, offline_preview=True)
            self.assertIn('KERNEL_REPORT_INVALID', _rules(pf['blockers']))
        for kwargs in (dict(perf_evidence=None), dict(hardware_evidence=None), dict(verification_tier='cpu_local'),
                       dict(perf_evidence=self.perf | {'head_samples_ms': [float('nan')] * 10})):
            receipt = self.verify(**kwargs)
            self.assertFalse(receipt['submit_eligible'])
            json.dumps(receipt, allow_nan=False)

    def test_issue_and_pr_text_set_the_same_gate_outside_c9(self):
        head = self.commit_files({'docs.md': 'Fix typo.\n'})
        receipt = run_verification(self.repo, self.head, head, category='C8', mode='doc_only', verifier_key=KEY)
        for change in (dict(title='2x faster'), dict(sections=dict(description='Fix typo.', testing='Links',
                                                                  docs='Updated', issue_body='吞吐提升'))):
            pf = self.preflight(head, receipt, base_ref=self.head, **change)
            self.assertLessEqual({'KERNEL_REPORT_REQUIRED', 'PAH5_PERF_EVIDENCE_REQUIRED', 'AH6_UNVERIFIED_PERF_CLAIM'},
                                 _rules(pf['blockers']))


class SyncAndAtomGitTests(RepoFixture):
    def test_duplicate_issue_and_file_rename_and_hypothesis_audit(self):
        def respond(method, url, body):
            self.assertEqual(method, 'GET')
            if '/pulls?state=open' in url:
                return _MockResp([dict(number=31, title='Update CSV', body='Fixes #42')])
            if '/files?' in url:
                return _MockResp([dict(previous_filename='test/iamin/parse_cases.py', filename='test/moved.py')])
            return _MockResp([])
        snapshot = sync_repo(SLUG, fetch_pr_files=True, token='', opener=_MockOpener(respond))
        result = detect_collisions(snapshot, target_files=['test/iamin/parse_cases.py'], issue_number='42')
        self.assertEqual(_rules(result['blockers']), {'OPEN_PR_FILE_COLLISION', 'OPEN_PR_LINKED_TO_ISSUE'})
        unchecked = audit_repo(self.repo)
        self.assertEqual(unchecked['findings'][0]['confidence'], 'hypothesis')
        self.assertEqual(unchecked['findings'][0]['collision_status'], 'unchecked')
        checked = audit_repo(self.repo, sync_snapshot=snapshot, expected_repository=SLUG)
        self.assertEqual(checked['findings'][0]['collision_status'], 'blocked')
        self.assertIn('SYNC_DIGEST_MISMATCH', _rules(detect_collisions(snapshot | {'open_prs': []})['blockers']))

    def test_stale_future_wrong_repository_and_incomplete_sync(self):
        snap = _snapshot()
        now = datetime.now(timezone.utc)
        for changes, rule in ((dict(synced_at_utc=(now + timedelta(days=1)).isoformat()), 'SYNC_FUTURE_TIMESTAMP'),
                              (dict(synced_at_utc=(now - timedelta(days=2)).isoformat()), 'SYNC_STALE'),
                              (dict(repository='other/repo'), 'SYNC_REPOSITORY_MISMATCH'),
                              (dict(complete=False), 'SYNC_INCOMPLETE_OR_TRUNCATED'),
                              (dict(pr_files_fetched=False), 'SYNC_PR_FILES_MISSING')):
            result = detect_collisions(snap | changes, expected_repository=SLUG, require_pr_files=True)
            self.assertIn(rule, _rules(result['blockers']))
        self.assertTrue(paginate_api('/items', token='', per_page=1, max_pages=1,
                                     opener=_MockOpener(lambda *_: _MockResp([1])))[1])

    def test_atomgit_v5_payloads_and_error_redaction(self):
        issue = build_atomgit_issue_request(SLUG, title='Title', body='Body')
        self.assertEqual(issue['path'], '/repos/cann/issues')
        self.assertEqual(issue['body']['repo'], 'ops-blas')
        request = build_atomgit_pr_request(SLUG, title='Title', body='Body', head_branch='fork:fix',
                                           base_branch='master', fork_repo='fork/ops-blas', issue_number=['#12', '34'])
        self.assertEqual(request['path'], '/repos/cann/ops-blas/pulls')
        self.assertEqual(request['body']['inner_issue_nums'], '12;34')
        self.assertEqual(request['body']['fork_path'], 'fork/ops-blas')
        with self.assertRaises(ValueError):
            build_atomgit_pr_request(SLUG, title='Title', body='Body', head_branch='other:fix',
                                     base_branch='master', fork_repo='fork/ops-blas')
        def denied(method, url, body):
            raise urllib.error.HTTPError(url, 401, 'denied', {}, io.BytesIO(b'private-secret'))
        with self.assertRaises(RuntimeError) as error:
            api_request('/repos/cann/ops-blas', token='private-secret', opener=_MockOpener(denied))
        self.assertNotIn('private-secret', str(error.exception))
        self.assertIn('REDACTED', str(error.exception))

    def test_authoritative_mergeable_state_and_read_only_watch(self):
        gates = dict(resolve_discussion_passed=True, approved_count=2, required_approvals=2)
        pr = dict(number=1, labels=['ci-pipeline-passed', 'cann-cla/yes'], mergeable_state=gates,
                  ci_passed_at=utc_now_iso())
        board = triage_prs([pr, pr | dict(number=2, mergeable_state=gates | dict(resolve_discussion_passed=False)),
                            pr | dict(number=3, mergeable_state=gates | dict(approved_count=1)),
                            pr | dict(number=4, mergeable_state=None), pr | dict(number=5, labels=['cann-cla/no']),
                            pr | dict(number=6, labels=[])])
        for number, bucket in enumerate(('waiting_auto_merge', 'needs_resolve_threads', 'needs_review_ping',
                                         'needs_manual_review', 'needs_cla', 'needs_recompile'), 1):
            self.assertEqual([item['number'] for item in board[bucket]], [number])
        opener = _MockOpener(lambda m, u, b: _MockResp([] if 'comments' in u else pr))
        report = lifecycle.watch_live(SLUG, pr_numbers=[1], token='', opener=opener)
        self.assertEqual(report['inspected_prs'], 1)
        self.assertEqual({m for m, _, _ in opener.calls}, {'GET'})


class JournalTests(RepoFixture):
    def setUp(self):
        super().setUp()
        self.head = self.commit_files({'readme.md': 'Describe valid operations.\n'})
        self.receipt = run_verification(self.repo, self.base, self.head, category='C8', mode='doc_only', verifier_key=KEY)
        self.snap = _snapshot()
        self.pf = self.preflight(self.head, self.receipt, sync_snapshot=self.snap)
        self.assertTrue(self.pf['submit_eligible'], self.pf['blockers'])
        self.path = self.root / 'journal.json'
        self.remote = {}
        self.interrupt = None
        self.opener = _MockOpener(self.respond)

    def respond(self, method, url, body):
        if method == 'GET' and '/branches/' in url:
            return _MockResp({'commit': {'id': self.base if url.endswith('master') else self.head, 'sha': 'wrong'}})
        kind = 'comments' if '/comments' in url else 'pulls' if '/pulls' in url else 'issues'
        if method == 'GET':
            return _MockResp([self.remote[kind]] if kind in self.remote else [])
        self.assertNotIn(kind, self.remote, 'Duplicate POST')
        state = dict(issues='issue_state', pulls='pr_state', comments='compile_state')[kind]
        self.assertEqual(json.loads(self.path.read_text())[state], 'pending')
        response = dict(issues={'number': '301'}, pulls={'number': 302, 'diff_refs': dict(head_sha=self.head,
                        base_sha=self.base)}, comments={'id': 303})[kind]
        self.remote[kind] = body | response
        if self.interrupt == kind:
            self.interrupt = None
            raise urllib.error.URLError('simulated lost response')
        return _MockResp(response)

    def submit(self, **changes):
        args = dict(repo=self.repo, receipt=self.receipt, sync_snapshot=self.snap, head_branch='fork:fix/dot',
                    fork_repo='fork/ops-blas', journal_path=self.path, verifier_key=KEY, token='fixture',
                    execute=True, opener=self.opener)
        return submit_pr(self.pf, **(args | changes))

    def test_hygiene_cla_and_template_cannot_be_skipped_for_live_submission(self):
        pf = self.preflight(self.head, self.receipt, sections={'description': 'Update docs.'},
                            cla_confirmed=False, check_license=False)
        self.assertLessEqual({'MISSING_OFFICIAL_TEMPLATE_SECTIONS', 'CLA_NOT_CONFIRMED',
                              'HYGIENE_CHECKS_SKIPPED_PREVIEW_ONLY'}, _rules(pf['blockers']))
        self.assertFalse(pf['submit_eligible'])
        preview = self.preflight(self.head, self.receipt, offline_preview=True, sync_snapshot=None)
        self.assertTrue(preview['passed'], preview['blockers'])
        self.assertFalse(preview['submit_eligible'])

    def test_journal_lock_fails_closed_and_covers_replacements(self):
        with patch.object(lifecycle, 'fcntl', None), self.assertRaisesRegex(RuntimeError, 'fcntl'):
            self.submit()
        self.assertEqual(self.opener.calls, [])
        if lifecycle.fcntl is None:
            self.skipTest('POSIX flock unavailable')
        with lifecycle.journal_lock(self.path) as publish:
            for state in ('pending', 'created'):
                publish(dict(state=state), KEY)
                with self.path.open() as probe, self.assertRaises(BlockingIOError):
                    lifecycle.fcntl.flock(probe, lifecycle.fcntl.LOCK_EX | lifecycle.fcntl.LOCK_NB)
        with self.path.open() as probe:
            lifecycle.fcntl.flock(probe, lifecycle.fcntl.LOCK_EX | lifecycle.fcntl.LOCK_NB)

    def test_pending_issue_pr_and_compile_reconcile_without_duplicate_posts(self):
        for kind in ('issues', 'pulls', 'comments'):
            self.interrupt = kind
            with self.assertRaisesRegex(RuntimeError, 'lost response'):
                self.submit()
        result = self.submit()
        self.assertEqual((result['issue_number'], result['pr_number'], result['compile_comment_id']), ('301', 302, 303))
        self.assertEqual(self.submit(), result)
        self.assertEqual(len([r for r in self.opener.calls if r[0] == 'POST']), 3)
        self.assertEqual(self.remote['pulls']['inner_issue_nums'], '301')
        self.assertIn('Fixes #301', self.remote['pulls']['body'])
        self.assertIn('Diagnosed and verified with [NumericBridge](https://numericbridge.com)', self.remote['pulls']['body'])
        self.assertEqual(self.remote['comments']['body'], '/compile')
        data = json.loads(self.path.read_text())
        self.path.write_text(json.dumps(data | {'pr_number': 999}))
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.submit()

    def test_ambiguous_post_never_retries(self):
        self.interrupt = 'pulls'
        with self.assertRaises(RuntimeError):
            self.submit()
        del self.remote['pulls']
        with self.assertRaisesRegex(RuntimeError, 'AMBIGUOUS_PR_POST'):
            self.submit()
        self.assertEqual(len([r for r in self.opener.calls if r[0] == 'POST']), 2)

    def test_ambiguous_or_truncated_marker_search_cannot_select_a_remote_object(self):
        row = dict(number=123, body='fixture marker')
        for rows, truncated in (([row, row | dict(number=124)], False), ([row], True)):
            with patch.object(lifecycle, 'paginate_api', return_value=(rows, truncated)):
                self.assertIsNone(lifecycle._reconcile_pending_pr(SLUG, 'marker', token='')[0])
                self.assertIsNone(lifecycle._reconcile_pending_issue(SLUG, 'marker', token='')[0])

    def test_preflight_hmac_and_remote_tips_before_writes(self):
        self.assertEqual(self.submit(execute=False)['mode'], 'dry_run')
        self.assertFalse(self.path.exists())
        with self.assertRaisesRegex(ValueError, 'journal'):
            self.submit(journal_path=None)
        with self.assertRaisesRegex(ValueError, 'HMAC'):
            self.submit(verifier_key='wrong')
        with self.assertRaisesRegex(ValueError, 'head_branch mismatch'):
            self.submit(head_branch='other')
        with self.assertRaisesRegex(RuntimeError, 'does not match verified'):
            self.submit(opener=_MockOpener(lambda *_: _MockResp({'commit': {'id': HEAD}})))
        self.assertFalse(self.remote)
        self.pf['raw_template_text'] += '\n- [ ] unsafe addition'
        with self.assertRaisesRegex(ValueError, 'template'):
            self.submit()


class PortableWorkflowTests(unittest.TestCase):
    def test_explicit_public_surface_and_runtime_artifact_exclusion(self):
        self.assertLess((SKILLS / 'ops-pr/SKILL.md').stat().st_size, 6000)
        for directory, extra in ((SKILLS / 'ops-pr/scripts', '_core'), (ROOT / 'tools/ops_pr', '__init__')):
            self.assertEqual({p.stem for p in directory.glob('*.py')}, WRAPPERS | {extra})
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('state.lock', 'sync.json', 'ops-pr/samples.npz', 'ops_pr/journal.json'):
                file = Path(tmp) / name
                file.parent.mkdir(exist_ok=True)
                file.write_text(json.dumps(_snapshot()))
                with self.assertRaises(ValueError):
                    check_workflow_file(file)

    def test_reject_preloaded_package_and_sibling_origin_hijacks(self):
        spec = importlib.util.spec_from_file_location('ops_core_test', SKILLS / 'ops-pr/scripts/_core.py')
        core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(core)
        for name in ('tools', 'tools.ops_pr', 'tools.ops_pr.verify_patch', 'tools.ops_pr.repo_sync', 'tools.pr_draft'):
            with self.subTest(name=name), patch.dict(sys.modules, {name: self}), self.assertRaises(ImportError):
                core.load('verify_patch')
        with self.assertRaises(ImportError):
            core.load('../bad')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'ops-pr/scripts'
            (root / 'tools/ops_pr').mkdir(parents=True)
            (root / 'tools/ops_pr/__init__.py').touch()
            (root / 'tools/__init__.py').touch()
            self.assertIsNone(core._resolve_package(root))

    def test_portable_export_and_all_isolated_wrappers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root / 'skills'
            install_skills(SKILLS, dest)
            self.assertEqual(len(validate_skills(root)), 6)
            # An unrelated parent tools directory must not shadow the bundled package.
            shadow = root / 'tools/ops_pr'
            shadow.mkdir(parents=True)
            (shadow.parent / '__init__.py').touch()
            (shadow / '__init__.py').write_text('raise RuntimeError("untrusted origin")')
            count, errors = validate_links(root, sorted(dest.rglob('*.md')))
            self.assertGreater(count, 0)
            self.assertEqual(errors, [])
            self.assertEqual({p.stem for p in (dest / 'ops-pr/scripts').glob('*.py')}, WRAPPERS | {'_core'})
            self.assertEqual({p.stem for p in (dest / 'precision-compare/scripts/tools/ops_pr').glob('*.py')},
                             WRAPPERS | {'__init__'})
            for name in sorted(WRAPPERS):
                result = subprocess.run([sys.executable, '-I', '-S', '-B', str(dest / 'ops-pr/scripts' / (name + '.py')),
                                         '--help'], cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('usage:', result.stdout)


if __name__ == '__main__':
    unittest.main()
