#!/usr/bin/env python3
"""Compare decoded image or video tensors and emit scalar-metrics for nb-diffusion-v1 (NumPy).
Call: compare_media(a, b, data_range=None, channel_axis=-1, sides=None);
      CLI: python scripts/compare_media.py --side-a A.npy --side-b B.npy [--sides A B] [--data-range 1.0] --output NEW.json
Input: Two identical-shape finite image ([H,W], [H,W,C], [C,H,W]) or video ([T,H,W,C], [T,C,H,W], [T,H,W]) arrays (.npy or file.npz:key).
Output: Standard kind="scalar-metrics" report with frame_ssim_mean, frame_ssim_min, frame_psnr_mean, and (for T>=2) temporal_diff_cosine, directly accepted by acceptance.py --profile nb-diffusion-v1.
Requires: NumPy only (no OpenCV or scikit-image dependency).
"""

__all__ = ['compare_media', 'frame_ssim', 'frame_psnr']
import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np


def _load_array(spec):
    if ':' in spec and not Path(spec).exists():
        path_str, key = spec.rsplit(':', 1)
        data = np.load(path_str)
        try:
            if key not in data:
                raise ValueError(f'{path_str}: missing array key {key!r}')
            return np.asarray(data[key])
        finally:
            data.close()
    arr = np.load(spec)
    if isinstance(arr, np.lib.npyio.NpzFile):
        try:
            keys = list(arr.files)
            if len(keys) != 1:
                raise ValueError(f'{spec}: specify file.npz:key when archive has multiple arrays ({keys})')
            return np.asarray(arr[keys[0]])
        finally:
            arr.close()
    return np.asarray(arr)


def _to_thwc(arr, layout='auto'):
    arr = np.asarray(arr, dtype=np.float64)
    if arr.ndim == 2:
        return arr[None, :, :, None]
    if arr.ndim == 3:
        if layout == 'chw' or (layout == 'auto' and arr.shape[0] in (1, 3, 4) and arr.shape[-1] not in (1, 3, 4)):
            return np.transpose(arr, (1, 2, 0))[None, :, :, :]
        if layout == 'thw':
            return arr[:, :, :, None]
        return arr[None, :, :, :]
    if arr.ndim == 4:
        if layout == 'tchw' or (layout == 'auto' and arr.shape[1] in (1, 3, 4) and arr.shape[-1] not in (1, 3, 4)):
            return np.transpose(arr, (0, 2, 3, 1))
        return arr
    raise ValueError(f'expected 2D/3D image or 4D video array, got shape {arr.shape}')


def _gaussian_1d(win_size, sigma=1.5):
    coords = np.arange(win_size, dtype=np.float64) - (win_size - 1) / 2.0
    g = np.exp(-(coords ** 2) / (2.0 * sigma * sigma))
    return g / g.sum()


def _convolve2d_separable(img, kernel):
    k = len(kernel)
    pad = k // 2
    padded_h = np.pad(img, ((pad, pad), (0, 0)), mode='reflect')
    tmp = np.zeros_like(img, dtype=np.float64)
    for i, w in enumerate(kernel):
        tmp += w * padded_h[i:i + img.shape[0], :]
    padded_w = np.pad(tmp, ((0, 0), (pad, pad)), mode='reflect')
    out = np.zeros_like(img, dtype=np.float64)
    for j, w in enumerate(kernel):
        out += w * padded_w[:, j:j + img.shape[1]]
    return out


def frame_ssim(a_hwc, b_hwc, data_range):
    """Mean SSIM across channels for a single [H, W, C] float64 frame."""
    h, w, c = a_hwc.shape
    win = min(11, h, w)
    if win % 2 == 0:
        win = max(1, win - 1)
    c1 = (0.01 * data_range) ** 2
    c2 = (0.03 * data_range) ** 2
    kernel = _gaussian_1d(win) if win >= 3 else None
    scores = []
    for ch in range(c):
        x = a_hwc[:, :, ch]
        y = b_hwc[:, :, ch]
        if kernel is None:
            mx, my = float(x.mean()), float(y.mean())
            vx, vy = float(x.var()), float(y.var())
            cxy = float(((x - mx) * (y - my)).mean())
            num = (2.0 * mx * my + c1) * (2.0 * cxy + c2)
            den = (mx * mx + my * my + c1) * (vx + vy + c2)
            scores.append(num / den if den else 1.0)
            continue
        mu_x = _convolve2d_separable(x, kernel)
        mu_y = _convolve2d_separable(y, kernel)
        mu_x2, mu_y2, mu_xy = mu_x * mu_x, mu_y * mu_y, mu_x * mu_y
        sig_x2 = np.maximum(0.0, _convolve2d_separable(x * x, kernel) - mu_x2)
        sig_y2 = np.maximum(0.0, _convolve2d_separable(y * y, kernel) - mu_y2)
        sig_xy = _convolve2d_separable(x * y, kernel) - mu_xy
        num = (2.0 * mu_xy + c1) * (2.0 * sig_xy + c2)
        den = (mu_x2 + mu_y2 + c1) * (sig_x2 + sig_y2 + c2)
        ssim_map = np.where(den > 0, num / den, 1.0)
        scores.append(float(ssim_map.mean()))
    return float(np.mean(scores))


def frame_psnr(a_hwc, b_hwc, data_range, cap_db=100.0):
    mse = float(np.mean((a_hwc - b_hwc) ** 2))
    if mse <= 0.0:
        return float(cap_db)
    val = 10.0 * math.log10((data_range * data_range) / mse)
    return float(min(cap_db, val))


def compare_media(a, b, *, data_range=None, layout='auto', sides=None):
    raw_a = np.asarray(a)
    raw_b = np.asarray(b)
    if raw_a.shape != raw_b.shape:
        raise ValueError(f'media shape mismatch: {raw_a.shape} vs {raw_b.shape}')
    if not (np.all(np.isfinite(raw_a)) and np.all(np.isfinite(raw_b))):
        raise ValueError('media arrays contain NaN or Inf')
    va = _to_thwc(raw_a, layout=layout)
    vb = _to_thwc(raw_b, layout=layout)
    if data_range is None:
        if raw_a.dtype == np.uint8 and raw_b.dtype == np.uint8:
            dr = 255.0
        else:
            lo = min(float(va.min()), float(vb.min()))
            hi = max(float(va.max()), float(vb.max()))
            if lo >= -1.05 and hi <= 1.05 and lo < -0.05:
                dr = 2.0
            elif lo >= -0.05 and hi <= 1.05:
                dr = 1.0
            elif hi > 1.05 and hi <= 255.0 and lo >= 0.0:
                dr = 255.0
            else:
                dr = max(1e-6, hi - lo)
    else:
        dr = float(data_range)
        if not math.isfinite(dr) or dr <= 0:
            raise ValueError('data_range must be positive and finite')

    ssims = [frame_ssim(va[t], vb[t], dr) for t in range(va.shape[0])]
    psnrs = [frame_psnr(va[t], vb[t], dr) for t in range(va.shape[0])]
    metrics = dict(
        frame_ssim_mean=float(np.mean(ssims)),
        frame_ssim_min=float(np.min(ssims)),
        frame_psnr_mean=float(np.mean(psnrs)),
    )
    if va.shape[0] >= 2:
        da = np.diff(va, axis=0).ravel()
        db = np.diff(vb, axis=0).ravel()
        na = float(np.linalg.norm(da))
        nb = float(np.linalg.norm(db))
        if na == 0.0 and nb == 0.0:
            metrics['temporal_diff_cosine'] = 1.0
        elif na > 0.0 and nb > 0.0:
            metrics['temporal_diff_cosine'] = float(max(-1.0, min(1.0, float(np.dot(da, db)) / (na * nb))))

    report = dict(
        kind='scalar-metrics',
        schema_version=1,
        status='completed',
        data_range=dr,
        frames=int(va.shape[0]),
        shape=list(raw_a.shape),
        metrics=metrics,
        per_frame=dict(ssim=ssims, psnr_db=psnrs),
    )
    if sides is not None:
        if len(sides) != 2 or not all(isinstance(s, str) and s.strip() for s in sides):
            raise ValueError('sides must be two non-empty side IDs')
        report['sides'] = dict(side_a=sides[0].strip(), side_b=sides[1].strip())
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\nRequires:')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--side-a', required=True, help='path to side A .npy or file.npz:key')
    parser.add_argument('--side-b', required=True, help='path to side B .npy or file.npz:key')
    parser.add_argument('--sides', nargs=2, metavar=('LEFT', 'RIGHT'))
    parser.add_argument('--data-range', type=float, help='pixel range (default: auto-detect 1.0, 2.0, or 255.0)')
    parser.add_argument('--layout', default='auto', choices=('auto', 'hwc', 'chw', 'thwc', 'tchw', 'thw'))
    parser.add_argument('--output', required=True)
    args = parser.parse_args(argv)
    try:
        report = compare_media(
            _load_array(args.side_a),
            _load_array(args.side_b),
            data_range=args.data_range,
            layout=args.layout,
            sides=args.sides,
        )
        with Path(args.output).open('x', encoding='utf-8') as stream:
            json.dump(report, stream, indent=2, allow_nan=False)
            stream.write('\n')
        print(json.dumps(dict(frames=report['frames'], metrics=report['metrics'])))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2


if __name__ == '__main__':
    sys.exit(main())
