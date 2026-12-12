"""Regression tests for optional efficiency plugins, profile summarizer, and AscendBridge/TrainBridge handoffs."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.discover_plugins import discover_plugins  # noqa: E402
from tools.summarize_profile import summarize_profile_file, summarize_profile_text  # noqa: E402

sys.path.insert(0, str(ROOT / 'skills' / 'framework-adapt' / 'scripts'))
sys.path.insert(0, str(ROOT / 'skills' / 'operator-optimize' / 'scripts'))
import ascendbridge_handoff  # noqa: E402
import trainbridge_handoff  # noqa: E402


class DiscoverPluginsTests(unittest.TestCase):
    def test_discover_plugins_reports_availability_and_tiered_install_policies(self):
        with tempfile.TemporaryDirectory() as tmp:
            case_dir = Path(tmp) / 'case'
            (case_dir / 'plugins' / 'SLAI-AscendBridge').mkdir(parents=True)

            report = discover_plugins(
                case_dir=case_dir,
                env={},
                which_fn=lambda name: '/usr/local/bin/msprof' if name == 'msprof' else None,
                dist_version_fn=lambda name: '2.1.0' if name == 'flag-gems' else None,
            )
            self.assertEqual(report['kind'], 'plugin-discovery')
            self.assertEqual(report['decision_policy'], 'agent_choice_with_fail_fast_fallback')
            self.assertEqual(set(report['available_ids']), {'ascendbridge', 'msprof', 'flaggems'})
            # Zero/low-overhead preinstalled plugins are default_on; heavy or clone/install plugins stay opt_in
            self.assertEqual(set(report['default_active_ids']), {'msprof', 'flaggems'})
            self.assertIn('ascendbridge', report['selective_opt_in_ids'])
            self.assertIn('trainbridge', report['selective_opt_in_ids'])
            self.assertIn('cannbot', report['selective_opt_in_ids'])
            self.assertEqual(report['builtin_default_on'], ['tools/summarize_log.py', 'tools/summarize_profile.py'])
            # Only clone_private_only / pip_no_deps_guarded missing plugins appear in installable_ids
            self.assertEqual(set(report['installable_ids']), {'msprobe', 'trainbridge'})
            by_id = {p['id']: p for p in report['plugins']}
            self.assertEqual(by_id['msprof']['activation_mode'], 'default_on')
            self.assertEqual(by_id['flaggems']['activation_mode'], 'default_on')
            self.assertEqual(by_id['ascendbridge']['activation_mode'], 'opt_in')
            self.assertEqual(by_id['triton-ascend']['footprint'], 'heavy_toolchain_or_service')
            self.assertEqual(by_id['triton-ascend']['install_policy'], 'preinstalled_only')
            self.assertEqual(by_id['cannbot']['install_policy'], 'preinstalled_only')
            self.assertEqual(by_id['flaggems']['version'], '2.1.0')
            self.assertIn('dir:SLAI-AscendBridge', by_id['ascendbridge']['detected_via'])

            # Stage filtering works cleanly
            adapt_only = discover_plugins(
                stage='framework-adapt', case_dir=case_dir, env={},
                which_fn=lambda _: None, dist_version_fn=lambda _: None,
            )
            self.assertEqual([p['id'] for p in adapt_only['plugins']], ['ascendbridge'])


class SummarizeProfileTests(unittest.TestCase):
    def test_msprof_csv_torch_trace_and_nsys_csv_summaries(self):
        msprof_csv = (
            'Op Name,Task Type,Task Duration(us)\n'
            'MatMulV3,AI_CORE,420.5\n'
            'MatMulV3,AI_CORE,379.5\n'
            'RmsNorm,AI_VECTOR_CORE,150.0\n'
            'HcomAllReduce,HCCL,250.0\n'
        )
        ms = summarize_profile_text(msprof_csv, top_k=5)
        self.assertEqual(ms['format'], 'msprof-csv')
        self.assertEqual(ms['total_us'], 1200.0)
        self.assertEqual(ms['top_hotspots'][0]['name'], 'MatMulV3')
        self.assertEqual(ms['top_hotspots'][0]['calls'], 2)
        self.assertEqual(ms['top_hotspots'][0]['category'], 'compute_cube')
        self.assertAlmostEqual(ms['category_breakdown_pct']['communication'], 20.83, places=2)

        torch_trace = json.dumps({
            'traceEvents': [
                {'name': 'flash_attn_fwd', 'cat': 'kernel', 'ph': 'X', 'ts': 1, 'dur': 600},
                {'name': 'ncclAllReduce', 'cat': 'kernel', 'ph': 'X', 'ts': 2, 'dur': 300},
                {'name': 'rms_norm_kernel', 'cat': 'kernel', 'ph': 'X', 'ts': 3, 'dur': 100},
                {'name': 'aten::add', 'cat': 'cpu_op', 'ph': 'X', 'ts': 4, 'dur': 5000},
            ]
        })
        tt = summarize_profile_text(torch_trace, top_k=3)
        self.assertEqual(tt['format'], 'torch-trace')
        # Prefers device kernel events over cpu_op
        self.assertEqual(tt['total_us'], 1000.0)
        self.assertEqual(tt['top_hotspots'][0]['name'], 'flash_attn_fwd')
        self.assertEqual(tt['top_hotspots'][0]['category'], 'attention')

        nsys_csv = (
            'Time (%),Total Time (ns),Instances,Name\n'
            '70.0,700000,10,ampere_bf16_gemm\n'
            '30.0,300000,5,fused_rmsnorm_kernel\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'nsys.csv'
            p.write_text(nsys_csv, encoding='utf-8')
            ns = summarize_profile_file(p, top_k=5)
            self.assertEqual(ns['format'], 'nsys-csv')
            self.assertEqual(ns['total_us'], 1000.0)
            self.assertEqual(ns['top_hotspots'][0]['calls'], 10)
            self.assertEqual(ns['top_hotspots'][0]['share_pct'], 70.0)


class AscendBridgeAndTrainBridgeHandoffTests(unittest.TestCase):
    def test_ascendbridge_plan_and_ingest_strips_unverified_claims(self):
        req = ascendbridge_handoff.plan_ascendbridge_task(
            model='Wan-AI/Wan2.1-T2V-1.3B-Diffusers',
            framework='Diffusers',
            task='diffusion',
            output_dir='result/adapt/ascendbridge',
            error_summary={'kind': 'traceback', 'error_highlights': ['RuntimeError: aclnn op missing']},
            prior_attempts=2,
        )
        self.assertEqual(req['kind'], 'ascendbridge-adapt-request')
        self.assertEqual(req['recommended_skill'], 'ascend-diffusers-adaptation')
        self.assertFalse(req['verification']['trust_external_precision_claims'])

        ing = ascendbridge_handoff.ingest_ascendbridge_result(
            req,
            {
                'status': 'adapted',
                'launch_command': ['python', 'run_wan_npu.py', '--dtype', 'bf16'],
                'modified_files': ['adapters/wan_npu.py'],
                'env_overrides': {'ASCEND_LAUNCH_BLOCKING': '1'},
                'precision_passed': True,  # must be stripped!
            },
        )
        self.assertTrue(ing['ready_for_numericbridge_preflight'])
        self.assertEqual(ing['stripped_unverified_claims'], ['precision_passed'])
        self.assertNotIn('precision_passed', ing)

    def test_trainbridge_plan_and_ingest_enforces_independent_verification(self):
        prof = summarize_profile_text(
            'Op Name,Task Type,Task Duration(us)\nRmsNorm,AI_VECTOR_CORE,500\nMatMul,AI_CORE,500\n'
        )
        req = trainbridge_handoff.plan_trainbridge_task(
            model='Wan-AI/Wan2.1-T2V-1.3B-Diffusers',
            task='diffusion-train',
            framework='DiffSynth-Studio',
            output_dir='result/optimize/trainbridge',
            gpu_compile_evidence={'inductor_ir_path': 'artifacts/gpu_inductor.txt', 'supernodes': ['rms_norm+silu']},
            profile_summary=prof,
            baseline_step_ms=420.0,
        )
        self.assertEqual(req['kind'], 'trainbridge-optimize-request')
        self.assertEqual(req['precision_contract']['acceptance_profile'], 'nb-diffusion-train-v1')
        self.assertEqual(len(req['profile_hotspots']), 2)
        self.assertFalse(req['verification']['trust_external_speedup_claims'])

        ing = trainbridge_handoff.ingest_trainbridge_result(
            req,
            {
                'candidates': [
                    {
                        'name': 'tb-supernode-v1',
                        'stage': 'supernode-rewrite',
                        'patch_files': ['result/optimize/trainbridge/fused_block.py'],
                        'override_env': {'NB_OPT_VARIANT': 'tb-supernode-v1'},
                        'reported_step_ms': 280.0,
                    }
                ]
            },
        )
        self.assertEqual(ing['acceptance_profile'], 'nb-diffusion-train-v1')
        self.assertEqual(ing['candidates'][0]['verification_status'], 'pending_independent_verification')
        self.assertEqual(ing['candidates'][0]['unverified_reported_step_ms'], 280.0)

        with self.assertRaises(ValueError):
            trainbridge_handoff.ingest_trainbridge_result(
                req,
                {'candidates': [{'name': 'baseline', 'stage': 'combined', 'patch_files': ['a.py']}]},
            )


if __name__ == '__main__':
    unittest.main()
