"""Importer: .github/workflows/*.yml plus optional easyci.yml -> an ordered, honest plan."""
import fnmatch
import json
import re

import yaml

from easyci import expr, store, submodules
from easyci.actions import plan as action_plan
from easyci.backends import custom_shell, version_matches  # noqa: F401 - version_matches is re-exported for callers
from easyci.expr import Unsupported


class ConfigError(Exception):
    pass


TOP_KEYS = {'version', 'backend', 'container_backend', 'report', 'pr_comment', 'machine_label', 'profiles', 'jobs',
            'retention', 'gpu',
            'busy_paths',
            'artifact_threshold_mb', 'data',
            'busy_stale_minutes',
            'busy_wait_minutes', 'github_token'}
JOB_KEYS = {'skip', 'when', 'backend', 'command', 'timeout_minutes', 'stall_minutes', 'stall_action', 'skip_steps',
            'evidence', 'required_env', 'toolchains', 'on_kill', 'on_kill_minutes', 'services', 'env',
            'setup', 'cleanup', 'cleanup_minutes'}
SERVICES = {'postgres'}  # process-based services on the wsl backend (spec Phase 1; containers come in Phase 3)
PROFILE_KEYS = {'event', 'jobs', 'workflow'}
WORKFLOW_IGNORED = {'name', 'on', True, 'env', 'defaults', 'permissions', 'concurrency', 'jobs', 'run-name'}
JOB_IGNORED = {'permissions', 'concurrency'}
JOB_SUPPORTED = {'name', 'needs', 'if', 'runs-on', 'steps', 'env', 'defaults', 'outputs', 'timeout-minutes',
                 'container', 'services'} | JOB_IGNORED
STEP_KEYS = {'name', 'id', 'if', 'run', 'uses', 'with', 'env', 'shell', 'working-directory', 'continue-on-error',
             'timeout-minutes'}
COMPOSITE_STEP_KEYS = STEP_KEYS - {'timeout-minutes'}  # what GitHub allows in a composite action's steps
SETUP = {'actions/setup-node': ('node', 'node-version'), 'actions/setup-python': ('python', 'python-version'),
         'julia-actions/setup-julia': ('julia', 'version'), 'actions/setup-java': ('java', 'java-version'),
         'actions/setup-go': ('go', 'go-version'), 'astral-sh/setup-uv': ('uv', 'version')}
# setup-uv inputs that only concern its download or the hosted cache, so they change nothing
# when uv is already installed. Anything else (python-version, activate-environment, tool-dir,
# ...) changes the job's environment and is reported unsupported rather than ignored.
UV_IGNORED = {'version', 'enable-cache', 'cache-dependency-glob', 'cache-suffix', 'prune-cache',
              'ignore-nothing-to-cache', 'ignore-empty-workdir', 'github-token', 'working-directory', 'checksum',
              'save-cache', 'restore-cache', 'cache-python', 'manifest-file', 'server-url'}
CACHE = ('actions/cache', 'actions/cache/restore', 'actions/cache/save')  # local caches since Phase 1
# Actions EasyCI carries out itself, so any version tag or commit-SHA pin behaves the same here:
# repositories move to new majors (checkout v6/v7) or pin by SHA for supply-chain safety.
VERSIONED = {'actions/checkout', 'actions/upload-artifact', 'actions/download-artifact', *CACHE}
SHELLS = {'bash', 'sh', 'pwsh', 'powershell', 'cmd'}
WINDOWS_SHELLS = {'pwsh', 'powershell', 'cmd'}
BACKEND = re.compile(r'(native|fake|wsl(:[A-Za-z0-9._-]+)?|podman:[A-Za-z0-9._-]+)\Z')
LOCKFILES = ('package-lock.json', 'Project.toml', 'Manifest.toml', 'uv.lock', 'poetry.lock')


def backend_id(value, where):
    if not isinstance(value, str) or not BACKEND.match(value):
        raise ConfigError(f'{where}: backend must be native, wsl, wsl:<distro> or podman:<distro> (got {value!r})')
    return value


def number(value, where, minimum=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= minimum:
        raise ConfigError(f'{where} must be a positive number of minutes')
    return value


def load_config(text, source='easyci.yml'):
    """Parse and validate easyci.yml; raise ConfigError with a precise message."""
    try:
        cfg = yaml.safe_load(text) or {}
    except yaml.YAMLError as error:
        raise ConfigError(f'{source} is not valid YAML: {error}') from None
    if not isinstance(cfg, dict):
        raise ConfigError(f'{source} must be a mapping')
    unknown = set(cfg) - TOP_KEYS
    if unknown:
        raise ConfigError(f'{source}: unknown key(s) {sorted(map(str, unknown))}')
    if cfg.get('version', 1) != 1:
        raise ConfigError(f'{source}: only version 1 is supported')
    if 'backend' in cfg:
        backend_id(cfg['backend'], source)
    for key in ('report', 'pr_comment', 'machine_label'):
        if not isinstance(cfg.get(key, key == 'report'), bool):
            raise ConfigError(f'{source}: {key} must be true or false')
    if cfg.get('github_token', 'unsupported') not in ('unsupported', 'none', 'env'):
        raise ConfigError(f'{source}: github_token must be none or env')
    if cfg.get('gpu', 'optional') not in ('required', 'optional'):
        raise ConfigError(f'{source}: gpu must be required or optional')
    if not isinstance(cfg.get('busy_paths', []), list) or not all(isinstance(p, str) and p.strip()
                                                                  for p in cfg.get('busy_paths', [])):
        raise ConfigError(f'{source}: busy_paths must be a list of glob strings')
    if 'container_backend' in cfg and not str(cfg['container_backend']).startswith('podman:'):
        raise ConfigError(f'{source}: container_backend must be podman:<distro>')
    if 'artifact_threshold_mb' in cfg:
        number(cfg['artifact_threshold_mb'], f'{source}: artifact_threshold_mb')
    if not isinstance(cfg.get('data', []), list) or not all(isinstance(p, str) and p.strip() for p in cfg.get('data', [])):
        raise ConfigError(f'{source}: data must be a list of paths or globs')
    for key in ('busy_stale_minutes', 'busy_wait_minutes'):
        if key in cfg:
            number(cfg[key], f'{source}: {key}')
    if 'retention' in cfg and (type(cfg['retention']) is not int or cfg['retention'] < 1):
        raise ConfigError(f'{source}: retention must be a positive integer')
    for name, prof in (cfg.get('profiles') or {}).items():
        if not isinstance(prof, dict) or set(prof) - PROFILE_KEYS:
            raise ConfigError(f'{source}: profile {name} may only have {sorted(PROFILE_KEYS)}')
        if prof.get('event', 'pull_request') not in ('push', 'pull_request', 'workflow_dispatch'):
            raise ConfigError(f'{source}: profile {name} event must be push, pull_request or workflow_dispatch')
        if not isinstance(prof.get('jobs', []), list):
            raise ConfigError(f'{source}: profile {name} jobs must be a list')
    for name, job in (cfg.get('jobs') or {}).items():
        where = f'{source}: jobs.{name}'
        if not isinstance(job, dict) or set(job) - JOB_KEYS:
            raise ConfigError(f'{where} may only have {sorted(JOB_KEYS)}')
        if job.get('when', 'workflow') not in ('always', 'workflow'):
            raise ConfigError(f'{where}.when must be always or workflow')
        if job.get('stall_action', 'mark') not in ('mark', 'kill'):
            raise ConfigError(f'{where}.stall_action must be mark or kill')
        if 'backend' in job:
            backend_id(job['backend'], where)
        for key in ('timeout_minutes', 'stall_minutes', 'on_kill_minutes', 'cleanup_minutes'):
            if key in job:
                number(job[key], f'{where}.{key}')
        for key in ('command', 'on_kill', 'setup', 'cleanup'):
            if key in job and (not isinstance(job[key], str) or not job[key].strip()):
                raise ConfigError(f'{where}.{key} must be a non-empty string')
        for key in ('evidence', 'required_env', 'skip_steps'):
            if not isinstance(job.get(key, []), list):
                raise ConfigError(f'{where}.{key} must be a list')
        for name_ in job.get('required_env', []):
            if not isinstance(name_, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name_):
                raise ConfigError(f'{where}.required_env has an invalid variable name {name_!r}')
        tools = job.get('toolchains', {})
        if not isinstance(tools, dict) or any(v not in ('ignore', 'verify') for v in tools.values()):
            raise ConfigError(f'{where}.toolchains values must be ignore or verify')
        services = job.get('services', {})
        if not isinstance(services, dict) or set(services) - SERVICES or \
                any(not isinstance(v, (dict, type(None))) for v in services.values()):
            raise ConfigError(f'{where}.services must map {sorted(SERVICES)} to settings (or {{}})')
        for name_, settings in services.items():
            if set(settings or {}) - {'version'}:
                raise ConfigError(f'{where}.services.{name_} may only set version')
        env = job.get('env', {})
        if not isinstance(env, dict) or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', str(k)) for k in env):
            raise ConfigError(f'{where}.env must map variable names to values')
    return cfg


def glob_regex(pattern):
    """GitHub's filter pattern syntax (workflow-syntax "Filter pattern cheat sheet"): `*` stays within
    one folder, `**` crosses folders and `**/` may match no folder at all (so `**/*.py` matches
    `main.py`), `?` makes the preceding character optional, `+` repeats it, `[...]` is a character
    class, and anything else is literal."""
    out, i, p = [], 0, str(pattern)
    while i < len(p):
        c = p[i]
        if p.startswith('**/', i):
            out.append('(?:.*/)?')
            i += 3
        elif p.startswith('**', i):
            out.append('.*')
            i += 2
        elif c == '*':
            out.append('[^/]*')
            i += 1
        elif c in '?+' and out and out[-1][-1:] not in ('?', '+', '*'):
            out[-1] = f'(?:{out[-1]}){c}'  # zero or one / one or more of the preceding character
            i += 1
        elif c == '[' and ']' in p[i + 2:]:
            end = p.index(']', i + 2)
            body = p[i + 1:end]
            negate = body.startswith('!')
            body = re.escape(body[1:] if negate else body).replace(r'\-', '-')  # keep ranges like a-z
            out.append('[' + ('^' if negate else '') + body + ']')
            i = end + 1
        else:
            out.append(re.escape(c))
            i += 1
    return ''.join(out)


def glob_match(pattern, value):
    return re.fullmatch(glob_regex(pattern), value) is not None


def filter_match(patterns, value):
    """GitHub filter semantics: patterns apply in order and a `!pattern` that matches excludes the
    value again, so `['**', '!release/**']` matches everything except release branches."""
    matched = False
    for pattern in patterns or []:
        pattern = str(pattern)
        if pattern.startswith('!'):
            if glob_match(pattern[1:], value):
                matched = False
        elif glob_match(pattern, value):
            matched = True
    return matched


def triggers(doc):
    on = doc.get('on', doc.get(True))
    if isinstance(on, str):
        return {on: {}}
    if isinstance(on, list):
        return {str(k): {} for k in on}
    if isinstance(on, dict):
        return {str(k): (v if isinstance(v, dict) else {}) for k, v in on.items()}
    return {}


def applies(doc, path, inp):
    """(applies, note) for this workflow and the requested event."""
    trig, event = triggers(doc), inp['event']
    wanted = inp.get('workflow')
    if wanted and wanted not in (path.rsplit('/', 1)[-1], doc.get('name')):
        return False, f'not the selected workflow {wanted}'
    if event == 'workflow_dispatch':
        return 'workflow_dispatch' in trig and bool(wanted), 'workflow_dispatch: selectable by name only'
    if event not in trig:
        return False, f'not triggered by {event}'
    filt, notes = trig[event], []
    branch = inp['ref_name'] if event == 'push' else (inp.get('base_ref') or inp['default_branch'])
    if event == 'push' and ('tags' in filt or 'tags-ignore' in filt) and not ('branches' in filt or 'branches-ignore' in filt):
        return False, 'push filter only matches tags'
    if 'branches' in filt and not filter_match(filt['branches'], branch):
        return False, f'branch {branch} not in branches filter'
    if filter_match(filt.get('branches-ignore'), branch):
        return False, f'branch {branch} in branches-ignore'
    if 'paths' in filt or 'paths-ignore' in filt:
        changed = inp.get('changed')
        if changed is None:
            notes.append('paths filters not evaluated (no base to compare with); workflow included')
        elif 'paths' in filt and not any(filter_match(filt['paths'], f) for f in changed):
            return False, 'no changed file matches the paths filter'
        elif 'paths-ignore' in filt and changed and all(filter_match(filt['paths-ignore'], f) for f in changed):
            return False, 'every changed file is in paths-ignore'
    return True, '; '.join(notes) or f'triggered by {event}'


def github_context(inp):
    ref_name = inp['ref_name']
    repository, default = inp.get('repository') or '', inp.get('default_branch') or ''
    ref = ref_name if ref_name.startswith('refs/') else f'refs/heads/{ref_name}'
    # As on GitHub: refs/tags/v1 is ref_type tag with ref_name v1; refs/heads/x is branch x.
    ref_type = 'tag' if ref.startswith('refs/tags/') else 'branch'
    short = ref.split('/', 2)[2] if ref.startswith(('refs/tags/', 'refs/heads/')) else ref_name
    gh = {'sha': inp['commit'], 'ref': ref,
          'ref_name': short, 'ref_type': ref_type, 'repository': repository,
          'repository_owner': repository.split('/')[0] if '/' in repository else '', 'event_name': inp['event'],
          'server_url': 'https://github.com', 'api_url': 'https://api.github.com',
          'graphql_url': 'https://api.github.com/graphql', 'head_ref': '', 'base_ref': '',
          # github.token: never stored in the plan; the supervisor adds it at run time (github_token: env).
          'token': '',
          'event': {'repository': {'default_branch': default}}}
    if inp['event'] == 'push':  # the commit before the push: the run's base (--base; else the merge-base)
        gh['event']['before'] = inp['base']
    if inp['event'] == 'pull_request':
        target = inp.get('base_ref') or default  # the branch the pull request targets
        gh['event']['pull_request'] = {'head': {'sha': inp['commit']}, 'base': {'sha': inp['base'], 'ref': target}}
        gh['head_ref'] = '' if re.fullmatch(r'[0-9a-f]{40}', ref_name) else ref_name
        gh['base_ref'] = target
    return gh


def version_spec(requested, tool):
    text = str(requested).strip().lstrip('v')
    parts = text.split('.')
    if not text or not all(p.isdigit() or p in ('x', '*') for p in parts):
        raise Unsupported(f'toolchain_spec_unsupported:{tool} {requested}')
    return text


def resolve_shell(step_shell, defaults, backend, runs_on):
    shell = step_shell or defaults.get('shell')
    if shell is None:
        shell = 'pwsh' if backend == 'native' and 'windows' in runs_on else 'bash'
    if shell == 'python':
        return 'python {0}'  # what the runner makes of it
    if shell not in SHELLS:
        # A command of its own: `{0}` stands for the script's file. GitHub refuses it without one.
        try:
            known = '${{' not in str(shell) and custom_shell(str(shell), 'script')
        except ValueError:
            known = False
        if not known:
            raise Unsupported(f'unsupported_shell:{shell}')
    if str(backend).startswith(('wsl', 'podman:')) and shell.split()[0] in WINDOWS_SHELLS:
        raise Unsupported(f'unsupported_shell:{shell} on {backend}')
    return shell


def map_backend(job, jcfg, cfg, inp):
    if inp.get('backend'):
        return backend_id(inp['backend'], '--backend'), 'from --backend'
    if 'backend' in jcfg:
        return jcfg['backend'], 'from easyci.yml jobs.' + job
    return None, None


def runs_on_backend(runs_on, cfg, inp):
    labels = [runs_on] if isinstance(runs_on, str) else runs_on if isinstance(runs_on, list) else []
    labels = [str(x) for x in labels]
    if not labels or any('${{' in x for x in labels):
        raise Unsupported(f'unsupported_runs_on:{runs_on}')
    joined = ' '.join(labels)
    if any(x.startswith('ubuntu') for x in labels):
        return cfg.get('backend') or inp.get('default_backend') or 'wsl', f'runs-on {joined}'
    if any(x.startswith('windows') for x in labels):
        return 'native', f'runs-on {joined}'
    raise Unsupported(f'unsupported_runs_on:{joined}')


def step_name(step):
    if step.get('name'):
        return str(step['name'])
    if step.get('run'):
        return 'Run ' + str(step['run']).strip().splitlines()[0][:80]
    return 'Run ' + str(step.get('uses', 'step'))


def workspace_folder(value, what):
    """A workspace-relative folder in normal form ('' for the root): `app/.` is app, `app/..` the
    root. An expression, an absolute path or one that climbs out of the workspace is unsupported."""
    import posixpath
    text = str(value or '').strip().replace('\\', '/')
    if '${{' in text:
        raise Unsupported(f'toolchain_spec_unsupported:uv {what} expression')
    if text.startswith('/') or re.match(r'[A-Za-z]:', text):
        raise Unsupported(f'toolchain_spec_unsupported:uv {what} {text} is absolute')
    norm = posixpath.normpath(text) if text else '.'
    if norm == '..' or norm.startswith('../'):
        raise Unsupported(f'toolchain_spec_unsupported:uv {what} {text} is outside the workspace')
    return '' if norm == '.' else norm


def uv_required_version(with_, ctx):
    """The uv version setup-uv picks when its `version` input is left out: `required-version` from
    uv.toml, else `[tool.uv] required-version` from pyproject.toml, in its working-directory at the
    tested commit. None when neither pins one (setup-uv then installs the latest)."""
    import tomllib
    read = ctx.get('read_file')
    if read is None:  # planning without the repository (direct callers): nothing to read
        return None
    folder = workspace_folder(with_.get('working-directory'), 'working-directory')
    # The folder is in the workspace; the files are read from the repository. A checkout with
    # `path: src` puts the repository's root at src/, so src/app is app/ in the repository.
    checkouts = ctx.get('checkouts') or []
    if not checkouts:  # no checkout before this step: the workspace has none of the project's files
        return None
    if any(c['if'] not in (None, '', True, 'true') for c in checkouts):
        # Whether that checkout runs is only known at run time, and with it whether the files exist.
        raise Unsupported('toolchain_spec_unsupported:uv pin after a conditional checkout')
    roots = [workspace_folder(c['path'], 'checkout path') for c in checkouts]
    under = [r for r in roots if not r or folder == r or folder.startswith(r + '/')]
    if not under:
        raise Unsupported(f'toolchain_spec_unsupported:uv working-directory {folder or "(the workspace root)"} '
                          'is outside the checkout')
    root = max(under, key=len)
    folder = folder[len(root):].strip('/')
    for name, keys in (('uv.toml', ('required-version',)), ('pyproject.toml', ('tool', 'uv', 'required-version'))):
        path = f'{folder}/{name}' if folder and folder != '.' else name
        data = read(path)
        if data is None:
            continue
        try:
            value = tomllib.loads(data.decode('utf-8'))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError):
            raise Unsupported(f'toolchain_spec_unsupported:uv cannot read {path}') from None
        for key in keys:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            continue
        spec = str(value).strip()
        exact = re.fullmatch(r'(?:==\s*)?v?(\d+(?:\.\d+)*)', spec)
        if not exact:  # a range (>=0.5, ~=0.5): EasyCI checks one version, never a range
            raise Unsupported(f'toolchain_spec_unsupported:uv required-version {spec} in {path}')
        return exact.group(1)
    return None


def plan_step(index, step, ctx):
    """Map one workflow step; raise Unsupported with a precise reason."""
    unknown = set(step) - (COMPOSITE_STEP_KEYS if ctx.get('composite') else STEP_KEYS)
    if unknown:
        raise Unsupported(f'unsupported_step_key:{sorted(unknown, key=str)[0]}')
    if step.get('with') is not None and not isinstance(step['with'], dict):
        raise Unsupported(f'unsupported_expression:step with as one expression ({str(step["with"])[:60]})')
    if step.get('env') is not None and not isinstance(step['env'], dict):
        raise Unsupported(f'unsupported_expression:step env as one expression ({str(step["env"])[:60]})')
    # A composite action's steps read its inputs, and cannot read the calling job's `needs`.
    extra, without = (('inputs',), ('needs',)) if ctx.get('composite') else ((), ())
    for key in ('name', 'run', 'env', 'with', 'working-directory'):
        expr.check_template(step.get(key), extra, without)
    if 'if' in step:
        expr.parse_condition(step['if'], extra, without)
    out = {'index': index, 'name': step_name(step), 'id': step.get('id'), 'if': step.get('if'),
           'env': {k: expr.to_str(v) for k, v in (step.get('env') or {}).items()},
           'continue_on_error': step.get('continue-on-error', False),
           'timeout_minutes': step.get('timeout-minutes'),
           'working_directory': step.get('working-directory') or ctx['defaults'].get('working-directory')}
    if not isinstance(out['continue_on_error'], bool):
        raise Unsupported('unsupported_expression:continue-on-error')
    if 'run' in step:
        out.update(kind='run', run=str(step['run']),
                   shell=resolve_shell(step.get('shell'), ctx['defaults'], ctx['backend'], ctx['runs_on']),
                   decision='run step')
        return out
    uses, with_ = str(step.get('uses', '')), step.get('with') or {}
    name, _, ver = uses.partition('@')
    out.update(uses=uses, **{'with': {k: expr.to_str(v) if not isinstance(v, str) else v for k, v in with_.items()}})
    if name in VERSIONED and not ver.strip():
        raise Unsupported(f'unsupported_uses:{uses} (no version)')
    if name == 'actions/checkout':
        if '${{' in str(with_.get('submodules', '')):
            raise Unsupported(f'unsupported_checkout:submodules {with_["submodules"]}')
        if with_.get('repository') not in (None, '', ctx['github']['repository'], '${{ github.repository }}'):
            raise Unsupported(f'unsupported_checkout:repository {with_["repository"]}')
        ref = expr.interpolate(str(with_.get('ref', '')), {'github': ctx['github']})
        if ref not in ('', ctx['github']['sha'], ctx['github']['ref_name'], ctx['github']['ref']):
            raise Unsupported(f'unsupported_checkout:ref {ref}')
        out.update(kind='checkout', path=with_.get('path') or '', decision='clean clone of the run commit from the bundle')
        wanted = submodules.mode(with_.get('submodules'))
        if wanted:
            out.update(submodules=wanted, fetch_depth=submodules.depth(with_.get('fetch-depth')))
            out['decision'] += f', and its submodules{" and theirs" if wanted == "recursive" else ""} at the commits it pins'
    elif name in SETUP:
        tool, key = SETUP[name]
        if any(str(k).endswith('-file') and not (tool == 'uv' and k == 'manifest-file') for k in with_):
            raise Unsupported(f'toolchain_spec_unsupported:{tool} version file')
        if tool == 'uv':
            extra = sorted(str(k) for k in with_ if k not in UV_IGNORED)
            if extra:
                raise Unsupported(f'toolchain_spec_unsupported:uv {", ".join(extra)}')
        requested = with_.get(key)
        if ctx.get('composite') and isinstance(requested, str) and '${{' in requested:
            # e.g. python-version: ${{ inputs.python }}: known when the step starts, and checked then.
            out.update(kind='toolchain', tool=tool, requested=None, requested_expr=requested,
                       decision=f'verify {tool} {requested} on the backend when the step starts; nothing is installed')
            return out
        if isinstance(requested, str) and '${{' in requested:  # e.g. node-version: ${{ matrix.node }}
            requested = expr.to_str(expr.interpolate(requested, {'github': ctx['github'], 'matrix': ctx.get('matrix') or {},
                                                                 'strategy': ctx.get('strategy') or {}}))
        if tool == 'uv' and str(requested).strip().lower() == 'latest':  # after interpolation: ${{ matrix.uv }}
            requested = None  # setup-uv's default; any installed uv will do
        elif tool == 'uv' and requested is None:
            requested = uv_required_version(with_, ctx)
        if requested is not None:
            version_spec(requested, tool)
        out.update(kind='toolchain', tool=tool, requested=None if requested is None else str(requested),
                   decision=f'verify {tool} {requested or "(any)"} on the backend; nothing is installed')
    elif name == 'actions/upload-artifact':
        if not with_.get('path'):
            raise Unsupported('unsupported_upload_artifact:path missing')
        out.update(kind='upload-artifact', decision='copy files into the run evidence')
    elif name in CACHE:
        variant = {'actions/cache': 'cache', 'actions/cache/restore': 'restore', 'actions/cache/save': 'save'}[name]
        paths = [p.strip() for p in str(with_.get('path', '')).splitlines() if p.strip()]
        if not paths or not with_.get('key'):
            raise Unsupported(f'unsupported_cache:{name} needs path and key')
        if any(p.startswith('!') or any(c in p for c in '*?[') for p in paths):
            raise Unsupported('unsupported_cache:glob or ! paths')
        if any(k in with_ for k in ('enableCrossOsArchive', 'lookup-only', 'fail-on-cache-miss')) and \
                str(with_.get('lookup-only', 'false')).lower() == 'true':
            raise Unsupported('unsupported_cache:lookup-only')
        out.update(kind='cache', variant=variant,
                   decision={'cache': 'restore from the local cache; save after the job passes',
                             'restore': 'restore from the local cache', 'save': 'save into the local cache'}[variant])
    elif name == 'actions/download-artifact':
        if with_.get('pattern') or with_.get('artifact-ids') or with_.get('run-id') or with_.get('github-token'):
            raise Unsupported('unsupported_download_artifact:only name and path are supported')
        out.update(kind='download-artifact', decision='copy an artifact uploaded earlier in this run')
    elif not uses:
        raise Unsupported('unsupported_uses:?')
    else:
        action_plan.plan_uses(out, uses, ctx)
    return out


def note_checkout(ctx, planned, condition):
    """Remember where a planned step puts the repository's files, for the steps after it."""
    if planned['kind'] == 'checkout':
        ctx['checkouts'].append({'path': str(planned.get('path') or ''), 'if': condition})


def checkout_submodules(steps):
    """{'submodules', 'fetch_depth'} that a job's checkout steps ask for, or None. For a job whose steps
    easyci.yml replaces; an expression counts as recursive."""
    found = []
    for step in steps if isinstance(steps, list) else []:
        with_ = step.get('with') if isinstance(step, dict) else None
        if isinstance(with_, dict) and str(step.get('uses', '')).partition('@')[0] == 'actions/checkout':
            wanted = 'recursive' if '${{' in str(with_.get('submodules', '')) else submodules.mode(with_.get('submodules'))
            if wanted:
                found.append((wanted, submodules.depth(with_.get('fetch-depth'))))
    if not found:
        return None
    depths = [number_ for _, number_ in found]
    return {'submodules': 'recursive' if any(w == 'recursive' for w, _ in found) else 'true',
            'fetch_depth': 0 if 0 in depths else max(depths)}


def planned_toolchains(steps, policy, condition=None):
    """The setup steps of a job, composite actions included: [{tool, requested, step, if}]. Those with
    an `if` (their own, or that of an action around them) are checked when they run, not before the
    job. So are all steps of a local action, whose plan is only a preview."""
    out = []
    for step in steps:
        cond = condition or step.get('if')
        if step['kind'] == 'composite':
            inner = cond or ('when the action starts' if step['action']['kind'] == 'local' else None)
            out += planned_toolchains(step['steps'], policy, inner)
        elif step['kind'] == 'toolchain' and policy.get(step['tool']) != 'ignore':
            out.append({'tool': step['tool'], 'requested': step['requested'], 'step': step['index'],
                        'if': cond or ('needs the action\'s inputs' if step.get('requested_expr') else cond)})
    return out


def plan_containers(job, ctx):
    """(container | None, {service id: spec}) from a job's `container:` and `services:` keys."""
    from easyci.backends.podman import parse_options

    def spec(value, where):
        value = {'image': value} if isinstance(value, str) else value
        if not isinstance(value, dict) or not value.get('image'):
            raise Unsupported(f'unsupported_container:{where} needs an image')
        extra = set(value) - {'image', 'env', 'ports', 'options'}
        if extra:
            raise Unsupported(f'unsupported_container:{where}.{sorted(extra)[0]}')
        # Containers start before any step runs, so only github, matrix and strategy are known; a value
        # from needs/env/steps/... would silently become empty. Say so instead.
        for found in re.findall(r'\$\{\{(.*?)\}\}', json.dumps(value)):
            late = re.findall(r'\b(needs|env|steps|secrets|vars|inputs|job|runner)\.', found)
            if late:
                raise Unsupported(f'unsupported_container:{where} uses {late[0]} (only github and matrix are known '
                                  'when containers start)')
        value = expr.interpolate(dict(value), ctx)
        try:
            parse_options(value.get('options'))
        except ValueError as error:
            raise Unsupported(f'unsupported_container:{where} options {error}') from None
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/:@-]*', str(value['image'])):
            raise Unsupported(f'unsupported_container:{where} image {value["image"]}')
        return {'image': str(value['image']), 'env': {k: expr.to_str(v) for k, v in (value.get('env') or {}).items()},
                'ports': list(value.get('ports') or []), 'options': value.get('options') or ''}
    container = spec(job['container'], 'container') if job.get('container') else None
    services = {}
    for sid, value in (job.get('services') or {}).items():
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', str(sid)):
            raise Unsupported(f'unsupported_container:service name {sid}')
        services[str(sid)] = spec(value, f'services.{sid}')
    return container, services


MAX_MATRIX = 256


def slug(value):
    return re.sub(r'[^A-Za-z0-9._-]+', '-', expr.to_str(value)).strip('-')[:40] or 'x'


def expand_matrix(job, gh):
    """[(combo, strategy)] for a job's strategy.matrix, [] without one. Raises Unsupported.

    Follows GitHub: the cartesian product of the keys, minus `exclude` entries (all their keys
    match), then `include` entries extend the combinations whose original keys they match, or are
    added as new combinations when they match none.
    """
    strategy = job.get('strategy') or {}
    raw = strategy.get('matrix')
    if raw is None:
        return []
    try:
        matrix = expr.evaluate_value(raw, {'github': gh})
    except Unsupported:
        raise Unsupported('unsupported_matrix:only literal matrices or fromJSON of literals/github values') from None
    if not isinstance(matrix, dict):
        raise Unsupported('unsupported_matrix:matrix must be a mapping')
    include, exclude = matrix.get('include') or [], matrix.get('exclude') or []
    keys = [k for k in matrix if k not in ('include', 'exclude')]
    if any(not isinstance(matrix[k], list) for k in keys) or not isinstance(include, list) or not isinstance(exclude, list):
        raise Unsupported('unsupported_matrix:values must be lists')
    combos = [{}]
    for key in keys:
        combos = [{**c, key: v} for c in combos for v in matrix[key]]
    if not keys:
        combos = []
    combos = [c for c in combos if not any(isinstance(e, dict) and all(matrix_equal(c.get(k), v) for k, v in e.items())
                                           for e in exclude)]
    # GitHub's rule: an include entry is added to every original combination whose matrix values it
    # does not contradict (an entry with no matrix keys fits them all); it never overwrites an
    # original value but may overwrite one an earlier entry added. An entry that fits none becomes a
    # combination of its own; such added combinations are not matched by later entries.
    added = []
    for entry in include:
        if not isinstance(entry, dict):
            raise Unsupported('unsupported_matrix:include entries must be mappings')
        original = {k: v for k, v in entry.items() if k in keys}
        matched = False
        for combo in combos:
            if all(matrix_equal(combo.get(k), v) for k, v in original.items()):
                combo.update({k: v for k, v in entry.items() if k not in keys})
                matched = True
        if not matched:
            added.append(dict(entry))
    combos += added
    if not combos:
        raise Unsupported('unsupported_matrix:the matrix expands to no jobs')
    if len(combos) > MAX_MATRIX:
        raise Unsupported(f'unsupported_matrix:{len(combos)} combinations (limit {MAX_MATRIX})')
    fail_fast = strategy.get('fail-fast', True)
    if not isinstance(fail_fast, bool):
        raise Unsupported('unsupported_matrix:fail-fast must be true or false')
    return [(combo, {'job-index': i, 'job-total': len(combos), 'fail-fast': fail_fast,
                     'max-parallel': strategy.get('max-parallel', len(combos))}) for i, combo in enumerate(combos)]


def matrix_equal(a, b):
    """Matrix values compare by content: objects and lists structurally (two `{version: 20}` from
    different places are the same entry), scalars with the expression language's loose equality."""
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        return a == b
    return expr.equal(a, b)


def plan_matrix_jobs(wf_path, wf, jid, job, jcfg, cfg, inp, gh, reserved=None):
    """Plan a job, expanding strategy.matrix into one job per combination (id `build-ubuntu-20`,
    name `build (ubuntu, 20)`, `group` = the workflow's job id). `reserved` holds every job id in
    the workflows and every id generated so far; a combination never takes one of them."""
    reserved = set() if reserved is None else reserved
    try:
        expanded = expand_matrix(job, gh) if isinstance(job, dict) else []
    except Unsupported as error:
        out = plan_job(wf_path, wf, jid, job, jcfg, cfg, inp, gh)
        out['unsupported'].append(str(error))
        return [out]
    if not expanded:
        return [plan_job(wf_path, wf, jid, job, jcfg, cfg, inp, gh)]
    out = []
    for combo, strategy in expanded:
        values = [expr.to_str(v) for v in combo.values() if not isinstance(v, (dict, list))]
        sub = f'{jid}-' + '-'.join(slug(v) for v in values) if values else f'{jid}-{strategy["job-index"]}'
        while sub in reserved:
            sub += f'-{strategy["job-index"]}'
        reserved.add(sub)
        planned = plan_job(wf_path, wf, jid, job, jcfg, cfg, inp, gh, matrix=combo, strategy=strategy)
        planned['id'] = sub
        planned['group'] = jid
        if not job.get('name'):
            planned['name'] = f'{jid} ({", ".join(values)})'
        out.append(planned)
    return out


def plan_job(wf_path, wf, jid, job, jcfg, cfg, inp, gh, matrix=None, strategy=None):
    expr._GITHUB_TOKEN['used'] = False  # set again by any expression of this job that reads it
    reasons, notes = [], []
    if not isinstance(job, dict):
        raise ConfigError(f'{wf_path}: job {jid} must be a mapping')
    early = []
    if job.get('uses') and not jcfg.get('command'):
        # jobs.<id>.uses calls a reusable workflow, whose jobs EasyCI does not read yet. An easyci.yml
        # `command` replaces the job's steps, so the workflow is never needed and the override stands.
        early.append(f'unsupported_reusable_workflow:{job["uses"]}')
    for where, value in (('workflow env', wf.get('env')), ('job env', job.get('env'))):
        if value is not None and not isinstance(value, dict):  # e.g. env: ${{ fromJSON(...) }}
            early.append(f'unsupported_expression:{where} as one expression ({str(value)[:60]})')
    reasons.extend(early)
    if early or job.get('uses'):
        job = {k: v for k, v in job.items() if k not in (('env', 'uses') if early else ('uses', 'with', 'secrets'))}
        if not isinstance(wf.get('env'), (dict, type(None))):
            wf = {**wf, 'env': {}}
    needs = job.get('needs') or []
    needs = [needs] if isinstance(needs, str) else [str(n) for n in needs]
    out = {'id': jid, 'workflow': wf_path, 'name': str(job.get('name') or jid), 'needs': needs,
           'if': job.get('if'), 'when': jcfg.get('when', 'workflow'), 'skip': bool(jcfg.get('skip')),
           'runs_on': job.get('runs-on'), 'outputs': job.get('outputs') or {}, 'steps': [], 'toolchains': [],
           'timeout_minutes': jcfg.get('timeout_minutes') or job.get('timeout-minutes') or 360,
           'stall_minutes': jcfg.get('stall_minutes', 20), 'stall_action': jcfg.get('stall_action', 'mark'),
           'env': {**{k: expr.to_str(v) for k, v in (wf.get('env') or {}).items()},
                   **{k: expr.to_str(v) for k, v in (job.get('env') or {}).items()}},
           # Kept apart so the workflow layer is resolved before job values that reference it.
           'env_layers': [{k: expr.to_str(v) for k, v in (layer or {}).items()}
                          for layer in (wf.get('env'), job.get('env'), jcfg.get('env'))],
           'services': {k: dict(v or {}) for k, v in (jcfg.get('services') or {}).items()},
           'command': jcfg.get('command'), 'on_kill': jcfg.get('on_kill'),
           'cleanup': jcfg.get('cleanup'), 'cleanup_minutes': jcfg.get('cleanup_minutes', 10),
           'on_kill_minutes': jcfg.get('on_kill_minutes', 10), 'evidence': list(jcfg.get('evidence', [])),
           'required_env': list(jcfg.get('required_env', [])), 'toolchain_policy': dict(jcfg.get('toolchains', {})),
           'unsupported': reasons, 'notes': notes, 'group': jid, 'matrix': matrix or {}, 'strategy': strategy or {}}
    if matrix is not None:
        mctx = {'github': gh, 'matrix': matrix, 'strategy': strategy}
        try:
            out['name'] = expr.interpolate(out['name'], mctx)
            if isinstance(out['runs_on'], (str, list)):
                out['runs_on'] = expr.interpolate(out['runs_on'], mctx)
        except Unsupported as error:
            reasons.append(str(error))
    if isinstance(out['timeout_minutes'], str):
        reasons.append('unsupported_expression:timeout-minutes')
        out['timeout_minutes'] = 360
    backend, why = map_backend(jid, jcfg, cfg, inp)
    try:
        if backend is None:
            backend, why = runs_on_backend(out['runs_on'], cfg, inp)
    except Unsupported as error:
        reasons.append(str(error))
        backend = backend or 'native'
    try:
        # Container and service settings are resolved here, before the run has any token, so
        # github.token there would silently be empty: refuse it even when github_token is set.
        used_before, expr._GITHUB_TOKEN['used'] = expr._GITHUB_TOKEN['used'], False
        try:
            out['container'], out['gh_services'] = plan_containers(job, {'github': gh, 'matrix': matrix or {},
                                                                         'strategy': strategy or {}})
        finally:
            used_here, expr._GITHUB_TOKEN['used'] = expr._GITHUB_TOKEN['used'], used_before or expr._GITHUB_TOKEN['used']
        if used_here:
            raise Unsupported('unsupported_container:github.token in container or service settings '
                              '(they are resolved before the run has a token)')
    except Unsupported as error:
        reasons.append(str(error))
        out['container'], out['gh_services'] = None, {}
    if (out['container'] or out['gh_services']) and not str(backend).startswith('podman:'):
        if cfg.get('container_backend') and 'backend' not in jcfg and not inp.get('backend'):
            backend, why = cfg['container_backend'], 'container/services: container_backend from easyci.yml'
        else:
            reasons.append('unsupported_container:container/services need a podman backend '
                           '(set container_backend: podman:<distro> in easyci.yml)')
    out['backend'], out['backend_reason'] = backend, why
    if out['services'] and not str(backend).startswith(('wsl', 'podman')):
        reasons.append(f'unsupported_services:{",".join(out["services"])} needs a wsl backend')
    if out['services'] and out['container']:
        # easyci.yml services run in the distro on 127.0.0.1, which a job container cannot reach.
        reasons.append(f'unsupported_services:{",".join(out["services"])} from easyci.yml cannot be reached from a '
                       'job container; declare the service under the workflow job services: instead')
    if out['skip']:
        notes.append('skipped by easyci.yml')
        return out
    if out['when'] != 'always' and out['if'] not in (None, ''):
        try:
            late = expr.runtime_references(expr.parse_condition(out['if']))
            if late:
                reasons.append(f'unsupported_expression:{late[0]} in a job if: (only known while the job runs)')
        except Unsupported as error:
            reasons.append(str(error))
    elif out['when'] == 'always' and out['if']:
        notes.append(f'workflow if ignored (when: always): {out["if"]}')
    try:
        expr.check_template(out['env'])
        expr.check_template(out['outputs'])
    except Unsupported as error:
        reasons.append(str(error))
    if out['command']:
        out['steps'] = [{'index': 1, 'name': 'Run delegated command', 'id': None, 'if': None, 'env': {},
                         'continue_on_error': False, 'timeout_minutes': None, 'working_directory': None,
                         'kind': 'run', 'run': out['command'], 'shell': 'bash',
                         'decision': 'easyci.yml command replaces every workflow step'}]
        notes.append('steps replaced by easyci.yml command; uses: not evaluated')
        asked = checkout_submodules(job.get('steps'))
        if asked:  # the command's workspace gets what the workflow's own checkout would put there
            out['checkout'] = asked
        add_setup_step(out, jcfg)
        return out
    for key in sorted(set(job) - JOB_SUPPORTED):
        if key == 'strategy':
            continue  # strategy.matrix is expanded by plan_matrix_jobs
        reasons.append(f'unsupported_job_key:{key}')
    defaults = {**((wf.get('defaults') or {}).get('run') or {}), **((job.get('defaults') or {}).get('run') or {})}
    skip_steps = jcfg.get('skip_steps', [])
    # The resolved runner (a matrix `runs-on: ${{ matrix.os }}` is already filled in) picks the default shell.
    ctx = {'defaults': defaults, 'backend': backend, 'runs_on': str(out['runs_on']), 'github': gh,
           'matrix': matrix or {}, 'strategy': strategy or {}, 'read_file': inp.get('read_file'),
           'actions': inp.get('actions'), 'checkouts': []}
    for index, step in enumerate(job.get('steps') or [], 1):
        if not isinstance(step, dict):
            raise ConfigError(f'{wf_path}: job {jid} step {index} must be a mapping')
        if index in skip_steps or step_name(step) in skip_steps or step.get('name') in skip_steps:
            out['steps'].append({'index': index, 'name': step_name(step), 'kind': 'skipped', 'if': None,
                                 'decision': 'skipped by easyci.yml skip_steps'})
            continue
        try:
            mapped = plan_step(index, step, ctx)
            reasons.extend(action_plan.unsupported(mapped.get('steps') or []))
        except Unsupported as error:
            reasons.append(str(error))
            mapped = {'index': index, 'name': step_name(step), 'kind': 'unsupported', 'if': step.get('if'),
                      'uses': step.get('uses'), 'decision': str(error)}
        out['steps'].append(mapped)
        note_checkout(ctx, mapped, step.get('if'))
    out['toolchains'] = planned_toolchains(out['steps'], out['toolchain_policy'])
    reasons.extend(unprovided_outputs(job, out['steps']))
    # Read by the supervisor: with github_token: env, a job that reads the token needs GITHUB_TOKEN.
    out['uses_github_token'] = expr._GITHUB_TOKEN['used']
    if not out['steps']:
        reasons.append('unsupported_job:no steps')
    add_setup_step(out, jcfg)
    return out


# Outputs of a setup action that EasyCI does not produce. A job that reads one is unsupported:
# the value would silently be empty. (setup-uv's uv-version is produced from the probe.)
UNPROVIDED_OUTPUTS = {'uv': ('uv-path', 'uvx-path')}


def unprovided_outputs(job, steps):
    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)

    texts = list(strings(job))
    found = []
    for step in steps:
        if step.get('kind') != 'toolchain' or not step.get('id') or step.get('tool') not in UNPROVIDED_OUTPUTS:
            continue
        sid = re.escape(str(step['id']))
        for name in UNPROVIDED_OUTPUTS[step['tool']]:
            key = re.escape(name)
            # steps.uv.outputs.uv-path, and the index forms steps['uv'].outputs['uv-path']
            pattern = (rf"steps\s*(?:\.\s*{sid}\b|\[\s*['\"]{sid}['\"]\s*\])\s*\.\s*outputs\s*"
                       rf"(?:\.\s*{key}(?![\w-])|\[\s*['\"]{key}['\"]\s*\])")
            if any(re.search(pattern, text) for text in texts):
                found.append(f'unsupported_output:{step["uses"] if step.get("uses") else step["tool"]} {name}')
    return found


def refuse_unprovided_outputs(action, steps):
    found = unprovided_outputs(action, steps)
    if found:
        raise Unsupported(found[0])


def add_setup_step(out, jcfg):
    """easyci.yml `setup:` runs first, as step 0, with the job's environment. It can prepare the
    machine the way a project's own runner does (a swap file, a wrapper on $GITHUB_PATH) without
    changing the workflow. If it fails, the job fails there."""
    if jcfg.get('setup'):
        out['steps'].insert(0, {'index': 0, 'name': 'easyci.yml setup', 'id': None, 'if': None, 'env': {},
                                'continue_on_error': False, 'timeout_minutes': None, 'working_directory': None,
                                'kind': 'run', 'run': jcfg['setup'], 'shell': 'bash',
                                'decision': 'added by easyci.yml setup'})


def members(jobs, group):
    return [j for j in jobs if j.get('group', j['id']) == group]


def order_jobs(jobs):
    by_id, ordered, state = {j['id']: j for j in jobs}, [], {}
    groups = {}
    for job in jobs:
        groups.setdefault(job.get('group', job['id']), []).append(job['id'])

    def visit(jid, chain):
        if state.get(jid) == 'done':
            return
        if state.get(jid) == 'active':
            raise ConfigError(f'needs: cycle {" -> ".join(chain + [jid])}')
        state[jid] = 'active'
        for need in by_id[jid]['needs']:
            if need not in groups:
                raise ConfigError(f'job {jid} needs unknown job {need}')
            for member in groups[need]:
                visit(member, chain + [jid])
        state[jid] = 'done'
        ordered.append(by_id[jid])
    for job in jobs:
        visit(job['id'], [])
    return ordered


def parse_workflow(path, data):
    try:
        doc = yaml.safe_load(data)
    except yaml.YAMLError as error:
        raise ConfigError(f'{path} is not valid YAML: {error}') from None
    if not isinstance(doc, dict) or not isinstance(doc.get('jobs'), dict):
        raise ConfigError(f'{path} has no jobs mapping')
    return doc


def build_plan(workflows, cfg, inp):
    """workflows: [(path, bytes)]; cfg: validated easyci.yml dict or {}; inp: run inputs (see cli)."""
    with expr.github_token((cfg or {}).get('github_token', 'unsupported') != 'unsupported'):
        return _build_plan(workflows, cfg, inp)


def _build_plan(workflows, cfg, inp):
    """workflows: [(path, bytes)]; cfg: validated easyci.yml dict or {}; inp: run inputs (see cli)."""
    cfg = cfg or {}
    inp = dict(inp)
    profile = inp.get('profile')
    selection = inp.get('jobs') or None
    if profile:
        prof = (cfg.get('profiles') or {}).get(profile)
        if prof is None:
            raise ConfigError(f'profile {profile} is not defined in easyci.yml')
        inp['event'] = prof.get('event', inp['event'])
        selection = selection or prof.get('jobs') or None
        inp['workflow'] = inp.get('workflow') or prof.get('workflow')
    gh = github_context(inp)
    docs, plan_wfs, jobs, all_ids = [], [], [], set()
    for path, data in workflows:
        doc = parse_workflow(path, data)
        ok, note = applies(doc, path, inp)
        plan_wfs.append({'file': path, 'name': doc.get('name') or path, 'sha256': store.digest_bytes(data),
                         'applies': ok, 'note': note})
        all_ids.update(map(str, doc['jobs']))
        if ok:
            docs.append((path, doc))
    for jid in (cfg.get('jobs') or {}):
        if jid not in all_ids:
            raise ConfigError(f'easyci.yml names job {jid}, which is not in any workflow')
    seen = {}
    for path, doc in docs:
        for jid in doc['jobs']:
            seen.setdefault(str(jid), []).append(path)
    reserved = set(all_ids)  # matrix ids must not collide with any job id or with each other
    for path, doc in docs:
        for jid, job in doc['jobs'].items():
            jid = str(jid)
            if len(seen[jid]) > 1:
                raise ConfigError(f'job {jid} exists in several workflows ({", ".join(seen[jid])}); '
                                  'pick one with --workflow or a profile workflow:')
            jcfg = (cfg.get('jobs') or {}).get(jid, {})
            jobs.extend(plan_matrix_jobs(path, doc, jid, job, jcfg, cfg, inp, gh, reserved))
    ordered = order_jobs(jobs)
    if selection:
        groups = {}
        for job in ordered:
            groups.setdefault(job['group'], []).append(job)
        missing = [s for s in selection if s not in groups]
        if missing:
            raise ConfigError(f'selected job(s) not found for event {inp["event"]}: {", ".join(missing)}')
        include = set()

        def add(group):
            if group not in include:
                include.add(group)
                for need in groups[group][0]['needs']:
                    add(need)
        for group in selection:
            add(group)
        ordered = [j for j in ordered if j['group'] in include]
    for job in ordered:
        job['reported'] = (job['group'] in selection) if selection else not job['skip']
    plan = {'event': inp['event'], 'profile': profile, 'workflow': inp.get('workflow'), 'github': gh,
            'workflows': plan_wfs, 'jobs': ordered, 'gpu': cfg.get('gpu', 'optional'),
            'report': cfg.get('report', True), 'pr_comment': bool(cfg.get('pr_comment', False)),
            'artifact_threshold_mb': cfg.get('artifact_threshold_mb', 100), 'data': list(cfg.get('data', [])),
            'github_token': cfg.get('github_token', 'unsupported')}
    if inp.get('actions'):  # the commits this plan's actions resolved to; the run uses exactly these
        plan['actions'] = sorted(inp['actions'].records.values(), key=lambda r: (r['owner'], r['repo'], r['ref']))
    predict(plan)
    return plan


def group_result(results):
    """needs.<job>.result for a job and all its matrix combinations, as on GitHub."""
    if results and all(r == 'success' for r in results):
        return 'success'
    for state in ('failure', 'cancelled'):
        if state in results:
            return state
    return 'skipped'


def predict(plan):
    """Literal plan-time reading: outputs of earlier jobs are unknown (empty) until run time."""
    results = {}
    for job in plan['jobs']:
        needs = {n: {'result': group_result([results.get(m['id'], 'skipped') for m in members(plan['jobs'], n)]),
                     'outputs': {}} for n in job['needs']}
        results_ = [v['result'] for v in needs.values()]
        status = ('success' if all(r == 'success' for r in results_)
                  else 'failure' if any(r == 'failure' for r in results_) else 'skipped')  # same rule as the supervisor
        if job['skip']:
            state, reason = 'skipped', 'skipped_by_config'
        elif job['unsupported']:
            state, reason = 'unsupported', job['unsupported'][0]
        elif job['when'] == 'always':
            state, reason = 'run', None
        else:
            ok = expr.condition(job['if'], {'github': plan['github'], 'needs': needs, 'status': status,
                                            'runner': {'os': 'Linux'}, 'env': {}})
            state, reason = ('run', None) if ok else ('skipped', 'condition_false')
        job['predicted'], job['predicted_reason'] = state, reason
        results[job['id']] = {'run': 'success', 'skipped': 'skipped', 'unsupported': 'failure'}.get(state, 'failure')
        if reason == 'condition_false' and 'needs.' in str(job['if']):
            job['predicted_note'] = 'outputs of earlier jobs are only known at run time and read as empty here'
        job['run_steps'] = sum(1 for s in action_plan.nested(job['steps']) if s['kind'] == 'run')
        job['mapped'] = [f'{s["kind"]}:{s.get("uses")}' for s in job['steps'] if s['kind'] not in ('run', 'skipped')]
        results[job['id']] = 'success' if state == 'run' else 'skipped' if state == 'skipped' else 'failure'
    return plan


def lockfile_hashes(paths, read):
    out = {}
    for path in paths:
        base = path.rsplit('/', 1)[-1]
        if base in LOCKFILES or fnmatch.fnmatch(base, 'requirements*.txt'):
            data = read(path)
            if data is not None and '/node_modules/' not in f'/{path}':
                out[path] = store.digest_bytes(data)
    return out
