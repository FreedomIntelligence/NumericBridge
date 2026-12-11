#!/usr/bin/env python3
"""Standard PyTorch/Transformers eager inference capture adapter (CUDA, Ascend NPU, CPU FP64/FP32).
CLI: python scripts/adapters/transformers_capture.py --model MODEL_OR_PATH --prompts PROMPTS.json
     --device cuda|npu|cpu --dtype bf16|fp16|fp32|fp64 --side-id SIDE --output DIR [--receipt RECEIPT.json]
Output: scores.json (target logprobs), top100_probs.npz, meta.json, and readiness receipt.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time


def _parse_dtype(torch, name):
    return {
        'bf16': torch.bfloat16, 'fp16': torch.float16,
        'fp32': torch.float32, 'fp64': torch.float64,
    }[name]


def _load_prompts(path):
    doc = json.loads(Path(path).read_text(encoding='utf-8'))
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict) and isinstance(doc.get('prompts'), list):
        return doc['prompts']
    raise ValueError('prompts JSON must be a list of strings or {"prompts": [...]}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--model', required=True)
    parser.add_argument('--prompts', required=True, help='JSON list of prompt strings or {"prompts": [...]}')
    parser.add_argument('--device', default='cpu', choices=('cpu', 'cuda', 'npu'))
    parser.add_argument('--dtype', default='fp64', choices=('bf16', 'fp16', 'fp32', 'fp64'))
    parser.add_argument('--attn-implementation', default='eager')
    parser.add_argument('--side-id', default='transformers')
    parser.add_argument('--topk', type=int, default=100)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args(argv)

    t0 = time.monotonic()
    import numpy as np
    import torch
    if args.device == 'npu':
        import torch_npu  # noqa: F401
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.manual_seed(0)
    if args.device == 'cpu':
        torch.use_deterministic_algorithms(True, warn_only=True)
    dt = _parse_dtype(torch, args.dtype)
    tok = AutoTokenizer.from_pretrained(args.model, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(
        args.model, torch_dtype=dt, attn_implementation=args.attn_implementation, trust_remote_code=True,
    ).to(args.device).eval()

    prompts = _load_prompts(args.prompts)
    args.output.mkdir(parents=True, exist_ok=True)
    records = []
    top_arrays = {}
    with torch.no_grad():
        for idx, text in enumerate(prompts):
            enc = tok(text, return_tensors='pt')
            input_ids = enc['input_ids'].to(args.device)
            logits = model(input_ids=input_ids, use_cache=False).logits[0].to(torch.float64)
            logprobs = torch.log_softmax(logits, dim=-1)
            ids_cpu = input_ids[0].cpu().tolist()
            # Position t-1 predicts token t.
            target_lp = [float(logprobs[t - 1, ids_cpu[t]].item()) for t in range(1, len(ids_cpu))]
            probs = torch.exp(logprobs[:-1]) if len(ids_cpu) > 1 else torch.exp(logprobs)
            k = min(args.topk, probs.shape[-1])
            vals, inds = torch.topk(probs, k=k, dim=-1)
            top_arrays[f'p{idx}_ids'] = inds.cpu().numpy().astype(np.int32)
            top_arrays[f'p{idx}_probs'] = vals.cpu().numpy().astype(np.float64)
            records.append(dict(sample=idx, token_ids=ids_cpu, target_logprobs=target_lp))

    scores_path = args.output / 'scores.json'
    npz_path = args.output / 'top100.npz'
    np.savez(npz_path, **top_arrays)
    payload = dict(
        kind='transformers-capture', schema_version=1, side_id=args.side_id,
        model=args.model, device=args.device, dtype=args.dtype,
        attn_implementation=args.attn_implementation,
        prompts_sha256=hashlib.sha256(Path(args.prompts).read_bytes()).hexdigest(),
        top100_npz=npz_path.name, samples=records,
    )
    scores_path.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    wall = round(time.monotonic() - t0, 3)
    receipt = dict(ready=True, side_id=args.side_id, device=args.device, dtype=args.dtype,
                   samples=len(records), wall_seconds=wall)
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt))
    return 0


if __name__ == '__main__':
    sys.exit(main())
