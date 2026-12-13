"""Typed contributor input, compiled to public records and separate review attachments."""

from datetime import date
from hashlib import sha256
import html
import ipaddress
import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from tools.contribution_contract import require_upstream_base_branch, require_upstream_repository

from .records.submission import MAX_EVIDENCE_FILES, encode


Slug = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r'^[a-z0-9]+(?:-[a-z0-9]+)*$', max_length=60)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r'^[^\x00-\x1f\x7f]+$', max_length=120)]
SHA = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{40}$')]
Digest = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$')]
Url = Annotated[str, StringConstraints(min_length=1, max_length=1000)]
SettingName = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z][a-zA-Z0-9_ .-]{0,63}$')]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
HardwareName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Number = Annotated[float, Field(allow_inf_nan=False)] | int
Task = Literal['inference', 'sft', 'rl', 'diffusion', 'diffusion-train']
ExecutionMode = Literal['stock', 'patched', 'operator_policy']
_HARDWARE_SPEC_NOISE = re.compile(r'\b(?:PCI\s*ID|MiB|GiB|MHz|TDP|classification|actual|comparison)\b|[;/]', re.I)


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class PublicReference(Record):
    label: Short
    url: Url

    @model_validator(mode='after')
    def public_url(self):
        parts = urlsplit(self.url)
        host = parts.hostname or ''
        if (parts.scheme != 'https' or '.' not in host or parts.username is not None
                or parts.query or host.endswith(('.local', '.internal', '.localhost'))
                or any(c.isspace() or ord(c) < 32 for c in self.url)):
            raise ValueError('evidence requires a public HTTPS URL without credentials or query parameters')
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError('public evidence must use a public hostname, not an IP literal')
        return self


class Library(Record):
    name: Short
    version: Short
    commit: SHA | None = None


class Setup(Record):
    hardware: HardwareName
    libraries: Annotated[list[Library], Field(min_length=1, max_length=12)]
    settings: Annotated[dict[SettingName, Short | bool | Number], Field(max_length=24)] = Field(default_factory=dict)

    @model_validator(mode='after')
    def check_hardware(self):
        if _HARDWARE_SPEC_NOISE.search(self.hardware):
            raise ValueError('hardware must be a concise platform name (e.g. "Ascend 910C" or "NVIDIA H200"); '
                             'put device details like actual SKU, memory, or PCI ID in settings')
        return self


class Side(Setup):
    id: Slug


class Model(Record):
    name: Short
    revision: Short


class Operator(Record):
    name: Short
    shape: Annotated[list[Annotated[int, Field(gt=0)]], Field(min_length=1, max_length=8)]
    dtype: Short


class ModelSubject(Model):
    kind: Literal['model']


class OperatorSubject(Operator):
    kind: Literal['operator']


class Coverage(Record):
    observed: Annotated[int, Field(ge=0)]
    expected: Annotated[int, Field(gt=0)]
    unit: Short

    @model_validator(mode='after')
    def check_observed(self):
        if self.observed > self.expected:
            raise ValueError('observed coverage exceeds expected coverage')
        return self


class Metric(Record):
    id: Slug
    value: Number
    unit: Short


class Measurement(Record):
    id: Slug
    before: Number
    after: Number
    unit: Short


class Acceptance(Record):
    verdict: Literal['pass', 'gap', 'fail', 'noise_limited', 'incomplete']
    policy: Short
    criterion: Text


class EvaluationBaseline(Record):
    verdict: Literal['fail', 'noise_limited', 'not_run']
    summary: Text
    metrics: list[Metric] = Field(default_factory=list, max_length=40)

    @model_validator(mode='after')
    def check_baseline(self):
        _unique(self.metrics, 'baseline metric')
        if self.verdict in ('fail', 'noise_limited') and not self.metrics:
            raise ValueError('baseline fail or noise_limited requires at least one measured baseline metric')
        return self


class Evaluation(Record):
    kind: Literal['evaluation']
    id: Slug
    title: Title
    task: Task
    model: Model
    workload: Text
    sides: Annotated[list[Side], Field(min_length=2, max_length=2)]
    acceptance: Acceptance
    execution_mode: ExecutionMode = 'stock'
    baseline: EvaluationBaseline | None = None
    run_status: Literal['completed', 'partial'] = 'completed'
    metrics: Annotated[list[Metric], Field(min_length=1, max_length=40)]
    coverage: Coverage
    limitations: list[Text] = Field(default_factory=list, max_length=8)
    reproducer: Text | None = None
    references: list[PublicReference] = Field(default_factory=list, max_length=8)

    @model_validator(mode='after')
    def check_evaluation(self):
        _unique(self.sides, 'side')
        _unique(self.metrics, 'metric')
        _proof(self.reproducer, self.references)
        if self.execution_mode != 'stock' and self.baseline is None:
            raise ValueError('non-stock evaluation (patched or operator_policy) requires baseline failure or not_run data')
        if self.execution_mode == 'stock' and self.baseline is not None:
            raise ValueError('stock evaluation must not include a modified-from baseline')
        return self


_EXISTING_PR_RE = re.compile(
    r'^https://(?:github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*'
    r'|gitcode\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/merge_requests/[1-9][0-9]*)$'
)


class IssueDecision(Record):
    decision: Literal['pr_draft_attached', 'fixed_upstream', 'record_only']
    reason: Text
    fixed_in: Short | None = None
    existing_pr: Short | None = None
    existing_case: Short | None = None

    @model_validator(mode='after')
    def check_decision(self):
        if self.decision == 'fixed_upstream' and not self.fixed_in:
            raise ValueError('fixed_upstream contribution_decision requires fixed_in version or commit')
        if self.existing_pr is not None and not _EXISTING_PR_RE.fullmatch(self.existing_pr):
            raise ValueError('existing_pr must be a canonical GitHub pull request or GitCode merge request URL')
        return self


class Issue(Record):
    kind: Literal['issue']
    id: Slug
    title: Title
    task: Task
    subject: Annotated[ModelSubject | OperatorSubject, Field(discriminator='kind')]
    setup: Setup
    classification: Literal['confirmed-defect', 'numerical-discrepancy', 'unconfirmed-hypothesis']
    trigger: Text
    expected: Text
    observed: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000), Field(
        description='Concrete failure or numerical discrepancy on the real workload/model/hardware (never use H20Z; prefer NVIDIA H200). Include measured error magnitude when numerical.')]
    reproducer: Text | None = None
    references: list[PublicReference] = Field(default_factory=list, max_length=8)
    limitations: list[Text] = Field(default_factory=list, max_length=8)
    contribution_decision: IssueDecision | None = None

    @model_validator(mode='after')
    def check_evidence(self):
        _proof(self.reproducer, self.references)
        return self


class PatchTarget(Record):
    repository: Short
    base_branch: Short
    commit: SHA
    template_path: Short | None = None

    @model_validator(mode='after')
    def check_repository(self):
        require_upstream_repository(self.repository)
        require_upstream_base_branch(self.base_branch)
        return self


class BaselineFailure(Record):
    verdict: Literal['fail']
    summary: Text


class PatchedPass(Record):
    verdict: Literal['pass']
    summary: Text


class FocusedVerification(Record):
    scope: Text
    tested_commit: SHA
    tested_patch_sha256: Digest
    execution: Literal['native', 'offline']
    command: Text
    baseline: BaselineFailure
    patched: PatchedPass
    coverage: Coverage
    metrics: Annotated[list[Measurement], Field(min_length=1, max_length=40,
        description='Pair the metric that describes the problem under the same workload, configuration and definition. For precision/numerical defects, include measured numerical error (e.g. relative L2/RMSE, max abs error, NLL delta, or nonfinite count) alongside any test-pass metric rather than only a binary test count.')]
    references: list[PublicReference] = Field(default_factory=list, max_length=8)

    @model_validator(mode='after')
    def check_pair(self):
        if self.baseline.summary == self.patched.summary or self.coverage.observed == 0:
            raise ValueError('focused verification needs a measured baseline failure and a distinct patched pass')
        _unique(self.metrics, 'metric')
        return self


class TemplateSlot(Record):
    # Kinds are filled from verified structured fields; note is only extra prose.
    sections: Annotated[list[Literal['problem', 'change', 'validation', 'patch']], Field(max_length=4)] = Field(default_factory=list)
    note: Text | None = None


class PatchCandidate(Record):
    kind: Literal['patch_candidate']
    id: Slug
    title: Title
    issue_id: Slug
    change: Text
    target: PatchTarget
    patch: Annotated[str, StringConstraints(min_length=1, max_length=512000)]
    verification: FocusedVerification
    original_relation: Literal['independent', 'not_established']
    template_slots: list[TemplateSlot] | None = Field(default=None, max_length=40)
    limitations: list[Text] = Field(default_factory=list, max_length=8)

    @model_validator(mode='after')
    def check_patch(self):
        if not self.patch.startswith('diff --git ') or not self.patch.endswith('\n') or '\x00' in self.patch:
            raise ValueError('patch must be a Git unified diff, preserving the final newline')
        return self


Item = Annotated[Evaluation | Issue | PatchCandidate, Field(discriminator='kind')]


class Contribution(Record):
    schema_version: Literal[1]
    id: Slug
    title: Title
    measured_on: Annotated[str, StringConstraints(pattern=r'^\d{4}-\d{2}-\d{2}$')]
    items: Annotated[list[Item], Field(min_length=1, max_length=12)]

    @model_validator(mode='after')
    def check_items(self):
        if type(self.schema_version) is not int:
            raise ValueError('schema_version must be integer 1')
        date.fromisoformat(self.measured_on)
        _unique(self.items, 'item')
        issue_map = {item.id: item for item in self.items if isinstance(item, Issue)}
        patches = [item for item in self.items if isinstance(item, PatchCandidate)]
        if len(self.items) + len(patches) > MAX_EVIDENCE_FILES:
            raise ValueError(f'public evidence and private attachments exceed {MAX_EVIDENCE_FILES} objects')
        tasks = {item.task for item in self.items if not isinstance(item, PatchCandidate)}
        if len(tasks) != 1 or any(item.issue_id not in issue_map for item in patches):
            raise ValueError('one task per contribution; each patch must reference an issue in this contribution')
        patched_issues = {item.issue_id for item in patches}
        for issue in issue_map.values():
            if issue.classification != 'confirmed-defect':
                continue
            decision = issue.contribution_decision
            if issue.id in patched_issues:
                if decision is not None and decision.decision != 'pr_draft_attached':
                    raise ValueError(f'confirmed-defect issue {issue.id} has a PatchCandidate; '
                                     'contribution_decision must be pr_draft_attached or omitted')
            elif decision is None or decision.decision not in ('fixed_upstream', 'record_only'):
                raise ValueError(f'confirmed-defect issue {issue.id} requires a matching PatchCandidate or an explicit '
                                 'contribution_decision (fixed_upstream or record_only)')
        return self


def _unique(rows, label):
    if len({row.id for row in rows}) != len(rows):
        raise ValueError(f'duplicate {label} ID')


def _proof(reproducer, references):
    if not reproducer and not references:
        raise ValueError('provide a minimal public reproducer or at least one public evidence URL')


def _references(rows):
    return [row.model_dump() for row in rows]


def _setup(row):
    result = row.model_dump(exclude_none=True)
    result['frameworks'] = [item.name for item in row.libraries]
    return result


def _metric_table(metrics):
    def cell(value):
        # Use entities so a unit cannot add columns or introduce inline Markdown.
        escaped = html.escape(value, quote=False)
        return re.sub(r'[\r\n\t|`\\_*\[\]~#]', lambda m: ' ' if m[0].isspace() else f'&#{ord(m[0])};', escaped)

    rows = [f'| {metric.id} | {metric.before} | {metric.after} | {cell(metric.unit)} |'
            for metric in metrics]
    return '\n'.join(['| Metric | Before | After | Unit |', '| --- | ---: | ---: | --- |', *rows])


def _pr_attachment(candidate, issue, credit, trusted_repos):
    from tools.strict_pr import inspect_template, render_pr

    target = candidate.target
    version = dict(candidate_id=candidate.id, target_commit=target.commit,
                   patch_sha256=sha256(candidate.patch.encode('utf-8')).hexdigest(),
                   tested_commit=candidate.verification.tested_commit,
                   tested_patch_sha256=candidate.verification.tested_patch_sha256)
    args = dict(repository=target.repository, target_commit=target.commit, template_path=target.template_path,
                trusted_repos=trusted_repos, allow_unverified_default=True)
    template = inspect_template(**args, base_branch=target.base_branch)
    v = candidate.verification
    exact = (v.tested_commit, v.tested_patch_sha256) == (target.commit, version['patch_sha256'])
    checks = {}
    native_on_target = exact and v.execution == 'native' and v.coverage.observed == v.coverage.expected
    if native_on_target:
        checks['native_on_target'] = dict(status='passed', evidence=(
            f'Focused native red/green comparison at {v.tested_commit}; '\
            f'patch SHA-256 {v.tested_patch_sha256}; {v.coverage.observed}/{v.coverage.expected} covered.'))
    proof = issue.reproducer or '\n'.join(f'- [{ref.label}]({ref.url})' for ref in issue.references)
    fence = '`' * (max([2, *(len(x) for x in re.findall(r'`+', v.command))]) + 1)
    blocks = dict(problem=f'**Trigger:** {issue.trigger}\n\n**Expected:** {issue.expected}'
                          f'\n\n**Observed:** {issue.observed}',
                  change=candidate.change,
                  validation=(f'**Scope:** {v.scope}\n\n**Execution:** {v.execution}. '
                              f'**Coverage:** {v.coverage.observed}/{v.coverage.expected} {v.coverage.unit}.\n\n'
                              f'**Baseline (fail):** {v.baseline.summary}\n\n'
                              f'**Patched (pass):** {v.patched.summary}\n\n{_metric_table(v.metrics)}\n\n'
                              f'**Reproduction:**\n\n{proof}\n\n{fence}text\n{v.command}\n{fence}'),
                  patch=(f'**Target:** `{target.base_branch}` at `{target.commit}`.\n\n'
                         f'**Attached diff SHA-256:** `{version["patch_sha256"]}`.\n\n'
                         f'**Tested base:** `{v.tested_commit}`. '
                         f'**Tested diff SHA-256:** `{v.tested_patch_sha256}`.\n\n'
                         f'**Native on target:** {"Verified in this scope" if native_on_target else "Pending"}.'))
    contents = None
    if template['format_status'] in ('verified', 'unverified_default'):
        rows = candidate.template_slots
        if rows is None and template['template_proof']['source'] == 'numericbridge_default':
            rows = [TemplateSlot(sections=[key]) for key in blocks]
        if rows is None or len(rows) != len(template['slots']):
            raise ValueError(f'{candidate.id}: supply template_slots in the inspected official order')
        placed = [key for row in rows for key in row.sections]
        if len(placed) != len(blocks) or set(placed) != set(blocks):
            raise ValueError(f'{candidate.id}: place problem/change/validation/patch exactly once in template_slots')
        contents = ['\n\n'.join([*(blocks[key] for key in row.sections), *([row.note] if row.note else [])]) for row in rows]
    elif candidate.template_slots is not None:
        raise ValueError(f'{candidate.id}: unsupported template requires manual review, not custom slots')
    pr = render_pr(**args, base_branch=target.base_branch, title=candidate.title, section_contents=contents,
                   checks=checks, attribution=credit)
    return dict(upstream_pr_draft=pr, candidate_version=version, patch_text=candidate.patch)


def compile_contribution(packet, credit, *, trusted_repos=None):
    """Turn one typed packet into existing catalog additions and v5 review evidence."""
    if not isinstance(packet, Contribution):
        packet = Contribution.model_validate(packet)
    trusted_repos = trusted_repos or {}
    evaluations, entities, links, public, review = [], [], [], {}, {}
    case_id = f'contribution-{packet.id}'
    issues = {item.id: item for item in packet.items if isinstance(item, Issue)}
    case_refs = []

    def item_identity(item_id):
        return packet.id if item_id == packet.id else f'{packet.id}-{item_id}'

    def evidence(item, document):
        path = f'evidence/submissions/{item_identity(item.id)}.json'
        public[path] = document
        ref = dict(file=path, sha256=sha256(encode(document)).hexdigest())
        case_refs.append(ref)
        return ref

    def link(name, left, right, scope, ref):
        links.append(dict(id=f'{left[1]}-{name}-{right[1]}', relation=name,
                          **{'from': dict(kind=left[0], id=left[1]), 'to': dict(kind=right[0], id=right[1])},
                          scope=scope, evidence=[ref]))

    for item in packet.items:
        identity = item_identity(item.id)
        if isinstance(item, Evaluation):
            baseline_data = item.baseline.model_dump() if item.baseline is not None else None
            measured = dict(**({'reproducer': item.reproducer} if item.reproducer else {}),
                            references=_references(item.references),
                            execution_mode=item.execution_mode,
                            **({'baseline': baseline_data} if baseline_data is not None else {}))
            ref = evidence(item, measured)
            comparison = dict(id=identity, title=item.title, scope=item.workload,
                              side_ids=[side.id for side in item.sides],
                              metrics=[row.model_dump() | {'label':row.id} for row in item.metrics],
                              coverage=[item.coverage.model_dump() | {'label': 'Measured workload'}])
            evaluations.append(dict(id=identity, title=item.title, date=packet.measured_on, task=item.task,
                                    status=item.run_status, execution_mode=item.execution_mode,
                                    **({'baseline': baseline_data} if baseline_data is not None else {}),
                                    acceptance=item.acceptance.model_dump(), model=item.model.model_dump(),
                                    summary=item.workload, sides=[_setup(side) | {'label':side.id} for side in item.sides],
                                    common=[], differences=[], comparisons=[comparison], notes=item.limitations,
                                    evidence=[dict(label='Minimal verification', url=ref['file'])], archive=None))
            link('includes', ('case',case_id), ('comparison',identity), item.workload, ref)
        elif isinstance(item, Issue):
            report = item.model_dump(exclude={'kind','id','title'}, exclude_none=True)
            ref = evidence(item, report)
            details = dict(title=item.title, sources=[ref | {'pointer': '/observed'}],
                           classification=item.classification, limitations=item.limitations)
            entities.append(dict(id=identity, kind='issue', scope=item.trigger, evidence=[ref], details=details))
            link('includes', ('case',case_id), ('issue',identity), item.trigger, ref)
            if item.contribution_decision and item.contribution_decision.decision == 'fixed_upstream':
                fixed_in = item.contribution_decision.fixed_in
                primary_lib = item.setup.libraries[0]
                is_sha = bool(re.fullmatch(r'[a-f0-9]{40}', fixed_in))
                upgrade_id = f'{identity}-upgrade'
                upgrade_details = dict(
                    title=f'Upgrade {primary_lib.name} to {fixed_in}',
                    sources=[ref | {'pointer': '/contribution_decision'}],
                    solution_type='upgrade',
                    target=dict(library=primary_lib.name,
                                version=None if is_sha else fixed_in,
                                commit=fixed_in if is_sha else None),
                    applicability=item.trigger,
                    evidence_level='source-inspected',
                    decision='not-recorded',
                    limitations=item.limitations,
                )
                if is_sha:
                    upgrade_details['upstream'] = dict(
                        affected=[primary_lib.version],
                        fixed_in=fixed_in,
                        fixed_commit=fixed_in,
                    )
                entities.append(dict(id=upgrade_id, kind='candidate', scope=item.trigger,
                                     evidence=[ref], details=upgrade_details))
                link('includes', ('case',case_id), ('candidate',upgrade_id), item.trigger, ref)
                link('addresses', ('candidate',upgrade_id), ('issue',identity), item.trigger, ref)
        else:
            issue = issues[item.issue_id]
            v = item.verification
            attachment = _pr_attachment(item, issue, credit, trusted_repos)
            review[f'review/{identity}.json'] = attachment
            report = dict(change=item.change, original_relation=item.original_relation, scope=v.scope,
                          verification=dict(tested_commit=v.tested_commit, tested_patch_sha256=v.tested_patch_sha256,
                                            execution=v.execution, command=v.command, baseline=v.baseline.model_dump(),
                                            patched=v.patched.model_dump(), coverage=v.coverage.model_dump(),
                                            metrics=[metric.model_dump() for metric in v.metrics],
                                            references=_references(v.references)),
                          patch_sha256=attachment['candidate_version']['patch_sha256'], limitations=item.limitations)
            ref = evidence(item, report)
            details = dict(title=item.title, sources=[ref | {'pointer':'/verification'}], solution_type='patch',
                           target=dict(library=item.target.repository, version=item.target.base_branch, commit=item.target.commit),
                           applicability=v.scope,
                           evidence_level='runtime-tested-in-scope' if v.execution == 'native' else 'source-inspected',
                           decision='not-recorded', limitations=item.limitations)
            entities.append(dict(id=identity, kind='candidate', scope=v.scope, evidence=[ref], details=details))
            link('includes', ('case',case_id), ('candidate',identity), v.scope, ref)
            link('addresses', ('candidate',identity), ('issue',item_identity(issue.id)), v.scope, ref)
    primary = next(item for item in packet.items if not isinstance(item, PatchCandidate))
    model = primary.model.name if isinstance(primary, Evaluation) else (
        primary.subject.name if isinstance(primary.subject, ModelSubject) else None)
    setup = primary.sides[0] if isinstance(primary, Evaluation) else primary.setup
    entities.append(dict(id=case_id, kind='case', scope=packet.title, evidence=case_refs,
                         details=dict(title=packet.title, sources=[], category='repair-investigation' if issues else 'precision-evaluation',
                                      request=dict(hardware=setup.hardware, model=model, framework=setup.libraries[0].name,
                                                   task=primary.task, goal=packet.title))))
    return dict(evaluations=dict(evaluations=evaluations), repairs={},
                relations=dict(entities=entities, links=links), evidence=public), review
