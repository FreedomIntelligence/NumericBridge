"""Resolve tools.ops_pr modules from either a recognized repo checkout or a portable skill export."""
import importlib
import importlib.util
from pathlib import Path
import sys


def _resolve_package(scripts_dir):
    """Locate the authoritative tools package only in recognized checkout or export layouts."""
    if (scripts_dir.name != 'scripts' or scripts_dir.parent.name != 'ops-pr'
            or not (scripts_dir.parent / 'SKILL.md').is_file()):
        return None
    root = scripts_dir.parents[1]
    checkout = root.parent / 'tools'
    compare = root / 'precision-compare'
    bundled = compare / 'scripts' / 'tools'
    if (compare / 'SKILL.md').is_file() and (bundled / 'ops_pr').is_dir():
        package = bundled
    elif (root.name == 'skills' and (root.parent / 'scripts' / 'install.py').is_file()
          and (checkout / 'ops_pr' / '__init__.py').is_file()):
        package = checkout
    else:
        return None
    for entry in (package / '__init__.py', package / 'ops_pr' / '__init__.py', package / 'pr_draft.py'):
        if not entry.is_file() or entry.resolve() != entry:
            return None
    return package


def _verify_module_origin(mod_name, expected_path):
    mod = sys.modules.get(mod_name)
    if mod is None:
        return None
    mod_file = getattr(mod, '__file__', None)
    if not mod_file or Path(mod_file).resolve() != expected_path.resolve():
        raise ImportError(
            f'Preloaded module {mod_name!r} ({mod_file}) does not match expected origin ({expected_path})'
        )
    if expected_path.name == '__init__.py' and list(getattr(mod, '__path__', [])) != [str(expected_path.parent)]:
        raise ImportError(f'Unexpected package search path for {mod_name!r}')
    return mod


def load(module_name):
    if not isinstance(module_name, str) or not module_name.isidentifier():
        raise ImportError(f'Invalid ops_pr module name: {module_name!r}')
    scripts = Path(__file__).resolve().parent
    package = _resolve_package(scripts)
    if package is None:
        raise ImportError(
            'tools.ops_pr package is missing from recognized checkout or portable export layout; '
            'export skills with python -m scripts.install --output DIRECTORY '
            '(ops-pr requires sibling precision-compare when exported standalone)'
        )

    expected_tools = (package / '__init__.py').resolve()
    expected_ops_pr = (package / 'ops_pr' / '__init__.py').resolve()
    expected_target = package / 'ops_pr' / f'{module_name}.py'
    if not expected_target.is_file() or expected_target.resolve() != expected_target:
        raise ImportError(f'Expected module file not found: {expected_target}')

    # Validate any already-loaded modules across the entire hierarchy before returning/importing.
    existing_tools = _verify_module_origin('tools', expected_tools)
    _verify_module_origin('tools.ops_pr', expected_ops_pr)
    for path in (package / 'ops_pr').glob('*.py'):
        if path.resolve() != path:
            raise ImportError(f'Unexpected operator module origin: {path}')
        if path.name != '__init__.py':
            _verify_module_origin(f'tools.ops_pr.{path.stem}', path)
    _verify_module_origin('tools.pr_draft', package / 'pr_draft.py')

    if existing_tools is None:
        spec = importlib.util.spec_from_file_location(
            'tools', expected_tools, submodule_search_locations=[str(package)]
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules['tools'] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop('tools', None)
            raise

    loaded = importlib.import_module(f'tools.ops_pr.{module_name}')
    _verify_module_origin('tools.ops_pr', expected_ops_pr)
    _verify_module_origin(f'tools.ops_pr.{module_name}', expected_target)
    return loaded
