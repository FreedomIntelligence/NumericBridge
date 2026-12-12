#!/usr/bin/env python3
"""Look up standard precision collection recipes by hardware x task x framework (stdlib).
Call: lookup_recipe(hardware, task, framework)
Input: Hardware string (e.g. 'Ascend 910C', 'NVIDIA H200', 'CPU'), task ('inference'|'sft'|'rl'), framework ('vLLM', ...).
Output: Matching recipe(s) from skills/precision-compare/references/recipes/index.json with doc paths and guards.
Requires: Standard library only.

CLI: python tools/recipe_lookup.py --hardware "CPU" --task inference --framework vLLM
"""

__all__ = ['lookup_recipe', 'hardware_family']
import argparse
import json
from pathlib import Path
import re
import sys

RECIPES_DIR = Path(__file__).resolve().parents[1] / 'skills' / 'precision-compare' / 'references' / 'recipes'
_HW_RULES = (
    (re.compile(r'ascend|\b910[bc]\b|\bnpu\b', re.I), 'ascend'),
    (re.compile(r'nvidia|cuda|\bh[12]00\b|\bb200\b|\brtx\b|\ba100\b', re.I), 'nvidia'),
    (re.compile(r'\bcpu\b|x86_64|aarch64|arm64', re.I), 'cpu'),
    (re.compile(r'moore|\bmtt\b', re.I), 'moore'),
)


def _norm(value):
    return str(value or '').strip().lower().replace(' ', '-')


def hardware_family(hardware):
    raw = str(hardware or '').strip()
    for pattern, family in _HW_RULES:
        if pattern.search(raw):
            return family
    return _norm(raw) or 'unknown'


def _load_index(recipes_dir=RECIPES_DIR):
    path = Path(recipes_dir) / 'index.json'
    return json.loads(path.read_text(encoding='utf-8'))


def lookup_recipe(*, hardware, task, framework, recipes_dir=RECIPES_DIR):
    if task not in ('inference', 'sft', 'rl', 'diffusion', 'diffusion-train'):
        raise ValueError('task must be inference|sft|rl|diffusion|diffusion-train')
    query_task = 'inference' if task == 'diffusion' else ('sft' if task == 'diffusion-train' else task)
    hw_fam = hardware_family(hardware)
    fw_key = _norm(framework)
    doc = _load_index(recipes_dir)
    exact, fallback = [], []
    for recipe in doc.get('recipes', []):
        task_ok = query_task in recipe.get('tasks', [])
        hw_ok = hw_fam in recipe.get('hardware_families', [])
        fw_ok = fw_key in {_norm(x) for x in recipe.get('frameworks', [])}
        entry = dict(recipe, doc_path=str((Path(recipes_dir) / recipe['doc']).resolve()))
        if task == 'diffusion' and recipe.get('profile') != 'nb-diffusion-v1':
            continue
        if task == 'diffusion-train' and recipe.get('profile') != 'nb-diffusion-train-v1':
            continue
        if task_ok and hw_ok and fw_ok:
            exact.append(entry)
        elif task_ok and (fw_ok or hw_ok):
            fallback.append(entry)
    return dict(
        kind='recipe-lookup',
        schema_version=1,
        query=dict(hardware=hardware, hardware_family=hw_fam, task=task, framework=framework),
        matched=bool(exact),
        recipes=exact,
        fallback_recipes=[] if exact else fallback[:3],
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.partition('\n\nCLI:')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--hardware', required=True)
    parser.add_argument('--task', required=True, choices=('inference', 'sft', 'rl', 'diffusion', 'diffusion-train'))
    parser.add_argument('--framework', required=True)
    parser.add_argument('--output', help='write full recipe lookup JSON to this new path and print a compact summary')
    args = parser.parse_args(argv)
    try:
        result = lookup_recipe(hardware=args.hardware, task=args.task, framework=args.framework)
        if args.output:
            with Path(args.output).open('x', encoding='utf-8') as stream:
                json.dump(result, stream, indent=2, ensure_ascii=False)
                stream.write('\n')
            ids = [r['id'] for r in result['recipes']]
            print(json.dumps(dict(matched=result['matched'], output=str(Path(args.output).resolve()),
                                  recipes=ids,
                                  avoid_cpu_port=any(r.get('avoid_cpu_port') for r in result['recipes'])),
                             ensure_ascii=False))
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(status='error', reason=str(exc))))
        return 2


if __name__ == '__main__':
    sys.exit(main())
