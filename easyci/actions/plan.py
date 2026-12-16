"""Plan a step that uses an action (docs/spec/RUNTIME.md, section 4; RT-RES, RT-COMP).

Remote and `$/` composite actions are expanded into the plan, so `easyci plan` shows exactly what
will run. A local `./` action can only be known when its step starts, because an earlier step may
change it; the plan holds a preview read from the tested commit, and the supervisor calls `expand`
again with the workspace's own action.yml.

JavaScript actions (slice R2) and Docker actions (slice R4) are still `unsupported_uses:`.
"""
import posixpath

from easyci import expr
from easyci.actions import metadata, refs, resolve
from easyci.expr import Unsupported

MAX_DEPTH = 10  # composite actions nested in one another, as GitHub documents
LATER = {'node': 'a JavaScript action (EasyCI runs these from slice R2 of its action runtime)',
         'docker': 'a Docker action (EasyCI runs these from slice R4 of its action runtime)'}


class Loader:
    """Finds actions for one plan or one run: remote ones through the action cache, `$/` ones and
    previews of `./` ones in the tested commit (`read_file(path)` gives bytes or None).

    `pins` are the records of an earlier plan: a run uses the commits its plan resolved, even when a
    branch or tag has moved since."""

    def __init__(self, read_file, commit, source=None, pins=()):
        self.read_file, self.commit, self.source = read_file, commit, source
        self.repository = None  # owner/repo of the tested repository, for the folder of `$/` actions
        self.pins = {self.key(p): p['sha'] for p in pins}
        self.records = {self.key(p): dict(p) for p in pins}
        self.failures = {}

    @staticmethod
    def key(item):
        return f'{item["owner"]}/{item["repo"]}'.lower() + '@' + item['ref']

    def remote(self, parsed):
        """The resolved action (resolve.resolve). Each repository and ref is looked up once."""
        key = self.key(parsed)
        if key in self.failures:
            raise self.failures[key]
        known = self.records.get(key) or ({'sha': self.pins[key]} if key in self.pins else None)
        wanted = {**parsed, 'ref': known['sha'], 'is_sha': True} if known else parsed
        try:
            found = resolve.resolve(wanted, self.source)
        except resolve.ResolveError as error:
            if not parsed['path'] or error.reason != f'action_not_found:{parsed["text"]}':  # not just this folder
                self.failures[key] = error
            raise
        self.records[key] = {'owner': parsed['owner'], 'repo': parsed['repo'], 'ref': parsed['ref'],
                             'sha': found['sha'], 'digest': found['digest']}
        return {**found, 'ref': parsed['ref']}

    def at_commit(self, path, label):
        """Metadata of the action in `path` of the tested commit."""
        for name in ('action.yml', 'action.yaml'):
            file = f'{path}/{name}' if path else name
            data = self.read_file(file) if self.read_file else None
            if data is not None:
                return metadata.parse(data, file, label)
        raise metadata.missing(label)


def repository_path(path, checkouts):
    """Where a workspace path lies in the repository, given the checkouts before the step, or None
    when no checkout put the repository there."""
    best = None
    for checkout in checkouts or []:
        root = posixpath.normpath(str(checkout.get('path') or '.').replace('\\', '/'))
        root = '' if root == '.' else root
        if '${{' in root or root.startswith(('/', '..')):
            continue
        if not root or path == root or path.startswith(root + '/'):
            best = root if best is None or len(root) > len(best) else best
    return None if best is None else path[len(best):].strip('/')


def plan_uses(out, uses, ctx):
    """Complete a planned step whose `uses:` is an action EasyCI does not carry out itself."""
    loader = ctx.get('actions')
    try:
        parsed = refs.parse(uses)
    except refs.RefError as error:
        raise Unsupported(error.reason) from None
    if loader is None or parsed['kind'] == 'docker':
        raise Unsupported(f'unsupported_uses:{uses}')
    if ctx.get('depth', 0) >= MAX_DEPTH:
        raise Unsupported(f'unsupported_action_nesting:{uses} (more than {MAX_DEPTH} composite actions in one another)')
    outer = ctx.get('remote')  # the remote action whose steps these are
    if parsed['kind'] == 'self' and outer:
        # In a remote action `$/` is that action's own repository, at the commit it was resolved to.
        name = '/'.join(p for p in (outer['owner'], outer['repo'], parsed['path']) if p)
        parsed = {**outer, 'text': f'{name}@{outer["ref"]}', 'path': parsed['path']}
    action = {'kind': parsed['kind'], 'path': parsed['path']}
    meta = None
    if parsed['kind'] == 'local':
        meta = preview(action, parsed, loader, ctx)
    else:
        try:
            if parsed['kind'] == 'self':
                action['sha'] = loader.commit
                meta = loader.at_commit(parsed['path'], uses)
            else:
                found = loader.remote(parsed)
                action.update({k: found[k] for k in ('owner', 'repo', 'ref', 'sha', 'digest')})
                meta = metadata.load(found['dir'], uses)
        except (resolve.ResolveError, metadata.MetadataError) as error:
            raise Unsupported(error.reason) from None
    out.update(kind='composite', action=action)
    if meta is None:
        out.update(steps=[], decision=f'run the action in the workspace when the step starts ({action["preview"]})')
        return
    out.update(expand(meta, uses, {**ctx, 'remote': parsed if parsed['kind'] == 'remote' else outer,
                                   'conditional': ctx.get('conditional') or out.get('if')}, out['index']))
    where = {'local': 'read again from the workspace when the step starts',
             'self': f'from this repository at {loader.commit[:12]}',
             'remote': f'from commit {action.get("sha", "")[:12]}'}[parsed['kind']]
    out['decision'] = f'run the composite action\'s {len(out["steps"])} step(s), {where}'


def preview(action, parsed, loader, ctx):
    """A `./` action as the tested commit has it. A missing or invalid one is only noted: the step
    itself decides when it starts, as on GitHub."""
    path = repository_path(parsed['path'], ctx.get('checkouts'))
    if path is None:
        action['preview'] = 'no earlier checkout in this job puts it there'
        return None
    try:
        meta = loader.at_commit(path, parsed['text'])
    except metadata.MetadataError as error:
        if error.reason.startswith('action_metadata_missing:') and any(
                loader.read_file and loader.read_file(posixpath.join(path, name)) is not None for name in metadata.DOCKERFILES):
            raise Unsupported(f'unsupported_uses:{parsed["text"]}') from None  # a Docker action without metadata
        if error.reason.startswith('unsupported_action_runtime:'):
            raise Unsupported(error.reason) from None
        action['preview'] = str(error)
        return None
    action['preview'] = 'the tested commit'
    return meta


def expand(meta, uses, ctx, index):
    """{'inputs', 'outputs', 'steps'} of a composite action: every step planned like a job's step,
    numbered `<index>.<n>`. One that cannot run has the kind `unsupported` (see `unsupported`), so the
    plan shows the whole action; the job then does not run."""
    from easyci import workflow
    if meta['kind'] != 'composite':
        raise Unsupported(f'unsupported_uses:{uses}')
    outputs = {name: expr.to_str(spec.get('value')) for name, spec in meta['outputs'].items()}
    inner = {**ctx, 'composite': True, 'defaults': {}, 'depth': ctx.get('depth', 0) + 1}
    steps = []

    def refuse(error):
        text = str(error)
        return text if ' (used by ' in text else f'{text} (used by {uses})'
    for number, step in enumerate(meta['runs']['steps'], 1):
        if not isinstance(step, dict):
            raise Unsupported(f'action_metadata_invalid:{uses}')
        try:
            planned = workflow.plan_step(f'{index}.{number}', step, inner)
        except Unsupported as error:
            planned = {'index': f'{index}.{number}', 'name': workflow.step_name(step), 'kind': 'unsupported',
                       'if': step.get('if'), 'uses': step.get('uses'), 'decision': refuse(error)}
        workflow.note_checkout(inner, planned, step.get('if') or ctx.get('conditional'))
        steps.append(planned)
    try:
        for spec in meta['inputs'].values():
            expr.check_template(spec['default'], without=('env', 'needs', 'steps'))  # as GitHub's schema
        expr.check_template(outputs, ('inputs',), ('needs',))
        workflow.refuse_unprovided_outputs({'steps': meta['runs']['steps'], 'outputs': outputs}, steps)
    except Unsupported as error:
        raise Unsupported(refuse(error)) from None
    return {'inputs': meta['inputs'], 'outputs': outputs, 'steps': steps}


def unsupported(steps):
    """The reasons of every step, inside actions too, that EasyCI cannot run."""
    return [step['decision'] for step in nested(steps) if step['kind'] == 'unsupported']


def nested(steps):
    """Every step of a plan, with the steps of composite actions, outer ones first."""
    for step in steps:
        yield step
        yield from nested(step.get('steps') or [])
