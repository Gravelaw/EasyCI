"""The detached per-run supervisor: queue, snapshot, jobs, heartbeat, stall/timeout/cancel, seal.

It is the only process that writes run.json while the run is live (the reaper writes it only
after this process is gone).
"""
import base64
import json
import os
import pathlib
import posixpath
import shutil
import re
import signal
import sys
import threading
import time
import traceback
import types
import urllib.parse
import xml.sax.saxutils

from easyci import backends, expr, github, launch, snapshot, store, submodules, workflow
from easyci.actions import composite, metadata, node, plan as action_plan, protocol

PATH_SEP = {True: ':', False: os.pathsep}  # wsl: Linux PATH; native: Windows PATH
RESULT = {'passed': 'success', 'skipped': 'skipped', 'cancelled': 'cancelled'}
SECRET_NAME = re.compile(r'TOKEN|SECRET|PASSWORD|KEY', re.I)
TOKEN_PATTERN = re.compile(rb'\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})')


def poll_s():
    return store.setting('EASYCI_POLL_S', 0.5)


def keep_awake(on):
    if os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x1 if on else 0))  # CONTINUOUS|SYSTEM_REQUIRED


def ignore_console_signals():
    for name in ('SIGINT', 'SIGBREAK', 'SIGHUP'):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), signal.SIG_IGN)
            except (OSError, ValueError):
                pass
    if os.name == 'nt':
        import ctypes
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, True)


def encoded_forms(value):
    """A secret as it is, and as GitHub's runner also masks it: escaped for JSON, an expression, a URI
    or XML, and in base64 (whole, or from its second or third byte on)."""
    text = value.decode('utf-8', errors='replace')
    forms = [json.dumps(text)[1:-1], json.dumps(text, ensure_ascii=False)[1:-1], text.replace("'", "''"),
             urllib.parse.quote(text, safe=''), xml.sax.saxutils.escape(text, {'"': '&quot;', "'": '&apos;'})]
    coded = [base64.b64encode(value[shift:]) for shift in range(3) if len(value) > shift + 3]
    return {value, *coded, *(form.encode('utf-8') for form in forms)}


def toolchain_problem(job, tool, probe, where=None):
    """(reason, fix) when the backend lacks the requested toolchain, else None."""
    where = where or job['backend'].replace('wsl:', 'WSL distro ')
    actual = probe.get(tool['tool'])
    if not actual:
        return (f'toolchain_missing:{tool["tool"]}',
                f'Install {tool["tool"]} on {where}, or set toolchains: {{{tool["tool"]}: ignore}} for job {job["id"]} in easyci.yml.')
    if tool['requested'] and not backends.version_matches(tool['requested'], actual):
        have = re.search(r'\d+(?:\.\d+)*', actual).group(0)
        return (f'toolchain_mismatch:{tool["tool"]} {have} != {tool["requested"]}',
                f'{where} has {tool["tool"]} {have} but the workflow asks for {tool["requested"]}. Install '
                f'{tool["tool"]} {tool["requested"]} there, pick another backend, or set toolchains: '
                f'{{{tool["tool"]}: ignore}} for job {job["id"]} in easyci.yml.')
    return None


def inside_workspace(path):
    """True for a relative path that cannot climb out of the workspace (no drive, root or `..`)."""
    norm = str(path).replace('\\', '/')
    if not norm.strip() or norm.startswith('/') or re.match(r'[A-Za-z]:', norm):
        return False
    return '..' not in norm.split('/')


def artifact_patterns(patterns, workspace, temp):
    """(True when they are under RUNNER_TEMP, the patterns relative to their root). Absolute paths may
    name the workspace or RUNNER_TEMP (`${{ runner.temp }}/report`); ValueError for anything else."""
    roots, out = set(), []
    for pattern in patterns:
        text = pattern.strip().replace('\\', '/')
        negate = '!' if text.startswith('!') else ''
        text = text[len(negate):].strip()
        root = 'workspace'
        if text.startswith('/') or re.match(r'[A-Za-z]:', text):
            for root, folder in (('workspace', workspace), ('temp', temp)):
                base = str(folder).replace('\\', '/').rstrip('/')
                same = str.casefold if re.match(r'[A-Za-z]:', base) else str
                if same(text) == same(base) or same(text).startswith(same(base) + '/'):
                    text = text[len(base):].strip('/') or '**'
                    break
            else:
                raise ValueError(f'EasyCI can upload files from the workspace and RUNNER_TEMP only, not {pattern.strip()}')
        roots.add(root)
        out.append(negate + text)
    if len(roots) > 1:
        raise ValueError('EasyCI cannot put files from the workspace and from RUNNER_TEMP into one artifact')
    return roots == {'temp'}, out


class Cancelled(Exception):
    pass


class Supervisor:
    masked = None, []  # (number of secrets, what redact replaces); built when a secret is added

    def __init__(self, rd):
        self.rd = pathlib.Path(rd)
        self.request = store.read_json(self.rd / 'request.json')
        self.plan = store.read_json(self.rd / 'plan.json')
        self.run = store.read_json(self.rd / 'run.json')
        self.run_id = self.run['run_id']
        self.beat = {'phase': 'queued', 'job': None, 'step': None, 'child': None}
        self.stop = threading.Event()
        self.cancel_requested = False
        self.locked = False
        self.backends, self.probes = {}, {}
        self.outputs = {}
        self.annotations = []
        self.secrets = [os.environ[n].encode() for n in ('GH_TOKEN', 'GITHUB_TOKEN') if os.environ.get(n)]
        self.last_save = 0
        # The plan was checked with the project's github_token setting; evaluate it the same way.
        expr.allow_github_token(self.plan.get('github_token', 'unsupported') != 'unsupported')

    # ---- bookkeeping -----------------------------------------------------------------------
    def github(self):
        """The github context for expressions. github.token is never in the plan (it is sealed
        evidence); with github_token: env it is the host's GITHUB_TOKEN, masked in logs like other
        secrets (see self.secrets), and with none it stays empty."""
        gh = dict(self.plan['github'])
        if self.plan.get('github_token') == 'env':
            gh['token'] = os.environ.get('GITHUB_TOKEN', '')
        return gh

    def save(self):
        self.last_save = time.time()
        store.write_json(self.rd / 'run.json', self.run)

    def write_beat(self):
        store.write_json(self.rd / 'heartbeat.json', {'at': store.iso(), 'pid': os.getpid(), **self.beat})

    def heartbeat_loop(self):
        while not self.stop.wait(store.heartbeat_s()):
            try:
                self.write_beat()
            except OSError as error:
                self.log(f'{self.run_id}: heartbeat write failed: {error}')

    def job_rec(self, jid):
        return next(j for j in self.run['jobs'] if j['name'] == jid)

    def set_state(self, state):
        self.run['state'] = state
        self.beat['phase'] = state
        if state == 'preparing':
            self.run['started_at'] = store.iso()
        self.save()
        self.write_beat()

    def cancelled(self):
        if not self.cancel_requested and (self.rd / 'cancel').exists():
            self.cancel_requested = True
        return self.cancel_requested

    def report(self):
        try:
            github.sync(self.rd, self.run)
        except Exception as error:  # noqa: BLE001 - reporting never fails a run
            self.log(f'{self.run_id}: reporting error {error}')
        self.save()

    def mask(self, text):
        return self.redact(str(text).encode('utf-8')).decode('utf-8', errors='replace')

    def log(self, text):
        store.log(self.mask(text))

    def redact(self, data):
        # Whole values first, then (like GitHub) each line of a multiline secret such as a private
        # key, because the log is redacted line by line and no single line holds the whole value.
        (known, values), count = self.masked, len(self.secrets)
        if known != count:  # secrets are only ever added, also while this runs on another thread
            secrets = [v for v in self.secrets[:count] if v]
            parts = {line.strip() for v in secrets if b'\n' in v for line in v.splitlines() if len(line.strip()) >= 4}
            parts.update(form for v in secrets for form in encoded_forms(v))
            values = sorted(parts, key=len, reverse=True)
            self.masked = count, values
        for value in values:
            data = data.replace(value, b'***')
        return TOKEN_PATTERN.sub(b'***', data)

    # ---- lifecycle -------------------------------------------------------------------------
    def execute(self):
        (self.rd / 'supervisor.pid').write_text(str(os.getpid()), encoding='ascii')
        self.run['supervisor_pid'] = os.getpid()
        for _ in range(50):  # the CLI writes launch.json right after spawning us
            info = store.read_json(self.rd / 'launch.json')
            if info:
                self.run['launch'] = info.get('launch')
                break
            time.sleep(0.1)
        self.save()
        self.write_beat()
        self.hb_thread = threading.Thread(target=self.heartbeat_loop, daemon=True)
        self.hb_thread.start()
        if not self.wait_queue():
            return self.finalize()
        self.set_state('preparing')
        keep_awake(True)
        self.report()
        try:
            self.prepare()
        except Cancelled:
            return self.finalize()
        self.set_state('running')
        for job in self.plan['jobs']:
            self.run_job(job)
        self.finalize()

    def wait_queue(self):
        no_queue = self.request['options'].get('no_queue')
        while True:
            if self.cancelled():
                return False
            store.reap(exclude=self.run_id)
            mine = [t for t in store.tickets() if store.ticket_run(t) == self.run_id]
            if not mine:
                store.add_ticket(self.run_id)
                continue
            first = store.tickets()[0]
            if store.ticket_run(first) == self.run_id and store.try_lock(self.run_id, os.getpid()):
                self.locked = True
                store.remove_ticket(self.run_id)
                self.run.pop('queued_behind', None)
                return True
            if no_queue:
                self.run['reason'] = 'busy'
                self.cancel_requested = True
                return False
            owner = (store.lock_owner() or {}).get('run_id') or store.ticket_run(first)
            if self.run.get('queued_behind') != owner:
                self.run['queued_behind'] = owner
                self.save()
            time.sleep(poll_s())

    def backend(self, backend_id):
        if backend_id not in self.backends:
            self.backends[backend_id] = backends.get(backend_id)
        return self.backends[backend_id]

    def wait_external(self):
        """Wait while a runner started outside EasyCI is busy on this repository (busy_paths).

        A matching file is busy if it is JSON with `status: running` and something in its folder
        changed within busy_stale_minutes; old 'running' summaries left by a crash do not block.
        """
        busy = self.plan.get('busy') or {}
        if not busy.get('paths'):
            return
        deadline = time.time() + float(busy.get('wait_minutes', 120)) * 60
        while True:
            found = store.busy_file(self.request['repo'], busy['paths'], float(busy.get('stale_minutes', 15)) * 60)
            if not found:
                if self.run.pop('waiting_for', None):
                    self.save()
                return
            if self.run.get('waiting_for') != found:
                self.run['waiting_for'] = found
                self.log(f'{self.run_id}: waiting for another runner ({found})')
                self.save()
            if self.cancelled():
                raise Cancelled
            if time.time() > deadline:
                self.run['reason'] = 'busy_timeout'
                self.cancel_requested = True
                raise Cancelled
            time.sleep(max(poll_s(), min(30.0, store.setting('EASYCI_BUSY_POLL_S', 30.0))))

    def prepare(self):
        self.wait_external()
        repo, commit, base = self.request['repo'], self.run['commit'], self.run['base']
        self.beat['step'] = 'snapshot'
        try:
            self.run['tree'] = snapshot.make_bundle(repo, commit, base, self.rd / 'source.bundle')
            self.run['bundle_sha256'] = store.digest(self.rd / 'source.bundle')
            if self.plan.get('data'):
                self.run['data'] = store.data_hashes(repo, self.plan['data'], self.run['commit'])
        except (snapshot.GitError, OSError) as error:
            self.fail_all('failed', f'snapshot_failed:{error}')
            raise Cancelled from None
        links = snapshot.links_in_tree(repo, commit)
        if links:
            self.fail_all('unsupported', f'unsupported_tree:symlink {links[0]}')
            raise Cancelled
        self.prepare_submodules()
        tools = {}
        for job in self.plan['jobs']:
            if job['skip'] or job['unsupported']:
                continue
            need = tools.setdefault(job['backend'], {'git'})
            need.update(t['tool'] for t in job['toolchains'])
            if self.plan.get('gpu') == 'required':
                need.add('nvidia-smi')
        self.run.setdefault('toolchains', {})
        self.run.setdefault('platforms', {})
        for backend_id, need in tools.items():
            if self.cancelled():
                raise Cancelled
            try:
                backend = self.backend(backend_id)
                self.probes[backend_id] = backend.probe(sorted(need))
                self.run['platforms'][backend_id] = backend.label()
            except Exception as error:  # noqa: BLE001 - recorded per job
                self.probes[backend_id] = {'error': str(error)}
            self.run['toolchains'][backend_id] = self.probes[backend_id]
        self.save()

    def prepare_submodules(self):
        """Fetch what the planned checkouts ask for before any job starts. A failure is only raised by
        the checkout step that needs them, so other jobs still run."""
        for job in self.plan['jobs']:
            if job['skip'] or job['unsupported']:
                continue
            for step in [job.get('checkout') or {}, *action_plan.nested(job['steps'])]:
                if step.get('submodules'):
                    try:
                        self.submodules(step)
                    except submodules.SubmoduleError as error:
                        self.log(f'{self.run_id}: {error}')

    def submodules(self, step):
        """The submodules a checkout step asks for (submodules.gather), fetched once per run."""
        key = step['submodules'] == 'recursive', int(step.get('fetch_depth', 1))
        known = self.__dict__.setdefault('_submodules', {})
        if key not in known:
            def stop():
                if self.cancelled():
                    raise Cancelled
            self.beat['step'] = 'submodules'
            try:
                known[key] = submodules.gather(self.request['repo'], self.run['commit'], *key, stop)
            except submodules.SubmoduleError as error:
                known[key] = error
            else:
                records = self.run.setdefault('submodules', [])
                for path, module in submodules.flat(known[key]):
                    record = {'path': path, **{k: module[k] for k in ('url', 'commit', 'sha256', 'fetch_depth')}}
                    if record not in records:
                        records.append(record)
                self.save()
        if isinstance(known[key], Exception):
            raise known[key]
        return known[key]

    def place_submodules(self, step, backend, target, is_linux):
        """Put the submodules a checkout asks for into the clone at `target`."""
        repo, commit = self.request['repo'], self.run['commit']
        if getattr(self, '_has_submodules', None) is None:
            self._has_submodules = bool(submodules.listed(repo, commit))
        if self._has_submodules:  # so that `git submodule update` in a `run:` step finds relative URLs
            backend.set_origin(target, submodules.base_url(repo))
        if not step.get('submodules'):
            return
        modules = self.submodules(step)
        backend.checkout_submodules(target, modules)
        for place, module in submodules.flat(modules):
            self.marker(f'submodule {place} at {module["commit"]} ({module["url"]})')
            if module['symlinks'] and not is_linux:
                self.marker(f'submodule {place} has {module["symlinks"]} symbolic link(s), which are text files here')

    def fail_all(self, state, reason):
        for job in self.run['jobs']:
            if job['state'] == 'pending':
                job['state'], job['reason'] = state, reason
        self.run['reason'] = reason

    # ---- jobs ------------------------------------------------------------------------------
    def end_job(self, jr, state, reason=None, fix=None):
        if reason:  # its detail may hold a value a step masked; the part before `:` is EasyCI's own word
            kind, colon, detail = reason.partition(':')
            reason = kind + colon + self.mask(detail)
        jr.update(state=state, reason=reason, finished_at=store.iso(), stalled=False)
        if fix:
            jr['fix'] = self.mask(fix)
        if jr.get('started_at'):
            jr['elapsed_s'] = int(time.time() - store.parse_iso(jr['started_at']))
        self.run['stalled'] = False
        self.beat.update(job=None, step=None, child=None)
        self.save()
        self.report()

    def check_job(self, job, jr, needs):
        """(state, reason, fix) if the job cannot run, else None."""
        if job['skip']:
            return 'skipped', 'skipped_by_config', None
        if job['unsupported']:
            return 'unsupported', job['unsupported'][0], 'Change the workflow or add an override in easyci.yml.'
        if self.plan.get('github_token') == 'env' and job.get('uses_github_token') and not os.environ.get('GITHUB_TOKEN'):
            # Checked here, before any condition reads it: `easyci run` checks too, but a run started
            # through Task Scheduler gets only EASYCI_* settings, never secrets (launch.write_launch_env).
            return ('unsupported', 'missing_env:GITHUB_TOKEN',
                    'github_token: env needs GITHUB_TOKEN in the environment that runs the job.')
        # As on GitHub: success() needs every dependency to have succeeded, failure() needs one to have
        # failed. A skipped or cancelled dependency makes both false, so an `if: failure()` rollback
        # does not run just because an optional upstream job was disabled.
        results = [n['result'] for n in needs.values()]
        status = ('success' if all(r == 'success' for r in results)
                  else 'failure' if any(r == 'failure' for r in results) else 'skipped')
        if job['when'] != 'always':
            ctx = {'github': self.github(), 'needs': needs, 'status': status, 'env': job['env'],
                   'matrix': job.get('matrix') or {}, 'strategy': job.get('strategy') or {},
                   'runner': {'os': 'Windows' if job['backend'] == 'native' else 'Linux'}}
            if not expr.condition(job['if'], ctx):
                return 'skipped', 'condition_false' if job['if'] else 'dependency_not_passed', None
        probe = self.probes.get(job['backend'], {})
        if 'error' in probe:
            return 'failed', f'backend_unavailable:{probe["error"][:120]}', 'Run easyci doctor.'
        missing = [n for n in job['required_env'] if n not in os.environ]
        if missing:
            return 'unsupported', f'missing_env:{missing[0]}', f'Set {missing[0]} before running easyci run.'
        for tool in job['toolchains']:
            if tool.get('if') not in (None, '') or job.get('container'):
                continue  # checked when the step runs: conditional ones only if enabled, container jobs in the image
            problem = toolchain_problem(job, tool, probe)
            if problem:
                return ('unsupported', *problem)
        if any(step['kind'] == 'javascript' for step in action_plan.nested(job['steps'])) and not self.node(job['backend']):
            return ('unsupported', f'action_node_missing:{job["backend"]}',
                    f'Run: easyci setup --node --backend {job["backend"]}   (downloads Node.js {node.MAJOR} from nodejs.org)')
        if self.plan.get('gpu') == 'required' and not probe.get('nvidia-smi'):
            return 'unsupported', 'gpu_missing', f'nvidia-smi was not found on {job["backend"]}; install the GPU driver.'
        return None

    def node(self, backend_id):
        """The Node that runs JavaScript actions in a backend (looked for once per run), or None."""
        known = self.__dict__.setdefault('_nodes', {})
        if backend_id not in known:
            known[backend_id] = node.executable(backend_id)
        return known[backend_id]

    def run_job(self, job):
        jid, jr = job['id'], self.job_rec(job['id'])
        needs = {}
        for n in job['needs']:  # a matrix job's dependents see all its combinations as one result
            group = workflow.members(self.plan['jobs'], n)
            outputs = {}
            for member in group:
                outputs.update(self.outputs.get(member['id'], {}))
            needs[n] = {'result': workflow.group_result([RESULT.get(self.job_rec(m['id'])['state'], 'failure')
                                                         for m in group]), 'outputs': outputs}
        if job.get('strategy', {}).get('fail-fast') and any(
                self.job_rec(m['id'])['state'] in ('failed', 'timed_out', 'interrupted')
                for m in workflow.members(self.plan['jobs'], job.get('group', job['id'])) if m['id'] != job['id']):
            return self.end_job(jr, 'cancelled', 'fail_fast')
        if self.cancelled():
            return self.end_job(jr, 'cancelled', 'cancelled')
        verdict = self.check_job(job, jr, needs)
        if verdict:
            return self.end_job(jr, *verdict)
        backend = self.backend(job['backend'])
        job_dir = self.rd / 'jobs' / jid
        (job_dir / 'tmp').mkdir(parents=True, exist_ok=True)
        jr.update(state='running', started_at=store.iso(), steps_done=0, stalled=False)
        self.beat.update(job=jid, step=None)
        self.save()
        self.report()
        self.log_handle = open(job_dir / 'log.txt', 'ab')
        steps_record, outcome = [], None
        self.kill_reason = self.step_env = None
        self.pending_caches = []
        self.last_output = time.time()
        deadline = time.time() + float(job['timeout_minutes']) * 60
        ws = backend.workspace(self.rd, self.run_id, jid)
        try:
            self.marker(f'job {jid} on {job["backend"]} ({self.run.get("platforms", {}).get(job["backend"], "")})')
            self.service_env = {}
            self.job_services = {}
            if job.get('container') or job.get('gh_services'):
                self.marker('starting containers: ' + ', '.join(
                    ([f'job container {job["container"]["image"]}'] if job.get('container') else []) +
                    [f'{sid} ({spec["image"]})' for sid, spec in job.get('gh_services', {}).items()]))
                self.job_services = backend.start_job(self.run_id, jid, ws, job_dir, job.get('container'),
                                                      job.get('gh_services'))
            if job.get('services'):
                self.service_env = backend.start_services(job['services'], self.run_id, jid)
                # The generated password is masked everywhere, including inside DATABASE_URL.
                self.secrets.append(self.service_env.get('PGPASSWORD', '').encode())
                self.marker(f'services ready: {", ".join(job["services"])} '
                            f'(DATABASE_URL on port {self.service_env.get("PGPORT")})')
            if job['command']:
                self.marker('cloning the run commit into a clean workspace')
                backend.checkout(ws, self.rd / 'source.bundle', self.run['commit'], self.run['tree'], self.origin_refs())
                self.place_submodules(job.get('checkout') or {}, backend, ws, backends.is_linux(job['backend']))
            else:
                backend.mkdirs(ws)
            outcome = self.run_steps(job, jr, backend, ws, job_dir, needs, deadline, steps_record)
        except submodules.SubmoduleError as error:  # for a job with its own `command:`
            self.marker(str(error))
            outcome = 'failed', error.reason
        except Cancelled:
            outcome = 'cancelled', 'cancelled'
        except Exception as error:  # noqa: BLE001 - becomes a job failure with a reason
            self.log(f'{self.run_id}: job {jid} error {traceback.format_exc()}')
            self.marker(f'EasyCI error: {error}')
            outcome = outcome or ('failed', f'internal_error:{self.mask(error)[:120]}')
        finally:
            # Hooks run while the job's container, services and workspace still exist; then everything
            # the job (and its hooks) left running is stopped.
            try:
                if self.kill_reason and job.get('on_kill') and self.step_env is not None:
                    self.run_on_kill(job, jr, backend, ws, job_dir)
                if job.get('cleanup') and self.step_env is not None:
                    self.run_hook(jr, backend, ws, job_dir, 'cleanup', job['cleanup'], job.get('cleanup_minutes') or 10,
                                  {'EASYCI_JOB_STATE': outcome[0] if outcome else 'failed'})
            except Exception as error:  # noqa: BLE001 - a hook never stops teardown
                self.marker(f'hook error: {error}')
            backend.end_job()
            if job.get('services'):
                try:
                    backend.stop_services(self.run_id, jid)
                    self.marker('services stopped')
                except Exception as error:  # noqa: BLE001 - recorded; cleanup also runs at the end of the run
                    self.marker(f'services stop error: {error}')
        if outcome and outcome[0] == 'passed':
            for store_, cache_ws, paths, key in self.pending_caches:  # actions/cache saves after a passing job
                try:
                    saved = store_.save(cache_ws, paths, key)
                    self.marker(f'cache {"saved" if saved else "not saved (key exists or nothing to store)"}: {key}')
                except Exception as error:  # noqa: BLE001 - a cache failure never fails the job
                    self.marker(f'cache save failed: {error}')
        try:
            if job['evidence']:
                copied = backend.collect(ws, job['evidence'], job_dir / 'artifacts' / 'evidence', layout='workspace')
                self.marker(f'evidence: copied {len(copied)} file(s)')
            metrics = backend.metrics(ws) if backend.exists(ws) else None
            if metrics is not None:
                store.write_json(job_dir / 'metrics.json', metrics)
                jr['metrics'] = metrics
        except Exception as error:  # noqa: BLE001
            self.marker(f'evidence collection error: {error}')
        self.log_handle.close()
        state, reason = outcome
        jr['steps'] = [{k: s.get(k) for k in ('index', 'name', 'outcome', 'exit_code', 'elapsed_s')} for s in steps_record]
        self.end_job(jr, state, reason)
        store.write_json(job_dir / 'job.json', {**jr, 'name': jid, 'steps': steps_record})  # the full step records

    def run_on_kill(self, job, jr, backend, ws, job_dir):
        """After EasyCI stopped a step (cancel, timeout, stall kill), run the job's on_kill command in the
        same workspace and environment, so a delegated runner can release what it set up outside
        EasyCI's process tree (for JuliaFlow: the WSL job's PostgreSQL cluster and swap file). It runs
        before evidence is collected and the workspace is removed, is not itself cancellable, has its
        own time limit, and never changes the job's state."""
        reason = self.kill_reason
        self.marker(f'running on_kill cleanup (job stopped: {reason})')
        self.run_hook(jr, backend, ws, job_dir, 'on_kill', job['on_kill'], job.get('on_kill_minutes') or 10,
                      {'EASYCI_KILL_REASON': reason}, {'reason': reason})

    def run_hook(self, jr, backend, ws, job_dir, name, script, limit_min, extra_env, record=None):
        """Run an easyci.yml hook (on_kill, cleanup) in the job's workspace and environment. It is not
        cancellable, has its own time limit, and never changes the job's state; its exit code is
        recorded on the job."""
        limit_min = float(limit_min)
        if name != 'on_kill':
            self.marker(f'running {name}')
        env = {**self.step_env, **extra_env}
        started, timed_out, code = time.time(), False, None
        try:
            proc = backend.start('bash', script, env, ws, job_dir, name)
            thread = self.stream(proc)
            while proc.popen.poll() is None and time.time() < started + limit_min * 60:
                time.sleep(poll_s())
            if proc.popen.poll() is None:
                timed_out = True
                self.marker(f'{name} exceeded {limit_min:g} minutes; stopping it')
                backend.kill(proc)
                try:
                    proc.popen.wait(timeout=30)
                except Exception:  # noqa: BLE001
                    pass
            thread.join(timeout=10)
            code = proc.popen.returncode
        except Exception as error:  # noqa: BLE001 - reported, never fatal
            self.marker(f'{name} error: {error}')
        elapsed = round(time.time() - started, 1)
        self.scrub_scripts(job_dir)
        jr[name] = {**(record or {}), 'exit_code': code, 'timed_out': timed_out, 'elapsed_s': elapsed}
        exit_text = '' if code is None else f' (exit {code})'
        self.marker(f'{name} {"passed" if code == 0 else "failed"}{exit_text} after {elapsed}s')
        self.save()

    def marker(self, text):
        self.log_handle.write(self.redact(f'##[easyci] {text}\n'.encode('utf-8')))
        self.log_handle.flush()
        self.last_output = time.time()

    def run_steps(self, job, jr, backend, ws, job_dir, needs, deadline, record):
        is_linux = backends.is_linux(job['backend'])  # wsl: and podman: steps run on Linux
        join = posixpath.join if is_linux else os.path.join
        tmp = job_dir / 'tmp'
        runner = {'os': 'Linux' if is_linux else 'Windows', 'arch': 'X64', 'temp': backend.to_backend_path(tmp),
                  'tool_cache': backend.tool_cache()}
        workflow_name = next((w['name'] for w in self.plan['workflows'] if w['file'] == job.get('workflow')), '')
        gh = self.github()
        event = backend.to_backend_path(protocol.event_file(tmp, gh.get('event') or {}))
        gh = protocol.job_context(gh, job, workflow_name, self.run_id, ws, event)
        base_env = {'CI': 'true', 'EASYCI': '1', 'EASYCI_RUN_ID': self.run_id, 'EASYCI_JOB': job['id'], 'EASYCI_SHA': self.run['commit'],
                    'EASYCI_BASE': self.run['base'], 'EASYCI_EVENT': self.run['event'],
                    'EASYCI_PROFILE': self.run.get('profile') or '',
                    **protocol.default_env(gh, runner, (posixpath if is_linux else os.path).dirname(ws))}
        for name in job['required_env']:
            base_env[name] = os.environ[name]
            if SECRET_NAME.search(name) and os.environ[name]:
                self.secrets.append(os.environ[name].encode())
        # required_env values are the lowest layer of the `env` context, so `if:`, names and `with:`
        # see what run-script interpolation sees; workflow/job env and exported values win.
        passed = {name: base_env[name] for name in job['required_env']}
        passed.update(getattr(self, 'service_env', {}) or {})  # DATABASE_URL, PG* from services
        base_env.update(getattr(self, 'service_env', {}) or {})
        ctx = {'github': gh, 'needs': needs, 'runner': runner,
               'steps': {}, 'env': dict(passed), 'matrix': job.get('matrix') or {}, 'strategy': job.get('strategy') or {},
               'job': {'status': 'success', 'services': getattr(self, 'job_services', {}) or {}}, '__hash_files__': lambda patterns: backend.hash_files(ws, patterns)}
        job_env = dict(passed)
        for layer in job.get('env_layers') or [job['env']]:  # workflow env first, then job env
            job_env.update(expr.interpolate(layer, {**ctx, 'env': dict(job_env)}))
        jr['steps_total'] = len(job['steps'])
        # What the job's steps share. `extra_env` and `extra_path` hold what they exported through
        # $GITHUB_ENV and $GITHUB_PATH, also from inside composite actions.
        jc = types.SimpleNamespace(job=job, jr=jr, backend=backend, ws=ws, job_dir=job_dir, tmp=tmp, join=join,
                                   is_linux=is_linux, deadline=deadline, base_env=base_env, job_env=job_env,
                                   extra_env={}, extra_path=[], placed=set(), checkouts=[], job_status='success',
                                   # actions: what later phases need of earlier ones, by step index
                                   loaded={}, inner={}, state={}, posts=[], with_post=set(), old_node=[])
        frame = types.SimpleNamespace(ctx=ctx, steps=job['steps'], record=record, depth=0, over={}, status='success',
                                      failed=None, deadline=None, allowed=False)
        self.annotations = []
        try:
            ended = self.run_phases(jc, frame)
            if jc.old_node:
                self.annotate('warning', metadata.NODE_FORCED_WARNING.format(actions=', '.join(dict.fromkeys(jc.old_node))))
        finally:
            if self.annotations:
                store.write_json(job_dir / 'annotations.json', [
                    {k: self.mask(v) if isinstance(v, str) else v for k, v in a.items()} for a in self.annotations])
        if ended:
            return ended
        status = frame.status
        # Include the last step's exports and its result: a failing final step makes job.status failure.
        ctx = {**ctx, 'status': status, 'env': {**job_env, **jc.extra_env}, 'job': {**ctx['job'], 'status': status}}
        self.outputs[job['id']] = {k: expr.to_str(expr.interpolate(v, ctx)) for k, v in job['outputs'].items()}
        jr['outputs'] = {k: self.redact(v.encode('utf-8')).decode('utf-8', errors='replace')
                         for k, v in self.outputs[job['id']].items()}
        return ('passed', None) if status == 'success' else ('failed', 'step_failed')

    def environment(self, jc, over=None):
        """The process environment of the job's steps as it is now (`over`: the `env:` of the composite
        action's own step, which the action's steps inherit)."""
        path = {'EASYCI_PATH_PREPEND': PATH_SEP[jc.is_linux].join(jc.extra_path)} if jc.extra_path else {}
        return {**jc.base_env, **jc.job_env, **jc.extra_env, **(over or {}), **path}

    def run_phases(self, jc, frame):
        """A job's steps with the `pre` phases of its actions before them and the `post` phases after
        (RT-NODE-3). Returns (state, reason) when the job must end early, else None; then, as for steps
        with `if: always()`, no `post` runs."""
        own = [step for step in frame.steps if step['index'] == 0]  # `setup:` of easyci.yml: part of the machine
        ended = self.run_sequence(jc, frame, own) if own else None
        for step in frame.steps:
            ended = ended or self.run_pre(jc, frame, frame, step)
        ended = ended or self.run_sequence(jc, frame, [step for step in frame.steps if step['index'] != 0])
        while jc.posts and not ended:
            ended = self.run_post(jc, frame, *jc.posts.pop())
        return ended

    def run_pre(self, jc, top, frame, step):
        """Run a step's `pre`, whatever its `if:` says, as GitHub does. For a composite action: those of the
        actions inside it, in order."""
        if step['kind'] not in ('composite', 'javascript') or not action_plan.has_phase(step, 'pre'):
            return None
        if step['kind'] == 'javascript':
            return self.run_phase(jc, top, frame, step, 'pre')
        self.note_post(jc, frame, step)
        self.refresh(jc, top, frame, step)
        try:
            folder, planned = self.load_action(jc, frame, step, {})
        except composite.ActionError as error:
            return self.phase_error(top, step, error)
        inner = self.inner_frame(jc, frame, step, folder, planned)
        for nested in inner.steps:
            ended = self.run_pre(jc, top, inner, nested)
            if ended:
                return ended
        return None

    def note_post(self, jc, frame, step):
        """Remember, the first time a phase of a step really starts, that it may have a `post`: they run in
        the opposite order. One inside a composite action runs in that action's turn."""
        if step['index'] not in jc.with_post:
            jc.with_post.add(step['index'])
            if frame.depth == 0:
                jc.posts.append((frame, step))

    def run_post(self, jc, top, frame, step):
        folder, planned = jc.loaded.get(step['index'], (None, None))
        if planned is None:  # its `pre` or `main` never got as far as having the action
            return None
        if planned['kind'] == 'javascript':
            return self.run_phase(jc, top, frame, step, 'post') if 'post' in planned['runs'] else None
        # Inputs and `env:` may read what has changed since, such as job.status; the action's own `steps` stay.
        self.refresh(jc, top, frame, step)
        before, inner = jc.inner.get(step['index']), self.inner_frame(jc, frame, step, folder, planned)
        if before:
            inner.ctx['steps'] = before.ctx['steps']
        for nested in reversed(inner.steps):
            ended = self.run_post(jc, top, inner, nested) if nested['index'] in jc.with_post else None
            if ended:
                return ended
        return None

    def refresh(self, jc, top, frame, step):
        """Bring a frame's contexts up to date for a `pre` or `post` of one of its steps."""
        jc.job_status = top.status
        names = dict(zip((str(s['index']) for s in top.steps), protocol.action_names(top.steps)))
        frame.ctx.update(status=top.status, env={**jc.job_env, **jc.extra_env, **frame.over},
                         job={**frame.ctx['job'], 'status': top.status},
                         github={**frame.ctx['github'], 'action': names[str(step['index']).partition('.')[0]]})

    def phase_error(self, top, step, error):
        for message in error.messages:
            self.annotate('failure', message)
        if error.terminal:
            return 'failed', error.terminal
        top.status = 'failure'
        top.failed = top.failed or {'index': step['index'], 'name': step['name'], 'exit_code': None}
        return None

    def run_phase(self, jc, top, frame, step, phase):
        """Run the `pre` or `post` of one JavaScript action; a failure fails the job."""
        index, jr = f'{phase}-{step["index"]}', jc.jr
        if self.cancelled():
            return 'cancelled', 'cancelled'
        self.refresh(jc, top, frame, step)
        ctx = frame.ctx
        try:
            folder, planned = jc.loaded.get(step['index']) or self.load_action(jc, frame, step, {})
        except composite.ActionError as error:
            return self.phase_error(top, step, error)
        jc.loaded[step['index']] = folder, planned
        rec = {'index': index, 'name': self.mask(f'{phase.title()} {expr.to_str(expr.interpolate(step["name"], ctx))}'),
               'kind': 'javascript', 'started_at': store.iso()}
        top.record.append(rec)
        # Unlike a step's `if:`, these have no success() of their own; the default is always(). Like it,
        # they see the step's own `env:`.
        cond_ctx = {**ctx, 'env': {**ctx['env'], **expr.interpolate(step.get('env') or {}, ctx)}}
        if not expr.truthy(expr.evaluate(expr.parse_condition(planned['runs'].get(f'{phase}-if', 'always()')), cond_ctx)):
            rec['outcome'] = rec['conclusion'] = 'skipped'
            return None
        self.note_post(jc, frame, step)
        jr.update(current_step_name=rec['name'])
        self.save()
        self.marker(f'step {index}: {rec["name"]}')
        started = time.time()
        ok, result = self.javascript(jc, frame, step, folder, planned, phase)
        rec.update(outcome='success' if ok else result.get('outcome', 'failure'), exit_code=result.get('exit_code'),
                   finished_at=store.iso(), elapsed_s=round(time.time() - started, 1))
        self.marker(f'step {index} {rec["outcome"]}'
                    f'{"" if rec["exit_code"] is None else f" (exit {rec["exit_code"]})"} after {rec["elapsed_s"]}s')
        jc.extra_env.update(result.get('env', {}))
        jc.extra_path[:0] = list(reversed(result.get('path', [])))
        self.step_env = self.environment(jc)
        ends = result.get('terminal') or result.get('outcome') in ('timed_out', 'cancelled', 'stalled')
        allowed = not ends and (step.get('continue_on_error') or frame.allowed)
        rec['conclusion'] = 'success' if ok or allowed else rec['outcome']
        if ok or allowed:
            return None
        top.status = 'failure'
        top.failed = top.failed or {'index': index, 'name': rec['name'], 'exit_code': rec['exit_code']}
        jr['failed_step'] = {k: v for k, v in top.failed.items() if k != 'exit_code'}
        if result.get('terminal'):
            return 'failed', result['terminal']
        return {'timed_out': ('timed_out', 'timeout'), 'cancelled': ('cancelled', 'cancelled'),
                'stalled': ('failed', 'stalled')}.get(result.get('outcome'))

    def run_sequence(self, jc, frame, steps=None):
        """Run a job's steps (or `steps`, a part of them), or the steps of one composite action (frame.depth > 0). frame.status and
        frame.failed tell how it went; returns (state, reason) when the whole job must end, else None."""
        jr, ctx, top = jc.jr, frame.ctx, frame.depth == 0
        names = {step['index']: name for step, name in zip(frame.steps, protocol.action_names(frame.steps))}
        for step in frame.steps if steps is None else steps:
            index, action_name = step['index'], names[step['index']]
            rec = {'index': index, 'name': step['name'], 'kind': step['kind'], 'started_at': store.iso()}
            frame.record.append(rec)
            if top:
                jc.job_status = frame.status
                ctx['github'] = {**ctx['github'], 'action': action_name}
            else:  # GITHUB_ACTION stays the calling step's; success() and failure() look at the action's steps
                ctx['github'] = {**ctx['github'], 'action_status': frame.status}
            ctx.update(status=frame.status, env={**jc.job_env, **jc.extra_env, **frame.over},
                       job={'status': jc.job_status, 'services': getattr(self, 'job_services', {}) or {}})  # job_env holds `passed`
            if self.cancelled():
                rec['outcome'] = 'cancelled'
                return 'cancelled', 'cancelled'
            # The step's own `env:` is visible to its `if:` (requested by the maintainer on PR #1).
            step_env = expr.interpolate(step.get('env') or {}, ctx)
            cond_ctx = {**ctx, 'env': {**ctx['env'], **step_env}} if step_env else ctx
            if step['kind'] == 'skipped' or not expr.condition(step.get('if'), cond_ctx):
                rec['outcome'] = rec['conclusion'] = 'skipped'
                if step.get('id'):
                    ctx['steps'][step['id']] = {'outputs': {}, 'outcome': 'skipped', 'conclusion': 'skipped'}
                if top:
                    jr['steps_done'] = index
                continue
            name = self.mask(expr.to_str(expr.interpolate(step['name'], ctx)))
            rec['name'] = name
            if top:
                self.beat.update(step=index)
                jr.update(current_step=index, current_step_name=name)
                self.save()
            self.marker(f'step {index}/{len(frame.steps)}: {name}' if top else f'step {index}: {name}')
            started = time.time()
            ok, result = self.run_step(jc, frame, step, rec)
            rec.update(outcome='success' if ok else result.get('outcome', 'failure'), exit_code=result.get('exit_code'),
                       finished_at=store.iso(), elapsed_s=round(time.time() - started, 1))
            code = '' if rec['exit_code'] is None else f' (exit {rec["exit_code"]})'
            self.marker(f'step {index} {rec["outcome"]}{code} after {rec["elapsed_s"]}s')
            # `terminal`: EasyCI cannot run the step, which continue-on-error must not turn into a success.
            ends = result.get('terminal') or result.get('outcome') in ('timed_out', 'cancelled', 'stalled')
            # conclusion is the outcome after continue-on-error: a failed step allowed to fail is a success.
            rec['conclusion'] = 'success' if not ok and step.get('continue_on_error') and not ends else rec['outcome']
            if step.get('id'):  # as on GitHub, a step without an id is not in `steps`
                ctx['steps'][step['id']] = {'outputs': result.get('outputs', {}), 'outcome': rec['outcome'],
                                            'conclusion': rec['conclusion']}
            jc.extra_env.update(result.get('env', {}))
            jc.extra_path[:0] = list(reversed(result.get('path', [])))  # later additions come first, as on GitHub
            # Hooks (cleanup, on_kill) see the job's environment including this step's exports.
            self.step_env = self.environment(jc)
            if top:
                jr['steps_done'] = index
            failed = {'index': index, 'name': name, 'exit_code': rec['exit_code']}
            if result.get('inner'):  # the step inside the composite action that failed
                failed['inner'] = result['inner']
            if ends:
                frame.failed = failed
                if top:
                    jr['failed_step'] = {k: v for k, v in failed.items() if k != 'exit_code'}
                if result.get('terminal'):
                    return 'failed', result['terminal']
                return {'timed_out': ('timed_out', 'timeout'), 'cancelled': ('cancelled', 'cancelled'),
                        'stalled': ('failed', 'stalled')}[result['outcome']]
            if not ok and not step.get('continue_on_error'):
                frame.status = 'failure'
                frame.failed = frame.failed or failed
                if top:
                    jr['failed_step'] = frame.failed
            if frame.deadline and time.time() > frame.deadline:  # the calling step's timeout-minutes
                frame.status, frame.failed = 'failure', frame.failed or failed
                return None
        return None

    def annotate(self, level, message):
        """An annotation EasyCI itself makes, and its line in the log."""
        self.annotations.append(protocol.annotation(level, message))
        self.log_handle.write(self.redact(f'##[{protocol.SHOWN[level]}]{message}\n'.encode('utf-8')))
        self.log_handle.flush()

    def add_mask(self, value):
        data = value.encode('utf-8')
        if data not in self.secrets:
            self.secrets.append(data)

    def commands(self, env=None):
        """A reader for the workflow commands (`::name::`) in one process's output."""
        def on(name):
            return str((env or {}).get(name, '')).lower() == 'true'
        return protocol.Commands(self.add_mask, lambda item: self.annotations.append(item),
                                 debug=on('ACTIONS_STEP_DEBUG'), unsecure=on('ACTIONS_ALLOW_UNSECURE_COMMANDS'))

    def load_action(self, jc, frame, step, rec):
        """(folder on the backend, planned action) for a composite step that is about to start. Raises
        composite.ActionError."""
        action = step['action']
        rec['action'] = dict(action)
        if action['kind'] != 'local':
            where, archive = composite.archive(step, self.loader(), self.self_archive)
            root = jc.join(jc.backend.runner_root(self.rd, self.run_id, jc.job['id']), '_actions', *where.split('/'))
            if root not in jc.placed:
                jc.backend.unpack(archive, root)
                jc.placed.add(root)
            return jc.join(root, action['path']) if action['path'] else root, step
        plan_ctx = {'backend': jc.job['backend'], 'runs_on': str(jc.job.get('runs_on')), 'github': self.plan['github'],
                    'matrix': jc.job.get('matrix') or {}, 'strategy': jc.job.get('strategy') or {}, 'defaults': {},
                    'read_file': self.loader().read_file, 'actions': self.loader(), 'checkouts': list(jc.checkouts),
                    'depth': frame.depth}
        used, expr._GITHUB_TOKEN['used'] = expr._GITHUB_TOKEN['used'], False
        try:
            folder, planned, found = composite.local(step, plan_ctx, jc.backend, jc.ws, jc.join)
            reads_token = expr._GITHUB_TOKEN['used']
        finally:
            expr._GITHUB_TOKEN['used'] = used
        rec['action'].update(found)
        if reads_token and self.plan.get('github_token') == 'env' and not os.environ.get('GITHUB_TOKEN'):
            raise composite.ActionError([f'{step["uses"]} reads github.token; github_token: env needs GITHUB_TOKEN in '
                                         'the environment that runs the job.'], terminal='missing_env:GITHUB_TOKEN')
        if not found['same_as_plan'] and step['index'] not in jc.loaded:
            self.marker(f'{step["uses"]}: running the workspace\'s copy, which differs from the tested commit\'s')
        return folder, planned

    def action_step(self, jc, frame, step, rec):
        """The `main` phase of a step that uses a composite or JavaScript action."""
        try:
            folder, planned = self.load_action(jc, frame, step, rec)
        except composite.ActionError as error:
            for message in error.messages:
                self.annotate('failure', message)
            return False, {'terminal': error.terminal}
        jc.loaded[step['index']] = folder, planned
        rec['kind'] = planned['kind']  # a `./` action may have become the other kind since the plan
        self.note_post(jc, frame, step)
        if planned['kind'] == 'javascript':
            return self.javascript(jc, frame, step, folder, planned, 'main')
        return self.composite_step(jc, frame, step, rec, folder, planned)

    def javascript(self, jc, frame, step, folder, planned, phase):
        """Run one phase of a JavaScript action on EasyCI's own Node (RT-NODE, RT-IN-1, RT-FILE-4)."""
        ctx, action, runs = frame.ctx, step['action'], planned['runs']
        if phase != 'pre' and 'pre' in runs and action['kind'] == 'local':
            self.annotate('warning', f"`pre` execution is not supported for local action from '{step['uses']}'")
        program = self.node(jc.job['backend'])
        if program and getattr(jc.backend, 'container', None) and not jc.backend.runs_in_container(program):
            self.annotate('failure', f'the image {jc.job["container"]["image"]} cannot run Node.js {node.MAJOR} '
                                     '(for example because it is based on Alpine), so EasyCI cannot run this action in it')
            program = None
        if not program:  # found out now for an action that an earlier step changed, else in check_job
            return False, {'terminal': f'action_node_missing:{jc.job["backend"]}'}
        over = {**frame.over, **expr.interpolate(step.get('env') or {}, ctx)}
        step_ctx = {**ctx, 'env': {**ctx['env'], **over}}
        inputs, warnings = composite.inputs(planned['inputs'], expr.interpolate(step.get('with') or {}, step_ctx),
                                            {k: v for k, v in step_ctx.items() if k != 'inputs'})
        for message in warnings:
            self.annotate('warning', message)
        if runs['deprecated']:
            jc.old_node.append(step['uses'])
        remote = action['kind'] == 'remote'
        github = {**ctx['github'], 'action_repository': f'{action["owner"]}/{action["repo"]}' if remote else '',
                  'action_ref': action['ref'] if remote else ''}
        files = protocol.create_files(jc.tmp)
        env = {**self.environment(jc, over), **protocol.step_env(github),
               **{n: jc.backend.to_backend_path(p) for n, p in files.items()}}
        state = jc.state.setdefault(step['index'], {})
        own = {**{metadata.input_variable(k): v for k, v in inputs.items()}, **{f'STATE_{k}': v for k, v in state.items()}}
        index = step['index'] if phase == 'main' else f'{phase}-{step["index"]}'
        self.step_env = env
        proc = jc.backend.start_action([program, jc.join(folder, runs[phase])], own, env, jc.ws, jc.job_dir, index)
        ok, result = self.finish(jc, frame, step, proc, files, self.commands(env))
        state.update(result.pop('state'))
        return ok, result

    def inner_frame(self, jc, frame, step, folder, planned):
        """The steps of a composite action with their own `inputs` and `steps` contexts (RT-COMP-1)."""
        ctx = frame.ctx
        over = {**frame.over, **expr.interpolate(step.get('env') or {}, ctx)}
        step_ctx = {**ctx, 'env': {**ctx['env'], **over}}
        given = expr.interpolate(step.get('with') or {}, step_ctx)
        inputs, warnings = composite.inputs(planned['inputs'], given,
                                            {k: v for k, v in step_ctx.items() if k != 'inputs'})
        for message in warnings:
            self.annotate('warning', message)
        inner = types.SimpleNamespace(
            ctx={**ctx, 'github': {**ctx['github'], 'action_path': folder}, 'inputs': inputs, 'steps': {}},
            steps=planned['steps'], record=[], depth=frame.depth + 1, over=over, status='success', failed=None,
            deadline=self.step_deadline(frame, step), allowed=frame.allowed or bool(step.get('continue_on_error')))
        jc.loaded[step['index']], jc.inner[step['index']] = (folder, planned), inner
        return inner

    def composite_step(self, jc, frame, step, rec, folder, planned):
        """Run a composite action's steps, then work out its outputs (RT-COMP)."""
        if step['action']['kind'] == 'local' and any(action_plan.has_phase(s, 'pre') for s in planned['steps']):
            self.annotate('warning', f"`pre` execution is not supported for local action from '{step['uses']}'")
        inner = self.inner_frame(jc, frame, step, folder, planned)
        over = inner.over
        rec['steps'] = inner.record
        ended = self.run_sequence(jc, inner)
        result = {'outputs': {}}
        if inner.failed:
            result['inner'] = inner.failed.get('inner') or {k: inner.failed[k] for k in ('index', 'name')}
            result['exit_code'] = inner.failed['exit_code']
        if ended:
            killed = {'timeout': 'timed_out', 'cancelled': 'cancelled', 'stalled': 'stalled'}.get(ended[1])
            return False, {**result, **({'outcome': killed} if killed else {'terminal': ended[1]})}
        out_ctx = {**inner.ctx, 'status': inner.status, 'env': {**jc.job_env, **jc.extra_env, **over}}
        result['outputs'] = {k: expr.to_str(expr.interpolate(v, out_ctx)) for k, v in planned['outputs'].items()}
        return inner.status == 'success', result

    def step_deadline(self, frame, step):
        """When the step must end: its own timeout-minutes, or that of the composite step around it."""
        own = time.time() + float(step['timeout_minutes']) * 60 if step.get('timeout_minutes') else None
        return min((d for d in (own, frame.deadline) if d), default=None)

    def loader(self):
        """Finds actions at the commits the plan resolved them to."""
        if getattr(self, '_loader', None) is None:
            repo, commit = self.request['repo'], self.run['commit']
            self._loader = action_plan.Loader(lambda path: snapshot.show(repo, commit, path), commit,
                                              pins=self.plan.get('actions') or ())
            self._loader.repository = self.plan['github'].get('repository')
        return self._loader

    def self_archive(self):
        """The tested commit as an archive, for `$/` actions (RT-RES-3): made once per run."""
        path = self.rd / 'workspace' / '.self.tar.gz'  # removed when the run ends, never sealed
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            snapshot.archive(self.request['repo'], self.run['commit'], path)
        return path

    def run_step(self, jc, frame, step, rec):
        kind, index, ctx = step['kind'], step['index'], frame.ctx
        job, jr, backend, ws, job_dir, join = jc.job, jc.jr, jc.backend, jc.ws, jc.job_dir, jc.join
        if kind in ('composite', 'javascript'):
            return self.action_step(jc, frame, step, rec)
        env = self.environment(jc, frame.over)
        if kind == 'checkout':
            step_env = expr.interpolate(step.get('env') or {}, {**ctx, 'env': env})
            path_ctx = {**ctx, 'env': {**env, **step_env}}
            path = expr.to_str(expr.interpolate(step['path'], path_ctx)) if step.get('path') else ''
            if path and not inside_workspace(path):
                # checkout replaces its destination, so a path outside the workspace could delete
                # unrelated folders (even the developer's checkout). Refuse it.
                self.marker(f'checkout path {path!r} must be a relative path inside the workspace; refusing it')
                return False, {'exit_code': 1}
            target = join(ws, path) if path else ws
            backend.checkout(target, self.rd / 'source.bundle', self.run['commit'], self.run['tree'], self.origin_refs())
            jc.checkouts.append({'path': path, 'if': None})
            self.marker(f'checked out {self.run["commit"]} (tree {self.run["tree"]})')
            try:
                self.place_submodules(step, backend, target, jc.is_linux)
            except submodules.SubmoduleError as error:  # GitHub might have them, so never a pass
                self.annotate('failure', str(error))
                return False, {'terminal': error.reason}
            except Cancelled:
                return False, {'outcome': 'cancelled'}
            return True, {}
        if kind == 'toolchain':
            entry, checked = None, False
            if (job.get('toolchain_policy') or {}).get(step['tool']) != 'ignore':
                entry = {'tool': step['tool'], 'requested': step['requested']}
                if step.get('requested_expr'):  # inside a composite action: ${{ inputs.python-version }}
                    asked = expr.to_str(expr.interpolate(step['requested_expr'], ctx)).strip()
                    try:
                        if step['tool'] == 'uv' and asked.lower() == 'latest':
                            asked = ''
                        elif step['tool'] == 'uv' and not asked:  # the project's own pin, as setup-uv reads it
                            asked = workflow.uv_required_version(self.step_inputs(step, ctx, env), {
                                'read_file': self.loader().read_file, 'checkouts': jc.checkouts}) or ''
                        entry['requested'] = workflow.version_spec(asked, step['tool']) if asked else None
                    except expr.Unsupported as error:
                        self.marker(f'EasyCI cannot check this version: {error}')
                        return False, {'terminal': str(error)}
                # An unconditional setup step was checked before the job started (check_job).
                checked = any(t.get('step') == index and t.get('if') in (None, '') for t in job['toolchains'])
            if job.get('container') and getattr(backend, 'container', None):
                # The steps run in the job's image, so that is where the toolchain must be.
                probe = backend.probe_in_container([step['tool']])
                where = f'the job container image {job["container"]["image"]}'
                # Recorded on the job (and so in the sealed report): the version this image really has,
                # not the distro's from run.toolchains.
                jr.setdefault('toolchains', {})[step['tool']] = {'version': probe.get(step['tool']),
                                                                 'image': job['container']['image']}
                problem = toolchain_problem(job, entry, probe, where) if entry else None
            else:
                probe = self.probes.setdefault(job['backend'], {})
                if entry and step['tool'] not in probe:  # a local action changed after planning asks for it
                    probe.update(backend.probe([step['tool']]))
                problem = toolchain_problem(job, entry, probe) if entry and not checked else None
            if problem:  # a step that was not checked before the job: enforce it here. GitHub would install
                # the version, so continue-on-error must not hide that EasyCI does not have it.
                self.marker(f'{problem[0]}. {problem[1]}')
                return False, {'exit_code': 1, 'terminal': problem[0]}
            actual = probe.get(step['tool'])
            if entry is None:  # toolchains: {tool: ignore} in easyci.yml: nothing was checked
                self.marker(f'{step["tool"]} not checked (toolchains: {step["tool"]}: ignore in easyci.yml)')
                return True, {}
            self.marker(f'{step["tool"]} {actual} verified (requested {entry["requested"] or "any"})')
            if step['tool'] == 'uv':  # setup-uv's own output; uv-path and uvx-path are refused when planning
                found = re.search(r'\d+(?:\.\d+)*', actual or '')
                return True, {'outputs': {'uv-version': found.group(0) if found else ''}}
            return True, {}
        if kind == 'cache':
            return self.cache_step(step, ctx, backend, ws, env)
        if kind == 'download-artifact':
            return self.download_step(step, ctx, backend, ws, env)
        if kind == 'upload-artifact':
            # Inputs see the job env plus this step's own `env:`, as run scripts do.
            step_env = expr.interpolate(step.get('env') or {}, {**ctx, 'env': env})
            with_ = expr.interpolate(step['with'], {**ctx, 'env': {**ctx['env'], **step_env}})
            name = store.artifact_dir_name(with_.get('name') or 'artifact')
            paths = [p for p in str(with_.get('path', '')).splitlines() if p.strip()]
            try:
                in_temp, paths = artifact_patterns(paths, ws, ctx['runner']['temp'])
            except ValueError as error:
                self.annotate('failure', str(error))
                return False, {'exit_code': 1}
            self.reclaim_artifact(job_dir, name)
            dest = job_dir / 'artifacts' / name
            copied = backends.collect(jc.tmp, paths, dest) if in_temp else backend.collect(ws, paths, dest)
            self.marker(f'artifact {name}: {len(copied)} file(s)')
            if copied or (job_dir / 'artifacts' / name).is_dir():
                self.offload_artifact(job_dir, name)
            if not copied and with_.get('if-no-files-found', 'warn') == 'error':
                self.marker(f'no files found for {paths} (if-no-files-found: error)')
                return False, {'exit_code': 1}
            return True, {}
        files = protocol.create_files(jc.tmp)
        env = {**env, **expr.interpolate(step['env'], {**ctx, 'env': env}), **protocol.step_env(ctx['github']),
               **{n: backend.to_backend_path(p) for n, p in files.items()}}
        script = expr.interpolate(step['run'], {**ctx, 'env': env})
        workdir = expr.to_str(expr.interpolate(step['working_directory'], {**ctx, 'env': env})) \
            if step.get('working_directory') else ''
        cwd = join(ws, workdir) if workdir else ws
        self.step_env = env
        proc = backend.start(step['shell'], script, env, cwd, job_dir, index)
        ok, result = self.finish(jc, frame, step, proc, files, self.commands(env))
        result.pop('state')
        if not ok and not result.get('outcome') and result['exit_code']:
            self.annotate('failure', f'Process completed with exit code {result["exit_code"]}.')
        return ok, result

    def finish(self, jc, frame, step, proc, files, commands):
        """Wait for a step's process, then read what it handed over through its output and files."""
        job_dir = jc.job_dir
        self.beat['child'] = proc.info
        outcome = self.watch(proc, jc.backend, jc.job, jc.jr, jc.deadline, self.step_deadline(frame, step), commands)
        self.beat['child'] = None
        self.scrub_scripts(job_dir)
        # Values handed to later steps must be the real ones; only persisted copies are masked.
        written = protocol.collect(files)
        for message in written['errors']:
            self.annotate('failure', message)
        result = {'exit_code': proc.popen.returncode, 'outputs': {**commands.outputs, **written['outputs']},
                  'env': {**commands.env, **written['env']}, 'path': commands.path + written['path'],
                  'state': {**commands.state, **written['state']}}
        if written['summary']:
            with open(job_dir / 'summary.md', 'a', encoding='utf-8', newline='\n') as handle:
                handle.write(self.mask(written['summary']).rstrip('\r\n') + '\n')
        if outcome:
            result['outcome'] = outcome
            return False, result
        return proc.popen.returncode == 0 and not written['failed'] and not commands.failed, result

    def reclaim_artifact(self, job_dir, name):
        """A second upload to an artifact that was moved to the artifact store: bring its files back and
        drop the pointer, so the new files are added as for any artifact and the whole is sized again.
        Otherwise the old pointer would win over the newer files at promote time."""
        pointer = job_dir / 'artifacts' / f'{name}.pointer.json'
        info = store.read_pointer(pointer)
        if info is None:
            return
        location = pathlib.Path(info['location'])
        if location.is_dir():
            shutil.copytree(location, job_dir / 'artifacts' / name, dirs_exist_ok=True)
            shutil.rmtree(location, ignore_errors=True)
        store.remove_file(pointer)

    def offload_artifact(self, job_dir, name):
        """Move an artifact over artifact_threshold_mb out of the run folder into the artifact store
        (%EASYCI_HOME%/artifacts/<project>/<run>/<job>/<name>, DVC-friendly), leaving a pointer with
        every file's sha256. The pointer is sealed with the run; `easyci verify` checks the files."""
        folder = job_dir / 'artifacts' / name
        files = [p for p in folder.rglob('*') if p.is_file()]
        size = sum(p.stat().st_size for p in files)
        if size <= float(self.plan.get('artifact_threshold_mb', 100)) * 2 ** 20:
            return
        target = store.artifact_store(self.run['project']) / self.run_id / job_dir.name / name
        target.parent.mkdir(parents=True, exist_ok=True)
        hashes = {p.relative_to(folder).as_posix(): store.digest(p) for p in files}
        shutil.move(str(folder), str(target))
        store.write_json(job_dir / 'artifacts' / f'{name}.pointer.json',
                         {'schema': 'easyci/1', 'kind': 'artifact-pointer', 'name': name, 'location': str(target),
                          'size_bytes': size, 'files': hashes})
        self.marker(f'artifact {name} is {size / 2 ** 20:.0f} MB; stored outside the run folder: {target}')

    def origin_refs(self):
        """refs/remotes/origin/<default branch> at the base commit (which the bundle always holds)."""
        default = ((self.plan.get('github') or {}).get('event') or {}).get('repository', {}).get('default_branch')
        base = self.run.get('base')
        if default and base and re.fullmatch(r'[A-Za-z0-9._/-]+', default):
            return {f'refs/remotes/origin/{default}': base}
        return {}

    def step_inputs(self, step, ctx, env):
        step_env = expr.interpolate(step.get('env') or {}, {**ctx, 'env': env})
        return expr.interpolate(step.get('with') or {}, {**ctx, 'env': {**ctx['env'], **step_env}})

    def cache_step(self, step, ctx, backend, ws, env):
        from easyci import cache as cache_mod
        with_ = self.step_inputs(step, ctx, env)
        key, paths = with_.get('key', '').strip(), cache_mod.split_lines(with_.get('path'))
        if not key:
            self.marker('cache key is empty after evaluation; skipping the cache')
            return True, {'outputs': {'cache-hit': 'false'}}
        if getattr(backend, 'container', None):
            # The cache store lives in the distro, not in the job's image; a hit there would not put the
            # files in the container. Always a miss (install steps run), never saved.
            self.marker(f'cache not used inside a job container; treated as a miss: {key}')
            if str(with_.get('fail-on-cache-miss', 'false')).lower() == 'true' and step['variant'] != 'save':
                return False, {'exit_code': 1, 'outputs': {'cache-hit': 'false'}}
            return True, {'outputs': {'cache-hit': 'false', 'cache-primary-key': key, 'cache-matched-key': ''}}
        store_ = backend.cache(self.run['project'])
        if step['variant'] == 'save':
            saved = store_.save(ws, paths, key)
            self.marker(f'cache {"saved" if saved else "not saved (key exists or nothing to store)"}: {key}')
            return True, {}
        matched, exact = store_.restore(ws, paths, key, cache_mod.split_lines(with_.get('restore-keys')))
        self.marker(f'cache {"hit" if exact else "restored from " + matched if matched else "miss"}: {key}')
        if step['variant'] == 'cache' and not exact:
            self.pending_caches.append((store_, ws, paths, key))
        if not matched and str(with_.get('fail-on-cache-miss', 'false')).lower() == 'true':
            return False, {'exit_code': 1, 'outputs': {'cache-hit': 'false'}}
        return True, {'outputs': {'cache-hit': 'true' if exact else 'false', 'cache-primary-key': key,
                                  'cache-matched-key': matched or ''}}

    def download_step(self, step, ctx, backend, ws, env):
        with_ = self.step_inputs(step, ctx, env)
        name, path = with_.get('name', '').strip(), with_.get('path', '').strip()
        if path and not inside_workspace(path):
            self.marker(f'download path {path!r} must be a relative path inside the workspace; refusing it')
            return False, {'exit_code': 1}
        # Job by job, local folders then offloaded ones, as promote reads them: when two jobs upload the
        # same name, the same files win in a download and in a promotion, offloaded or not.
        roots = []
        for job_dir in sorted(p for p in (self.rd / 'jobs').glob('*') if p.is_dir()):
            roots += sorted(p for p in (job_dir / 'artifacts').glob('*') if p.is_dir() and p.name != 'evidence')
            for pointer in sorted((job_dir / 'artifacts').glob('*.pointer.json')):  # offloaded big artifacts
                info = store.read_pointer(pointer)
                location = pathlib.Path(info['location']) if info else None
                if location and location.is_dir():
                    roots.append(location)
        chosen = [p for p in roots if p.name == store.artifact_dir_name(name)] if name else roots
        if name and not chosen:
            self.marker(f'artifact {name} was not uploaded earlier in this run')
            return False, {'exit_code': 1}
        total = 0
        for artifact in chosen:  # without a name every artifact lands in its own folder, as on GitHub
            folder = store.artifact_name(artifact.name)
            total += backend.copy_in(artifact, ws, path if name else posixpath.join(path, folder) if path else folder)
        self.marker(f'downloaded {len(chosen)} artifact(s), {total} file(s)')
        return True, {'outputs': {'download-path': path or '.'}}

    def scrub_scripts(self, job_dir):
        """Step scripts may contain secret values interpolated from `${{ env.X }}`; the running process
        needs them, the evidence must not keep them. Mask them once the process has ended."""
        for path in (pathlib.Path(job_dir) / 'steps').glob('*'):
            try:
                data = path.read_bytes()
                masked = self.redact(data)
                if masked != data:
                    path.write_bytes(masked)
            except OSError as error:
                self.log(f'{self.run_id}: could not mask {path.name}: {error}')

    def stream(self, proc, commands=None):
        """Copy a process's output into the job log on a daemon thread; return the thread. Workflow
        commands are carried out as their lines arrive (RT-CMD-1), and every line is masked."""
        handle, commands = self.log_handle, commands or self.commands()

        def write(line):
            lines = [line.rstrip(b'\r')]
            if line.lstrip().startswith(b'::'):
                text = lines[0].decode('utf-8', errors='replace')
                try:
                    shown = commands.feed(text)
                except Exception as error:  # noqa: BLE001 - the pipe must be read on, or the step hangs
                    commands.failed = True
                    shown = [text, f'##[error]EasyCI could not read this workflow command: {error}']
                if shown != [text]:
                    lines = [item.encode('utf-8') for item in shown]
            for item in lines:
                handle.write(self.redact(item) + b'\n')
            handle.flush()

        def reader():
            # Read whatever has arrived (not whole lines), so progress output without newlines
            # (dots, \r progress bars) still counts as activity for stall detection. Only complete
            # lines are redacted and written; a very long unterminated line is flushed in pieces.
            pending = b''
            try:
                while True:
                    chunk = proc.popen.stdout.read1(65536)
                    if not chunk:
                        break
                    self.last_output = time.time()
                    pending += chunk
                    *lines, pending = pending.split(b'\n')
                    for line in lines:
                        write(line)
                    if len(pending) > 1 << 20:
                        write(pending)
                        pending = b''
            except (OSError, ValueError):
                pass  # the job ended while a background child still held the pipe
            if pending:
                write(pending)
        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        return thread

    def watch(self, proc, backend, job, jr, deadline, step_deadline, commands=None):
        """Stream output; enforce cancel, job timeout, step timeout and stall. Return a kill reason or None."""
        thread = self.stream(proc, commands)
        stall_s = float(job['stall_minutes']) * 60
        reason = None
        while proc.popen.poll() is None or thread.is_alive():
            now = time.time()
            if proc.popen.poll() is None:
                if self.cancelled():
                    reason = 'cancelled'
                elif now > deadline:
                    reason = 'timed_out'
                elif step_deadline and now > step_deadline:
                    reason = 'step_timeout'
                silent = now - self.last_output
                if silent > stall_s and not jr.get('stalled'):
                    jr['stalled'] = self.run['stalled'] = True
                    jr['stalled_since'] = store.iso(self.last_output)
                    self.save()
                    self.log(f'{self.run_id}: job {job["id"]} stalled ({int(silent)} s silent)')
                    if job['stall_action'] == 'kill':
                        reason = 'stalled'
                elif silent < stall_s and jr.get('stalled'):
                    jr['stalled'] = self.run['stalled'] = False
                    self.save()
                if reason:
                    self.marker({'cancelled': 'cancelled on request', 'timed_out':
                                 f'job exceeded timeout of {job["timeout_minutes"]} minutes; stopping it',
                                 'step_timeout': 'step exceeded its timeout; stopping it',
                                 'stalled': f'no output for {job["stall_minutes"]} minutes (stall_action: kill)'}[reason])
                    self.kill_reason = reason
                    backend.kill(proc)
                    try:
                        proc.popen.wait(timeout=30)
                    except Exception:  # noqa: BLE001
                        pass
                    thread.join(timeout=10)
                    break
            else:
                thread.join(timeout=5)  # a background child may keep the pipe open; do not wait on it
                break
            if time.time() - self.last_save > 5:
                jr['last_output_at'] = store.iso(self.last_output)
                self.save()
            time.sleep(poll_s())
        thread.join(timeout=1)
        jr['last_output_at'] = store.iso(self.last_output)
        return 'failure' if reason == 'step_timeout' else reason

    # ---- the end ---------------------------------------------------------------------------
    def finalize(self, crashed=None):
        for job in self.run['jobs']:
            if job['state'] in ('pending', 'running'):
                job['state'], job['reason'] = ('cancelled', 'cancelled') if self.cancel_requested else ('failed', 'not_run')
        states = [j['state'] for j in self.run['jobs']]
        if crashed:
            state, self.run['reason'] = 'failed', f'internal_error:{crashed}'
        elif self.cancel_requested:
            state = 'cancelled'
            self.run['reason'] = self.run.get('reason') or 'cancelled'
        elif 'timed_out' in states:
            state = 'timed_out'
        elif 'failed' in states or 'interrupted' in states:
            state = 'failed'
        elif 'unsupported' in states:
            state = 'unsupported'
        else:
            state = 'passed'
        self.run.update(state=state, finished_at=store.iso(), stalled=False)
        self.beat.update(phase='finished', job=None, step=None, child=None)
        self.save()
        self.report()
        if self.plan.get('pr_comment'):
            try:
                github.post_comment(self.rd, self.run)
            except Exception as error:  # noqa: BLE001 - a comment never fails a run
                self.log(f'{self.run_id}: PR comment error {error}')
        store.write_report(self.rd, self.run)
        if not self.request['options'].get('keep'):
            for backend in self.backends.values():
                try:
                    backend.cleanup(self.rd, self.run_id)
                except Exception as error:  # noqa: BLE001
                    self.log(f'{self.run_id}: cleanup failed {error}')
        try:  # only the native backend's cleanup removes the folder it is in
            store.remove_file(self.rd / 'workspace' / '.self.tar.gz')
        except OSError as error:
            self.log(f'{self.run_id}: cleanup failed {error}')
        if self.locked:
            store.release_lock(self.run_id)
        store.remove_ticket(self.run_id)
        keep_awake(False)
        self.stop.set()
        if getattr(self, 'hb_thread', None):
            self.hb_thread.join(timeout=10)  # no heartbeat write may land after the seal
        self.write_beat()
        if self.run.get('launch') == 'schtasks':
            launch.delete_task(self.run_id)
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (AttributeError, OSError, ValueError):
                pass
        store.seal(self.rd)
        self.log(f'{self.run_id}: finished {state}')


def main(argv):
    rd = pathlib.Path(argv[0]).resolve()
    if sys.stdout is None or sys.stderr is None:  # pythonw (schtasks path): no standard streams
        sys.stdout = open(rd / 'supervisor.out', 'a', encoding='utf-8')
        sys.stderr = open(rd / 'supervisor.err', 'a', encoding='utf-8')
    ignore_console_signals()
    sup = Supervisor(rd)
    try:
        sup.execute()
    except Exception as error:  # noqa: BLE001 - last resort: never leave the run live
        sup.log(f'{sup.run_id}: supervisor crash {traceback.format_exc()}')
        try:
            sup.finalize(crashed=sup.mask(error)[:200])
        except Exception:  # noqa: BLE001
            sup.log(f'{sup.run_id}: finalize after crash failed {traceback.format_exc()}')
            if sup.locked:
                store.release_lock(sup.run_id)
    return 0
