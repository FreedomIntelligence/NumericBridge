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
from tools.cpu_reference import plan_cpu_reference  # noqa: E402
from tools.workflow import init_plan  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
