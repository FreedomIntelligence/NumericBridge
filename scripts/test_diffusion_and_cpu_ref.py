import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMPARE_SCRIPTS = ROOT / 'skills' / 'precision-compare' / 'scripts'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(COMPARE_SCRIPTS))

import acceptance  # noqa: E402
import compare_media  # noqa: E402
from tools.cpu_reference import plan_cpu_reference  # noqa: E402
from tools.recipe_lookup import lookup_recipe  # noqa: E402
from tools.workflow import init_plan  # noqa: E402

OPT_SCRIPTS = ROOT / 'skills' / 'operator-optimize' / 'scripts'
sys.path.insert(0, str(OPT_SCRIPTS))
import cannbot_handoff  # noqa: E402


def _array_report(cosine, side_a_norm, side_b_norm, error_norm, stage, sides=('ascend-910c', 'nvidia-h200')):
    return dict(
        status='completed',
        exact_equal=error_norm == 0.0,
        stage=stage,
        sides=dict(side_a=sides[0], side_b=sides[1]),
        coverage=dict(missing={}),
        metrics=dict(
            cosine=dict(value=cosine),
            side_a_norm=dict(value=side_a_norm),
            side_b_norm=dict(value=side_b_norm),
            error_norm=dict(value=error_norm),
            rmse=dict(value=error_norm / 10.0),
        ),
    )


class DiffusionAcceptanceTests(unittest.TestCase):
    def test_nb_default_v1_criterion_unchanged_and_distinct_from_diffusion(self):
        default_none = acceptance.criterion_sha256(None, 'bf16', 'adaptive')
        default_named = acceptance.criterion_sha256('nb-default-v1', 'bf16', 'adaptive')
        diffusion = acceptance.criterion_sha256('nb-diffusion-v1', 'bf16', 'adaptive')
        self.assertEqual(default_none, default_named)
        self.assertNotEqual(default_none, diffusion)

    def test_diffusion_pass_gap_and_fail_verdicts(self):
        exact = dict(kind='exact-checks', checks={'noise-sha256': True, 'nan-inf-free': True}, missing=[])
        pass_reports = [
            ('step', _array_report(0.9995, 100.0, 100.2, 1.0, 'diffusion-step')),
            ('latent', _array_report(0.997, 80.0, 80.3, 2.0, 'diffusion-latent')),
            ('pixel', _array_report(0.996, 50.0, 50.1, 1.0, 'diffusion-pixel')),
            ('media', dict(kind='scalar-metrics', metrics=dict(
                frame_ssim_mean=0.99, frame_ssim_min=0.975, frame_psnr_mean=40.0, temporal_diff_cosine=0.993))),
            ('exact', exact),
        ]
        res_pass = acceptance.evaluate(pass_reports, profile='nb-diffusion-v1', dtype='bf16', require_numeric=True)
        self.assertEqual(res_pass['profile'], 'nb-diffusion-v1')
        self.assertEqual(res_pass['source'], 'default')
        self.assertEqual(res_pass['verdict'], 'pass')
        self.assertTrue(res_pass['passed'])

        gap_reports = [
            ('step', _array_report(0.997, 100.0, 101.5, 5.0, 'diffusion-step')),
            ('latent', _array_report(0.99, 80.0, 81.5, 8.0, 'diffusion-latent')),
            ('exact', exact),
        ]
        res_gap = acceptance.evaluate(gap_reports, profile='nb-diffusion-v1', dtype='bf16', require_numeric=True)
        self.assertEqual(res_gap['verdict'], 'gap')
        self.assertTrue(res_gap['passed'])
        self.assertEqual(res_gap['route'], 'optimize_optional')

        fail_reports = [
            ('step', _array_report(0.980, 100.0, 100.0, 18.0, 'diffusion-step')),
            ('media', dict(kind='scalar-metrics', metrics=dict(frame_ssim_mean=0.88, frame_psnr_mean=24.0))),
            ('exact', exact),
        ]
        res_fail = acceptance.evaluate(fail_reports, profile='nb-diffusion-v1', dtype='bf16', require_numeric=True)
        self.assertEqual(res_fail['verdict'], 'fail')
        self.assertFalse(res_fail['passed'])
        self.assertEqual(res_fail['route'], 'diagnose')
        self.assertIn('diffusion_step_cosine', res_fail['failing'])
        self.assertIn('diffusion_step_rel_l2', res_fail['failing'])
        self.assertIn('frame_ssim_mean', res_fail['failing'])
        self.assertIn('frame_psnr_mean', res_fail['failing'])

    def test_diffusion_cli_builtin_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            step = root / 'step.json'
            exact = root / 'exact.json'
            out = root / 'acceptance.json'
            step.write_text(json.dumps(_array_report(0.9994, 100.0, 100.1, 1.0, 'diffusion-step')))
            exact.write_text(json.dumps(dict(kind='exact-checks', checks={'noise-sha256': True}, missing=[])))
            proc = subprocess.run(
                [sys.executable, str(COMPARE_SCRIPTS / 'acceptance.py'),
                 '--profile', 'nb-diffusion-v1',
                 '--array-report', 'diffusion-step', str(step),
                 '--exact-report', str(exact),
                 '--sides', 'ascend-910c', 'nvidia-h200',
                 '--dtype', 'bf16', '--output', str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            doc = json.loads(out.read_text())
            self.assertEqual(doc['profile'], 'nb-diffusion-v1')
            self.assertEqual(doc['source'], 'default')
            self.assertEqual(doc['verdict'], 'pass')

    def test_workflow_init_supports_diffusion_profile_and_cpu_ref(self):
        plan = init_plan('inference', ['ascend-910c'], dtype='bf16', mode='cpu-ref',
                         profile='nb-diffusion-v1', cpu_dtype='fp32')
        self.assertEqual(plan['workload'], dict(
            task='inference', sides=['ascend-910c', 'cpu-fp32'], mode='cpu-ref',
            cpu_dtype='fp32', profile='nb-diffusion-v1'))
        by_id = {s['id']: s for s in plan['stages']}
        self.assertIn('capture-cpu-fp32', by_id)
        self.assertNotIn('capture-cpu-fp32-repeat', by_id)
        self.assertEqual(by_id['capture-cpu-fp32']['argv'][0], 'TODO-cpu-fp32-reference-command')
        self.assertIn('compare-diffusion-step', by_id)
        self.assertIn('compare-diffusion-latent', by_id)
        acc_argv = by_id['acceptance']['argv']
        self.assertIn('--profile', acc_argv)
        self.assertEqual(acc_argv[acc_argv.index('--profile') + 1], 'nb-diffusion-v1')

    def test_task_diffusion_sugar_works_across_workflow_bootstrap_cpu_ref_and_recipe(self):
        from tools.bootstrap_case import bootstrap_case

        plan = init_plan('diffusion', ['ascend-910c', 'nvidia-h200'], dtype='bf16')
        self.assertEqual(plan['workload']['task'], 'inference')
        self.assertEqual(plan['workload']['profile'], 'nb-diffusion-v1')

        cpu_plan = plan_cpu_reference(framework='Diffusers', task='diffusion',
                                      param_count=2_000_000_000, host_ram_bytes=64 * (1024 ** 3))
        self.assertEqual(cpu_plan['profile'], 'nb-diffusion-v1')
        self.assertEqual(cpu_plan['task'], 'inference')

        rec = lookup_recipe(hardware='Ascend 910C', task='diffusion', framework='Diffusers')
        self.assertTrue(rec['matched'])
        self.assertEqual([r['id'] for r in rec['recipes']], ['diffusion-generation-all'])

        with tempfile.TemporaryDirectory() as tmp:
            res = bootstrap_case(Path(tmp) / 'diff', model='MiniMax-H3', framework='Diffusers',
                                 task='diffusion', sides=['ascend-910c', 'nvidia-h200'], dtype='bf16')
            self.assertEqual(res['profile'], 'nb-diffusion-v1')
            self.assertTrue((Path(tmp) / 'diff' / 'contracts' / 'diffusion-step.json').is_file())

    def test_diffusion_train_profile_acceptance_and_task_sugar(self):
        from tools.bootstrap_case import bootstrap_case

        # nb-diffusion-train-v1 evaluates both diffusion-step and training objective/gradients/updates
        exact = dict(kind='exact-checks', checks={'noise-sha256': True, 'batch-sample-ids': True}, missing=[])
        pass_reports = [
            ('step', _array_report(0.9995, 100.0, 100.1, 1.0, 'diffusion-step')),
            ('obj', dict(kind='scalar-metrics', metrics={}, objective_pairs=dict(loss=[1.0, 1.0005]))),
            ('grad', _array_report(0.9995, 50.0, 50.2, 0.5, 'gradients')),
            ('upd', _array_report(0.995, 10.0, 10.05, 0.2, 'updates')),
            ('exact', exact),
        ]
        res_pass = acceptance.evaluate(pass_reports, profile='nb-diffusion-train-v1', dtype='bf16', require_numeric=True)
        self.assertEqual(res_pass['profile'], 'nb-diffusion-train-v1')
        self.assertEqual(res_pass['verdict'], 'pass')

        fail_reports = [
            ('step', _array_report(0.9995, 100.0, 100.1, 1.0, 'diffusion-step')),
            ('grad', _array_report(0.85, 50.0, 50.0, 20.0, 'gradients')),
            ('exact', exact),
        ]
        res_fail = acceptance.evaluate(fail_reports, profile='nb-diffusion-train-v1', dtype='bf16', require_numeric=True)
        self.assertEqual(res_fail['verdict'], 'fail')
        self.assertIn('gradient_cosine', res_fail['failing'])

        # --task diffusion-train maps cleanly across workflow, cpu_reference, recipe_lookup, and bootstrap_case
        plan = init_plan('diffusion-train', ['ascend-910c', 'nvidia-h200'], dtype='bf16')
        self.assertEqual(plan['workload']['task'], 'sft')
        self.assertEqual(plan['workload']['profile'], 'nb-diffusion-train-v1')
        by_id = {s['id']: s for s in plan['stages']}
        self.assertIn('compare-diffusion-step', by_id)
        self.assertIn('compare-gradients', by_id)

        cpu_mm = plan_cpu_reference(framework='MindSpeed-MM', task='diffusion-train',
                                    param_count=1_300_000_000, host_ram_bytes=64 * (1024 ** 3))
        self.assertEqual(cpu_mm['profile'], 'nb-diffusion-train-v1')
        self.assertTrue(cpu_mm['avoid_cpu_port'])
        self.assertEqual(cpu_mm['backend'], 'diffusers-eager-cpu')

        rec = lookup_recipe(hardware='Ascend 910C', task='diffusion-train', framework='DiffSynth-Studio')
        self.assertTrue(rec['matched'])
        self.assertEqual([r['id'] for r in rec['recipes']], ['diffusion-training-all'])

        with tempfile.TemporaryDirectory() as tmp:
            res = bootstrap_case(Path(tmp) / 'dtrain', model='Wan-AI/Wan2.1-T2V-1.3B-Diffusers',
                                 framework='DiffSynth-Studio', task='diffusion-train',
                                 sides=['ascend-910c', 'nvidia-b200'], dtype='bf16')
            self.assertEqual(res['profile'], 'nb-diffusion-train-v1')
            self.assertEqual(res['recipes']['side_a'], ['diffusion-training-all'])
            self.assertTrue((Path(tmp) / 'dtrain' / 'contracts' / 'diffusion-step.json').is_file())
            self.assertTrue((Path(tmp) / 'dtrain' / 'contracts' / 'gradients.json').is_file())
            self.assertTrue((Path(tmp) / 'dtrain' / 'contracts' / 'updates.json').is_file())


class CpuReferencePlannerTests(unittest.TestCase):
    def test_vllm_avoids_cpu_port_and_auto_selects_fp32_when_fp64_exceeds_ram(self):
        gib = 1024 ** 3
        # 7B params: FP64 working set ~89.6 GiB, FP32 ~44.8 GiB; host RAM 96 GiB (75% budget = 72 GiB)
        plan = plan_cpu_reference(framework='vLLM', task='inference',
                                  param_count=7_000_000_000, host_ram_bytes=96 * gib)
        self.assertEqual(plan['cpu_dtype'], 'fp32')
        self.assertEqual(plan['side_id'], 'cpu-fp32')
        self.assertEqual(plan['scope_mode'], 'full-model')
        self.assertTrue(plan['avoid_cpu_port'])
        self.assertEqual(plan['backend'], 'pytorch-transformers-eager-cpu')
        self.assertFalse(plan['repeat_capture_required'])

    def test_small_model_selects_fp64_and_native_cpu_framework(self):
        gib = 1024 ** 3
        plan = plan_cpu_reference(framework='Transformers', task='inference',
                                  param_count=600_000_000, host_ram_bytes=64 * gib)
        self.assertEqual(plan['cpu_dtype'], 'fp64')
        self.assertEqual(plan['side_id'], 'cpu-fp64')
        self.assertEqual(plan['scope_mode'], 'full-model')
        self.assertFalse(plan['avoid_cpu_port'])
        self.assertTrue(plan['same_framework_on_cpu'])

    def test_huge_diffusion_model_marks_bounded_scope(self):
        gib = 1024 ** 3
        plan = plan_cpu_reference(framework='Diffusers', task='inference', profile='nb-diffusion-v1',
                                  param_count=30_000_000_000, host_ram_bytes=64 * gib)
        self.assertEqual(plan['cpu_dtype'], 'fp32')
        self.assertEqual(plan['scope_mode'], 'bounded-layer-or-window')
        self.assertEqual(plan['backend'], 'diffusers-eager-cpu')


class RecipeLookupAndCannbotTests(unittest.TestCase):
    def test_recipe_lookup_redirects_cpu_vllm_and_matches_diffusion(self):
        cpu_vllm = lookup_recipe(hardware='CPU', task='inference', framework='vLLM')
        self.assertTrue(cpu_vllm['matched'])
        self.assertEqual(cpu_vllm['recipes'][0]['id'], 'vllm-inference-cpu-guard')
        self.assertTrue(cpu_vllm['recipes'][0]['avoid_cpu_port'])

        h3 = lookup_recipe(hardware='Ascend 910C', task='inference', framework='MiniMax-H3')
        self.assertTrue(h3['matched'])
        self.assertEqual(h3['recipes'][0]['profile'], 'nb-diffusion-v1')

        for fw in ('SGLang Diffusion', 'vLLM-Omni', 'xDiT', 'MindIE-SD'):
            rec = lookup_recipe(hardware='Ascend 910C', task='diffusion', framework=fw)
            self.assertTrue(rec['matched'], fw)
            self.assertEqual(rec['recipes'][0]['id'], 'diffusion-generation-all')
            cpu_plan = plan_cpu_reference(framework=fw, task='diffusion',
                                          param_count=1_300_000_000, host_ram_bytes=64 * (1024 ** 3))
            self.assertTrue(cpu_plan['avoid_cpu_port'], fw)
            self.assertEqual(cpu_plan['backend'], 'diffusers-eager-cpu', fw)

    def test_cannbot_plan_and_ingest_into_kernel_check_spec(self):
        handoff = dict(
            issue='H11',
            operator=dict(name='fused_rmsnorm', side='A', call_site='vllm_ascend.ops.rmsnorm'),
            shapes=[dict(tokens=47, hidden=5120, dtype='bf16', reduction=5120)],
            reference_semantics=dict(source='transformers RMSNorm', precision='fp32 intermediate'),
            operands=[dict(file='late-operands.npz', sha256='a' * 64)],
            entry='required',
        )
        req = cannbot_handoff.plan_cannbot_task(
            handoff,
            output_dir='result/optimize/rmsnorm/cannbot',
            target_device='Ascend 910C',
            preferred_backend='triton-ascend',
            bound=0.05,
            cann_version='9.1.0',
        )
        self.assertEqual(req['kind'], 'cannbot-operator-request')
        self.assertTrue(req['precision_contract']['precision_first'])
        self.assertEqual(req['target']['cann_version'], '9.1.0')

        base_spec = dict(
            operator='fused_rmsnorm', dtype='bf16', reduction=5120,
            cases=[dict(id='captured-0', shape_class='captured', reference='ref.npy',
                        variants=dict(baseline='base.npy'))],
            timing=dict(unit='ms', conditions=dict(host='ascend-01'), variants=dict(baseline=[1.2, 1.1])),
        )
        candidates = dict(candidates=[dict(
            name='cannbot-triton-v1',
            backend='triton-ascend',
            source_files=['result/optimize/rmsnorm/cannbot/kernel.py'],
            override_entry='cannbot_rmsnorm:install_override',
            outputs={'captured-0': ['cand_r1.npy', 'cand_r2.npy']},
            timing_ms=[0.95, 0.96],
        )])
        ingested = cannbot_handoff.ingest_cannbot_candidates(req, candidates, base_spec=base_spec)
        self.assertIn('cannbot-triton-v1', ingested['kernel_spec']['cases'][0]['variants'])
        self.assertEqual(ingested['kernel_spec']['timing']['variants']['cannbot-triton-v1'], [0.95, 0.96])
        self.assertEqual(ingested['variants'][0]['producer'], 'cannbot')

        # Reserved variant names must be rejected
        bad = dict(candidates=[dict(candidates['candidates'][0], name='baseline')])
        with self.assertRaises(ValueError):
            cannbot_handoff.ingest_cannbot_candidates(req, bad, base_spec=base_spec)


class CompareMediaTests(unittest.TestCase):
    def test_video_ssim_psnr_temporal_feeds_nb_diffusion_v1(self):
        import numpy as np
        rng = np.random.default_rng(7)
        vid_a = rng.uniform(0.0, 1.0, size=(4, 24, 24, 3)).astype(np.float32)
        vid_b = np.clip(vid_a + rng.normal(0.0, 0.002, size=vid_a.shape), 0.0, 1.0).astype(np.float32)
        report = compare_media.compare_media(vid_a, vid_b, sides=('ascend-910c', 'nvidia-h200'))
        self.assertEqual(report['kind'], 'scalar-metrics')
        self.assertEqual(report['frames'], 4)
        self.assertGreater(report['metrics']['frame_ssim_mean'], 0.99)
        self.assertGreater(report['metrics']['frame_psnr_mean'], 45.0)
        self.assertGreater(report['metrics']['temporal_diff_cosine'], 0.999)

        exact = dict(kind='exact-checks', checks={'noise-sha256': True}, missing=[])
        verdict = acceptance.evaluate([('media', report), ('exact', exact)],
                                      profile='nb-diffusion-v1', dtype='bf16',
                                      require_numeric=True, expected_sides=('ascend-910c', 'nvidia-h200'))
        self.assertEqual(verdict['verdict'], 'pass')

        # Degraded video should fail nb-diffusion-v1
        vid_bad = np.clip(vid_a + rng.normal(0.0, 0.25, size=vid_a.shape), 0.0, 1.0).astype(np.float32)
        bad_report = compare_media.compare_media(vid_a, vid_bad, sides=('ascend-910c', 'nvidia-h200'))
        bad_verdict = acceptance.evaluate([('media', bad_report), ('exact', exact)],
                                          profile='nb-diffusion-v1', dtype='bf16',
                                          require_numeric=True, expected_sides=('ascend-910c', 'nvidia-h200'))
        self.assertEqual(bad_verdict['verdict'], 'fail')
        self.assertIn('frame_ssim_mean', bad_verdict['failing'])
        self.assertIn('frame_psnr_mean', bad_verdict['failing'])

    def test_compare_tensors_diffusion_stages_feed_acceptance_and_triage(self):
        import numpy as np
        import compare_tensors
        sys.path.insert(0, str(ROOT / 'skills' / 'precision-repair' / 'scripts'))
        import triage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a_arr = np.linspace(0.1, 1.0, 64, dtype=np.float32).reshape(4, 4, 4)
            b_close = (a_arr + 0.001).astype(np.float32)
            b_far = (-a_arr).astype(np.float32)
            np.save(root / 'a.npy', a_arr)
            np.save(root / 'b_close.npy', b_close)
            np.save(root / 'b_far.npy', b_far)

            common = {'model': 'H3', 'inputs': 'noise-v1', 'numerics': 'bf16', 'scope': 'step-0'}
            contract = {
                'kind': 'tensors', 'schema_version': 2, 'stage': 'diffusion-step',
                'thresholds': None, 'expected_ranks': {'ascend-910c': [0], 'nvidia-h200': [0]},
                'common': common,
                'tensors': [{'name': 'dit_t0', 'shape': [4, 4, 4], 'present': True}],
            }
            (root / 'env.json').write_text(json.dumps({'rank': 0, 'versions': {'torch': '2.9.0'}, 'actual': common}))
            (root / 'status.json').write_text(json.dumps({'rank': 0, 'status': 'completed'}))
            def _manifest(side, npy_name):
                return {
                    'kind': 'tensors', 'schema_version': 2, 'stage': 'diffusion-step',
                    'side': side, 'common': common, 'expected_ranks': [0],
                    'ranks': [{'rank': 0, 'environment': 'env.json', 'status': 'status.json'}],
                    'tensors': [{
                        'name': 'dit_t0', 'shape': [4, 4, 4], 'present': True,
                        'shards': [{'offset': 0, 'value': {'path': npy_name, 'dtype': 'float32', 'shape': [4, 4, 4]}}],
                    }],
                }
            c_path = root / 'contract.json'
            a_path = root / 'side_a.json'
            b_ok_path = root / 'side_b_ok.json'
            b_bad_path = root / 'side_b_bad.json'
            c_path.write_text(json.dumps(contract))
            a_path.write_text(json.dumps(_manifest('ascend-910c', 'a.npy')))
            b_ok_path.write_text(json.dumps(_manifest('nvidia-h200', 'b_close.npy')))
            b_bad_path.write_text(json.dumps(_manifest('nvidia-h200', 'b_far.npy')))

            rep_ok = compare_tensors.compare(c_path, a_path, b_ok_path)
            self.assertEqual(rep_ok['status'], 'no_thresholds', rep_ok)
            self.assertEqual(rep_ok['stage'], 'diffusion-step')
            rep_nf = compare_tensors.compare(c_path, a_path, b_ok_path, mode='nonfinite')
            self.assertEqual(rep_nf['status'], 'no_thresholds')

            exact = dict(kind='exact-checks', checks={'noise-sha256': True, 'nan-inf-free': True}, missing=[])
            acc_ok = acceptance.evaluate([('step', rep_ok), ('exact', exact)],
                                         profile='nb-diffusion-v1', dtype='bf16',
                                         require_numeric=True, expected_sides=('ascend-910c', 'nvidia-h200'))
            self.assertEqual(acc_ok['verdict'], 'pass')

            rep_bad = compare_tensors.compare(c_path, a_path, b_bad_path)
            acc_bad = acceptance.evaluate([('step', rep_bad), ('exact', exact)],
                                          profile='nb-diffusion-v1', dtype='bf16',
                                          require_numeric=True, expected_sides=('ascend-910c', 'nvidia-h200'))
            self.assertEqual(acc_bad['verdict'], 'fail')
            self.assertIn('diffusion_step_cosine', acc_bad['failing'])
            tri = triage.triage(acc_bad, [('step', rep_bad)])
            self.assertEqual(tri['verdict'], 'fail')
            self.assertTrue(any('diffusion_step_cosine' in (c.get('evidence', {}).get('checks') or [])
                                for c in tri['candidates']))


if __name__ == '__main__':
    unittest.main()
