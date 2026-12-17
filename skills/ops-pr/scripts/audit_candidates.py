#!/usr/bin/env python3
"""Static candidate auditor for operator repositories; implementation in tools.ops_pr.audit_candidates."""
import importlib.util
from pathlib import Path
import sys

_spec = importlib.util.spec_from_file_location('_ops_pr_core', Path(__file__).with_name('_core.py'))
_entry = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_entry)
_module = _entry.load('audit_candidates')
if __name__ == '__main__':
    raise SystemExit(_module.main())
else:
    globals().update({k: v for k, v in vars(_module).items() if not k.startswith('__')})
    __doc__ = _module.__doc__
    sys.modules[__name__] = _module
