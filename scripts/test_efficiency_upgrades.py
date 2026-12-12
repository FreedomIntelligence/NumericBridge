import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'skills' / 'precision-compare' / 'scripts' / 'adapters'))

from tools.bootstrap_case import bootstrap_case  # noqa: E402
from tools.case_state import summarize_telemetry, validate as validate_state  # noqa: E402
from tools.check_env_parity import check_parity  # noqa: E402
from tools.record_run import extract_error_excerpt  # noqa: E402
import diffusion_capture  # noqa: E402
import vllm_capture  # noqa: E402


class EfficiencyUpgradesTests(unittest.TestCase):
    def test_extract_error_excerpt_strips_tqdm_and_keeps_traceback(self):
        noisy = '\n'.join([
            'Loading checkpoint shards:   0%|          | 0/4 [00:00<?, ?it/s]\rLoading checkpoint shards: 100%|██████████| 4/4 [00:02<00:00,  2.00it/s]',
            'WARNING: repeated warning',
            'WARNING: repeated warning',
            'WARNING: repeated warning',
            'Traceback (most recent call last):',
            '  File "run.py", line 42, in <module>',
            '    out = model(x)',
            'RuntimeError: ACL_ERROR_RT_MEMORY_ALLOCATION',
        ])
        excerpt = extract_error_excerpt(noisy, max_lines=10)
        self.assertFalse(any('Loading checkpoint shards' in line for line in excerpt))
        self.assertEqual(excerpt.count('WARNING: repeated warning'), 1)
        self.assertIn('RuntimeError: ACL_ERROR_RT_MEMORY_ALLOCATION', excerpt)

    def test_check_env_parity_catches_skew_and_allows_cpu_reference(self):
        env_a = dict(
            backend='cann',
            framework=dict(status='observed', name='vllm', value='0.18.0+empty'),
            torch=dict(status='observed', name='torch', value='2.9.0'),
            libraries=dict(transformers='5.3.0', peft='0.20.0'),
        )
        env_b = dict(
            backend='cuda',
            framework=dict(status='observed', name='vllm', value='0.18.0+cu128'),
            torch=dict(status='observed', name='torch', value='2.9.0+cu128'),
            libraries=dict(transformers='4.57.0', peft='0.20.0'),
        )
        skew = check_parity(env_a, env_b)
        self.assertEqual(skew['status'], 'mismatch')
        self.assertEqual([m['library'] for m in skew['mismatches']], ['transformers'])

        env_cpu = dict(
            backend='cpu',
            framework=dict(status='observed', name='transformers', value='5.3.0'),
            torch=dict(status='observed', name='torch', value='2.9.0+cpu'),
            libraries=dict(transformers='5.3.0', peft='0.20.0'),
        )
        cpu_ok = check_parity(env_a, env_cpu)
        self.assertEqual(cpu_ok['status'], 'ok')
        self.assertEqual(len(cpu_ok['intentional_diffs']), 1)

    def test_bootstrap_case_paired_and_diffusion_cpu_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            paired_dir = Path(tmp) / 'paired'
            res = bootstrap_case(
                paired_dir,
                model='Qwen/Qwen3-0.6B',
                framework='vLLM',
                task='inference',
                sides=['ascend-910c', 'nvidia-h200'],
                dtype='bf16',
            )
            self.assertEqual(res['status'], 'bootstrapped')
            self.assertTrue((paired_dir / 'plan.json').is_file())
            self.assertTrue((paired_dir / 'case-state.json').is_file())
            self.assertTrue((paired_dir / 'recipe-lookup.json').is_file())
            self.assertIn('vllm-inference-ascend', res['recipes']['side_a'])
            self.assertIn('vllm-inference-nvidia', res['recipes']['side_b'])

            diff_dir = Path(tmp) / 'h3'
            res2 = bootstrap_case(
                diff_dir,
                model='MiniMax-H3',
                framework='Diffusers',
                task='inference',
                sides=['ascend-910c'],
                dtype='bf16',
                mode='cpu-ref',
                profile='nb-diffusion-v1',
                cpu_dtype='fp32',
                param_count=8_000_000_000,
                host_ram_bytes=96 * (1024 ** 3),
            )
            self.assertEqual(res2['profile'], 'nb-diffusion-v1')
            self.assertEqual(res2['cpu_dtype'], 'fp32')
            self.assertTrue((diff_dir / 'cpu-reference-plan.json').is_file())
            self.assertTrue((diff_dir / 'contracts' / 'diffusion-step.json').is_file())

    def test_adapters_helpers_and_case_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            noise_path = Path(tmp) / 'noise.npy'
            info = diffusion_capture.init_noise([1, 4, 2, 8, 8], 42, noise_path)
            self.assertEqual(len(info['sha256']), 64)
            self.assertTrue(noise_path.is_file())

        aligned = vllm_capture.extract_prompt_target_logprobs(
            [101, 202, 303],
            [None, {202: -0.5}, {303: -1.25}],
        )
        self.assertEqual(aligned, [-0.5, -1.25])

        state = dict(
            status='in_progress', stage='comparison', next_action='Run acceptance',
            running_jobs=[], sessions=1,
            delivery_summary=dict(schema_version=1,
                                  original=dict(verdict='not_run', verification='not_run', evidence=[]),
                                  delivery=dict(outcome='partial', evidence=[]), candidates=[]),
            stage_telemetry=dict(stages=[
                dict(stage='environment', entered_at='2026-12-11T00:00:00Z', exited_at='2026-12-11T00:02:00Z',
                     attempts=2, command_wall_seconds=45.5, agent_turns=6,
                     token_usage=dict(input_tokens=12000, output_tokens=1500, cached_tokens=8000)),
            ]),
        )
        self.assertEqual(validate_state(state)['status'], 'ok')
        tel = summarize_telemetry(state)
        self.assertEqual(tel['total_retries'], 1)
        self.assertEqual(tel['total_agent_turns'], 6)
        self.assertEqual(tel['token_usage']['input_tokens'], 12000)

    def test_workflow_md_stays_lean_and_preserves_all_nine_stages(self):
        wf = (ROOT / 'skills' / 'numericbridge' / 'references' / 'workflow.md').read_text(encoding='utf-8')
        self.assertLess(len(wf), 8000, 'workflow.md router should stay lean (<8 KB)')
        snippets = wf.split('```xml\n')[1:]
        stage_ids = [
            stage.attrib['id'] for snippet in snippets
            for stage in ElementTree.fromstring('<workflow>' + snippet.split('```', 1)[0] + '</workflow>').findall('stage')
        ]
        self.assertEqual(stage_ids, [
            'request', 'community_lookup', 'environment', 'comparison',
            'diagnosis', 'repair', 'operator_optimization', 'delivery', 'community_contribution',
        ])

    def test_precision_repair_router_is_lean_and_summarize_log_condenses_pytest(self):
        from tools.summarize_log import summarize_log_text

        skill = (ROOT / 'skills' / 'precision-repair' / 'SKILL.md').read_text(encoding='utf-8')
        self.assertLess(len(skill), 6000, 'precision-repair SKILL.md router should stay lean (<6 KB)')
        for heading in ('## Diagnose', '## Hand off to optimization', '## Patch and verify', '## Declare contribution decisions'):
            self.assertIn(heading, skill)
        for stage_doc in ('stage-localize.md', 'stage-patch-verify.md', 'stage-decisions.md'):
            self.assertTrue((ROOT / 'skills' / 'precision-repair' / 'references' / stage_doc).is_file())

        verbose_log = '\n'.join(
            ['=== test session starts ===']
            + [f'DEBUG step {i} tensor norm=1.000' for i in range(400)]
            + [
                'Traceback (most recent call last):',
                'AssertionError: max abs diff 0.125 > 0.001',
                'FAILED tests/test_rms.py::test_bf16 - AssertionError: max abs diff 0.125 > 0.001',
                '========================= 1 failed, 12 passed in 3.21s =========================',
            ]
        )
        digest = summarize_log_text(verbose_log, tail=5, max_errors=5)
        self.assertEqual(digest['kind'], 'pytest')
        self.assertEqual(digest['total_lines'], 405)
        self.assertTrue(any('1 failed, 12 passed' in s for s in digest['test_summary']))
        self.assertTrue(any('AssertionError' in e for e in digest['error_highlights']))
        self.assertEqual(len(digest['tail_lines']), 5)

    def test_environment_receipt_parity_output_and_runtime_probe_distributions(self):
        from tools.environment_receipt import collect_environment, collect_parity_bundle, main as env_main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rec_a = root / 'env-a.json'
            par_a = root / 'parity-a.json'
            sha = 'a' * 64
            env_main([
                '--backend', 'cpu', '--framework', 'pip', '--no-plugin', '--bare-metal',
                '--include-source-state', '--parity-output', str(par_a),
                '--checkpoint-sha256', sha, '--output', str(rec_a),
            ])
            strict_doc = json.loads(rec_a.read_text(encoding='utf-8'))
            parity_doc = json.loads(par_a.read_text(encoding='utf-8'))
            self.assertNotIn('libraries', strict_doc)
            self.assertEqual(parity_doc['kind'], 'environment-parity-input')
            self.assertEqual(parity_doc['checkpoint_sha256'], sha)
            self.assertIn('libraries', parity_doc)

            # check_parity also reads runtime_probe.py `distributions` format
            probe_a = dict(backend='cuda', framework=dict(status='observed', name='vllm', value='0.18.0'),
                           distributions=dict(transformers=dict(version='5.3.0')))
            probe_b = dict(backend='cann', framework=dict(status='observed', name='vllm', value='0.18.0'),
                           distributions=dict(transformers=dict(version='4.57.0')))
            res = check_parity(probe_a, probe_b)
            self.assertEqual(res['status'], 'mismatch')
            self.assertEqual([m['library'] for m in res['mismatches']], ['transformers'])
            # Helper API also validates receipt and builds bundle
            b = collect_parity_bundle(collect_environment('cpu', 'pip', no_plugin=True, bare_metal=True))
            self.assertEqual(b['kind'], 'environment-parity-input')


if __name__ == '__main__':
    unittest.main()
