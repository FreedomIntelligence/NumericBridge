"""Unit tests for cross-hardware upstream lineage recall, RC6 negative-transfer guard, and 3-axis taxonomy."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'skills' / 'precision-repair' / 'scripts'))

from community.records.search import HARDWARE_RULES
import diagnosis_state
from tools.community_search import search
import triage as triage_mod


def _fake_index():
    zero_sha = '0' * 64
    return dict(
        schema_version=1,
        kind='numericbridge-search-index',
        policy_version=2,
        observation_date='2026-06-30',
        sources=[
            dict(file='data/evaluations.json', sha256=zero_sha),
            dict(file='data/repairs.json', sha256=zero_sha),
            dict(file='data/relations.json', sha256=zero_sha),
        ],
        hardware_rules=HARDWARE_RULES,
        aliases=dict(
            hardware={'ascend 910c': 'Ascend 910C', 'h200': 'NVIDIA H200', 'b200': 'NVIDIA B200'},
            model={},
            model_size={},
            library={
                'vllm': 'vLLM',
                'vllm-ascend': 'vllm_ascend',
                'vllm_ascend': 'vllm_ascend',
                'megatron-lm': 'Megatron-LM',
            },
            task={},
        ),
        cases=[
            dict(
                id='case-gpu-vllm-isomorphic',
                title='vLLM paged attention mask off-by-one',
                category='repair',
                scope='Paged attention causal mask off-by-one under chunked prefill.',
                content={},
                source=dict(file='data/repairs.json', sha256=zero_sha),
                evidence=[],
                search_text='vllm paged attention mask off-by-one chunked prefill',
                configurations=[
                    dict(
                        id='cfg-gpu-vllm-1',
                        date='2026-05-15',
                        model='Qwen/Qwen3-8B',
                        model_architecture='Qwen3',
                        model_size='8B',
                        platforms=['NVIDIA H200'],
                        tasks=['inference'],
                        libraries=[dict(name='vLLM', version='0.8.5', keys=['vllm'])],
                        record=dict(kind='repair', id='rep-1'),
                        recommendation_gaps=[],
                        recommendations=[],
                        keys=dict(
                            hardware=['nvidia h200'],
                            model=['qwen/qwen3-8b', 'qwen3'],
                            library=['vllm'],
                        ),
                    )
                ],
                issues=[
                    dict(
                        id='iss-vllm-iso',
                        title='Paged attention skips causal mask on tail chunk',
                        classification='confirmed-defect',
                        taxonomy=dict(
                            root_cause='RC1_SEMANTICS_STATE',
                            error_propagation='EP2_SILENT_LOGIT_OUTPUT',
                            intervention='INT1_BUG_FIX',
                            hw_divergence_specific=False,
                        ),
                        record_ids=['rep-1'],
                    )
                ],
                solutions=[
                    dict(
                        id='sol-vllm-iso',
                        title='Apply causal mask on tail chunk',
                        solution_type='patch',
                        target=dict(library='vLLM'),
                        issue_ids=['iss-vllm-iso'],
                        verification_ids=['ver-1'],
                    )
                ],
            ),
            dict(
                id='case-gpu-vllm-rc6-hw-only',
                title='NVIDIA SM90 PTX register spill in FP8 GEMM',
                category='repair',
                scope='SM90-only PTX lowering defect in FP8 GEMM kernel.',
                content={},
                source=dict(file='data/repairs.json', sha256=zero_sha),
                evidence=[],
                search_text='nvidia sm90 ptx register spill fp8 gemm vllm',
                configurations=[
                    dict(
                        id='cfg-gpu-vllm-rc6',
                        date='2026-06-01',
                        model='Qwen/Qwen3-8B',
                        model_architecture='Qwen3',
                        model_size='8B',
                        platforms=['NVIDIA H200'],
                        tasks=['inference'],
                        libraries=[dict(name='vLLM', version='0.8.5', keys=['vllm'])],
                        record=dict(kind='repair', id='rep-2'),
                        recommendation_gaps=[],
                        recommendations=[],
                        keys=dict(
                            hardware=['nvidia h200'],
                            model=['qwen/qwen3-8b', 'qwen3'],
                            library=['vllm'],
                        ),
                    )
                ],
                issues=[
                    dict(
                        id='iss-vllm-sm90-rc6',
                        title='SM90 PTX wgmma lowering corrupts FP8 accumulator',
                        classification='confirmed-defect',
                        taxonomy=dict(
                            root_cause='RC6_BACKEND_HW_ADAPT',
                            error_propagation='EP2_SILENT_LOGIT_OUTPUT',
                            intervention='INT6_KERNEL_LOWERING_REWRITE',
                            hw_divergence_specific=True,
                        ),
                        record_ids=['rep-2'],
                    )
                ],
                solutions=[
                    dict(
                        id='sol-vllm-sm90-rc6',
                        title='Rewrite SM90 PTX fence',
                        solution_type='patch',
                        target=dict(library='vLLM'),
                        issue_ids=['iss-vllm-sm90-rc6'],
                        verification_ids=['ver-2'],
                    )
                ],
            ),
            dict(
                id='case-multi-hw-comparison-rc6',
                title='H200 vs Ascend 910C comparison with GPU-only SM90 RC6 defect',
                category='comparison',
                scope='Cross-hardware comparison where SM90 PTX bug is NVIDIA-only.',
                content={},
                source=dict(file='data/evaluations.json', sha256=zero_sha),
                evidence=[],
                search_text='h200 ascend 910c comparison sm90 fp8 vllm',
                configurations=[
                    dict(
                        id='cfg-cmp-gpu',
                        date='2026-06-05',
                        model='Qwen/Qwen3-32B',
                        model_architecture='Qwen3',
                        model_size='32B',
                        platforms=['NVIDIA H200'],
                        tasks=['inference'],
                        libraries=[dict(name='vLLM', version='0.8.5', keys=['vllm'])],
                        record=dict(kind='comparison', id='cmp-1'),
                        recommendation_gaps=[],
                        recommendations=[],
                        keys=dict(
                            hardware=['nvidia h200'],
                            model=['qwen/qwen3-32b', 'qwen3'],
                            library=['vllm'],
                        ),
                    ),
                    dict(
                        id='cfg-cmp-npu',
                        date='2026-06-05',
                        model='Qwen/Qwen3-32B',
                        model_architecture='Qwen3',
                        model_size='32B',
                        platforms=['Ascend 910C'],
                        tasks=['inference'],
                        libraries=[dict(name='vllm_ascend', version='0.8.5', keys=['vllm_ascend'])],
                        record=dict(kind='comparison', id='cmp-1'),
                        recommendation_gaps=[],
                        recommendations=[],
                        keys=dict(
                            hardware=['ascend 910c'],
                            model=['qwen/qwen3-32b', 'qwen3'],
                            library=['vllm_ascend'],
                        ),
                    ),
                ],
                issues=[
                    dict(
                        id='iss-cmp-gpu-only-rc6',
                        title='NVIDIA SM90-only fp8 kernel bug in H200 vs 910C run',
                        classification='confirmed-defect',
                        taxonomy=dict(
                            root_cause='RC6_BACKEND_HW_ADAPT',
                            error_propagation='EP2_SILENT_LOGIT_OUTPUT',
                            intervention='INT6_KERNEL_LOWERING_REWRITE',
                            hw_divergence_specific=True,
                        ),
                        record_ids=['cmp-1'],
                    )
                ],
                solutions=[
                    dict(
                        id='sol-cmp-gpu-only-rc6',
                        title='Fix SM90 fp8 kernel in vLLM',
                        solution_type='patch',
                        target=dict(library='vLLM'),
                        issue_ids=['iss-cmp-gpu-only-rc6'],
                        verification_ids=['ver-cmp'],
                    )
                ],
            ),
            dict(
                id='case-npu-vllm-ascend-rc6',
                title='Ascend CANN FIA attention requires contiguous K/V',
                category='repair',
                scope='Ascend 910C FIA attention corrupts non-contiguous K/V.',
                content={},
                source=dict(file='data/repairs.json', sha256=zero_sha),
                evidence=[],
                search_text='ascend cann fia attention contiguous vllm_ascend',
                configurations=[
                    dict(
                        id='cfg-npu-va-rc6',
                        date='2026-06-10',
                        model='DeepSeek-V3',
                        model_architecture='DeepSeek',
                        model_size='671B',
                        platforms=['Ascend 910C'],
                        tasks=['inference'],
                        libraries=[dict(name='vllm_ascend', version='0.8.5', keys=['vllm_ascend'])],
                        record=dict(kind='repair', id='rep-3'),
                        recommendation_gaps=[],
                        recommendations=[],
                        keys=dict(
                            hardware=['ascend 910c'],
                            model=['deepseek-v3', 'deepseek'],
                            library=['vllm_ascend'],
                        ),
                    )
                ],
                issues=[
                    dict(
                        id='iss-va-cann-rc6',
                        title='Ascend FIA attention corrupts non-contiguous key tensor',
                        classification='confirmed-defect',
                        taxonomy=dict(
                            root_cause='RC6_BACKEND_HW_ADAPT',
                            error_propagation='EP2_SILENT_LOGIT_OUTPUT',
                            intervention='INT1_BUG_FIX',
                            hw_divergence_specific=True,
                        ),
                        record_ids=['rep-3'],
                    )
                ],
                solutions=[
                    dict(
                        id='sol-va-cann-rc6',
                        title='Call key.contiguous() before FIA attention',
                        solution_type='patch',
                        target=dict(library='vllm_ascend'),
                        issue_ids=['iss-va-cann-rc6'],
                        verification_ids=['ver-3'],
                    )
                ],
            ),
            dict(
                id='case-gpu-megatron-shard',
                title='Megatron-LM distributed optimizer shard order mismatch',
                category='repair',
                scope='Mixed-dtype checkpoint shard order mismatch.',
                content={},
                source=dict(file='data/repairs.json', sha256=zero_sha),
                evidence=[],
                search_text='megatron-lm distributed optimizer checkpoint shard order',
                configurations=[
                    dict(
                        id='cfg-gpu-meg-1',
                        date='2026-05-01',
                        model='Qwen/Qwen3-32B',
                        model_architecture='Qwen3',
                        model_size='32B',
                        platforms=['NVIDIA H200'],
                        tasks=['rl', 'sft'],
                        libraries=[dict(name='Megatron-LM', version='0.11', keys=['megatron-lm'])],
                        record=dict(kind='repair', id='rep-4'),
                        recommendation_gaps=[],
                        recommendations=[],
                        keys=dict(
                            hardware=['nvidia h200'],
                            model=['qwen/qwen3-32b', 'qwen3'],
                            library=['megatron-lm'],
                        ),
                    )
                ],
                issues=[
                    dict(
                        id='iss-meg-shard',
                        title='Distributed optimizer shard order mismatch',
                        classification='confirmed-defect',
                        taxonomy=dict(
                            root_cause='RC1_SEMANTICS_STATE',
                            error_propagation='EP1_SCALAR_MASKING',
                            intervention='INT1_BUG_FIX',
                            hw_divergence_specific=False,
                        ),
                        record_ids=['rep-4'],
                    )
                ],
                solutions=[
                    dict(
                        id='sol-meg-shard',
                        title='Align shard ordering',
                        solution_type='patch',
                        target=dict(library='Megatron-LM'),
                        upstream_status=dict(pr_url='https://github.com/NVIDIA/Megatron-LM/pull/5835', state='merged'),
                        issue_ids=['iss-meg-shard'],
                        verification_ids=['ver-4'],
                    )
                ],
            ),
        ],
    )


class CrossHwTaxonomyTest(unittest.TestCase):
    def test_npu_recalls_upstream_gpu_isomorphic_and_filters_gpu_rc6(self):
        idx = _fake_index()
        req = dict(hardware='Ascend 910C', model='Llama-4-Scout', library='vllm-ascend', task='inference')
        res = search(idx, req, defect_limit=10, include_upstream_lineage=True)
        ids = [d['issue_id'] for d in res['known_defects']]
        # Same-library Ascend RC6 must be kept (same hardware family 'npu')
        self.assertIn('iss-va-cann-rc6', ids)
        # Upstream GPU vLLM isomorphic (RC1) must be recalled for vllm_ascend!
        self.assertIn('iss-vllm-iso', ids)
        # Upstream GPU SM90-only RC6 (both standalone AND inside multi-HW comparison) must be FILTERED OUT!
        self.assertNotIn('iss-vllm-sm90-rc6', ids)
        self.assertNotIn('iss-cmp-gpu-only-rc6', ids)

        iso = next(d for d in res['known_defects'] if d['issue_id'] == 'iss-vllm-iso')
        self.assertEqual(iso['match_scope'], 'upstream_library')
        self.assertTrue(iso.get('upstream_lineage'))
        self.assertEqual(iso['taxonomy']['root_cause'], 'RC1_SEMANTICS_STATE')

        # Same-family GPU query on NVIDIA B200 MUST still see NVIDIA H200 RC6 defects
        res_gpu = search(idx, dict(hardware='NVIDIA B200', model='Llama-4-Scout', library='vLLM', task='inference'))
        gpu_ids = [d['issue_id'] for d in res_gpu['known_defects']]
        self.assertIn('iss-vllm-sm90-rc6', gpu_ids)
        self.assertIn('iss-cmp-gpu-only-rc6', gpu_ids)

    def test_missing_hardware_still_blocks_upstream_rc6_negative_transfer(self):
        idx = _fake_index()
        res = search(idx, dict(library='vllm-ascend', query='fp8'), defect_limit=10, include_upstream_lineage=True)
        ids = [d['issue_id'] for d in res['known_defects']]
        self.assertNotIn('iss-vllm-sm90-rc6', ids)
        self.assertNotIn('iss-cmp-gpu-only-rc6', ids)

    def test_underscore_library_variant_and_upstream_pr_guidance(self):
        idx = _fake_index()
        # mindspeed_llm is NOT in aliases['library'], must still recall Megatron-LM via normalized UPSTREAM_LIBRARIES
        res = search(idx, dict(hardware='Ascend 910C', library='mindspeed_llm', task='rl'), include_upstream_lineage=True)
        ids = [d['issue_id'] for d in res['known_defects']]
        self.assertIn('iss-meg-shard', ids)
        meg = next(d for d in res['known_defects'] if d['issue_id'] == 'iss-meg-shard')
        self.assertIn('downstream port may still be required', meg['guidance'])

        acc = dict(verdict='fail', profile='rl', failing=['objective_rel'],
                   checks=[dict(name='objective_rel', value=0.25, result='fail')])
        tri = triage_mod.triage(acc, (), community=res)
        meg_cand = next(c for c in tri['candidates'] if (c.get('evidence') or {}).get('issue') == 'iss-meg-shard')
        self.assertIn('downstream port may still be required', meg_cand['check'])

    def test_ablation_flag_disables_upstream_lineage(self):
        idx = _fake_index()
        req = dict(hardware='Ascend 910C', model='Llama-4-Scout', library='vllm-ascend', task='inference')
        res = search(idx, req, defect_limit=10, include_upstream_lineage=False)
        ids = [d['issue_id'] for d in res['known_defects']]
        self.assertIn('iss-va-cann-rc6', ids)
        self.assertNotIn('iss-vllm-iso', ids)

    def test_triage_surfaces_upstream_prior_and_taxonomy(self):
        idx = _fake_index()
        req = dict(hardware='Ascend 910C', model='Llama-4-Scout', library='vllm-ascend', task='inference')
        comm = search(idx, req, defect_limit=10, include_upstream_lineage=True)
        acc = dict(verdict='fail', profile='inference', failing=['target_logprob_mae'], checks=[])
        tri = triage_mod.triage(acc, (), community=comm)
        upstream_cands = [c for c in tri['candidates'] if (c.get('evidence') or {}).get('upstream_lineage')]
        self.assertEqual(len(upstream_cands), 1)
        self.assertEqual(upstream_cands[0]['evidence']['taxonomy']['root_cause'], 'RC1_SEMANTICS_STATE')
        self.assertIn('hardware-specific (RC6)', upstream_cands[0]['check'])

    def test_diagnosis_state_all_empirical_enums_and_validation(self):
        with tempfile.TemporaryDirectory() as td:
            st_path = Path(td) / 'diagnosis.json'
            acc = dict(verdict='fail', profile='inference', failing=['target_logprob_mae'], route='diagnose')
            diagnosis_state.init(st_path, acc, case='test-case')
            state = diagnosis_state._read(st_path)
            for ep in (
                'EP1_SCALAR_MASKING', 'EP2_SILENT_LOGIT_OUTPUT', 'EP3_NAN_INF_EXPLOSION',
                'EP4_NONDET_EXEC_DRIFT', 'EP5_RL_SCORE_TRAIN_INSTAB', 'EP6_GUARDED_CORRUPTION',
            ):
                diagnosis_state.conclude(
                    state,
                    'supported_defect',
                    f'Verified {ep}',
                    root_cause='RC2_IMPL_LAYOUT',
                    error_propagation=ep,
                    intervention='INT1_BUG_FIX',
                    hw_divergence_specific='true',
                )
                self.assertEqual(state['conclusion']['taxonomy']['error_propagation'], ep)
            self.assertTrue(state['conclusion']['taxonomy']['hw_divergence_specific'])
            md = diagnosis_state.render(state)
            self.assertIn('Taxonomy: root_cause=RC2_IMPL_LAYOUT', md)

            with self.assertRaises(ValueError):
                diagnosis_state.conclude(state, 'supported_defect', 'bad rc', root_cause='RC99_INVALID')
            with self.assertRaises(ValueError):
                diagnosis_state.conclude(state, 'supported_defect', 'bad ep', error_propagation='EP1_SILENT_METRIC_DRIFT')

    def test_soft_query_fallback_preserves_term_priority_and_rc6_guard(self):
        idx = _fake_index()
        # 1. Exact query match on upstream vLLM ranks ahead of non-matching same-lib vllm_ascend fallback
        req_match = dict(hardware='Ascend 910C', model='Llama-4-Scout', library='vllm-ascend', task='inference', query='chunked')
        res_match = search(idx, req_match, defect_limit=10, include_upstream_lineage=True)
        defects = res_match['known_defects']
        self.assertGreaterEqual(len(defects), 2)
        self.assertEqual(defects[0]['issue_id'], 'iss-vllm-iso')
        self.assertNotIn('query_fallback', defects[0])
        fb = next(d for d in defects if d['issue_id'] == 'iss-va-cann-rc6')
        self.assertTrue(fb.get('query_fallback'))
        # Cross-family GPU RC6 remains blocked even during soft fallback
        ids_match = [d['issue_id'] for d in defects]
        self.assertNotIn('iss-vllm-sm90-rc6', ids_match)
        self.assertNotIn('iss-cmp-gpu-only-rc6', ids_match)

        # 2. Unmatched query on library-anchored request falls back in tier order instead of returning []
        req_miss = dict(hardware='Ascend 910C', model='Llama-4-Scout', library='vllm-ascend', task='inference', query='rare_op_xyz')
        res_miss = search(idx, req_miss, defect_limit=10, include_upstream_lineage=True)
        self.assertEqual(res_miss['matches'], [])
        self.assertEqual(res_miss['related'], [])
        miss_ids = [d['issue_id'] for d in res_miss['known_defects']]
        self.assertEqual(miss_ids[:2], ['iss-va-cann-rc6', 'iss-vllm-iso'])
        self.assertNotIn('iss-vllm-sm90-rc6', miss_ids)
        self.assertNotIn('iss-cmp-gpu-only-rc6', miss_ids)
        self.assertTrue(all(d.get('query_fallback') is True for d in res_miss['known_defects']))

        # 3. Unanchored keyword-only search (no library/model) keeps strict term filtering
        res_kw_only = search(idx, dict(query='rare_op_xyz'), defect_limit=10, include_upstream_lineage=True)
        self.assertEqual(res_kw_only['known_defects'], [])


if __name__ == '__main__':
    unittest.main()
