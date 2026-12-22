"""Run-time side of composite and JavaScript actions (docs/spec/RUNTIME.md, RT-RES, RT-IN, RT-COMP).

The planner (plan.py) describes an action; the supervisor runs it. This module finds the
action's folder and metadata when its step starts, and works out the action's inputs.
"""
from easyci import expr, store
from easyci.actions import metadata, plan, refs, resolve
from easyci.expr import Unsupported


class ActionError(Exception):
    """The step cannot start. `messages` are shown as errors, as the runner words them. `terminal`:
    the action is valid but EasyCI cannot run it, so the job fails even with continue-on-error."""

    def __init__(self, messages, terminal=None):
        super().__init__(messages[0])
        self.messages, self.terminal = messages, terminal


def local(step, ctx, backend, workspace, join):
    """(folder, what plan.describe gives, record) of a `./` action as the workspace has it now
    (RT-RES-2). The record says what was read, and whether the plan's preview still holds."""
    uses = step['uses']
    folder = join(workspace, uses)  # kept as GitHub has it: <workspace>/./path
    for name in ('action.yml', 'action.yaml'):
        data = backend.read_file(join(folder, name))
        if data is not None:
            break
    else:
        if any(backend.read_file(join(folder, name)) is not None for name in metadata.DOCKERFILES):
            raise ActionError([f'EasyCI cannot run {uses}: it is a Docker action'], terminal=f'unsupported_uses:{uses}')
        raise ActionError([f"Can't find 'action.yml', 'action.yaml' or 'Dockerfile' under '{folder}'. Did you forget "
                           'to run actions/checkout before running your local action?'])
    try:
        found = plan.describe(metadata.parse(data, name, uses), uses, ctx, step['index'], step.get('with') or {})
        for reason in plan.unsupported(found['steps']):
            raise Unsupported(reason)
    except metadata.MetadataError as error:
        if error.reason.startswith('unsupported_action_runtime:'):  # GitHub may know it; EasyCI does not
            raise ActionError([f'EasyCI cannot run {uses}: {error}'], terminal=error.reason) from None
        path = join(folder, name)
        where = f'{path} (Line: {error.mark[0]}, Col: {error.mark[1]}): {error.detail}' if error.mark else str(error)
        raise ActionError([where, f'Failed to load {path}']) from None
    except Unsupported as error:
        raise ActionError([f'EasyCI cannot run {uses}: {error}'], terminal=str(error)) from None
    preview = {key: step.get(key) for key in found}
    return folder, found, {'read_from': 'workspace', 'metadata_sha256': store.digest_bytes(data),
                           'same_as_plan': found == preview}


def archive(step, loader, self_archive):
    """(folder below `_actions`, archive file) of a planned remote or `$/` action."""
    action = step['action']
    if action['kind'] == 'self':
        repository = loader.repository or 'local/repository'
        return f'{repository}/{action["sha"]}', self_archive()
    name = '/'.join(p for p in (action['owner'], action['repo'], action['path']) if p)
    try:
        found = loader.remote(refs.parse(f'{name}@{action["ref"]}'))  # the planned commit; the cache is checked again here
    except resolve.ResolveError as error:
        raise ActionError([f'{error}. {error.fix}']) from None
    return (f'{action["owner"]}/{action["repo"]}/{action["ref"]}',
            resolve.archive_path(found['owner'], found['repo'], found['sha']))


def inputs(declared, given, ctx):
    """(the `inputs` context, warnings). Defaults may hold expressions; names match in any case; an
    input the action does not declare warns and is still there (RT-IN-2, RT-IN-3)."""
    passed = {str(name).casefold() for name in given}
    declared = dict(sorted(declared.items(), key=lambda item: item[1].get('order', 0)))  # plan.json sorts its keys
    values = {name: expr.to_str(expr.interpolate(spec['default'], ctx))
              if spec['default'] is not None and name.casefold() not in passed else '' for name, spec in declared.items()}
    by_fold, unexpected = {name.casefold(): name for name in declared}, []
    for name, value in given.items():
        known = by_fold.get(str(name).casefold())
        if known is None:
            unexpected.append(str(name))
        values[known or str(name)] = expr.to_str(value)
    warnings = []
    if unexpected:
        warnings.append('Unexpected input(s) ' + ', '.join(f"'{n}'" for n in unexpected) + ', valid inputs are ['
                        + ', '.join(f"'{n}'" for n in declared) + ']')
    return values, warnings
