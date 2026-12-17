"""Operator-repository PR workflow tools with strict verification and anti-hack gates.

Supports standalone operator library pull requests (such as cann/ops-blas on GitCode)
without violating NumericBridge's core model-diagnosis inbox-only workflow boundary.
"""

from datetime import datetime, timezone
import difflib
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import posixpath
import subprocess
import tempfile

__all__ = [
    'CATEGORIES',
    'CATEGORY_ORDER',
    'DEFAULT_DIFF_LIMITS',
    'HARD_DIFF_LINE_CAP',
    'POLICY_VERSION',
    'TIER_ORDER',
    'VERIFICATION_TIERS',
    'ZERO_OID',
    'atomic_write_json',
    'blob_diff_lines',
    'blob_is_binary',
    'canonical_json_bytes',
    'canonical_sha256',
    'diff_bytes',
    'diff_sha256',
    'git_run',
    'inspect_diff_tree',
    'list_tree_entries',
    'load_evidence',
    'materialize_commit',
    'read_blob',
    'resolve_commit',
    'sign_digest',
    'tier_at_least',
    'utc_now_iso',
    'verify_signature',
]

POLICY_VERSION = 'ops-pr-policy-v3'
CATEGORY_ORDER = ('C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9')
VERIFICATION_TIERS = ('cpu_local', 'static_plus_ci', 'npu_real')
TIER_ORDER = {'cpu_local': 0, 'static_plus_ci': 1, 'npu_real': 2}

CATEGORIES = {
    'C1': {
        'slug': 'build-ci-scripts',
        'label': 'Build / CI / Packaging scripts',
        'track': 'track-build-test',
        'default_tier': 'cpu_local',
        'min_tier': 'cpu_local',
        'requires_red_green': True,
        'requires_kernel_report': False,
        'requires_hardware_evidence': False,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': False,
    },
    'C2': {
        'slug': 'test-harness-tools',
        'label': 'Test harness / profiling / experimental utilities',
        'track': 'track-build-test',
        'default_tier': 'cpu_local',
        'min_tier': 'cpu_local',
        'requires_red_green': True,
        'requires_kernel_report': False,
        'requires_hardware_evidence': False,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': False,
    },
    'C3': {
        'slug': 'host-contract-parity',
        'label': 'Host parameter validation / leak / launch-status parity',
        'track': 'track-host-numerical',
        'default_tier': 'static_plus_ci',
        'min_tier': 'static_plus_ci',
        'requires_red_green': True,
        'requires_kernel_report': False,
        'requires_hardware_evidence': False,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': False,
    },
    'C4': {
        'slug': 'index-overflow-safety',
        'label': '32-bit to 64-bit stride/offset/shape overflow guards',
        'track': 'track-host-numerical',
        'default_tier': 'static_plus_ci',
        'min_tier': 'static_plus_ci',
        'requires_red_green': True,
        'requires_kernel_report': False,
        'requires_hardware_evidence': False,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': False,
    },
    'C5': {
        'slug': 'numerical-edge-kernel',
        'label': 'Kernel numerical edge cases (NaN/Inf/subnormal/overflow/sync)',
        'track': 'track-host-numerical',
        'default_tier': 'npu_real',
        'min_tier': 'npu_real',
        'requires_red_green': True,
        'requires_kernel_report': True,
        'requires_hardware_evidence': True,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': False,
    },
    'C6': {
        'slug': 'ut-golden-regression',
        'label': 'CPU golden reference fixes and regression test coverage',
        'track': 'track-host-numerical',
        'default_tier': 'static_plus_ci',
        'min_tier': 'cpu_local',
        'requires_red_green': False,
        'requires_kernel_report': False,
        'requires_hardware_evidence': False,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': False,
    },
    'C7': {
        'slug': 'op-arch-dtype-slice',
        'label': 'Roadmap small operator arch parity and Ex/Lt single-dtype slices',
        'track': 'track-op-slice',
        'default_tier': 'npu_real',
        'min_tier': 'npu_real',
        'requires_red_green': False,
        'requires_kernel_report': True,
        'requires_hardware_evidence': True,
        'requires_tests_and_docs': True,
        'requires_perf_evidence': False,
    },
    'C8': {
        'slug': 'doc-contract-example',
        'label': 'Contract doc corrections, link validity, and example fixes',
        'track': 'track-doc-contract',
        'default_tier': 'cpu_local',
        'min_tier': 'cpu_local',
        'requires_red_green': False,
        'requires_kernel_report': False,
        'requires_hardware_evidence': False,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': False,
    },
    'C9': {
        'slug': 'perf-kernel-opt',
        'label': 'Kernel / host performance optimization',
        'track': 'track-performance',
        'default_tier': 'npu_real',
        'min_tier': 'npu_real',
        'requires_red_green': False,
        'requires_kernel_report': True,
        'requires_hardware_evidence': True,
        'requires_tests_and_docs': False,
        'requires_perf_evidence': True,
    },
}

HARD_DIFF_LINE_CAP = 5000
DEFAULT_DIFF_LIMITS = {
    'C1': 300,
    'C2': 300,
    'C3': 500,
    'C4': 500,
    'C5': 600,
    'C6': 600,
    'C7': 1500,
    'C8': 300,
    'C9': 800,
}
ZERO_OID = '0' * 40


def tier_at_least(actual, minimum):
    return TIER_ORDER.get(actual, -1) >= TIER_ORDER.get(minimum, 999)


def utc_now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def canonical_json_bytes(payload):
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def canonical_sha256(payload):
    return sha256(canonical_json_bytes(payload)).hexdigest()


def load_evidence(path):
    """Keep an omitted option distinct from a supplied null or invalid evidence file."""
    if path is None:
        return None
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(payload, dict):
        raise ValueError(f'{path}: expected a JSON evidence object')
    canonical_json_bytes(payload)
    return payload


def sign_digest(digest, key):
    if not key:
        return None
    return hmac.new(key.encode('utf-8'), digest.encode('ascii'), sha256).hexdigest()


def verify_signature(digest, signature, key, *, required=False):
    if not key:
        return not required
    if not isinstance(signature, str) or len(signature) != 64 or not signature.isascii():
        return False
    expected = sign_digest(digest, key)
    return hmac.compare_digest(expected, signature)


def _fsync_dir(directory):
    try:
        dir_fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def atomic_write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _minimal_git_env():
    """Minimal allowlisted environment for Git subprocesses (no inherited tokens/credentials)."""
    path = os.environ.get('PATH', '/usr/bin:/bin:/usr/local/bin')
    return {
        'PATH': path,
        'LANG': 'C.UTF-8',
        'LC_ALL': 'C.UTF-8',
        'TZ': 'UTC',
        'GIT_TERMINAL_PROMPT': '0',
        'GIT_CONFIG_NOSYSTEM': '1',
        'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_NO_REPLACE_OBJECTS': '1',
        'GIT_NO_LAZY_FETCH': '1',
        'GIT_ALLOW_PROTOCOL': '',
    }


def git_run(repo, *args, check=True, text=True, timeout=60, input_data=None):
    result = subprocess.run(
        [
            'git', '--no-optional-locks', '-C', str(repo),
            '-c', 'protocol.allow=never',
            '-c', 'core.quotepath=off',
            '-c', 'diff.mnemonicPrefix=false',
            '-c', 'diff.noprefix=false',
            *args,
        ],
        env=_minimal_git_env(),
        input=input_data,
        capture_output=True,
        text=text,
        timeout=timeout,
    )
    if check and result.returncode != 0:
        err = result.stderr if text else result.stderr.decode('utf-8', 'replace')
        raise ValueError(f"git {' '.join(args)} failed: {err.strip()[:300]}")
    return result


def resolve_commit(repo, ref):
    out = git_run(repo, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}')
    return out.stdout.strip()


def diff_bytes(repo, base_sha, head_sha):
    out = git_run(
        repo, 'diff', '--no-ext-diff', '--no-textconv', '--binary',
        f'{base_sha}..{head_sha}', text=False,
    )
    return out.stdout


def diff_sha256(repo, base_sha, head_sha):
    return sha256(diff_bytes(repo, base_sha, head_sha)).hexdigest()


def read_blob(repo, oid):
    if not oid or set(oid) == {'0'}:
        return b''
    return git_run(repo, 'cat-file', 'blob', oid, text=False).stdout


def blob_is_binary(data):
    """Independently classify opaque/binary/non-UTF-8 blobs regardless of .gitattributes."""
    if not data:
        return False
    if b'\x00' in data:
        return True
    try:
        data.decode('utf-8')
    except UnicodeDecodeError:
        return True
    return False


def blob_diff_lines(old_bytes, new_bytes):
    """Compute exact added and removed lines directly from authoritative old/new UTF-8 blobs."""
    old_lines = old_bytes.decode('utf-8').splitlines() if old_bytes else []
    new_lines = new_bytes.decode('utf-8').splitlines() if new_bytes else []
    added = []
    removed = []
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ('replace', 'delete'):
            removed.extend(old_lines[i1:i2])
        if tag in ('replace', 'insert'):
            added.extend(new_lines[j1:j2])
    return added, removed


def inspect_diff_tree(repo, base_sha, head_sha):
    """Authoritative NUL-delimited diff-tree inventory with 1:1 numstat and blob-level binary checks."""
    raw_out = git_run(
        repo, 'diff-tree', '-r', '--raw', '-z', '-M', '--no-textconv', '--no-ext-diff',
        base_sha, head_sha, text=False,
    ).stdout
    num_out = git_run(
        repo, 'diff-tree', '-r', '--numstat', '-z', '-M', '--no-textconv', '--no-ext-diff',
        base_sha, head_sha, text=False,
    ).stdout

    num_map = {}
    ntokens = num_out.split(b'\0')
    i = 0
    while i < len(ntokens):
        tok = ntokens[i]
        i += 1
        if not tok:
            continue
        parts = tok.split(b'\t', 2)
        if len(parts) != 3:
            raise ValueError(f'Unexpected git numstat record: {tok!r}')
        add_b, rem_b, path_b = parts
        is_bin = (add_b == b'-' or rem_b == b'-')
        added = 0 if is_bin else int(add_b)
        removed = 0 if is_bin else int(rem_b)
        if path_b == b'':
            if i + 1 >= len(ntokens):
                raise ValueError('Truncated git numstat rename record')
            old_p = ntokens[i].decode('utf-8', 'surrogateescape')
            new_p = ntokens[i + 1].decode('utf-8', 'surrogateescape')
            i += 2
            num_map[(old_p, new_p)] = (added, removed, is_bin)
        else:
            p = path_b.decode('utf-8', 'surrogateescape')
            num_map[(p, p)] = (added, removed, is_bin)

    entries = []
    rtokens = raw_out.split(b'\0')
    j = 0
    while j < len(rtokens):
        meta = rtokens[j]
        j += 1
        if not meta:
            continue
        if not meta.startswith(b':'):
            raise ValueError(f'Unexpected git raw record: {meta!r}')
        fields = meta[1:].decode('ascii').split()
        if len(fields) < 5:
            raise ValueError(f'Malformed git raw header: {meta!r}')
        old_mode, new_mode, old_oid, new_oid, status = fields[:5]
        status_code = status[0]
        if status_code in ('R', 'C'):
            if j + 1 >= len(rtokens):
                raise ValueError('Truncated git raw rename record')
            old_path = rtokens[j].decode('utf-8', 'surrogateescape')
            new_path = rtokens[j + 1].decode('utf-8', 'surrogateescape')
            j += 2
        else:
            if j >= len(rtokens):
                raise ValueError('Truncated git raw path record')
            path = rtokens[j].decode('utf-8', 'surrogateescape')
            j += 1
            old_path = None if status_code == 'A' else path
            new_path = None if status_code == 'D' else path

        lookup_key = (old_path or new_path, new_path or old_path)
        if lookup_key not in num_map:
            raise ValueError(f'Missing numstat entry for diff-tree record {lookup_key!r}')
        added, removed, git_bin = num_map[lookup_key]
        is_symlink = '120000' in (old_mode, new_mode)
        is_submodule = '160000' in (old_mode, new_mode)

        blob_bin = False
        if not is_symlink and not is_submodule:
            old_blob = read_blob(repo, old_oid) if old_oid and set(old_oid) != {'0'} else b''
            new_blob = read_blob(repo, new_oid) if new_oid and set(new_oid) != {'0'} else b''
            blob_bin = blob_is_binary(old_blob) or blob_is_binary(new_blob)
            if not blob_bin and git_bin:
                # Git marked binary via .gitattributes; recompute real text line counts from blobs.
                added_lines, removed_lines = blob_diff_lines(old_blob, new_blob)
                added = len(added_lines)
                removed = len(removed_lines)

        entries.append({
            'status': status_code,
            'old_path': old_path,
            'new_path': new_path,
            'old_mode': old_mode,
            'new_mode': new_mode,
            'old_oid': old_oid,
            'new_oid': new_oid,
            'added_lines': added,
            'removed_lines': removed,
            'is_binary': bool(git_bin or blob_bin),
            'blob_binary': bool(blob_bin),
            'is_symlink': is_symlink,
            'is_submodule': is_submodule,
        })

    if len(entries) != len(num_map):
        raise ValueError(f'Git diff-tree inventory mismatch: raw={len(entries)} vs numstat={len(num_map)}')
    return entries


def _validate_tree_relpath(rel_path):
    if not rel_path or rel_path.startswith('/') or '\\' in rel_path or '\x00' in rel_path:
        raise ValueError(f'Unsafe Git tree path: {rel_path!r}')
    norm = posixpath.normpath(rel_path)
    if norm in ('.', '..') or norm.startswith('../') or norm.startswith('/'):
        raise ValueError(f'Escaping Git tree path: {rel_path!r}')
    if norm.split('/')[0] == '.git':
        raise ValueError(f'Forbidden .git path in tree: {rel_path!r}')
    return norm


def list_tree_entries(repo, commit_sha):
    """Return authoritative tree entries {path: {mode, type, oid}} via git ls-tree -r -z."""
    out = git_run(repo, 'ls-tree', '-r', '-z', commit_sha, text=False).stdout
    entries = {}
    for rec in out.split(b'\0'):
        if not rec:
            continue
        meta_b, sep, path_b = rec.partition(b'\t')
        if not sep:
            raise ValueError(f'Malformed ls-tree entry: {rec!r}')
        mode, obj_type, oid = meta_b.decode('ascii').split()
        rel_path = _validate_tree_relpath(path_b.decode('utf-8', 'surrogateescape'))
        entries[rel_path] = {'mode': mode, 'type': obj_type, 'oid': oid}
    return entries


def _batch_read_blobs(repo, oids):
    """Read exact raw blob bytes for a list of OIDs in one git cat-file --batch call."""
    unique_oids = list(dict.fromkeys(oids))
    if not unique_oids:
        return {}
    stdin_bytes = ('\n'.join(unique_oids) + '\n').encode('ascii')
    out = git_run(repo, 'cat-file', '--batch', text=False, input_data=stdin_bytes).stdout
    blobs = {}
    pos = 0
    total = len(out)
    for expected_oid in unique_oids:
        nl = out.find(b'\n', pos)
        if nl < 0:
            raise ValueError(f'Truncated cat-file --batch header for {expected_oid}')
        header = out[pos:nl].decode('ascii')
        pos = nl + 1
        parts = header.split()
        if len(parts) < 3 or parts[1] != 'blob':
            raise ValueError(f'Unexpected cat-file --batch entry for {expected_oid}: {header!r}')
        oid, _, size_str = parts[0], parts[1], parts[2]
        size = int(size_str)
        if pos + size > total:
            raise ValueError(f'Truncated blob payload for {oid}')
        data = out[pos:pos + size]
        pos += size
        if pos < total and out[pos:pos + 1] == b'\n':
            pos += 1
        blobs[oid] = data
    return blobs


def materialize_commit(repo, commit_sha, dest_dir):
    """Materialize exact commit bytes via ls-tree + cat-file (immune to .gitattributes export-*)."""
    dest = Path(dest_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    tree = list_tree_entries(repo, commit_sha)

    blob_oids = [
        info['oid'] for info in tree.values()
        if info['type'] == 'blob' and info['mode'] in ('100644', '100755')
    ]
    blobs = _batch_read_blobs(repo, blob_oids)

    manifest = {}
    for rel_path, info in sorted(tree.items()):
        mode = info['mode']
        obj_type = info['type']
        oid = info['oid']
        if obj_type != 'blob':
            # Submodule/commit entries are never materialized into the isolated checkout.
            continue
        if mode == '120000':
            # Never materialize symlinks into untrusted execution sandboxes; check containment only.
            link_bytes = read_blob(repo, oid)
            link_target = link_bytes.decode('utf-8', 'replace')
            if link_target.startswith('/') or '..' in Path(link_target).parts:
                raise ValueError(f'Unsafe symlink in commit {commit_sha[:12]}: {rel_path} -> {link_target!r}')
            continue
        if mode not in ('100644', '100755'):
            raise ValueError(f'Unsupported Git file mode {mode} for {rel_path}')

        target = dest / Path(*rel_path.split('/'))
        target.parent.mkdir(parents=True, exist_ok=True)
        # Ensure no parent component is a symlink and target does not escape dest.
        cur = dest
        for part in rel_path.split('/')[:-1]:
            cur = cur / part
            if cur.is_symlink():
                raise ValueError(f'Symlink directory encountered while materializing {rel_path}')
        if not target.parent.resolve().is_relative_to(dest):
            raise ValueError(f'Materialized path escapes dest: {rel_path}')

        data = blobs[oid]
        file_mode = 0o755 if mode == '100755' else 0o644
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, 'O_NOFOLLOW'):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(target), flags, file_mode)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
        except BaseException:
            try:
                os.unlink(target)
            except OSError:
                pass
            raise
        os.chmod(target, file_mode)
        manifest[rel_path] = {'oid': oid, 'mode': mode, 'size': len(data), 'sha256': sha256(data).hexdigest()}

    return dest, manifest
