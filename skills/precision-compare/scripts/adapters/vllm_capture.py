#!/usr/bin/env python3
"""Standard vLLM / vLLM-Ascend inference capture adapter handling prompt_logprobs None offsets.
CLI: python scripts/adapters/vllm_capture.py --model MODEL_OR_PATH --prompts PROMPTS.json
     --dtype bfloat16 --tp 1 --side-id SIDE --output DIR [--enforce-eager] [--receipt RECEIPT.json]
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time


def _load_prompts(path):
    doc = json.loads(Path(path).read_text(encoding='utf-8'))
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict) and isinstance(doc.get('prompts'), list):
        return doc['prompts']
    raise ValueError('prompts JSON must be a list of strings or {"prompts": [...]}')


def extract_prompt_target_logprobs(prompt_token_ids, prompt_logprobs):
    """Extract target token logprobs aligned to prompt_token_ids[1:], skipping vLLM's leading None."""
    if not prompt_logprobs:
        return []
    aligned = []
    for pos in range(1, len(prompt_token_ids)):
        entry = prompt_logprobs[pos] if pos < len(prompt_logprobs) else None
        tok_id = prompt_token_ids[pos]
        if entry is None or tok_id not in entry:
            aligned.append(None)
        else:
            item = entry[tok_id]
            aligned.append(float(item.logprob if hasattr(item, 'logprob') else item))
    return aligned


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--model', required=True)
    parser.add_argument('--prompts', required=True)
    parser.add_argument('--dtype', default='bfloat16')
    parser.add_argument('--tp', type=int, default=1)
    parser.add_argument('--max-tokens', type=int, default=1)
    parser.add_argument('--prompt-logprobs', type=int, default=20)
    parser.add_argument('--enforce-eager', action='store_true')
    parser.add_argument('--side-id', default='vllm')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args(argv)

    t0 = time.monotonic()
    from vllm import LLM, SamplingParams

    prompts = _load_prompts(args.prompts)
    llm = LLM(
        model=args.model, dtype=args.dtype, tensor_parallel_size=args.tp,
        enforce_eager=args.enforce_eager, trust_remote_code=True,
    )
    sp = SamplingParams(
        temperature=0.0, max_tokens=args.max_tokens,
        prompt_logprobs=args.prompt_logprobs, logprobs=args.prompt_logprobs,
    )
    outputs = llm.generate(prompts, sp)
    args.output.mkdir(parents=True, exist_ok=True)
    records = []
    for idx, out in enumerate(outputs):
        pids = list(out.prompt_token_ids or [])
        target_lp = extract_prompt_target_logprobs(pids, out.prompt_logprobs)
        first_gen = out.outputs[0] if out.outputs else None
        records.append(dict(
            sample=idx,
            token_ids=pids,
            target_logprobs=target_lp,
            generated_token_ids=list(first_gen.token_ids) if first_gen else [],
        ))

    payload = dict(
        kind='vllm-capture', schema_version=1, side_id=args.side_id,
        model=args.model, dtype=args.dtype, tensor_parallel_size=args.tp,
        enforce_eager=args.enforce_eager,
        prompts_sha256=hashlib.sha256(Path(args.prompts).read_bytes()).hexdigest(),
        samples=records,
    )
    (args.output / 'scores.json').write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    receipt = dict(ready=True, side_id=args.side_id, dtype=args.dtype, tp=args.tp,
                   samples=len(records), wall_seconds=round(time.monotonic() - t0, 3))
    if args.receipt:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt))
    return 0


if __name__ == '__main__':
    sys.exit(main())
