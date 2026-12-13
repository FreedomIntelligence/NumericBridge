"""Offline strict v1 PR regressions; no real credentials, remotes, or submissions."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.pr_draft import render_legacy_branded_pr_footer, render_pr_footer
from tools.strict_pr import inspect_template, load_registry, render_pr, verify_pr


SLUG = 'fixture/project'
ANONYMOUS = {'mode': 'anonymous'}
TEMPLATE = '.github/pull_request_template.md'
OFFICIAL = ('<!-- Instructions stay in Git. -->\r\n'
            '## Summary ###\r\n\r\n'
            '### Observed result\r\n\r\n'
            '# Pre-commit checks\r\n\r\n'
            '- [x] Human reviewer ran the tests\r\n'
            '* [ ] Docs were updated\r\n').encode()


class StrictPRTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='strict-pr-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repository'
        self.git('init', '-q', '-b', 'main', str(self.repo), cwd=self.root)
        self.registry = {SLUG: self.repo}
        self.commit = self.write_commit({TEMPLATE: OFFICIAL,
                                         'CONTRIBUTING.md': b'You must link the issue. Provide DCO. You must personally run tests.\n'})

    def git(self, *args, cwd=None):
        out = subprocess.run(['git', '-C', str(cwd or self.repo), '-c', 'core.hooksPath=/dev/null',
                              '-c', 'commit.gpgsign=false', '-c', 'user.name=Fixture',
                              '-c', 'user.email=fixture@example.invalid', *args], check=True,
                             capture_output=True, timeout=10)
        return out.stdout.decode().strip()

    def write_commit(self, files):
        for name, text in files.items():
            dest = self.repo / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(text)
        self.git('add', '--all')
        self.git('commit', '-qm', 'Offline fixture')
        return self.git('rev-parse', 'HEAD')

    def render(self, **overrides):
        return render_pr(**(dict(repository=SLUG, base_branch='main', target_commit=self.commit,
                                  title='Correct the synthetic result',
                                  section_contents=['A reproducible error.', 'Two samples are correct.\n\n```diff\n- bad\n+ good\n```',
                                                    'The maintainer will review the pending items.'],
                                  checks={}, attribution=ANONYMOUS, trusted_repos=self.registry) | overrides))

    def test_exact_template_headings_checklist_and_canonical_footer(self):
        metadata = inspect_template(repository=SLUG, target_commit=self.commit, trusted_repos=self.registry,
                                    base_branch='main')
        self.assertEqual(metadata['slots'], [dict(index=0, level=2, heading='Summary'),
                                             dict(index=1, level=3, heading='Observed result'),
                                             dict(index=2, level=1, heading='Pre-commit checks')])
        self.assertEqual(metadata['checklist'][0], dict(section_index=2, label='Human reviewer ran the tests'))
        data = self.render()
        self.assertEqual(data['template_proof'], dict(target_commit=self.commit, path=TEMPLATE,
                                                      sha256=sha256(OFFICIAL).hexdigest(), source='repository_template'))
        self.assertEqual(data['contribution_requirements']['commit'], self.commit)
        body = data['body_markdown']
        heading_lines = [line for line in body.splitlines() if line.startswith('#')]
        self.assertEqual(heading_lines, ['## Summary ###', '### Observed result', '# Pre-commit checks'])
        self.assertIn('- [ ] Human reviewer ran the tests\n* [ ] Docs were updated', body)
        self.assertNotIn('Instructions stay in Git.', body)
        self.assertNotIn('[x]', body)
        self.assertIn('*Diagnosed and verified with [NumericBridge](https://numericbridge.com) ([Case Library](https://numericbridge.com/#/cases)).*', body)
        self.assertNotIn('numericbridge-logo.svg', body)
        self.assertNotIn('img.shields.io', body)
        self.assertIn('https://numericbridge.com/#/cases', body)
        self.assertTrue({'dco', 'human_review', 'human_test', 'issue_link', 'upstream_checklist'} <= set(data['pending_checks']))
        self.assertEqual(verify_pr(data, attribution=ANONYMOUS, trusted_repos=self.registry), data)
        # Case deep-link helper emits direct case URL without badges.
        case_footer = render_pr_footer(case_id='roll-fsdp2-generate')
        self.assertIn('([Case roll-fsdp2-generate](https://numericbridge.com/#/cases/roll-fsdp2-generate))', case_footer)
        self.assertNotIn('shields.io', case_footer)
        # Historical branded HTML-badge footer and legacy <sub> footer remain accepted during verify_pr rollout.
        branded = deepcopy(data)
        branded['body_markdown'] = (
            branded['body_markdown'].split('\n\n---\n')[0]
            + '\n\n'
            + render_legacy_branded_pr_footer(ANONYMOUS, escape_markdown=True)
            + '\n'
        )
        self.assertEqual(verify_pr(branded, attribution=ANONYMOUS, trusted_repos=self.registry), branded)
        legacy = deepcopy(data)
        legacy_footer = (
            '---\n<sub>Diagnosed and verified with '
            '[NumericBridge](https://github.com/FreedomIntelligence/NumericBridge) · '
            '[Case Library](https://freedomintelligence.github.io/NumericBridge/index.html#/cases)</sub>\n'
        )
        legacy['body_markdown'] = legacy['body_markdown'].split('\n\n---\n')[0] + '\n\n' + legacy_footer
        self.assertEqual(verify_pr(legacy, attribution=ANONYMOUS, trusted_repos=self.registry), legacy)

    def test_scope_of_trusted_footer_and_verification_against_tampering(self):
        named = {'mode': 'nickname', 'name': 'Reviewer_1'}
        data = self.render(attribution=named)
        self.assertIn('Discovered by Reviewer\\_1.*', data['body_markdown'])
        self.assertEqual(len(data['attribution']['scope']), 3)
        for updates in (dict(body_markdown=data['body_markdown'].replace('### Observed', '## Observed')),
                        dict(body_markdown=data['body_markdown'] + '\n## Summary\n\nDuplicate.'),
                        dict(template_proof=data['template_proof'] | {'sha256': 'a' * 64}),
                        dict(template_proof=data['template_proof'] | {'path': 'another.md'}),
                        dict(pending_checks=[]), dict(schema_version=True)):
            with self.subTest(updates=updates), self.assertRaisesRegex(ValueError, 'does not match'):
                verify_pr(data | updates, attribution=named, trusted_repos=self.registry)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            verify_pr(data, attribution=ANONYMOUS, trusted_repos=self.registry)
        with self.assertRaises(ValueError):
            self.render(attribution={'mode': 'anonymous', 'name': 'Unapproved'})

    def test_checklist_only_slot_can_keep_just_official_items(self):
        metadata = inspect_template(repository=SLUG, target_commit=self.commit, trusted_repos=self.registry,
                                    base_branch='main')
        self.assertEqual(metadata['checklist_only_slots'], [2])
        draft = self.render(section_contents=['Observed a mismatch.', 'The fixture matched.', ''])
        self.assertIn('# Pre-commit checks\n\n- [ ] Human reviewer ran the tests\n* [ ] Docs were updated',
                      draft['body_markdown'])
        self.assertIn('upstream_checklist', draft['pending_checks'])
        self.assertEqual(verify_pr(draft, attribution=ANONYMOUS, trusted_repos=self.registry), draft)
        with self.assertRaisesRegex(ValueError, 'non-empty visible content'):
            self.render(section_contents=['', 'The fixture matched.', ''])

    def test_reject_undefined_empty_and_misleading_slot_content(self):
        examples = ['', ' \t ', '<!-- only a comment -->', 'TODO', '{{fill me}}',
                    'Some prose.\n\n## Summary\n\nSpoofed section.',
                    'Some prose.\n\nLate section\n====',
                    'Some prose.\n\n- [x] Test passed', '&#32;', '[](https://example.test)',
                    'Some prose.\n- - ## Nested heading.', 'Some prose.\n\nAll target tests passed.',
                    'Some prose.\n\n<sub>Untrusted attribution</sub>',
                    'Some prose.\n\n```', '```\n \n```',
                    'Some prose.\n- I personally ran all tests.', 'Some prose.\n> Signed-off-by: Nobody']
        for contents in examples:
            with self.subTest(contents=contents), self.assertRaises(ValueError):
                self.render(section_contents=[contents, 'Other evidence.', 'Manual checklist.'])
        with self.assertRaisesRegex(ValueError, 'one content block per'):
            self.render(section_contents=['Not enough.'])
        for title in ('', 'A\nB', 'Draft TODO'):
            with self.subTest(title=title), self.assertRaisesRegex(ValueError, 'title'):
                self.render(title=title)

    def test_only_machine_checks_with_evidence_can_pass(self):
        success = self.render(checks={
            'repo_style_test': {'status': 'passed', 'evidence': 'Red: 1 failed; green: 1 passed.'},
            'native_on_target': {'status': 'failed', 'evidence': 'Target run did not complete.'},
            'performance': {'status': 'not_applicable', 'evidence': 'No performance claim.'},
            'issue_link': {'status': 'passed', 'evidence': f'https://github.com/{SLUG}/issues/10'},
        })
        self.assertEqual(success['pending_checks'], ['applies_cleanly', 'native_on_target', 'human_review',
                                                     'human_test', 'dco', 'upstream_checklist'])
        for bad in ({'native_on_target': {'status': 'passed'}},
                    {'native_on_target': {'status': 'not_applicable', 'evidence': 'Skipped.'}},
                    {'human_review': {'status': 'passed', 'evidence': 'An agent checked.'}},
                    {'human_test': {'status': 'not_applicable', 'evidence': 'An agent ran it.'}},
                    {'dco': {'status': 'failed', 'evidence': 'Will be signed later.'}},
                    {'issue_link': {'status': 'passed', 'evidence': 'https://other.example/issues/1'}},
                    {'unknown_item': {'status': 'pending'}}, {'template_body': {'status': 'passed'}},
                    {'upstream_checklist': {'status': 'passed'}}):
            with self.subTest(checks=bad), self.assertRaises(ValueError):
                self.render(checks=bad)

    def test_choice_and_new_pinned_commit(self):
        second = 'docs/PULL_REQUEST_TEMPLATE/test.md'
        latest = self.write_commit({second: b'## Different\n', TEMPLATE: b'## New heading\n'})
        with self.assertRaisesRegex(ValueError, 'Multiple official templates'):
            self.render(target_commit=latest, section_contents=['Byte-level change.'])
        result = self.render(target_commit=latest, template_path=second, section_contents=['Byte-level change.'])
        self.assertEqual(result['template_proof']['path'], second)
        self.assertEqual(result['template_proof']['target_commit'], latest)
        self.assertIn('## Different\n', result['body_markdown'])
        self.assertIn('### Observed result', self.render()['body_markdown'])
        with self.assertRaisesRegex(ValueError, 'not an official template'):
            self.render(target_commit=latest, template_path='/tmp/not-approved.md')

    def test_fallback_only_for_verified_absence_and_manual_for_unsupported(self):
        invalid = deepcopy(self.render())
        for content in (b'<details>\n<summary>Summary</summary>\n</details>\n',
                        b'No headings, just a visible checklist.\n- [ ] Test.\n',
                        b'## Duplicate\n## Duplicate\n', b'## Ignored\n\n    - [ ] Nested item\n',
                        b'## Placeholder\n\nTODO\n'):
            with self.subTest(content=content):
                commit = self.write_commit({TEMPLATE: content})
                result = self.render(target_commit=commit, section_contents=None)
                self.assertEqual(result['format_status'], 'manual_review')
                self.assertIsNone(result['body_markdown'])
                self.assertEqual(result['template_proof']['sha256'], sha256(content).hexdigest())
                self.assertIn('template_body', result['pending_checks'])
                self.assertEqual(verify_pr(result, attribution=ANONYMOUS, trusted_repos=self.registry), result)
                with self.assertRaisesRegex(ValueError, 'manual review'):
                    self.render(target_commit=commit, section_contents=['Bypass.'])
        self.git('rm', '-q', TEMPLATE)
        commit = self.write_commit({'example.py': b'print("demo")\n'})
        fallback = self.render(target_commit=commit, section_contents=['A problem.', 'A change.', 'A validation.', 'A patch.'])
        self.assertEqual(fallback['template_source'], 'numericbridge_default')
        self.assertTrue(fallback['fallback_used'])
        self.assertIsNone(fallback['template_proof']['path'])
        self.assertEqual([line for line in fallback['body_markdown'].splitlines() if line.startswith('#')],
                         ['## Problem', '## Change', '## Validation', '## Patch'])
        invalid['source']['target_commit'] = commit
        with self.assertRaisesRegex(ValueError, 'not an official template'):
            verify_pr(invalid, attribution=ANONYMOUS, trusted_repos=self.registry)

    def test_symlink_template_is_pinned_but_never_followed(self):
        secret = self.root / 'outside.md'
        secret.write_text('## Do not read this file\n', encoding='utf-8')
        self.git('rm', '-q', TEMPLATE)
        (self.repo / TEMPLATE).parent.mkdir(exist_ok=True)
        (self.repo / TEMPLATE).symlink_to(secret)
        commit = self.write_commit({})
        data = self.render(target_commit=commit, section_contents=None)
        self.assertEqual(data['format_status'], 'manual_review')
        self.assertEqual(data['template_proof']['sha256'], sha256(str(secret).encode()).hexdigest())
        self.assertIsNone(data['body_markdown'])
        secret.write_text('## Changed externally\n', encoding='utf-8')
        self.assertEqual(verify_pr(data, attribution=ANONYMOUS, trusted_repos=self.registry), data)

    def test_branch_ancestry_rev_resolution_and_absent_clone_fail_closed(self):
        self.git('switch', '-qc', 'unmerged')
        head = self.write_commit({TEMPLATE: b'## Open PR only\n'})
        self.git('switch', '-q', 'main')
        self.git('tag', '-am', 'A tag object', 'annotated', self.commit)
        tag = self.git('rev-parse', 'refs/tags/annotated')
        with self.assertRaisesRegex(ValueError, 'not reachable'):
            self.render(target_commit=head)
        with self.assertRaisesRegex(ValueError, 'full lowercase'):
            self.render(target_commit='HEAD')
        with self.assertRaisesRegex(ValueError, 'not an indirect'):
            self.render(target_commit=tag)
        with self.assertRaisesRegex(ValueError, 'No trusted offline'):
            self.render(trusted_repos={})
        with self.assertRaisesRegex(ValueError, 'valid short Git branch'):
            self.render(base_branch='refs/pull/1/head')
        self.git('remote', 'add', 'origin', 'https://invalid.example/no-network')
        with self.assertRaisesRegex(ValueError, 'authoritative base branch'):
            self.render()
        self.git('update-ref', 'refs/remotes/origin/main', self.commit)
        self.git('merge', '--ff-only', 'unmerged')
        self.assertEqual(self.render()['source']['target_commit'], self.commit)
        with self.assertRaisesRegex(ValueError, 'not reachable'):
            self.render(target_commit=head)

    def test_only_operator_registry_resolves_configured_local_git_directories(self):
        config = self.root / 'trusted.json'
        config.write_text(json.dumps({SLUG: 'repository'}), encoding='utf-8')
        self.assertEqual(load_registry(config), {SLUG: self.repo.resolve()})
        self.assertEqual(load_registry(None), {})
        config.write_text('{"fixture/project":"repository","fixture/project":"repository"}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Duplicate repository'):
            load_registry(config)
        (self.repo / 'nested').mkdir()
        config.write_text('{"fixture/project":"repository/nested"}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'root of a Git worktree'):
            load_registry(config)
        config.write_text('{"../project":"repository"}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'owner/repo'):
            load_registry(config)

    def test_unverified_default_allows_missing_clone_without_claiming_template_verification(self):
        metadata = inspect_template(repository=SLUG, target_commit=self.commit, trusted_repos={},
                                    base_branch='main', allow_unverified_default=True)
        self.assertEqual(metadata['format_status'], 'unverified_default')
        self.assertEqual(metadata['template_proof'], dict(target_commit=self.commit, path=None,
                                                          sha256=None, source='numericbridge_default'))
        self.assertEqual([s['heading'] for s in metadata['slots']], ['Problem', 'Change', 'Validation', 'Patch'])
        draft = self.render(trusted_repos={}, allow_unverified_default=True,
                            section_contents=['A problem.', 'A change.', 'A validation.', 'A patch.'])
        self.assertEqual(draft['format_status'], 'unverified_default')
        self.assertTrue(draft['fallback_used'])
        self.assertFalse(draft['contribution_requirements']['checked'])
        self.assertTrue({'template_body', 'upstream_checklist', 'human_review'} <= set(draft['pending_checks']))
        self.assertEqual([line for line in draft['body_markdown'].splitlines() if line.startswith('#')],
                         ['## Problem', '## Change', '## Validation', '## Patch'])
        self.assertEqual(verify_pr(draft, attribution=ANONYMOUS, trusted_repos={}), draft)
        self.assertEqual(verify_pr(draft, attribution=ANONYMOUS, trusted_repos=self.registry), draft)
        for updates in (dict(body_markdown=draft['body_markdown'] + '\nTampered.'),
                        dict(format_status='verified'),
                        dict(contribution_requirements=draft['contribution_requirements'] | {'checked': True}),
                        dict(pending_checks=['human_review'])):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                verify_pr(draft | updates, attribution=ANONYMOUS, trusted_repos={})
        with self.assertRaisesRegex(ValueError, 'valid short Git branch'):
            inspect_template(repository=SLUG, target_commit=self.commit, trusted_repos={},
                             base_branch='refs/pull/1/head', allow_unverified_default=True)
        with self.assertRaisesRegex(ValueError, 'configured trusted offline'):
            inspect_template(repository=SLUG, target_commit=self.commit, trusted_repos={},
                             base_branch='main', template_path=TEMPLATE, allow_unverified_default=True)

    def test_rejects_numericbridge_self_repositories_as_upstream_targets(self):
        for bad_repo in ('FreedomIntelligence/NumericBridge', 'freedomintelligence/numericbridge',
                         'FreedomIntelligence/NumericBridge-admin', 'FreedomIntelligence/NumericBridge-site'):
            with self.subTest(bad_repo=bad_repo):
                with self.assertRaisesRegex(ValueError, 'not an upstream repair target'):
                    inspect_template(repository=bad_repo, target_commit=self.commit, trusted_repos={},
                                     base_branch='main', allow_unverified_default=True)
                with self.assertRaisesRegex(ValueError, 'not an upstream repair target'):
                    self.render(repository=bad_repo, trusted_repos={}, allow_unverified_default=True,
                                section_contents=['A problem.', 'A change.', 'A validation.', 'A patch.'])
                config = self.root / 'self-trusted.json'
                config.write_text(json.dumps({bad_repo: 'repository'}), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'not an upstream repair target'):
                    load_registry(config)

    def test_rejects_version_tags_and_invented_backport_branches(self):
        for bad_branch in ('v0.15.0', '0.7.5', 'community-0.7.5-backport', 'tags/v0.15.0'):
            with self.subTest(bad_branch=bad_branch):
                with self.assertRaisesRegex(ValueError, 'version tag or invented backport branch'):
                    inspect_template(repository=SLUG, target_commit=self.commit, trusted_repos={},
                                     base_branch=bad_branch, allow_unverified_default=True)
                with self.assertRaisesRegex(ValueError, 'version tag or invented backport branch'):
                    self.render(base_branch=bad_branch, trusted_repos={}, allow_unverified_default=True,
                                section_contents=['A problem.', 'A change.', 'A validation.', 'A patch.'])

    def test_tiered_filing_policy_classification(self):
        from tools.pr_draft import classify_filing_policy, inspect_repo

        gated = classify_filing_policy('https://github.com/huggingface/peft.git')
        self.assertEqual(gated['tier'], 'issue_approval_required')
        self.assertTrue(gated['open_issue_first'])
        self.assertFalse(gated['pair_issue_and_pr'])
        self.assertTrue(gated['avoid_burst_submit'])

        gated_flag = classify_filing_policy('owner/custom', requires_issue_approval=True)
        self.assertEqual(gated_flag['tier'], 'issue_approval_required')

        paired_tf = classify_filing_policy('huggingface/transformers')
        self.assertEqual(paired_tf['tier'], 'paired_issue_and_pr')
        self.assertFalse(paired_tf['open_issue_first'])
        self.assertTrue(paired_tf['pair_issue_and_pr'])

        paired_vllm = classify_filing_policy('vllm-project/vllm', requires_issue_link=True)
        self.assertEqual(paired_vllm['tier'], 'paired_issue_and_pr')
        self.assertTrue(paired_vllm['pair_issue_and_pr'])

        rfc = classify_filing_policy('axolotl-ai-cloud/axolotl', introduces_public_api=True)
        self.assertEqual(rfc['tier'], 'rfc_or_case_library')
        self.assertTrue(rfc['open_issue_first'])

        info = inspect_repo(self.repo, ref='main', repository='huggingface/peft')
        self.assertEqual(info['filing_policy']['tier'], 'issue_approval_required')
        self.assertEqual(info['issue_templates'], [])

        pt_gated = classify_filing_policy('pytorch/pytorch')
        self.assertEqual(pt_gated['tier'], 'issue_approval_required')
        self.assertTrue(pt_gated['open_issue_first'])

    def test_pr_draft_check_warns_on_precision_draft_without_quantitative_metrics(self):
        from tools.pr_draft import check as check_pr_draft

        base_doc = dict(
            repository='huggingface/transformers',
            base_branch='main',
            title='Preserve float64 logits in loss_utils',
            guidance_urls=[],
            pending_checks=[],
            template_source='numericbridge_default',
        )
        weak = base_doc | {
            'body_markdown': (
                '## Problem\nFP64 logits are cast to float32.\n\n'
                '## Change\nPreserve float64 dtype.\n\n'
                '## Validation\nAdded a dtype assertion test.\n\n'
                '## Patch\n```diff\n- x.float()\n+ x\n```\n\n'
                '---\n*Diagnosed and verified with [NumericBridge](https://numericbridge.com).*\n'
            )
        }
        weak_report = check_pr_draft(weak)
        self.assertEqual(weak_report['status'], 'ok')
        self.assertTrue(any('quantitative Before/After' in w for w in weak_report['warnings']), weak_report)

        strong = base_doc | {
            'body_markdown': weak['body_markdown'].replace(
                'Added a dtype assertion test.',
                '| Metric | Before | After | Unit |\n| --- | ---: | ---: | --- |\n'
                '| nll-abs-error | 7.83e-5 | 0.0 | nat/token |',
            )
        }
        strong_report = check_pr_draft(strong)
        self.assertEqual(strong_report['status'], 'ok')
        self.assertEqual(strong_report['warnings'], [])


if __name__ == '__main__':
    unittest.main()
