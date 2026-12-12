#!/usr/bin/env python3
"""Capture one side's software versions without launching a workload.

Call collect_environment() in the preflight worker after the native path has run,
then write_receipt() to a new JSON file. The CLI inventories the current process;
a fresh CLI process normally has no loaded accelerator runtime. Apply the same
contract on the target and reference. Receipts contain no hostnames, system paths
or environment dumps. Package metadata is explicitly labelled as installed.
"""
import argparse
import ctypes
import importlib.metadata
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import subprocess

_FIELDS = ('framework', 'plugin', 'runtime', 'driver', 'container')
_OPTIONAL_FIELDS = ('hardware', 'source_state')
_BACKENDS = ('cpu', 'cuda', 'cann', 'other')
_COMPONENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}')
_VALUE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+!:/@-]{0,239}')
_HARDWARE_VALUE = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._+()-]{0,79}')
_HARDWARE_FORBIDDEN = re.compile(r'(?:\bpci\b|\bmib\b|\bgib\b|\bclassification\b|\bdevice\s+sku\b|/|\\|\n|\r)', re.IGNORECASE)
_COMMIT = re.compile(r'[0-9a-f]{40}')
_SHA256 = re.compile(r'[0-9a-f]{64}')
_PARITY_PACKAGES = (
    'torch', 'transformers', 'peft', 'accelerate', 'trl', 'diffusers', 'vllm',
    'sglang', 'axolotl', 'llamafactory', 'ms-swift', 'openrlhf', 'slime',
    'verl', 'mindspeed', 'mindspeed-llm',
)
_UNKNOWNS = {'unknown', 'n/a', 'none', 'null', 'not-applicable', 'not-recorded'}
_SOURCES = {'framework': {'installed-distribution', 'native-evidence'},
            'plugin': {'installed-distribution', 'native-evidence'},
            'runtime': {'loaded-cuda-runtime-api', 'loaded-cann-library-path', 'native-evidence'},
            'driver': {'nvidia-smi-driver-query', 'ascend-driver-version-file', 'native-evidence'},
            'container': {'launcher-image'},
            'hardware': {'nvidia-smi-gpu-name', 'ascend-npu-smi-name', 'declared-hardware', 'native-evidence'}}


def _entry(value=None, source=None, applies=True):
    if not applies:
        return {'status': 'not-applicable'}
    if not isinstance(value, str) or not _VALUE.fullmatch(value) or value.lower() in _UNKNOWNS:
        return {'status': 'unknown'}
    return {'status': 'observed', 'value': value, 'source': source}


def _distribution(name):
    if not _COMPONENT.fullmatch(name):
        raise ValueError('expected a Python distribution name')
    try:
        version = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        version = None
    return {'name': name, **_entry(version, 'installed-distribution')}


def _loaded_paths(pattern):
    try:
        with open('/proc/self/maps', encoding='utf-8', errors='replace') as stream:
            paths = set()
            for line in stream:
                parts = line.rstrip('\n').split(maxsplit=5)
                if len(parts) == 6 and parts[5].startswith('/'):
                    path = Path(parts[5])
                    if pattern.fullmatch(path.name):
                        paths.add(path)
            return sorted(paths)
    except OSError:
        return []


def _cuda_runtime():
    paths = _loaded_paths(re.compile(r'libcudart(?:-[\da-f]+)?\.so(?:\.\d+)*'))
    if len(paths) != 1 or not hasattr(os, 'RTLD_NOLOAD'):
        return None
    try:
        library = ctypes.CDLL(str(paths[0]), mode=os.RTLD_NOLOAD | os.RTLD_LOCAL)
        get_version = library.cudaRuntimeGetVersion
        get_version.argtypes = [ctypes.POINTER(ctypes.c_int)]
        get_version.restype = ctypes.c_int
        result = ctypes.c_int()
        if get_version(ctypes.byref(result)) == 0 and result.value >= 1000:
            return f'{result.value // 1000}.{result.value % 1000 // 10}'
    except (AttributeError, OSError):
        pass
    return None


def _cann_runtime():
    paths = _loaded_paths(re.compile(r'(?:libascendcl|libopapi(?:_transformer)?)\.so(?:\.\d+)*'))
    versions = set()
    for path in paths:
        version = None
        for root in path.parents:
            if match := re.fullmatch(r'cann-(\d+\.\d+(?:\.\d+)*(?:[._-][A-Za-z0-9]+)*)', root.name):
                version = match[1]
                break
            if root.parent.name == 'ascend-toolkit' and re.fullmatch(r'\d+\.\d+(?:\.\d+)*', root.name):
                version = root.name
                break
        if version is None:
            return None
        versions.add(version)
    return next(iter(versions)) if len(versions) == 1 else None


def _cuda_driver():
    try:
        report = subprocess.run(['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'],
                                capture_output=True, text=True, timeout=5, check=True)
        versions = {row.strip() for row in report.stdout.splitlines() if row.strip()}
        if len(versions) == 1:
            version = next(iter(versions))
            if re.fullmatch(r'\d+(?:\.\d+)+', version):
                return version
    except (OSError, UnicodeError, subprocess.SubprocessError):
        pass
    return None


def _cann_driver():
    try:
        with Path('/usr/local/Ascend/driver/version.info').open(encoding='utf-8') as stream:
            versions = set(re.findall(r'^Version\s*=\s*([^\s]+)[ \t]*$', stream.read(16384), re.MULTILINE))
        return next(iter(versions)) if len(versions) == 1 else None
    except (OSError, UnicodeError):
        return None


def _hardware_entry(value=None, source=None, applies=True):
    if not applies:
        return {'status': 'not-applicable'}
    if not isinstance(value, str):
        return {'status': 'unknown'}
    cleaned = ' '.join(value.strip().split())
    if (not cleaned or cleaned.lower() in _UNKNOWNS
            or not _HARDWARE_VALUE.fullmatch(cleaned) or _HARDWARE_FORBIDDEN.search(cleaned)):
        return {'status': 'unknown'}
    return {'status': 'observed', 'value': cleaned, 'source': source}


def _cuda_hardware():
    try:
        report = subprocess.run(['nvidia-smi', '--query-gpu=name', '--format=csv,noheader'],
                                capture_output=True, text=True, timeout=5, check=True)
        names = [row.strip() for row in report.stdout.splitlines() if row.strip()]
        unique = set(names)
        if len(unique) == 1:
            name = next(iter(unique))
            return f'{len(names)}x {name}' if len(names) > 1 else name
    except (OSError, UnicodeError, subprocess.SubprocessError):
        pass
    return None


def _source_state_for(name):
    """Detect editable/local-git cleanliness for a distribution without leaking paths."""
    try:
        dist = importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return {'status': 'unknown'}
    raw = dist.read_text('direct_url.json')
    if not raw:
        return {'status': 'installed_wheel', 'editable': False}
    try:
        info = json.loads(raw)
    except ValueError:
        return {'status': 'unknown'}
    editable = bool((info.get('dir_info') or {}).get('editable'))
    url = info.get('url', '')
    parsed = urlsplit(url)
    if parsed.scheme != 'file' or not parsed.path:
        return {'status': 'direct_url', 'editable': editable}
    folder = Path(parsed.path)
    if not folder.is_dir():
        return {'status': 'local_dir', 'editable': editable}
    state = {'status': 'local_dir', 'editable': editable}
    try:
        commit = subprocess.run(['git', '-C', str(folder), 'rev-parse', 'HEAD'],
                                capture_output=True, text=True, timeout=5, check=True).stdout.strip().lower()
        if _COMMIT.fullmatch(commit):
            dirty = bool(subprocess.run(['git', '-C', str(folder), 'status', '--porcelain', '--untracked-files=no'],
                                        capture_output=True, text=True, timeout=5, check=True).stdout.strip())
            state.update(status='git_checkout', commit=commit, dirty=dirty)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        pass
    return state


def collect_environment(backend, framework, *, plugin=None, no_plugin=False, container=None, bare_metal=False,
                        hardware=None, include_source_state=False):
    """Return an allowlisted receipt. Supply a container image ID from the launcher.

    Select no_plugin/bare_metal only when known. CANN versions are inferred
    from versioned paths of mapped CANN libraries; mixed or unversioned paths
    remain unknown. CUDA uses the mapped libcudart API, not the driver banner
    or a framework's build version. Fields for other accelerators are reserved
    and unknown until a collector is added.
    """
    if backend not in _BACKENDS or (plugin and no_plugin) or (container and bare_metal):
        raise ValueError('invalid backend or conflicting environment options')
    runtime, driver = _entry(applies=backend != 'cpu'), _entry(applies=backend != 'cpu')
    if backend == 'cuda':
        runtime = _entry(_cuda_runtime(), 'loaded-cuda-runtime-api')
        driver = _entry(_cuda_driver(), 'nvidia-smi-driver-query')
    elif backend == 'cann':
        runtime = _entry(_cann_runtime(), 'loaded-cann-library-path')
        driver = _entry(_cann_driver(), 'ascend-driver-version-file')
    receipt = dict(schema_version=1, backend=backend, framework=_distribution(framework),
                   plugin=_distribution(plugin) if plugin else _entry(applies=not no_plugin),
                   runtime=runtime, driver=driver, container=_entry(container, 'launcher-image', not bare_metal))
    if hardware is not None:
        hw_entry = _hardware_entry(hardware, 'declared-hardware')
        if hw_entry['status'] != 'observed':
            raise ValueError('hardware must be a short canonical platform label without device dumps or paths')
        receipt['hardware'] = hw_entry
    elif backend == 'cuda':
        detected = _cuda_hardware()
        if detected is not None:
            hw_entry = _hardware_entry(detected, 'nvidia-smi-gpu-name')
            if hw_entry['status'] == 'observed':
                receipt['hardware'] = hw_entry
    if include_source_state:
        states = {'framework': _source_state_for(framework)}
        if plugin:
            states['plugin'] = _source_state_for(plugin)
        receipt['source_state'] = states
    return receipt


def _validate_source_state(entry, label):
    if not isinstance(entry, dict):
        raise ValueError(f'invalid source_state entry: {label}')
    status = entry.get('status')
    if status not in ('unknown', 'installed_wheel', 'direct_url', 'local_dir', 'git_checkout'):
        raise ValueError(f'invalid source_state status: {label}')
    if 'editable' in entry and type(entry['editable']) is not bool:
        raise ValueError(f'source_state editable must be boolean: {label}')
    if status == 'git_checkout':
        if not isinstance(entry.get('commit'), str) or not _COMMIT.fullmatch(entry['commit']):
            raise ValueError(f'source_state git_checkout requires 40-char commit: {label}')
        if type(entry.get('dirty')) is not bool:
            raise ValueError(f'source_state git_checkout requires boolean dirty flag: {label}')


def validate_receipt(receipt):
    """Validate the portable receipt, including receipts from native adapters."""
    required = {'schema_version', 'backend', *_FIELDS}
    allowed = required | set(_OPTIONAL_FIELDS)
    if (not isinstance(receipt, dict) or not (required <= set(receipt) <= allowed)
            or type(receipt['schema_version']) is not int or receipt['schema_version'] != 1
            or receipt['backend'] not in _BACKENDS):
        raise ValueError('invalid environment receipt schema')
    backend = receipt['backend']
    for field in _FIELDS:
        entry = receipt[field]
        if not isinstance(entry, dict):
            raise ValueError(f'invalid environment field: {field}')
        status = entry.get('status')
        expected = {'status'}
        if field == 'framework' or field == 'plugin' and ('name' in entry or status == 'observed'):
            expected.add('name')
            if not isinstance(entry.get('name'), str) or not _COMPONENT.fullmatch(entry['name']):
                raise ValueError(f'invalid environment component: {field}')
        if status == 'observed':
            expected.update(('value', 'source'))
            source = entry.get('source')
            if (not isinstance(source, str) or source not in _SOURCES[field]
                    or _entry(entry.get('value'), source)['status'] != 'observed'
                    or source in ('loaded-cuda-runtime-api', 'nvidia-smi-driver-query') and backend != 'cuda'
                    or source in ('loaded-cann-library-path', 'ascend-driver-version-file') and backend != 'cann'):
                raise ValueError(f'invalid environment observation: {field}')
        if (status not in ('observed', 'unknown', 'not-applicable') or set(entry) != expected
                or field == 'framework' and status == 'not-applicable'
                or field == 'plugin' and 'name' in entry and status == 'not-applicable'
                or field in ('runtime', 'driver') and (status == 'not-applicable') != (backend == 'cpu')):
            raise ValueError(f'invalid environment field state: {field}')
    if 'hardware' in receipt:
        entry = receipt['hardware']
        if not isinstance(entry, dict) or entry.get('status') not in ('observed', 'unknown', 'not-applicable'):
            raise ValueError('invalid environment field: hardware')
        if entry['status'] == 'observed':
            source = entry.get('source')
            if (set(entry) != {'status', 'value', 'source'} or source not in _SOURCES['hardware']
                    or _hardware_entry(entry.get('value'), source)['status'] != 'observed'):
                raise ValueError('invalid environment observation: hardware')
        elif set(entry) != {'status'}:
            raise ValueError('invalid environment field state: hardware')
    if 'source_state' in receipt:
        states = receipt['source_state']
        if not isinstance(states, dict) or not states or set(states) - {'framework', 'plugin'}:
            raise ValueError('invalid environment field: source_state')
        for key, item in states.items():
            _validate_source_state(item, key)


def collect_parity_bundle(receipt, *, extra_packages=(), checkpoint_sha256=None):
    """Build a check_env_parity.py input JSON from a validated strict receipt + installed core libraries."""
    validate_receipt(receipt)
    names = []
    seen = set()
    fw_name = (receipt.get('framework') or {}).get('name')
    for candidate in (fw_name, *_PARITY_PACKAGES, *extra_packages):
        if not candidate:
            continue
        key = str(candidate).strip()
        norm = key.lower().replace('_', '-')
        if norm in seen:
            continue
        seen.add(norm)
        names.append(key)
    libraries = {}
    for name in names:
        if not _COMPONENT.fullmatch(name):
            raise ValueError(f'invalid extra package name: {name}')
        try:
            ver = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        if ver:
            libraries[name] = ver
    bundle = {
        'kind': 'environment-parity-input',
        'schema_version': 1,
        'backend': receipt['backend'],
        'framework': receipt['framework'],
        'libraries': libraries,
    }
    if 'source_state' in receipt:
        bundle['source_state'] = receipt['source_state']
    if checkpoint_sha256 is not None:
        digest = str(checkpoint_sha256).strip().lower()
        if not _SHA256.fullmatch(digest):
            raise ValueError('checkpoint_sha256 must be a 64-char lowercase hex SHA-256')
        bundle['checkpoint_sha256'] = digest
    return bundle


def write_receipt(path, receipt):
    """Write a new receipt without replacing an earlier run's evidence."""
    validate_receipt(receipt)
    payload = json.dumps(receipt, indent=2, allow_nan=False) + '\n'
    with Path(path).open('x', encoding='utf-8') as stream:
        stream.write(payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--backend', choices=_BACKENDS, required=True)
    parser.add_argument('--framework', required=True, help='Python distribution name')
    plugin = parser.add_mutually_exclusive_group()
    plugin.add_argument('--plugin', help='Python distribution name')
    plugin.add_argument('--no-plugin', action='store_true')
    container = parser.add_mutually_exclusive_group()
    container.add_argument('--container', help='image name, digest or both from launcher')
    container.add_argument('--bare-metal', action='store_true')
    parser.add_argument('--hardware', help='short canonical hardware platform label (e.g. "NVIDIA H200", "Ascend 910C")')
    parser.add_argument('--include-source-state', action='store_true',
                        help='record editable/git commit and dirty cleanliness for framework/plugin without paths')
    parser.add_argument('--parity-output', type=Path,
                        help='also write a check_env_parity.py input JSON with installed core libraries')
    parser.add_argument('--extra-package', action='append', default=[],
                        help='additional Python distribution name to include in --parity-output (repeatable)')
    parser.add_argument('--checkpoint-sha256',
                        help='64-char SHA-256 digest of pinned checkpoint to record in --parity-output')
    parser.add_argument('--output', required=True, type=Path)
    a = vars(parser.parse_args(argv))
    output = a.pop('output')
    parity_output = a.pop('parity_output')
    extra_packages = a.pop('extra_package')
    checkpoint_sha256 = a.pop('checkpoint_sha256')
    try:
        receipt = collect_environment(**a)
        bundle = None
        if parity_output is not None:
            bundle = collect_parity_bundle(receipt, extra_packages=extra_packages,
                                           checkpoint_sha256=checkpoint_sha256)
        write_receipt(output, receipt)
        if parity_output is not None:
            with parity_output.open('x', encoding='utf-8') as stream:
                stream.write(json.dumps(bundle, indent=2, allow_nan=False) + '\n')
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
