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
    """`detail` and `mark` (line, column) are set when the runner names the place in the file."""

    def __init__(self, reason, message, detail=None, mark=None):
        super().__init__(message)
        self.reason, self.detail, self.mark = reason, detail, mark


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
        raise missing(label)
    return parse(path.read_bytes(), path, label)


def missing(label):
    return MetadataError(f'action_metadata_missing:{label}', f'{label} has no action.yml or action.yaml')


def step_mark(text, index):
    """(line, column) of step `index` of `runs.steps`, counted from 1 as the runner prints them."""
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    for key in ('runs', 'steps'):
        node = next(value for name, value in node.value if name.value == key)
    mark = node.value[index].start_mark
    return mark.line + 1, mark.column + 1


def parse(data, path, label):
    """The same as load, for the bytes of an action.yml read from anywhere (`path` names it)."""
    path = pathlib.PurePath(path)
    try:
        text = data.decode('utf-8-sig')
        doc = yaml.safe_load(text)
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} is not valid YAML: {error}') from None
    if not isinstance(doc, dict) or not isinstance(doc.get('runs'), dict):
        raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} has no `runs:` section')
    runs = doc['runs']
    using = str(runs.get('using', '')).strip()
    for key in ('inputs', 'outputs'):
        if not isinstance(doc.get(key) or {}, dict):
            raise MetadataError(f'action_metadata_invalid:{label}', f'`{key}` in {path.name} of {label} is not a mapping')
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
                                    f'{path.name} of {label}, step {i}: Required property is missing: shell',
                                    detail='Required property is missing: shell', mark=step_mark(text, i - 1))
        result.update(kind='composite', runtime=None)
    elif lowered == 'docker':
        if not runs.get('image'):
            raise MetadataError(f'action_metadata_invalid:{label}', f'{path.name} of {label} has no `runs.image`')
        result.update(kind='docker', runtime=None)
    else:
        raise MetadataError(f'unsupported_action_runtime:{using or "(none)"}',
                            f'{label} runs with `using: {using}`, which EasyCI does not run')
    return result
