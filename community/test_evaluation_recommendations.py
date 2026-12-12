"""Exercise evaluation eligibility through catalog validation and published search."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from community.normalize import normalize_draft
from community.records.catalog import Catalog
from community.records.validation import validate_evaluations
from scripts.export_statistics import export
from tools.community_search import load_index, search


DATE = '2026-01-02'
REQUEST = dict(hardware='CPU', model='Fixture model', library='Fixture engine', version='1.0', task='inference')


def evaluation(**fields):
    def side(identity):
        return dict(id=identity, label=identity, hardware=REQUEST['hardware'], settings={},
                    libraries=[dict(name=REQUEST['library'], version=REQUEST['version'])],
                    frameworks=[REQUEST['library']])

    return dict(id='paired-evaluation', date=DATE, title='Synthetic paired evaluation', task=REQUEST['task'],
                status='completed', acceptance=dict(verdict='pass'), model=dict(name=REQUEST['model'], revision='v1'),
                summary='Compare outputs on a synthetic fixture.', sides=[side('a'), side('b')], common=[],
                differences=[], notes=[], archive=None, evidence=[dict(label='Fixture', url='evidence/fixture.json')],
                comparisons=[dict(id='paired', title='Paired', scope='Synthetic inputs', side_ids=['a', 'b'],
                                  metrics=[dict(id='mismatch', label='Mismatches', unit='output', value=0)],
                                  coverage=[dict(label='Inputs', observed=8, expected=8, unit='sample')])]) | fields


def write_site(site, *records):
    (site / 'data').mkdir(parents=True, exist_ok=True)
    (site / 'evidence').mkdir(exist_ok=True)
    payload = b'{"mismatches":0}'
    (site / 'evidence/fixture.json').write_bytes(payload)
    evidence = [dict(file='evidence/fixture.json', sha256=sha256(payload).hexdigest())]
    case = dict(kind='case', id='fixture-case')
    request = dict(hardware=REQUEST['hardware'], model=REQUEST['model'], framework=REQUEST['library'],
                   task=REQUEST['task'], goal='Compare outputs')
    relations = dict(entities=[dict(case, scope='Fixture', evidence=evidence,
                                    details=dict(title='Fixture case', sources=[], request=request))] if records else [],
                     links=[dict(id='includes-' + r['id'], relation='includes', scope='Fixture', evidence=evidence,
                                 **{'from': case, 'to': dict(kind='comparison', id=r['id'])}) for r in records])
    survey = dict(updated_at=DATE, branches=[dict(branch='survey/fixture', commit='1' * 40)],
                  sources=[dict(id='fixture-source')], models=[dict(id='fixture-model')],
                  records=[dict(id='fixture-view', model_id='fixture-model', comparison_kind='native-reference',
                                label='Fixture view', scope='Synthetic', metrics=[], source=dict(
                                    id='fixture-source', commit='1' * 40, json_pointer='',
                                    url='https://example.org/' + '1' * 40))],
                  coverage=dict(recorded_views=1, numeric_metrics=0, branches=1, unique_source_files=1,
                                raw_json_sources=1))
    for name, body in dict(evaluations=dict(updated_at=DATE, evaluations=records),
                           repairs=dict(updated_at=DATE, repairs=[], library_groups=[]), relations=relations,
                           differences=survey, **{'differences-raw': dict(sources={'fixture-source': {}})}).items():
        (site / 'data' / (name + '.json')).write_text(json.dumps(dict(schema_version=1, **body)), encoding='utf-8')


class EvaluationRecommendationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.site = Path(temporary.name) / 'site'

    def test_legacy_acceptance_pass_and_gap_still_recommend(self):
        for acceptance in ('passed', dict(verdict='pass'), dict(verdict='gap')):
            with self.subTest(acceptance=acceptance):
                write_site(self.site, evaluation(acceptance=acceptance))
                self.assertEqual(validate_evaluations(self.site), 1)
                result = Catalog(self.site).search(REQUEST)
                self.assertEqual(result['status'], 'matched')
                self.assertEqual(result['recommendation']['basis'], 'recorded-numerical-acceptance')
                record = result['recommendation']['configuration']['record']
                self.assertEqual(record['acceptance'], acceptance)
                self.assertNotIn('recommendation_eligible', record)

    def test_report_only_is_retrievable_from_published_index_without_recommendations(self):
        record = evaluation(recommendation_eligible=False, acceptance=dict(verdict='pass', passed=True))
        write_site(self.site, record)
        for module, args in [('scripts', ['export-search']), ('scripts', ['export-search', '--check']),
                             ('community.records', ['validate'])]:
            subprocess.run([sys.executable, '-B', '-m', module, *args, '--site', str(self.site)],
                           check=True, capture_output=True, text=True)
        index, _ = load_index(self.site / 'data/search-index.json')
        result = search(index, REQUEST | {'query': 'mismatches'})
        self.assertEqual(result['status'], 'matched')
        self.assertEqual([match['id'] for match in result['matches']], ['fixture-case'])
        self.assertEqual(len(result['matches'][0]['configurations']), 2)
        self.assertIsNone(result['recommendation'])
        self.assertEqual(result['recommendations'], [])
        self.assertIn('report-only', result['recommendation_gaps'])
        for config in result['matches'][0]['configurations']:
            self.assertEqual(config['record']['status'], 'completed')
            self.assertEqual(config['record']['acceptance'], record['acceptance'])
            self.assertIs(config['record']['recommendation_eligible'], False)
            self.assertEqual(config['recommendation_gaps'], ['report-only'])
        self.assertEqual(search(index, REQUEST | {'version': '2.0'}, allow_alternatives=True)['alternatives'], [])
        self.assertEqual(Catalog(self.site).case_bundle('fixture-case')['records'][0]['record'], record)

    def test_report_only_does_not_block_another_eligible_evaluation_in_the_same_case(self):
        write_site(self.site, evaluation(recommendation_eligible=False), evaluation(id='eligible-evaluation'))
        result = Catalog(self.site).search(REQUEST)
        self.assertEqual([match['id'] for match in result['matches']], ['fixture-case'])
        self.assertEqual({config['record']['id'] for config in result['matches'][0]['configurations']},
                         {'paired-evaluation', 'eligible-evaluation'})
        self.assertEqual({option['configuration']['record']['id'] for option in result['recommendations']},
                         {'eligible-evaluation'})

    def test_explicit_true_leaves_existing_gates_in_force(self):
        for fields, gap in [({'status': 'partial'}, 'incomplete-workload'),
                            ({'acceptance': {'verdict': 'fail'}}, 'no-recorded-numerical-acceptance')]:
            with self.subTest(gap=gap):
                write_site(self.site, evaluation(recommendation_eligible=True, **fields))
                self.assertEqual(validate_evaluations(self.site), 1)
                result = Catalog(self.site).search(REQUEST)
                self.assertEqual(result['status'], 'matched')
                self.assertIsNone(result['recommendation'])
                self.assertIn(gap, result['recommendation_gaps'])
                self.assertNotIn('report-only', result['recommendation_gaps'])
        write_site(self.site, evaluation(recommendation_eligible=True))
        result = Catalog(self.site).search(REQUEST)
        self.assertIs(result['recommendation']['configuration']['record']['recommendation_eligible'], True)

    def test_invalid_flag_types_are_rejected(self):
        for value in (None, 0, 1, 'true', 'false', [], {}):
            with self.subTest(value=value):
                write_site(self.site, evaluation(recommendation_eligible=value))
                for validate in (validate_evaluations, Catalog):
                    with self.assertRaisesRegex(ValueError, 'paired-evaluation: recommendation_eligible must be a boolean'):
                        validate(self.site)

    def test_review_and_statistics_projections_preserve_optional_flag(self):
        base = self.site.parent / 'base'
        write_site(base)
        for flag in ({}, {'recommendation_eligible': False}, {'recommendation_eligible': True}):
            with self.subTest(flag=flag):
                record = evaluation(archive=dict(revision='1' * 40, prefix='fixture/', replay_cases=1), **flag)
                write_site(self.site, record)
                summary = normalize_draft({'additions': {'evaluations': {'evaluations': [record]}}})['evaluations'][0]
                self.assertIs(summary['acceptance_passed'], True)
                statistics = export(base / 'data/evaluations.json', self.site / 'data/evaluations.json')['evaluations'][0]
                for projection in (summary, statistics):
                    self.assertEqual({k: v for k, v in projection.items() if k == 'recommendation_eligible'}, flag)

    def test_v5_issues_solutions_metrics_upstream_status_and_fixed_upstream_search(self):
        from hashlib import sha256
        from community.records.search import compile_index

        write_site(self.site, evaluation(id='eval-roll'))
        # Write v5 submission evidence files for an issue (fixed_upstream) + a patch candidate (unmerged)
        ev_dir = self.site / 'evidence' / 'submissions'
        ev_dir.mkdir(parents=True, exist_ok=True)
        issue_doc = {
            'trigger': 'Multi-rank FSDP2 generate on PEFT LoRA actor',
            'observed': 'DTensor mixing error at aten.mul.Tensor on rank 0',
            'expected': 'Root FSDP2 hook gathers weights before child linear op',
            'contribution_decision': {'decision': 'fixed_upstream', 'fixed_in': 'v0.5.0', 'reason': 'Fixed on main'},
        }
        issue_bytes = (json.dumps(issue_doc, indent=2) + '\n').encode('utf-8')
        issue_path = 'evidence/submissions/v5-issue.json'
        (self.site / issue_path).write_bytes(issue_bytes)
        issue_sha = sha256(issue_bytes).hexdigest()

        cand_doc = {
            'change': 'Call register_fsdp_forward_method(model, "generate") after sharding',
            'scope': '2-rank FSDP2 rollout on Ascend 910C and NVIDIA H200',
            'verification': {
                'execution': 'native',
                'baseline': {'verdict': 'fail', 'summary': '2/2 ranks failed'},
                'patched': {'verdict': 'pass', 'summary': '0/2 ranks failed'},
                'metrics': [{'id': 'failed-ranks', 'before': 2, 'after': 0, 'unit': 'rank'}],
            },
        }
        cand_bytes = (json.dumps(cand_doc, indent=2) + '\n').encode('utf-8')
        cand_path = 'evidence/submissions/v5-cand.json'
        (self.site / cand_path).write_bytes(cand_bytes)
        cand_sha = sha256(cand_bytes).hexdigest()

        rels_path = self.site / 'data' / 'relations.json'
        rels = json.loads(rels_path.read_text(encoding='utf-8'))
        rels['entities'].extend([
            {
                'id': 'v5-issue', 'kind': 'issue', 'scope': issue_doc['trigger'],
                'evidence': [{'file': issue_path, 'sha256': issue_sha}],
                'details': {'title': 'FSDP2 generate bypasses root hooks',
                            'sources': [{'file': issue_path, 'sha256': issue_sha, 'pointer': '/observed'}],
                            'classification': 'confirmed-defect', 'limitations': []},
            },
            {
                'id': 'v5-cand', 'kind': 'candidate', 'scope': cand_doc['scope'],
                'evidence': [{'file': cand_path, 'sha256': cand_sha}],
                'details': {'title': 'Register generate with FSDP2',
                            'sources': [{'file': cand_path, 'sha256': cand_sha, 'pointer': '/verification'}],
                            'solution_type': 'patch',
                            'target': {'library': 'vLLM', 'version': 'main', 'commit': 'a' * 40},
                            'applicability': cand_doc['scope'],
                            'evidence_level': 'runtime-tested-in-scope',
                            'decision': 'not-recorded', 'limitations': []},
            },
        ])
        rels['links'].extend([
            {'id': 'inc-issue', 'relation': 'includes',
             'from': {'kind': 'case', 'id': 'fixture-case'}, 'to': {'kind': 'issue', 'id': 'v5-issue'},
             'scope': 'issue', 'evidence': [{'file': issue_path, 'sha256': issue_sha}]},
            {'id': 'inc-cand', 'relation': 'includes',
             'from': {'kind': 'case', 'id': 'fixture-case'}, 'to': {'kind': 'candidate', 'id': 'v5-cand'},
             'scope': 'cand', 'evidence': [{'file': cand_path, 'sha256': cand_sha}]},
            {'id': 'addr-cand', 'relation': 'addresses',
             'from': {'kind': 'candidate', 'id': 'v5-cand'}, 'to': {'kind': 'issue', 'id': 'v5-issue'},
             'scope': 'fix', 'evidence': [{'file': cand_path, 'sha256': cand_sha}]},
        ])
        rels_path.write_text(json.dumps(rels, indent=2) + '\n', encoding='utf-8')

        index = compile_index(Catalog(self.site))
        # Exact match must return v5 case-scoped issues AND keyword query hits observed/change text
        req = dict(hardware=REQUEST['hardware'], model=REQUEST['model'],
                   library=REQUEST['library'], task=REQUEST['task'], query='aten.mul.Tensor')
        result = search(index, req)
        self.assertEqual(result['status'], 'matched')
        match = result['matches'][0]
        self.assertEqual([i['id'] for i in match['issues']], ['v5-issue'])
        self.assertIn('aten.mul.Tensor', match['issues'][0]['observed'])

        sol_by_id = {s['id']: s for s in match['solutions']}
        self.assertIn('v5-cand', sol_by_id)
        self.assertEqual(sol_by_id['v5-cand']['verification_summary']['metrics'],
                         [{'id': 'failed-ranks', 'before': 2, 'after': 0, 'unit': 'rank'}])
        self.assertEqual(sol_by_id['v5-cand']['upstream_status']['state'], 'not_fixed_upstream')
        self.assertFalse(sol_by_id['v5-cand']['upstream_status']['fixed_upstream'])

        # fixed_upstream issue automatically synthesizes a retrievable upgrade solution
        self.assertIn('v5-issue-upgrade', sol_by_id)
        self.assertEqual(sol_by_id['v5-issue-upgrade']['solution_type'], 'upgrade')
        self.assertTrue(sol_by_id['v5-issue-upgrade']['upstream_status']['fixed_upstream'])
        self.assertEqual(sol_by_id['v5-issue-upgrade']['upstream_status']['fixed_in'], 'v0.5.0')

        # Diffusion task is accepted by search normalization
        diff_res = search(index, dict(hardware='Ascend 910C', model='H3', library='Diffusers', task='diffusion'))
        self.assertEqual(diff_res['normalized_request']['task'], 'diffusion')


if __name__ == '__main__':
    unittest.main()
