"""Load an action's metadata, `action.yml` (docs/spec/RUNTIME.md, RT-RES-5, RT-IN-1, RT-NODE-1/2,
RT-COMP-2).

`load(folder)` returns a dict describing the action, or raises `MetadataError` whose `reason` is
an EasyCI unsupported reason. It does not evaluate expressions (input defaults may use them).
"""
import pathlib

import yaml

# GitHub's runner 2.338.2 runs actions that name node20 (and node16 or node12, treated as
# node20) on Node 24, with this warning (recorded 2026-12-05).
NODE_RUNTIME = 'node24'
NODE_VERSIONS = {'node12', 'node16', 'node20', 'node24'}
NODE_FORCED_WARNING = ('Node.js 20 is deprecated. The following actions target Node.js 20 but are being forced to '
                       'run on Node.js 24: {actions}. For more information see: '
                       'https://github.blog/changelog/2025-09-19-deprecation-of-node-20-on-github-actions-runners/')


class MetadataError(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def input_variable(name):
    """INPUT_<NAME>: upper case, spaces to `_`, hyphens kept (RT-IN-1, recorded)."""
    return 'INPUT_' + str(name).replace(' ', '_').upper()


def find(folder):
    folder = pathlib.Path(folder)
    for name in ('action.yml', 'action.yaml'):
        if (folder / name).is_file():
            return folder / name
    return None


def load(folder, label=None):
    """{'file', 'name', 'inputs': {name: {'default', 'required'}}, 'outputs', 'kind',
    'using', 'runtime', 'warnings', 'runs'} for the action in folder."""
    label = label or str(folder)
    path = find(folder)
    if path is None:
        raise MetadataError(f'action_metadata_missing:{label}', f'{label} has no action.yml or action.yaml')
    try:
        doc = yaml.safe_load(path.read_text(encoding='utf-8-sig'))
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} is not valid YAML: {error}') from None
    if not isinstance(doc, dict) or not isinstance(doc.get('runs'), dict):
        raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} has no `runs:` section')
    runs = doc['runs']
    using = str(runs.get('using', '')).strip()
    inputs = {}
    for name, spec in (doc.get('inputs') or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        default = spec.get('default')
        inputs[str(name)] = {'default': None if default is None else str(default) if not isinstance(default, bool)
                             else str(default).lower(),
                             'required': bool(spec.get('required', False))}
    outputs = {str(k): (v if isinstance(v, dict) else {}) for k, v in (doc.get('outputs') or {}).items()}
    result = {'file': str(path), 'name': doc.get('name'), 'inputs': inputs, 'outputs': outputs, 'runs': runs,
              'using': using, 'warnings': []}
    lowered = using.lower()
    if lowered in NODE_VERSIONS:
        if not runs.get('main'):
            raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} has no `runs.main`')
        result.update(kind='node', runtime=NODE_RUNTIME)
        if lowered != NODE_RUNTIME:
            result['warnings'].append(NODE_FORCED_WARNING.format(actions=label))
    elif lowered == 'composite':
        steps = runs.get('steps')
        if not isinstance(steps, list):
            raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} has no `runs.steps` list')
        for i, step in enumerate(steps, 1):
            if isinstance(step, dict) and 'run' in step and not step.get('shell'):
                # GitHub: "Required property is missing: shell", when the step starts (RT-COMP-2).
                raise MetadataError(f'action_metadata_invalid:{label}',
                                    f'{path.name} of {label}, step {i}: Required property is missing: shell')
        result.update(kind='composite', runtime=None)
    elif lowered == 'docker':
        if not runs.get('image'):
            raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} has no `runs.image`')
        result.update(kind='docker', runtime=None)
    else:
        raise MetadataError(f'unsupported_action_runtime:{using or "(none)"}',
                            f'{label} runs with `using: {using}`, which EasyCI does not run')
    return result
