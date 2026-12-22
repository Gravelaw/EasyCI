"""The step protocol: how a step talks back to the job (docs/spec/RUNTIME.md, RT-FILE, RT-CMD, RT-MASK).

- File commands: before each step, empty files named by `GITHUB_OUTPUT`, `GITHUB_ENV`,
  `GITHUB_PATH`, `GITHUB_STATE` and `GITHUB_STEP_SUMMARY`; after it, what the step wrote there.
- Workflow commands: lines of the form `::command key=value::message` in the step's output.
- `default_env`: the `GITHUB_*` and `RUNNER_*` variables every step sees (RT-ENV-1).

Behaviour follows actions/runner, checked against the recording of 2026-12-05 (runner 2.338.2).
Nothing here decides whether a job passes; the supervisor does.
"""
import json
import pathlib
import re
import uuid

from easyci import store

# variable -> the name GitHub gives the file, and what the runner calls the command in messages
FILES = {'GITHUB_OUTPUT': ('set_output', 'output'), 'GITHUB_ENV': ('set_env', 'env'),
         'GITHUB_PATH': ('add_path', 'path'), 'GITHUB_STATE': ('save_state', 'state'),
         'GITHUB_STEP_SUMMARY': ('step_summary', 'step_summary')}
REFUSED_ENV = {'NODE_OPTIONS'}  # the runner's own block list (RT-FILE-5)
DEPRECATED = ('The `{command}` command is deprecated and will be disabled soon. Please upgrade to using Environment '
              'Files. For more information see: https://github.blog/changelog/'
              '2022-10-11-github-actions-deprecating-save-state-and-set-output-commands/')
DISABLED = ('The `{command}` command is disabled. Please upgrade to using Environment Files or opt into unsecure command '
            'execution by setting the `ACTIONS_ALLOW_UNSECURE_COMMANDS` environment variable to `true`. For more '
            'information see: https://github.blog/changelog/'
            '2020-10-01-github-actions-deprecating-set-env-and-add-path-commands/')
LEVELS = {'error': 'failure', 'warning': 'warning', 'notice': 'notice'}  # command -> annotation level
SHOWN = {'failure': 'error', 'warning': 'warning', 'notice': 'notice'}
COMMANDS = {'add-mask', 'group', 'endgroup', 'debug', 'stop-commands', 'set-output', 'save-state', 'set-env',
            'add-path', *LEVELS}


# ---- file commands -------------------------------------------------------------------------

class FileCommandError(ValueError):
    """A line the runner refuses; it fails the step."""


def read_text(path):
    """A command file's text. Windows PowerShell 5.1 writes UTF-16 with a byte order mark."""
    try:
        data = pathlib.Path(path).read_bytes()
    except OSError:
        return ''
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return data.decode('utf-16', errors='replace')
    return data.decode('utf-8-sig', errors='replace')


def lines_of(text):
    """Split at line ends only (str.splitlines also splits at form feeds and the like)."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    return lines[:-1] if lines and lines[-1] == '' else lines


def pairs(text):
    """Yield (name, value) from `name=value` lines and `name<<DELIMITER` blocks (RT-FILE-2)."""
    lines, i = lines_of(text), 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line:
            continue
        equals, heredoc = line.find('='), line.find('<<')
        if heredoc >= 0 and (equals < 0 or heredoc < equals):
            name, delimiter = line.split('<<', 1)
            if not name or not delimiter:
                raise FileCommandError(f"Invalid format '{line}'. Name must not be empty and delimiter must not be empty")
            body = []
            while True:
                if i >= len(lines):
                    raise FileCommandError(f"Invalid value. Matching delimiter not found '{delimiter}'")
                if lines[i] == delimiter:
                    i += 1
                    break
                body.append(lines[i])
                i += 1
            yield name, '\n'.join(body)
        elif equals >= 0:
            if equals == 0:
                raise FileCommandError(f"Invalid format '{line}'. Name must not be empty")
            yield line[:equals], line[equals + 1:]
        else:
            raise FileCommandError(f"Invalid format '{line}'")


def create_files(tmp):
    """Fresh empty command files for one step: {variable: path}."""
    folder = pathlib.Path(tmp) / '_runner_file_commands'
    folder.mkdir(parents=True, exist_ok=True)
    ident, files = uuid.uuid4(), {}
    for variable, (prefix, _) in FILES.items():
        files[variable] = folder / f'{prefix}_{ident}'
        files[variable].write_bytes(b'')
    return files


def collect(files):
    """What the step wrote, and the files removed: {'outputs', 'env', 'path', 'state', 'summary',
    'errors', 'failed'}. `errors` are messages to show; `failed` means they fail the step (a line
    the runner cannot read), which a refused variable does not."""
    result = {'outputs': {}, 'env': {}, 'state': {}, 'errors': [], 'failed': False}
    for variable, key in (('GITHUB_OUTPUT', 'outputs'), ('GITHUB_ENV', 'env'), ('GITHUB_STATE', 'state')):
        try:
            for name, value in pairs(read_text(files[variable])):
                if key == 'env' and name.upper() in REFUSED_ENV:
                    result['errors'].append(f"Can't store {name} output parameter using '$GITHUB_ENV' command.")
                else:
                    result[key][name] = value
        except FileCommandError as error:
            result['errors'] += [f"Unable to process file command '{FILES[variable][1]}' successfully.", str(error)]
            result['failed'] = True
    result['path'] = [line.strip() for line in lines_of(read_text(files['GITHUB_PATH'])) if line.strip()]
    result['summary'] = read_text(files['GITHUB_STEP_SUMMARY'])
    for path in files.values():
        store.remove_file(path)
    return result


# ---- workflow commands -----------------------------------------------------------------------

def unescape(text, properties=False):
    for code, char in (('%0D', '\r'), ('%0A', '\n'), *((('%3A', ':'), ('%2C', ',')) if properties else ()), ('%25', '%')):
        text = re.sub(code, lambda _m, c=char: c, text, flags=re.I)
    return text


def parse_command(line):
    """(name in lower case, {property: value}, message) for a `::name key=value,...::message` line, else None."""
    text = line.lstrip()
    if not text.startswith('::'):
        return None
    end = text.find('::', 2)
    if end < 0:
        return None
    name, _, rest = text[2:end].partition(' ')
    if not name:
        return None
    properties = {}
    for item in rest.split(','):
        key, equals, value = item.partition('=')
        if equals and key.strip():
            properties[key.strip().lower()] = unescape(value, properties=True)
    return name.lower(), properties, unescape(text[end + 2:])


def annotation(level, message, properties=None):
    """The shape of a GitHub check-run annotation."""
    properties = properties or {}

    def number(key):
        value = str(properties.get(key) or '')
        return int(value) if re.fullmatch(r'[0-9]{1,9}', value) else None
    line, column = number('line'), number('col')
    return {'path': properties.get('file') or '.github', 'start_line': line, 'end_line': number('endline') or line,
            'start_column': column, 'end_column': number('endcolumn') or column, 'annotation_level': level,
            'title': properties.get('title') or '', 'message': message}


class Commands:
    """Reads one step's output line by line. `feed` returns the lines to show in the log.

    `mask(value)` and `annotate(annotation)` are called as soon as a command is read, so a mask
    applies from the next line on (RT-MASK-1). Lines after `::stop-commands::<token>` are plain
    text until `::<token>::` (RT-CMD-1). `failed`: a command the runner refuses, which fails the step."""

    def __init__(self, mask, annotate, debug=False, unsecure=False):
        self.mask, self.annotate, self.debug, self.unsecure = mask, annotate, debug, unsecure
        self.outputs, self.state, self.env, self.path = {}, {}, {}, []
        self.failed = False
        self.stop_token = None

    def feed(self, line):
        command = parse_command(line)
        if command is None:
            return [line]
        name, properties, message = command
        if self.stop_token is not None:
            if name == self.stop_token.lower():
                self.stop_token = None
            return [line]
        if name not in COMMANDS:
            return [line]
        if name == 'stop-commands':
            if not message or message.lower() in COMMANDS:  # it could never be ended, or end by accident
                return self.refuse(line, f"Invoked ::stop-commands:: with an invalid token: '{message}'.")
            self.stop_token = message
            if len(message) > 6:  # as the runner: a short token would mask ordinary text
                self.mask(message)
            return [line]
        if name == 'add-mask':
            if message.strip():
                self.mask(message)
                return []
            return self.note('warning', "Can't add secret mask for empty string in ##[add-mask] command.")
        if name == 'group':
            return [f'##[group]{message}']
        if name == 'endgroup':
            return ['##[endgroup]']
        if name == 'debug':
            return [f'##[debug]{message}'] if self.debug else []
        if name in LEVELS:
            return self.note(LEVELS[name], message, properties)
        if name in ('set-env', 'add-path') and not self.unsecure:
            return self.refuse(line, DISABLED.format(command=name))
        if name == 'add-path':
            self.path.append(message)
            return []
        if not properties.get('name'):
            return self.refuse(line, f"Required field 'name' is missing in ##[{name}] command.")
        if name == 'set-env':
            if properties['name'].upper() in REFUSED_ENV:
                return self.note('failure', f"Can't update {properties['name']} environment variable using ::set-env:: command.")
            self.env[properties['name']] = message
            return []
        (self.outputs if name == 'set-output' else self.state)[properties['name']] = message
        return self.note('warning', DEPRECATED.format(command=name))

    def refuse(self, line, reason):
        self.failed = True
        return self.note('failure', f"Unable to process command '{line.strip()}' successfully.") + self.note('failure', reason)

    def note(self, level, message, properties=None):
        self.annotate(annotation(level, message, properties))
        return [f'##[{SHOWN[level]}]{message}']


# ---- the environment every step sees ------------------------------------------------------------

def run_number(run_id):
    """GITHUB_RUN_ID: GitHub's is a number, so this is EasyCI's run id (`20261216-103015-ab12`) as
    one, with 16 digits: far above GitHub's own ids, and exact as a JavaScript number."""
    match = re.fullmatch(r'(\d{8})-(\d{6})-([0-9a-f]+)', run_id)
    return f'{match.group(1)}{match.group(2)}{int(match.group(3), 16) % 100:02d}' if match else run_id


def event_file(tmp, event):
    """Write the synthesized event where GitHub puts it: $RUNNER_TEMP/_github_workflow/event.json."""
    path = pathlib.Path(tmp) / '_github_workflow' / 'event.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(event, indent=2) + '\n', encoding='utf-8', newline='\n')
    return path


def job_context(gh, job, workflow_name, run_id, workspace, event_path):
    """The `github` context's job-level values that are only known once the job runs."""
    return {**gh, 'workspace': workspace, 'event_path': event_path, 'job': job.get('group') or job['id'],
            'workflow': workflow_name, 'workflow_sha': gh['sha'],
            'workflow_ref': f'{gh["repository"]}/{job.get("workflow", "")}@{gh["ref"]}',
            'run_id': run_number(run_id), 'run_attempt': '1',
            'action': '', 'action_path': '', 'action_ref': '', 'action_repository': '', 'action_status': ''}


# Variables EasyCI does not set, because only GitHub knows a true value, are listed with the reason
# in tests/conformance/compare.py (KNOWN_DIFFERENCES).
FROM_CONTEXT = ('sha', 'ref', 'ref_name', 'ref_type', 'head_ref', 'base_ref', 'repository', 'repository_owner',
                'event_name', 'server_url', 'api_url', 'graphql_url', 'workspace', 'event_path', 'job', 'workflow',
                'workflow_ref', 'workflow_sha', 'run_id', 'run_attempt')


def default_env(github, runner, runner_workspace):
    """The GITHUB_* and RUNNER_* variables of a job (RT-ENV-1). GITHUB_ACTIONS is not set: this is
    not GitHub Actions (product specification, section 20.3)."""
    env = {f'GITHUB_{key.upper()}': str(github.get(key) or '') for key in FROM_CONTEXT}
    env.update(RUNNER_OS=runner['os'], RUNNER_ARCH=runner['arch'], RUNNER_TEMP=runner['temp'],
               RUNNER_TOOL_CACHE=runner['tool_cache'], RUNNER_WORKSPACE=runner_workspace)
    return env


def step_env(github):
    """The variables that differ from step to step. GITHUB_ACTION_PATH exists only inside a composite
    action (also for the JavaScript actions it uses); the repository and ref are empty except for
    JavaScript actions from another repository."""
    env = {'GITHUB_ACTION': github.get('action') or '', 'GITHUB_ACTION_REF': github.get('action_ref') or '',
           'GITHUB_ACTION_REPOSITORY': github.get('action_repository') or ''}
    if github.get('action_path'):
        env['GITHUB_ACTION_PATH'] = github['action_path']
    return env


def action_names(steps):
    """GITHUB_ACTION for each step, by position: its id, or `__run`, `__run_2`, ... for `run:` steps
    without one, and likewise `__owner_repo` for actions and `__self` for local ones."""
    names, seen = [], {}
    for step in steps:
        if step.get('id'):
            names.append(str(step['id']))
            continue
        if step.get('index') == 0:  # easyci.yml `setup:` is not one of the workflow's steps
            names.append('__easyci_setup')
            continue
        uses = str(step.get('uses') or '')
        if not uses:
            base = '__run'
        elif uses.startswith(('./', '$/')):
            base = '__self'
        else:
            base = '__' + re.sub(r'[^A-Za-z0-9-]+', '_', '/'.join(uses.partition('@')[0].split('/')[:2]))
        seen[base] = seen.get(base, 0) + 1
        names.append(base if seen[base] == 1 else f'{base}_{seen[base]}')
    return names
