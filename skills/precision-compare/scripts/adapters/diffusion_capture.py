#!/usr/bin/env python3
"""Shared-noise utility & Diffusers/DiT capture adapter for nb-diffusion-v1.
Subcommands:
  init-noise --shape 1,16,8,32,32 --seed 42 --output initial-noise.npy
  capture --model MODEL --noise initial-noise.npy --prompt "..." --device cuda|npu|cpu
          --dtype bf16|fp16|fp32 --steps 4 --side-id SIDE --output DIR [--receipt RECEIPT.json]
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np


def init_noise(shape, seed, output):
    """Generate deterministic float64 CPU initial noise once and return its SHA-256."""
    rng = np.random.default_rng(seed)
    arr = rng.standard_normal(size=tuple(shape)).astype(np.float32)
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open('xb') as stream:
        np.save(stream, arr)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    return dict(status='written', path=str(out.resolve()), shape=list(shape), seed=seed, sha256=digest)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)

    p_noise = sub.add_parser('init-noise', help='Create frozen CPU initial noise .npy shared by both sides')
    p_noise.add_argument('--shape', required=True, help='comma-separated latent shape, e.g. 1,16,8,32,32')
    p_noise.add_argument('--seed', type=int, default=42)
    p_noise.add_argument('--output', required=True)

    p_cap = sub.add_parser('capture', help='Run Diffusers pipeline with shared frozen noise and save latents/frames')
    p_cap.add_argument('--model', required=True)
    p_cap.add_argument('--noise', required=True, type=Path)
    p_cap.add_argument('--prompt', required=True)
    p_cap.add_argument('--device', default='cpu', choices=('cpu', 'cuda', 'npu'))
    p_cap.add_argument('--dtype', default='bf16', choices=('bf16', 'fp16', 'fp32'))
    p_cap.add_argument('--steps', type=int, default=4)
    p_cap.add_argument('--side-id', default='diffusion')
    p_cap.add_argument('--output', required=True, type=Path)
    p_cap.add_argument('--receipt', type=Path)

    args = parser.parse_args(argv)
    if args.command == 'init-noise':
        shape = [int(x.strip()) for x in args.shape.split(',') if x.strip()]
        if not shape or any(d <= 0 for d in shape):
            print(json.dumps(dict(status='error', reason='shape must be positive integers')))
            return 2
        print(json.dumps(init_noise(shape, args.seed, args.output)))
        return 0

    t0 = time.monotonic()
    import torch
    if args.device == 'npu':
        import torch_npu  # noqa: F401
    from diffusers import DiffusionPipeline

    dt = {'bf16': torch.bfloat16, 'fp16': torch.float16, 'fp32': torch.float32}[args.dtype]
    noise_np = np.load(args.noise)
    noise_sha = hashlib.sha256(args.noise.read_bytes()).hexdigest()
    pipe = DiffusionPipeline.from_pretrained(args.model, torch_dtype=dt).to(args.device)
    latents = torch.from_numpy(noise_np).to(device=args.device, dtype=dt)

    step_captures = {}

    def _on_step_end(_pipe, step_idx, timestep, callback_kwargs):
        if step_idx in (0, max(0, args.steps // 2), args.steps - 1):
            step_captures[f'step_{step_idx}'] = callback_kwargs['latents'].detach().to(torch.float32).cpu().numpy()
        return callback_kwargs

    out = pipe(
        prompt=args.prompt,
        latents=latents,
        num_inference_steps=args.steps,
        output_type='np',
        callback_on_step_end=_on_step_end,
    )
    args.output.mkdir(parents=True, exist_ok=True)
    np.savez(args.output / 'step-tensors.npz', **step_captures)
    final_key = f'step_{args.steps - 1}'
    if final_key in step_captures:
        np.save(args.output / 'final-latent.npy', step_captures[final_key])
    frames = getattr(out, 'frames', None)
    if frames is None:
        frames = getattr(out, 'images', None)
    if frames is not None:
        np.save(args.output / 'decoded-media.npy', np.asarray(frames[0] if isinstance(frames, list) else frames))
    manifest = dict(
        kind='diffusion-capture', schema_version=1, side_id=args.side_id,
        model=args.model, device=args.device, dtype=args.dtype, steps=args.steps,
        noise_sha256=noise_sha, captured_steps=sorted(step_captures),
        has_media=(args.output / 'decoded-media.npy').is_file(),
    )
    (args.output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    receipt = dict(ready=True, side_id=args.side_id, device=args.device, dtype=args.dtype,
                   steps=args.steps, noise_sha256=noise_sha, wall_seconds=round(time.monotonic() - t0, 3))
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt))
    return 0


if __name__ == '__main__':
    sys.exit(main())
