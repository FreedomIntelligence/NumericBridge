"""Verify middle-stage workflow contracts and MCP/local search alignment."""

import asyncio
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from tools.case_state import template as case_template, validate as validate_case
from tools.community_search import load_index, search, validate_search_receipt
from tools.environment_receipt import collect_environment, validate_receipt, write_receipt
from tools.focused_verify import from_runs, run_focused
from tools.operator_optimization import scaffold as scaffold_opt
from tools.workflow import init_plan

ROOT = Path(__file__).resolve().parents[1]
COMPARE = ROOT / 'skills' / 'precision-compare' / 'scripts'
REPAIR = ROOT / 'skills' / 'precision-repair' / 'scripts'
diagnosis = import_module('skills.precision-repair.scripts.diagnosis_state')
op_verdict = import_module('skills.precision-repair.scripts.operator_verdict')
triage_mod = import_module('skills.precision-repair.scripts.triage')


def _digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


def _minimal_index(path: Path):
    doc = dict(
        schema_version=1,
        kind='numericbridge-search-index',
        policy_version=2,
        observation_date='2026-12-10',
        sources=[dict(file=f'data/{name}.json', sha256='0' * 64)
                 for name in ('evaluations', 'repairs', 'relations')],
        aliases={'hardware': {'h200': 'NVIDIA H200'}, 'library': {'sglang': 'SGLang'},
                 'model': {'qwen3-8b': 'Qwen/Qwen3-8B'}, 'model_size': {}, 'task': {'inference': 'inference'}},
        hardware_rules=[dict(pattern=r'h200', name='NVIDIA H200', family='gpu')],
        cases=[dict(
            id='case-sglang-h200',
            title='SGLang H200 test case',
            category='evaluation',
            scope='Inference parity check',
            content={},
            source=dict(file='data/relations.json', sha256='0' * 64),
            evidence=[],
            search_text='sglang h200 qwen3-8b inference rmsnorm',
            configurations=[dict(
                id='comparison:eval1:a',
                hardware='NVIDIA H200',
                platforms=['NVIDIA H200'],
                model='Qwen/Qwen3-8B',
                model_size='8B',
                frameworks=['SGLang'],
                libraries=[dict(name='SGLang', version='0.5.0', keys=['sglang'])],
                tasks=['inference'],
                settings={},
                scope='Inference parity',
                content={},
                date='2026-12-10',
                record=dict(kind='comparison', id='eval1', status='completed', acceptance={'verdict': 'pass'}),
                coverage=[],
                recommendations=[dict(basis='recorded-numerical-acceptance', candidate_id=None,
                                      verification_id=None, workload_id=None, scope='Inference')],
                recommendation_gaps=[],
                keys=dict(hardware=['nvidia h200'], model=['qwen/qwen3-8b'],
                          model_identity=['qwen/qwen3-8b'], library=['sglang']),
            )],
            issues=[dict(id='issue-1', title='RMSNorm mismatch', classification='confirmed-defect',
                         record_ids=['eval1'])],
            solutions=[],
        )],
    )
    path.write_text(json.dumps(doc), encoding='utf-8')
    return path


class SearchAlignmentTests(unittest.TestCase):
    def test_mcp_and_local_cli_produce_aligned_canonical_receipts(self):
        from community.mcp_search import create_server

        with TemporaryDirectory() as directory:
            root = Path(directory)
            index_path = _minimal_index(root / 'search-index.json')
            cli_out = root / 'cli-search.json'
            subprocess.run([
                sys.executable, '-B', str(COMPARE / 'community_search.py'),
                '--index', str(index_path),
                '--hardware', 'H200', '--model', 'OtherModel', '--library', 'SGLang', '--task', 'inference',
                '--output', str(cli_out),
            ], check=True, capture_output=True, text=True)
            cli_doc = json.loads(cli_out.read_text(encoding='utf-8'))
            self.assertEqual(cli_doc['kind'], 'community-search')
            self.assertEqual(cli_doc['retrieval']['transport'], 'local_file')
            self.assertEqual(cli_doc['status'], 'related-only')
            self.assertEqual(len(cli_doc['related']), 1)
            validate_search_receipt(cli_doc)

            server = create_server(index_path)

            async def call_mcp(**kwargs):
                res = await server.call_tool('search_community', kwargs)
                if isinstance(res, dict):
                    return res
                for attr in ('structured_content', 'structuredContent'):
                    val = getattr(res, attr, None)
                    if isinstance(val, dict):
                        return val
                raise AssertionError(f'unexpected call_tool result: {type(res)} {res!r}')

            mcp_doc = asyncio.run(call_mcp(
                hardware='H200', model='OtherModel', library='SGLang', task='inference',
            ))
            self.assertEqual(mcp_doc['kind'], 'community-search')
            self.assertEqual(mcp_doc['retrieval']['transport'], 'mcp')
            self.assertEqual(mcp_doc['status'], 'related-only')
            self.assertEqual(len(mcp_doc['related']), 1)
            validate_search_receipt(mcp_doc)
            validate_search_receipt({'structuredContent': mcp_doc})

            # Verify aligned query & allow_alternatives arguments work over MCP.
            mcp_alt = asyncio.run(call_mcp(
                hardware='H200', model='Qwen/Qwen3-8B', library='SGLang', task='inference',
                version='0.4.9', query='rmsnorm', allow_alternatives=True, include_workflows=False, limit=50,
            ))
            self.assertEqual(mcp_alt['recommendation_status'], 'available')
            self.assertEqual(mcp_alt['recommendation']['version_match'], 'alternative')

            # triage.py consumes both CLI and wrapped MCP search outputs seamlessly.
            acc = dict(kind='acceptance', schema_version=1, verdict='fail', route='diagnose',
                       checks=[], exact=[], failing=['target_logprob_mae'])
            for doc in (cli_doc, mcp_doc, {'structuredContent': mcp_doc}):
                triaged = triage_mod.triage(acc, community=doc)
                self.assertTrue(any('related community issue' in c['cause'] for c in triaged['candidates']), triaged)


class OperatorVerdictAndHandoffTests(unittest.TestCase):
    def test_operator_verdict_serializes_nonfinite_as_strict_json_null(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            np.save(root / 'ref.npy', np.array([1.0, 2.0], dtype=np.float64))
            np.save(root / 'a.npy', np.array([1.0, 2.0], dtype=np.float32))
            np.save(root / 'b.npy', np.array([np.nan, 2.0], dtype=np.float32))
            np.save(root / 'b_fixed.npy', np.array([1.0, 2.0], dtype=np.float32))
            spec = root / 'spec.json'
            out = root / 'verdict.json'
            spec.write_text(json.dumps(dict(
                operator='test-op', dtype='fp32', reduction=2,
                reference='ref.npy', A='a.npy', B='b.npy', patched={'B': 'b_fixed.npy'},
            )))
            subprocess.run([sys.executable, '-B', str(REPAIR / 'operator_verdict.py'),
                            '--spec', str(spec), '--output', str(out)], check=True, capture_output=True, text=True)
            raw = out.read_text(encoding='utf-8')
            self.assertNotIn('Infinity', raw)
            self.assertNotIn('NaN', raw)
            parsed = json.loads(raw)
            self.assertIsNone(parsed['sides']['B']['error'])
            self.assertEqual(parsed['sides']['B']['nonfinite'], 1)
            self.assertFalse(parsed['sides']['B']['near'])
            self.assertEqual(parsed['reading'], 'b_deviates')
            self.assertEqual(parsed['patched']['B']['change'], 'closer')
            self.assertIsNone(parsed['patched']['B']['before'])

            # operator_optimization.scaffold cross-checks verdict_report reading/entry.
            bad_handoff = dict(issue='H1', operator='test-op', reading='a_deviates', entry='required')
            with self.assertRaisesRegex(ValueError, 'does not match operator_verdict'):
                scaffold_opt(bad_handoff, verdict_report=parsed)
            good_handoff = dict(issue='H1', operator='test-op', reading='b_deviates', entry='required')
            payload = scaffold_opt(good_handoff, verdict_report=parsed)
            self.assertEqual(payload['round_status'], 'handoff_open')


class DiagnosisAuditGateTests(unittest.TestCase):
    def test_library_defect_cannot_bypass_pr_draft_and_numerical_policy_requires_verdict(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            ev = root / 'ev.json'
            ev.write_text('{"ok": true}')
            state_path = root / 'diagnosis.json'
            state = diagnosis.init(state_path, {'verdict': 'fail'})
            h_bug = diagnosis.add(state, 'Upstream library bug', 'Check kernel', 'cpu')
            h_pol = diagnosis.add(state, 'FP32 lm_head policy', 'Compare against FP64', 'cpu')
            diagnosis.record(state, h_bug, 'primary_cause_confirmed', 'Confirmed bug', [ev.name])
            diagnosis.record(state, h_pol, 'secondary_factor_confirmed', 'Policy difference', [ev.name])
            diagnosis.conclude(state, 'supported_defect', 'Both identified.')

            # Bypass attempt 1: library_defect + still_present + record_only must fail audit.
            diagnosis.decide(state, h_bug, 'library_defect', 'record_only', 'still_present',
                             repository='org/repo', upstream={'main': 'present'})
            # Bypass attempt 2: numerical_policy without operator_verdict must fail audit.
            diagnosis.decide(state, h_pol, 'numerical_policy', 'record_only', 'reference_semantics',
                             repository='org/repo')
            audited = diagnosis.audit(state, case_dir=root)
            self.assertEqual(audited['status'], 'incomplete')
            self.assertTrue(any('requires pr_draft_main or backport_draft' in p for p in audited['problems']), audited)
            self.assertTrue(any('requires --operator-verdict' in p for p in audited['problems']), audited)

            # Supplying real draft and real operator-verdict passes audit.
            draft = root / 'pr-draft.md'
            draft.write_text('# PR draft\n')
            verdict_file = root / 'op-verdict.json'
            verdict_file.write_text(json.dumps(dict(
                kind='operator-verdict', schema_version=1, reading='shared_policy',
                sides={'A': {'near': False}, 'B': {'near': False}},
            )))
            diagnosis.decide(state, h_bug, 'library_defect', 'pr_draft_main', 'still_present',
                             repository='org/repo', target_branch='main', draft=draft.name,
                             upstream={'main': 'present'})
            diagnosis.decide(state, h_pol, 'numerical_policy', 'record_only', 'reference_semantics',
                             repository='org/repo', operator_verdict=verdict_file.name)
            audited = diagnosis.audit(state, case_dir=root)
            self.assertEqual(audited['status'], 'ok', audited)


class AcceptanceExecutionModeTests(unittest.TestCase):
    def test_acceptance_enforces_execution_mode_and_side_modifications(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scores = root / 'scores.json'
            scores.write_text(json.dumps(dict(
                kind='target-scores', status='no_thresholds', sides={'side_a': 'A', 'side_b': 'B'},
                metrics=dict(mae_nat=0.001, p99_nat=0.002, nll_abs_diff_nat_per_token=0.0,
                             side_a_nll_nat_per_token=1.0, side_b_nll_nat_per_token=1.0),
            )))
            mods = root / 'mods.json'
            mods.write_text(json.dumps({'A': ['fp32_lm_head'], 'B': []}))
            id_stock = root / 'id-stock.json'
            id_stock.write_text(json.dumps(dict(workload_sha256=_digest('w'), base_sha256=_digest('b'), change_sha256=None)))
            id_patched = root / 'id-patched.json'
            id_patched.write_text(json.dumps(dict(workload_sha256=_digest('w'), base_sha256=_digest('b'), change_sha256=_digest('c'))))

            def run_acc(out_name, *extra):
                return subprocess.run(
                    [sys.executable, '-B', str(COMPARE / 'acceptance.py'), '--report', str(scores),
                     '--sides', 'A', 'B', '--dtype', 'bf16', '--output', str(root / out_name), *extra],
                    capture_output=True, text=True, check=False,
                )

            # Non-empty side modifications cannot be marked stock.
            bad = run_acc('bad1.json', '--execution-mode', 'stock', '--side-modifications', str(mods))
            self.assertEqual(bad.returncode, 2)
            # Patched cannot have null change_sha256.
            bad2 = run_acc('bad2.json', '--execution-mode', 'patched', '--tested-identity', str(id_stock))
            self.assertEqual(bad2.returncode, 2)
            # operator_policy requires modifications or change_sha256.
            bad3 = run_acc('bad3.json', '--execution-mode', 'operator_policy', '--tested-identity', str(id_stock))
            self.assertEqual(bad3.returncode, 2)

            # Valid stock and operator_policy share identical criterion_sha256.
            ok_stock = run_acc('stock.json', '--execution-mode', 'stock', '--tested-identity', str(id_stock))
            self.assertEqual(ok_stock.returncode, 0, ok_stock.stdout + ok_stock.stderr)
            ok_pol = run_acc('policy.json', '--execution-mode', 'operator_policy',
                             '--side-modifications', str(mods), '--tested-identity', str(id_stock))
            self.assertEqual(ok_pol.returncode, 0, ok_pol.stdout + ok_pol.stderr)
            ok_patch = run_acc('patched.json', '--execution-mode', 'patched', '--tested-identity', str(id_patched))
            self.assertEqual(ok_patch.returncode, 0, ok_patch.stdout + ok_patch.stderr)

            d_stock = json.loads((root / 'stock.json').read_text())
            d_pol = json.loads((root / 'policy.json').read_text())
            d_patch = json.loads((root / 'patched.json').read_text())
            self.assertEqual(d_stock['execution_mode'], 'stock')
            self.assertEqual(d_pol['execution_mode'], 'operator_policy')
            self.assertEqual(d_pol['side_modifications'], {'A': ['fp32_lm_head'], 'B': []})
            self.assertEqual(d_stock['criterion_sha256'], d_pol['criterion_sha256'])
            self.assertEqual(d_stock['criterion_sha256'], d_patch['criterion_sha256'])


class FocusedVerifyAndEnvReceiptTests(unittest.TestCase):
    def test_focused_verify_runs_red_green_and_rejects_non_red_before(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            report = run_focused(
                'bug-1', _digest('base'), _digest('change'), root / 'runs',
                [sys.executable, '-c', 'import sys; sys.exit(1)'],
                [sys.executable, '-c', 'import sys; sys.exit(0)'],
                case_dir=root,
            )
            self.assertTrue(report['verified'])
            self.assertEqual(report['before']['verdict'], 'fail')
            self.assertEqual(report['after']['verdict'], 'pass')
            self.assertNotEqual(report['before']['evidence'], report['after']['evidence'])

            bad = run_focused(
                'bug-1', _digest('base'), _digest('change'), root / 'runs-bad',
                [sys.executable, '-c', 'import sys; sys.exit(0)'],
                [sys.executable, '-c', 'import sys; sys.exit(0)'],
                case_dir=root,
            )
            self.assertFalse(bad['verified'])

            before_dir = (root / report['before']['evidence']).parent
            with self.assertRaisesRegex(ValueError, 'distinct'):
                from_runs('bug-1', _digest('base'), _digest('change'), before_dir, before_dir)

    def test_environment_receipt_hardware_and_source_state(self):
        receipt = collect_environment('cpu', 'pip', no_plugin=True, bare_metal=True,
                                      hardware='NVIDIA H200', include_source_state=True)
        validate_receipt(receipt)
        self.assertEqual(receipt['hardware']['value'], 'NVIDIA H200')
        self.assertIn('framework', receipt['source_state'])
        with self.assertRaisesRegex(ValueError, 'hardware'):
            collect_environment('cpu', 'pip', no_plugin=True, bare_metal=True,
                                hardware='NVIDIA H200 PCI ID 10de:2335 143771 MiB')


class CaseStateMiddleStageAndWorkflowModeTests(unittest.TestCase):
    def test_case_state_enforces_middle_stage_receipts_and_dual_track_restored(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            index_path = _minimal_index(root / 'index.json')
            idx, rec = load_index(index_path)
            search_doc = search(idx, dict(hardware='H200', model='Qwen/Qwen3-8B', library='SGLang', task='inference'))
            search_doc['retrieval'] = rec
            (root / 'search.json').write_text(json.dumps(search_doc))

            env = collect_environment('cpu', 'pip', no_plugin=True, bare_metal=True, hardware='CPU')
            write_receipt(root / 'env-a.json', env)

            (root / 'base-acc.json').write_text(json.dumps(dict(
                kind='acceptance', schema_version=1, verdict='fail', passed=False, route='diagnose',
                execution_mode='stock',
            )))
            (root / 'pol-acc.json').write_text(json.dumps(dict(
                kind='acceptance', schema_version=1, verdict='pass', passed=True, route='deliver',
                execution_mode='operator_policy',
            )))
            (root / 'report.md').write_text('Summary report\n')
            op_payload = scaffold_opt(dict(issue='H1', operator='lm_head', reading='a_deviates', entry='required'))
            (root / 'op-opt.json').write_text(json.dumps(op_payload))

            state = case_template()
            state.update(
                status='done', stage='delivery', next_action=None, delivery='report.md',
                failure_policy='diagnose',
                community_lookup=dict(status='completed', receipt='search.json'),
                environment_receipts={'A': 'env-a.json'},
                stage_telemetry=dict(stages=[dict(
                    stage='comparison', entered_at='2026-12-10T10:00:00Z',
                    exited_at='2026-12-10T10:05:00Z', attempts=1, command_wall_seconds=12.5,
                    agent_tokens=dict(input=1000, output=500, total=1500),
                )]),
                delivery_summary=dict(
                    schema_version=1,
                    original=dict(
                        verdict='pass', verification='supported_native', evidence=['pol-acc.json'],
                        baseline=dict(verdict='fail', verification='supported_native', evidence=['base-acc.json']),
                    ),
                    delivery=dict(
                        outcome='acceptance_restored', execution_mode='operator_policy',
                        evidence=['report.md'],
                    ),
                    candidates=[],
                ),
            )
            request = dict(failure_policy='diagnose', community_lookup='required')

            # Missing operator_optimization payload for operator_policy must fail!
            res = validate_case(state, request=request, case_dir=root)
            self.assertEqual(res['status'], 'invalid')
            self.assertTrue(any('operator_optimization' in p for p in res['problems']), res)

            # Claiming stock when acceptance.json says operator_policy must fail!
            state['delivery_summary']['delivery']['execution_mode'] = 'stock'
            res2 = validate_case(state, request=request, case_dir=root)
            self.assertEqual(res2['status'], 'invalid')
            self.assertTrue(any('contradicts non-stock' in p or 'cannot use execution_mode="stock"' in p
                                for p in res2['problems']), res2)

            # Providing valid operator_optimization payload passes!
            state['delivery_summary']['delivery']['execution_mode'] = 'operator_policy'
            state['delivery_summary']['delivery']['operator_optimization'] = 'op-opt.json'
            res3 = validate_case(state, request=request, case_dir=root)
            self.assertEqual(res3['status'], 'ok', res3)

    def test_workflow_init_supports_single_side_cpu_fp64_mode(self):
        plan = init_plan('inference', ['ascend-910c'], dtype='bf16', mode='cpu-fp64')
        self.assertEqual(plan['workload'], dict(task='inference', sides=['ascend-910c', 'cpu-fp64'], mode='cpu-fp64'))
        by_id = {s['id']: s for s in plan['stages']}
        self.assertIn('capture-ascend-910c', by_id)
        self.assertIn('capture-cpu-fp64', by_id)
        self.assertIn('capture-ascend-910c-repeat', by_id)
        self.assertNotIn('capture-cpu-fp64-repeat', by_id)
        self.assertEqual(by_id['capture-cpu-fp64']['argv'][0], 'TODO-cpu-fp64-reference-command')
        acc_argv = by_id['acceptance']['argv']
        sides_idx = acc_argv.index('--sides')
        self.assertEqual(acc_argv[sides_idx + 1:sides_idx + 3], ['ascend-910c', 'cpu-fp64'])

    def test_diagnosis_state_and_pr_draft_reject_numericbridge_as_upstream_target(self):
        from tools.pr_draft import check as check_pr_draft, scaffold as scaffold_pr_draft

        with TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / 'diagnosis.json'
            state = diagnosis.init(state_path, acceptance=dict(verdict='fail', profile='nb-default-v1', failing=['mae'], route='diagnose'))
            hid = diagnosis.add(state, 'Opt-in FP32 lm_head policy', 'Compare lm_head dtype')
            diagnosis.record(state, hid, 'primary_cause_confirmed', 'Confirmed policy sensitivity')
            diagnosis.conclude(state, 'expected_policy', 'Precision policy difference')
            for bad_repo in ('FreedomIntelligence/NumericBridge',
                             'https://github.com/FreedomIntelligence/NumericBridge.git',
                             'FreedomIntelligence/NumericBridge-admin',
                             'freedomintelligence/numericbridge-site'):
                with self.subTest(bad_repo=bad_repo):
                    with self.assertRaisesRegex(ValueError, 'not an upstream repair target'):
                        diagnosis.decide(state, hid, 'numerical_policy', 'pr_draft_main', 'benefit_measured',
                                         repository=bad_repo, target_branch='main', draft='draft.json')
                    with self.assertRaisesRegex(ValueError, 'not an upstream repair target'):
                        scaffold_pr_draft(
                            dict(decision='pr_draft_main', repository=bad_repo, target_branch='main', reason='benefit_measured'),
                            dict(title='Example', problem='P', change='C', reproducer='R', validation='V', patch='diff'),
                        )
                    report = check_pr_draft(dict(repository=bad_repo, base_branch='main', title='Example',
                                                 body_markdown='## Problem\n\nP\n', guidance_urls=[], pending_checks=[]))
                    self.assertEqual(report['status'], 'problems')
                    self.assertTrue(any('not an upstream repair target' in p for p in report['problems']), report)

            # Audit also catches tampered diagnosis.json targeting NumericBridge.
            state.setdefault('decisions', {})[hid] = dict(
                hypothesis=hid, statement='Opt-in policy', status='confirmed', ownership='library_defect',
                decision='pr_draft_main', reason='still_present', repository='FreedomIntelligence/NumericBridge',
                target_branch='main', draft='draft.json', checks={}, draft_status='incomplete',
            )
            audit_res = diagnosis.audit(state)
            self.assertEqual(audit_res['status'], 'incomplete')
            self.assertTrue(any('not an upstream repair target' in p for p in audit_res['problems']), audit_res)

            # Tags and invented backport branches are rejected as target_branch for PR drafts.
            for bad_branch in ('v0.15.0', '0.7.5', 'community-0.7.5-backport'):
                with self.subTest(bad_branch=bad_branch):
                    with self.assertRaisesRegex(ValueError, 'version tag or invented backport branch'):
                        diagnosis.decide(state, hid, 'library_defect', 'backport_draft', 'fixed_upstream_backport',
                                         repository='axolotl-ai-cloud/axolotl', target_branch=bad_branch,
                                         fixed_in='v0.16.0', upgrade_blocker='pinned container', draft='draft.json')
                    with self.assertRaisesRegex(ValueError, 'version tag or invented backport branch'):
                        scaffold_pr_draft(
                            dict(decision='backport_draft', repository='axolotl-ai-cloud/axolotl',
                                 target_branch=bad_branch, reason='fixed_upstream_backport',
                                 fixed_in='v0.16.0', upgrade_blocker='pinned container'),
                            dict(title='Backport', problem='P', change='C', reproducer='R', validation='V', patch='diff'),
                        )
                    report = check_pr_draft(dict(repository='axolotl-ai-cloud/axolotl', base_branch=bad_branch,
                                                 title='Backport', body_markdown='## Problem\n\nP\n',
                                                 guidance_urls=[], pending_checks=[]))
                    self.assertEqual(report['status'], 'problems')
                    self.assertTrue(any('version tag or invented backport branch' in p for p in report['problems']), report)

            # Fixed on main without a real release branch cleanly records fixed_upstream_no_target.
            diagnosis.decide(state, hid, 'library_defect', 'record_only', 'fixed_upstream_no_target',
                             repository='axolotl-ai-cloud/axolotl', upstream=dict(main='fixed', pinned='present'),
                             fixed_in='v0.16.0')
            ok_audit = diagnosis.audit(state)
            self.assertEqual(ok_audit['status'], 'ok', ok_audit)


if __name__ == '__main__':
    unittest.main()
