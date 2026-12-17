#!/usr/bin/env python3
"""Measure operator variants (baseline, slow fix, kernels) against an FP64 reference and each other.
Call: check(spec); CLI: python scripts/kernel_check.py --spec S.json --output NEW.json
Input: per test case, the FP64 (or analytic) reference recomputed on CPU and each variant's output
on the same operands (one array, or a list of repeated runs); optional paired timing samples.
Output: per variant and case the relative RMSE and max error vs FP64, the same errors for the
reference correctly rounded to the dtype (the floor a kernel in that dtype can reach), repeat
reproducibility, comparison with the baseline and slow fix, and timing statistics.
Requires: NumPy (NPY/NPZ arrays).

Details:
spec: {"operator":TEXT, "dtype":"bf16|fp16|fp32|fp64|complex64|complex128", "reduction":K,
  optional "bound":x, "c":1.0, "tolerance":0.05, optional "match_nonfinite":false, "strict_output_dtype":false, "head_sha":SHA,
  "baseline":"baseline", "slow_fix":"slow_fix", "reference_semantics":TEXT,
  "cases":[{"id":TEXT, "shape_class":"captured|random|edge", "reference":P, optional "mask":P,
            optional "match_nonfinite":false, "variants":{NAME: P | [P, P, ...]}}],
  optional "timing":{"unit":"ms", "conditions":{...}, "variants":{NAME:[samples]}}}
P is a .npy path or "file.npz:array"; relative paths resolve from the spec. A list of
outputs is scored run by run on identical inputs. Duplicate artifact references
count once. Per-case error uses the worst repeat; repeated outputs are also compared.
error = rmse(variant - ref) / rms(ref); max_error = max|variant - ref| / max|ref|
(using overflow/underflow-safe scaled norms). When match_nonfinite is true (strict JSON bool),
reference NaN and signed +/-Inf positions/signs must match exactly (componentwise for complex).
bound = spec bound, else c * u(dtype) * sqrt(K) (u = 2^-8 bf16, 2^-11 fp16, 2^-24 fp32/complex64, 2^-53 fp64/complex128).
rounded_reference: ref rounded to the dtype (bf16 via fp32, round-to-nearest-even) and scored the same.
Checks per variant: within_bound (all cases finite and error <= bound), reproducible (true, false,
or not_measured without repeats), vs_slow_fix (no case error above (1 + tolerance) * slow fix error),
vs_baseline per case (closer | farther | unchanged at the same tolerance).
Timing: median, min, max, interquartile range and sample count per variant, and median ratio to the
baseline. Timing samples must come from one host and session (paired); the tool reports raw values
and ratios and judges no performance limit. Missing measurements are reported as not_measured.
CLI exit: 0=report written, 2=input error.
"""

__all__ = ['check', 'round_to_dtype']
import argparse
import json
import math
from pathlib import Path
import sys
import re
import zipfile
import numpy as np

UNIT_ROUNDOFF = {
    'bf16': 2.0 ** -8,
    'fp16': 2.0 ** -11,
    'fp32': 2.0 ** -24,
    'fp64': 2.0 ** -53,
    'complex64': 2.0 ** -24,
    'complex128': 2.0 ** -53,
}
ALIASES = {
    'bfloat16': 'bf16',
    'float16': 'fp16',
    'half': 'fp16',
    'float32': 'fp32',
    'float64': 'fp64',
    'cfloat': 'complex64',
    'complex_fp32': 'complex64',
    'cdouble': 'complex128',
    'complex_fp64': 'complex128',
}
COMPLEX_DTYPES = frozenset({'complex64', 'complex128'})


def _dtype(name):
    name = ALIASES.get(str(name).lower(), str(name).lower())
    if name not in UNIT_ROUNDOFF:
        raise ValueError('dtype must be bf16, fp16, fp32, fp64, complex64 or complex128')
    return name


def round_to_dtype(values, dtype):
    """Round float64/complex128 values to the dtype and return in high-precision reference dtype."""
    dtype = _dtype(dtype)
    if dtype in COMPLEX_DTYPES:
        arr = np.asarray(values, dtype=np.complex128)
        if dtype == 'complex128':
            return arr.copy()
        return arr.astype(np.complex64).astype(np.complex128)
    values = np.asarray(values, dtype=np.float64)
    if dtype == 'fp64':
        return values.copy()
    if dtype == 'fp32':
        return values.astype(np.float32).astype(np.float64)
    if dtype == 'fp16':
        return values.astype(np.float16).astype(np.float64)
    bits = values.astype(np.float32).view(np.uint32)
    bits = (bits + (((bits >> 16) & 1) + np.uint32(0x7FFF))) & np.uint32(0xFFFF0000)
    return bits.view(np.float32).astype(np.float64)


def _source(ref, base):
    path, _, key = str(ref).partition(':')
    return (base / path).resolve(), key


def _canonical_npz_key(path, key):
    """Resolve NPZ archive member aliases (e.g. 'output' vs 'output.npy') canonically."""
    if not key:
        return ''
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
    member = key if key in names else key + '.npy'
    if names.count(member) != 1:
        raise ValueError(f'{path}: missing or ambiguous NPZ member {key!r}')
    return member


def _load(ref, base):
    path, key = _source(ref, base)
    if key:
        member = _canonical_npz_key(path, key)
        # Read exactly the member used for repeat identity, even for double suffixes.
        with zipfile.ZipFile(path) as archive, archive.open(member) as stream:
            return np.lib.format.read_array(stream, allow_pickle=False)
    data = np.load(path, allow_pickle=False)
    if not isinstance(data, np.ndarray):
        data.close()
        raise ValueError(f'{ref}: name the array as file.npz:array')
    return data


def _strict_bool(value, field):
    if type(value) is not bool:
        raise ValueError(f'{field} must be a JSON boolean')
    return value


def _strict_float(value, field):
    if type(value) is bool or not isinstance(value, (int, float)):
        raise ValueError(f'{field} must be a finite number, not {type(value).__name__}')
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f'{field} must be finite') from exc
    if not math.isfinite(out):
        raise ValueError(f'{field} must be finite')
    return out


def _strict_int(value, field):
    if type(value) is not int:
        raise ValueError(f'{field} must be an integer, not {type(value).__name__}')
    return value


def _max_comp_abs(arr, is_complex):
    if arr.size == 0:
        return 0.0
    if is_complex or np.iscomplexobj(arr):
        return max(float(np.max(np.abs(np.real(arr)))), float(np.max(np.abs(np.imag(arr)))))
    return float(np.max(np.abs(arr)))


def _unit_norms(arr, is_complex):
    """Return (scale, unit_rms, unit_peak) without overflow or subnormal underflow."""
    if arr.size == 0:
        return 0.0, 0.0, 0.0
    scale = _max_comp_abs(arr, is_complex)
    if scale == 0.0:
        return 0.0, 0.0, 0.0
    if not math.isfinite(scale):
        return math.inf, math.inf, math.inf
    if is_complex or np.iscomplexobj(arr):
        rs = np.real(arr) / scale
        is_ = np.imag(arr) / scale
        sq = rs * rs + is_ * is_
        return scale, float(np.sqrt(np.mean(sq))), float(np.sqrt(np.max(sq)))
    s = arr / scale
    sq = s * s
    return scale, float(np.sqrt(np.mean(sq))), float(np.max(np.abs(s)))


def _safe_ratio(scale_num, unit_num, scale_den, unit_den, shift=0):
    """Combine exponents last, preserving nonzero errors even below the float64 range."""
    if scale_num == 0 or unit_num == 0:
        return 0.0
    num, ne = math.frexp(scale_num)
    den, de = math.frexp(scale_den)
    try:
        ratio = math.ldexp((num * unit_num) / (den * unit_den), ne - de + shift)
    except OverflowError:
        return math.inf
    return max(ratio, math.ulp(0.0))


def _scaled_rel_errors_pair(value, reference, is_complex):
    """Subtract before normalization so adjacent floats and tiny residuals remain distinct."""
    if not reference.size:
        return 0.0, 0.0
    s_ref, ref_rms, ref_peak = _unit_norms(reference, is_complex)
    with np.errstate(over='ignore', under='ignore', invalid='ignore'):
        diff = value - reference
        shift = 0
        if not np.all(np.isfinite(diff)):
            # Two finite operands of opposite sign can overflow on subtraction.
            diff = value * 0.5 - reference * 0.5
            shift = 1
        scale, rms, peak = _unit_norms(diff, is_complex)
    if not math.isfinite(scale) or not math.isfinite(s_ref):
        return math.inf, math.inf
    if not s_ref:
        s_ref = ref_rms = ref_peak = 1.0  # Absolute errors for an all-zero reference.
    return (_safe_ratio(scale, rms, s_ref, ref_rms, shift),
            _safe_ratio(scale, peak, s_ref, ref_peak, shift))


def _arrays_equal_strict(first, second, is_complex):
    """Exact componentwise equality preserving int64 precision, NaN and signed +/-Inf."""
    a = np.asarray(first)
    b = np.asarray(second)
    if a.shape != b.shape:
        return False
    if np.issubdtype(a.dtype, np.integer) and np.issubdtype(b.dtype, np.integer):
        if a.dtype == b.dtype:
            return bool(np.array_equal(a, b))
        return bool(np.array_equal(a.astype(object), b.astype(object)))
    if np.issubdtype(a.dtype, np.bool_) or np.issubdtype(b.dtype, np.bool_):
        return a.dtype == b.dtype and bool(np.array_equal(a, b))
    if np.issubdtype(a.dtype, np.integer) or np.issubdtype(b.dtype, np.integer):
        return False
    if is_complex or np.iscomplexobj(a) or np.iscomplexobj(b):
        ac = np.asarray(a, dtype=np.complex128)
        bc = np.asarray(b, dtype=np.complex128)
        return (
            _arrays_equal_strict(np.real(ac), np.real(bc), False)
            and _arrays_equal_strict(np.imag(ac), np.imag(bc), False)
        )
    af = np.asarray(a, dtype=np.float64)
    bf = np.asarray(b, dtype=np.float64)
    if not np.array_equal(np.isnan(af), np.isnan(bf)):
        return False
    if not np.array_equal(np.isposinf(af), np.isposinf(bf)):
        return False
    if not np.array_equal(np.isneginf(af), np.isneginf(bf)):
        return False
    fin = np.isfinite(af)
    return bool(np.array_equal(af[fin], bf[fin]))


def _classify_storage_dtype(raw_val, declared_dtype, is_complex):
    """Validate array dtype against declared dtype and classify wider-precision storage."""
    arr = np.asarray(raw_val)
    if np.issubdtype(arr.dtype, np.bool_) or np.issubdtype(arr.dtype, np.integer):
        raise ValueError(
            f'integer/boolean array dtype {arr.dtype} cannot be lossily coerced to floating/complex {declared_dtype}'
        )
    if not is_complex and np.iscomplexobj(arr):
        raise ValueError(f'complex array dtype {arr.dtype} cannot be scored under real dtype {declared_dtype!r}')
    component_bytes = arr.dtype.itemsize // (2 if arr.dtype.kind == 'c' else 1)
    if arr.dtype.kind not in 'fc' or component_bytes > 8:
        raise ValueError(f'unsupported array dtype {arr.dtype} for {declared_dtype!r}')
    limit = {'fp16': 2, 'bf16': 2, 'fp32': 4, 'complex64': 4, 'fp64': 8, 'complex128': 8}
    wider = component_bytes > limit[declared_dtype]
    if declared_dtype == 'bf16' and component_bytes <= 4:
        # NumPy archives often store BF16 values as exactly widened FP32.
        fin = arr[np.isfinite(arr)]
        wider = not np.array_equal(fin, round_to_dtype(fin, 'bf16'))
    return str(arr.dtype), wider


def _measure_runs(runs, reference, mask, bound, floor, base, *, dtype='fp32',
                  match_nonfinite=False, is_complex=False, strict_output_dtype=False):
    seen, errors = set(), []
    first, identical = None, True
    storage_dtypes = []
    wider_any = False
    for ref in runs:
        path, key = _source(ref, base)
        info = path.stat()
        canon_key = _canonical_npz_key(path, key)
        identity = (info.st_dev, info.st_ino, canon_key)
        if identity in seen:
            continue
        seen.add(identity)
        value = _load(ref, base)
        storage, wider = _classify_storage_dtype(value, dtype, is_complex)
        if strict_output_dtype and wider:
            raise ValueError(
                f'{ref}: output storage dtype {storage} is wider than declared dtype {dtype}'
            )
        storage_dtypes.append(storage)
        wider_any |= wider
        error = _errors(value, reference, mask, match_nonfinite=match_nonfinite, is_complex=is_complex)
        error['within_bound'] = (
            math.isfinite(error['error'])
            and error['error'] <= bound
            and error.get('nonfinite_mismatches', 0) == 0
        )
        errors.append(error)
        if first is None:
            first = value
        else:
            identical &= _arrays_equal_strict(first, value, is_complex)
    worst = max(row['error'] for row in errors)
    row = dict(error=worst, max_error=max(row['max_error'] for row in errors),
               nonfinite=max(row['nonfinite'] for row in errors), within_bound=all(row['within_bound'] for row in errors),
               to_floor=worst / floor if floor > 0 else None,
               reproducible=identical if len(errors) > 1 else 'not_measured', repeats=len(errors),
               repeat_errors=errors, duplicate_outputs=len(runs) - len(errors),
               storage_dtype=storage_dtypes[0] if len(set(storage_dtypes)) == 1 else sorted(set(storage_dtypes)),
               wider_than_declared_dtype=wider_any)
    row['nonfinite_mismatches'] = max(r['nonfinite_mismatches'] for r in errors)
    return row


def _nonfinite_mismatch_count(value, reference, is_complex):
    if is_complex:
        parts = ((np.real(value), np.real(reference)), (np.imag(value), np.imag(reference)))
        bad = np.zeros(value.shape, dtype=bool)
        for v_part, r_part in parts:
            bad |= (np.isnan(v_part) != np.isnan(r_part))
            bad |= (np.isposinf(v_part) != np.isposinf(r_part))
            bad |= (np.isneginf(v_part) != np.isneginf(r_part))
        return int(bad.sum())
    bad = (
        (np.isnan(value) != np.isnan(reference))
        | (np.isposinf(value) != np.isposinf(reference))
        | (np.isneginf(value) != np.isneginf(reference))
    )
    return int(bad.sum())


def _errors(value, reference, mask, *, match_nonfinite=False, is_complex=False):
    raw_val = np.asarray(value)
    if np.issubdtype(raw_val.dtype, np.bool_) or np.issubdtype(raw_val.dtype, np.integer):
        raise ValueError(f'integer/boolean output dtype {raw_val.dtype} is not supported')
    if not is_complex and np.iscomplexobj(raw_val):
        raise ValueError('complex output cannot be scored under a real dtype')
    value = np.asarray(raw_val, dtype=np.complex128 if is_complex else np.float64)
    if value.shape != reference.shape:
        raise ValueError(f'shape {value.shape} differs from reference {reference.shape}')
    if mask is not None:
        value, reference = value[mask], reference[mask]
    if not value.size:
        raise ValueError('at least one unmasked reference element is required')
    if match_nonfinite:
        mismatches = _nonfinite_mismatch_count(value, reference, is_complex)
        nonfinite_count = int(value.size - np.isfinite(value).sum())
        if mismatches > 0:
            return dict(error=math.inf, max_error=math.inf, nonfinite=nonfinite_count,
                        nonfinite_mismatches=mismatches)
        if is_complex:
            # Drop fully nonfinite elements. In mixed elements, retain the finite
            # component with its original magnitude and zero the matched component.
            keep = np.isfinite(reference.real) | np.isfinite(reference.imag)
            value, reference = value[keep].copy(), reference[keep].copy()
            for a in (value, reference):
                a.real[~np.isfinite(a.real)] = 0
                a.imag[~np.isfinite(a.imag)] = 0
        else:
            keep = np.isfinite(reference)
            value, reference = value[keep], reference[keep]
        err, max_err = _scaled_rel_errors_pair(value, reference, is_complex)
        return dict(error=err, max_error=max_err, nonfinite=nonfinite_count, nonfinite_mismatches=0)
    if not np.all(np.isfinite(value)):
        count = int(value.size - np.isfinite(value).sum())
        return dict(error=math.inf, max_error=math.inf, nonfinite=count, nonfinite_mismatches=count)
    err, max_err = _scaled_rel_errors_pair(value, reference, is_complex)
    return dict(error=err, max_error=max_err, nonfinite=0, nonfinite_mismatches=0)


def _change(after, before, tolerance):
    if after < (1 - tolerance) * before:
        return 'closer'
    if after > (1 + tolerance) * before:
        return 'farther'
    return 'unchanged'


def _timing(samples):
    if not isinstance(samples, list) or not samples:
        raise ValueError('timing samples must be a non-empty list of positive numbers')
    cleaned = [_strict_float(s, 'timing sample') for s in samples]
    values = np.asarray(cleaned, dtype=np.float64)
    if values.ndim != 1 or values.size == 0 or not np.all(np.isfinite(values)) or np.any(values <= 0):
        raise ValueError('timing samples must be a non-empty list of positive numbers')
    q1, median, q3 = (float(v) for v in np.percentile(values, [25, 50, 75]))
    return dict(samples=int(values.size), median=median, min=float(values.min()), max=float(values.max()),
                iqr=q3 - q1)


def check(spec, base=Path('.')):
    dtype = _dtype(spec.get('dtype', ''))
    if 'head_sha' in spec and (not isinstance(spec['head_sha'], str) or not re.fullmatch('[0-9a-f]{40}', spec['head_sha'])):
        raise ValueError('head_sha must be a full commit SHA')
    if 'bound' in spec:
        bound, basis = _strict_float(spec['bound'], 'bound'), 'given'
    else:
        reduction = _strict_int(spec.get('reduction', 0), 'reduction')
        if reduction < 1:
            raise ValueError('give bound, or reduction >= 1')
        c_val = _strict_float(spec.get('c', 1.0), 'c')
        bound = c_val * UNIT_ROUNDOFF[dtype] * math.sqrt(reduction)
        basis = f"c*u({dtype})*sqrt({reduction})"
    tolerance = _strict_float(spec.get('tolerance', 0.05), 'tolerance')
    if not all(math.isfinite(x) and x >= 0 for x in (bound, tolerance)):
        raise ValueError('bound and tolerance must be finite and nonnegative')
    strict_output_dtype = _strict_bool(spec.get('strict_output_dtype', False), 'strict_output_dtype')
    baseline, slow_fix = spec.get('baseline', 'baseline'), spec.get('slow_fix', 'slow_fix')
    cases = spec.get('cases')
    if not isinstance(cases, list) or not cases:
        raise ValueError('cases must be a non-empty list')
    names = list(dict.fromkeys(name for case in cases for name in case.get('variants', {})))
    if baseline not in names:
        raise ValueError(f'every spec needs the baseline variant {baseline!r}')
    is_complex = dtype in COMPLEX_DTYPES
    default_match_nonfinite = _strict_bool(spec.get('match_nonfinite', False), 'match_nonfinite')
    rows, floors = {name: {} for name in names}, {}
    for case in cases:
        cid = case['id']
        if cid in floors:
            raise ValueError(f'duplicate kernel case {cid!r}')
        case_match_nonfinite = _strict_bool(case.get('match_nonfinite', default_match_nonfinite),
                                            f'{cid}.match_nonfinite')
        raw_ref = np.asarray(_load(case['reference'], base))
        if np.issubdtype(raw_ref.dtype, np.bool_) or np.issubdtype(raw_ref.dtype, np.integer):
            raise ValueError(f'{cid}: integer/boolean reference dtype {raw_ref.dtype} is not supported')
        if not is_complex and np.iscomplexobj(raw_ref):
            raise ValueError(f'{cid}: complex reference cannot be scored under real dtype {dtype!r}')
        if raw_ref.dtype.kind not in 'fc' or raw_ref.dtype.itemsize > (16 if np.iscomplexobj(raw_ref) else 8):
            raise ValueError(f'{cid}: unsupported reference dtype {raw_ref.dtype}')
        reference = np.asarray(raw_ref, dtype=np.complex128 if is_complex else np.float64)
        if not case_match_nonfinite and not np.all(np.isfinite(reference)):
            raise ValueError(f'{cid}: the FP64 reference has non-finite values')
        mask = None
        if case.get('mask') is not None:
            mask = np.asarray(_load(case['mask'], base), dtype=bool)
            mask = np.broadcast_to(mask.reshape(mask.shape + (1,) * (reference.ndim - mask.ndim)), reference.shape)
        floor = _errors(round_to_dtype(reference, dtype), reference, mask,
                        match_nonfinite=case_match_nonfinite, is_complex=is_complex)
        floors[cid] = dict(floor, shape=list(reference.shape), shape_class=case.get('shape_class'))
        for name, refs in case['variants'].items():
            runs = refs if isinstance(refs, list) else [refs]
            if not runs:
                raise ValueError(f'{cid}/{name}: no output')
            rows[name][cid] = dict(_measure_runs(runs, reference, mask, bound, floor['error'], base,
                                                 dtype=dtype, match_nonfinite=case_match_nonfinite,
                                                 is_complex=is_complex, strict_output_dtype=strict_output_dtype),
                                   shape_class=case.get('shape_class'))
    variants = {}
    for name in names:
        per_case = rows[name]
        result = dict(cases=per_case, missing_cases=[c['id'] for c in cases if c['id'] not in per_case])
        result['within_bound'] = not result['missing_cases'] and all(r['within_bound'] for r in per_case.values())
        flags = [r['reproducible'] for r in per_case.values()]
        result['reproducible'] = (False if any(f is False for f in flags)
                                  else True if not result['missing_cases'] and all(f is True for f in flags)
                                  else 'not_measured')
        if name != baseline:
            result['vs_baseline'] = {cid: _change(r['error'], rows[baseline][cid]['error'], tolerance)
                                     for cid, r in per_case.items() if cid in rows[baseline]}
        if slow_fix in rows and name != slow_fix:
            result['missing_slow_fix_cases'] = sorted(set(per_case) - set(rows[slow_fix]))
            result['vs_slow_fix'] = ('not_measured' if result['missing_slow_fix_cases'] else all(
                math.isfinite(per_case[cid]['error']) and math.isfinite(rows[slow_fix][cid]['error']) and
                per_case[cid]['error'] <= (1 + tolerance) * rows[slow_fix][cid]['error'] for cid in per_case))
        variants[name] = result
    timing = spec.get('timing')
    performance = dict(status='not_measured', reason='no timing samples in the spec')
    if timing:
        measured = {name: _timing(samples) for name, samples in (timing.get('variants') or {}).items()}
        performance = dict(status='measured', unit=timing.get('unit', 'ms'), conditions=timing.get('conditions'),
                           pairing='samples given in one spec are treated as one host and session',
                           variants=measured, not_measured=[n for n in names if n not in measured])
        if baseline in measured:
            for name, row in measured.items():
                row['median_ratio_to_baseline'] = row['median'] / measured[baseline]['median']
    # Nonfinite outputs are observed failures, represented as null errors in JSON.
    result_rows = [*floors.values(), *(row for cases in rows.values() for row in cases.values())]
    runs = [run for row in result_rows for run in row.get('repeat_errors', [])]
    for row in result_rows + runs:
        for key in ('error', 'max_error', 'to_floor'):
            val = row.get(key)
            if isinstance(val, float) and not math.isfinite(val):
                row[key] = None
    return dict(kind='kernel-check', schema_version=1, operator=spec.get('operator'), dtype=dtype,
                **({'head_sha': spec['head_sha']} if 'head_sha' in spec else {}),
                reduction=spec.get('reduction'), reference_semantics=spec.get('reference_semantics'),
                bound=bound, bound_basis=basis, tolerance=tolerance, baseline=baseline,
                slow_fix=slow_fix if slow_fix in rows else None, rounded_reference=floors,
                variants=variants, performance=performance,
                scope='these operands and shapes on the measured host; end-to-end effects are measured separately')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nDetails:\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--spec', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    try:
        spec = json.loads(args.spec.read_text())
        result = check(spec, args.spec.resolve().parent)
        text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
        if args.output:
            with args.output.open('x') as stream:
                stream.write(text)
        print(text, end='')
    except (OSError, ValueError, KeyError, TypeError, OverflowError, zipfile.BadZipFile) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
