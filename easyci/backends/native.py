"""`native`: steps run directly on Windows (Git for Windows bash, pwsh/powershell/cmd when declared)."""
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess

from easyci import snapshot, store, submodules
from easyci.backends import NO_WINDOW, Proc, WinJob, collect, custom_shell, find_metrics, host_env, kill_tree, run_quiet

PROBES = {'node': ['node', '--version'], 'npm': ['npm', '--version'], 'python': ['python', '--version'],
          'julia': ['julia', '--version'], 'java': ['java', '-version'], 'go': ['go', 'version'],
          'git': ['git', '--version'], 'pwsh': ['pwsh', '-NoProfile', '-Command', '$PSVersionTable.PSVersion.ToString()'],
          'nvidia-smi': ['nvidia-smi', '-L']}


def windows_path(path):
    """`/c/tools/bin` (as a Git Bash step writes it to $GITHUB_PATH) -> `C:\\tools\\bin`."""
    match = re.fullmatch(r'/([A-Za-z])(/.*)?', path.strip())
    return f'{match.group(1).upper()}:' + (match.group(2) or '/').replace('/', '\\') if match else path


def git_bash():
    """Git for Windows bash; never System32\\bash.exe (that is WSL)."""
    if os.environ.get('EASYCI_BASH'):
        return os.environ['EASYCI_BASH']
    if os.name != 'nt':
        return shutil.which('bash') or '/bin/bash'
    git = shutil.which('git')
    candidates = []
    if git:
        root = pathlib.Path(git).resolve().parent.parent
        candidates += [root / 'bin' / 'bash.exe', root / 'usr' / 'bin' / 'bash.exe', root.parent / 'bin' / 'bash.exe']
    candidates += [pathlib.Path(os.environ.get('PROGRAMFILES', r'C:\Program Files')) / 'Git' / 'bin' / 'bash.exe']
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def without_spaces(path):
    """The path in a form without spaces (Windows' short names), for a custom shell."""
    text = str(path)
    if ' ' in text and os.name == 'nt':
        import ctypes
        buffer = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(text, buffer, len(buffer)):
            text = buffer.value
    if ' ' in text:
        raise RuntimeError(f'a custom `shell:` needs a path without spaces, but EasyCI keeps the script at {path}. '
                           'Set EASYCI_HOME to a folder without spaces.')
    return text


def custom_command(shell, path, search):
    """A custom shell's command. Its program is looked up in `search`, the step's own PATH: Windows alone
    would look in the PATH (and the folder) of EasyCI's Python first."""
    base, path = shell.split()[0], without_spaces(path)
    command = custom_shell(shell, path.replace('\\', '/') if base in ('bash', 'sh') else path)
    bash = git_bash() if base in ('bash', 'sh') else None
    if base == 'sh' and bash:
        bash = next((str(p) for p in [pathlib.Path(bash).with_name('sh.exe')] if p.is_file()), None)
    program = bash or shutil.which(command[0], path=search)
    if not program:
        raise RuntimeError(f'{command[0]}: command not found (shell: {shell})')
    return [program, *command[1:]]


def shell_command(shell, path):
    p = str(path).replace('\\', '/') if shell in ('bash', 'sh') else str(path)
    if shell == 'bash':
        return [git_bash() or 'bash', '--noprofile', '--norc', '-eo', 'pipefail', p]
    if shell == 'sh':
        return [git_bash() or 'sh', '--posix', '-e', p]
    if shell in ('pwsh', 'powershell'):
        exe = 'pwsh' if shell == 'pwsh' else 'powershell'
        return [exe, '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', f". '{p}'"]
    if shell == 'cmd':
        return f'cmd /D /E:ON /V:OFF /S /C "CALL "{p}""'  # a string: list quoting would break /S /C
    raise ValueError(shell)


def script_text(shell, body):
    shell = shell.split()[0]
    if shell in ('pwsh', 'powershell'):
        return ("$ErrorActionPreference = 'stop'\n" + body +
                "\nif ((Test-Path -LiteralPath variable:\\LASTEXITCODE)) { exit $LASTEXITCODE }\n")
    if shell == 'cmd':
        return body.replace('\r\n', '\n').replace('\n', '\r\n')
    return body.replace('\r\n', '\n')


EXT = {'bash': '.sh', 'sh': '.sh', 'pwsh': '.ps1', 'powershell': '.ps1', 'cmd': '.cmd', 'python': '.py'}


class Native:
    id = 'native'

    def label(self):
        return f'windows-{platform.release().lower()}:native' if os.name == 'nt' else f'{platform.system().lower()}:native'

    def probe(self, tools):
        env = host_env()
        out = {}
        for tool in tools:
            cmd = list(PROBES.get(tool, [tool, '--version']))
            exe = shutil.which(cmd[0], path=env.get('PATH'))
            if not exe:
                out[tool] = None
                continue
            code, text = run_quiet([exe, *cmd[1:]], timeout=30, env=env)
            first = next((line for line in text.splitlines() if line.strip()), None) if code == 0 and text else None
            out[tool] = first  # the first non-empty line (gradle --version starts with a blank one)
        if 'julia' in tools:  # recorded for reproducibility (spec section 13)
            out['julia_depot'] = os.environ.get('JULIA_DEPOT_PATH') or str(pathlib.Path.home() / '.julia')
        return out

    def to_backend_path(self, win_path):
        return str(win_path)

    def workspace(self, rd, run_id, job):
        return str(pathlib.Path(rd) / 'workspace' / job)

    def checkout(self, ws, bundle, commit, tree, refs=None):
        dest = pathlib.Path(ws)
        if dest.exists():
            store.make_writable_and_remove(dest)
        snapshot.clone_bundle(bundle, dest, commit, tree, refs)

    def set_origin(self, ws, url):
        snapshot.git(['remote', 'set-url', 'origin', url], ws)

    def checkout_submodules(self, ws, modules):
        submodules.checkout(pathlib.Path(ws), modules)

    def runner_root(self, rd, run_id, job):
        """The folder the job's copies of its actions go under (`_actions`), next to its workspace."""
        return str(pathlib.Path(rd) / 'workspace' / f'.{job}')

    def tool_cache(self):
        return str(store.home() / 'tool-cache')

    def unpack(self, archive, dest):
        """Unpack an action's archive into dest, without its top folder."""
        from easyci.actions import resolve
        self.mkdirs(dest)
        resolve.extract(pathlib.Path(archive).read_bytes(), dest)

    def read_file(self, path):
        try:
            return pathlib.Path(path).read_bytes()
        except OSError:
            return None

    def mkdirs(self, path):
        pathlib.Path(path).mkdir(parents=True, exist_ok=True)

    def exists(self, path):
        return pathlib.Path(path).is_dir()

    def start_action(self, words, own_env, env, cwd, job_dir, index):
        """Start an action's program. `own_env` (INPUT_*, STATE_*) may have names a shell cannot export."""
        return self.start(None, None, {**env, **own_env}, cwd, job_dir, index, words)

    def start(self, shell, body, env, cwd, job_dir, index, words=None):
        steps = pathlib.Path(job_dir) / 'steps'
        steps.mkdir(parents=True, exist_ok=True)
        if not words:
            path = steps / f'{index}{EXT.get(shell.split()[0], "")}'
            path.write_bytes(script_text(shell, body).encode('utf-8'))
        full_env = {**host_env(), **env}
        if env.get('EASYCI_PATH_PREPEND'):  # $GITHUB_PATH additions of earlier steps
            full_env['PATH'] = os.pathsep.join([*map(windows_path, env['EASYCI_PATH_PREPEND'].split(os.pathsep)),
                                                full_env.get('PATH', '')])
        if os.name == 'nt' and getattr(self, 'winjob', None) is None:
            self.winjob = WinJob()
        job = getattr(self, 'winjob', None)
        kwargs = {'start_new_session': True} if os.name != 'nt' else {'creationflags': NO_WINDOW | 0x4}  # SUSPENDED
        command = words or (custom_command(shell, path, full_env.get('PATH')) if '{0}' in shell else
                            shell_command(shell, path))
        popen = subprocess.Popen(command, cwd=cwd, env=full_env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, close_fds=True, **kwargs)
        if job and not job.adopt(popen):
            store.log(f'could not assign step {index} to a job object; kill falls back to taskkill /T')
        return Proc(popen, {'backend': self.id, 'pid': popen.pid})

    def kill(self, proc):
        if getattr(self, 'winjob', None):
            self.winjob.terminate()
        kill_tree(proc.popen.pid)

    def end_job(self):
        """Like GitHub, processes a job left running (e.g. `server &`) end with the job."""
        job, self.winjob = getattr(self, 'winjob', None), None
        if job:
            job.terminate()
            job.close()

    def collect(self, ws, patterns, dest, layout='artifact'):
        return collect(ws, patterns, dest, layout)

    def hash_files(self, ws, patterns):
        from easyci.backends import hash_files
        return hash_files(ws, patterns)

    def copy_in(self, src_dir, ws, rel):
        from easyci.backends import copy_in
        return copy_in(src_dir, pathlib.Path(ws) / rel if rel else pathlib.Path(ws))

    def cache(self, project):
        from easyci.cache import NativeCache
        return NativeCache(project)

    def metrics(self, ws):
        return find_metrics(ws)

    def cleanup(self, rd, run_id):
        store.make_writable_and_remove(pathlib.Path(rd) / 'workspace')


class Fake(Native):
    """Native execution with toolchain probes taken from EASYCI_FAKE_PROBES (tests and dry runs)."""
    id = 'fake'

    def label(self):
        return 'fake:native'

    def probe(self, tools):
        data = json.loads(os.environ.get('EASYCI_FAKE_PROBES') or '{}')
        return {tool: data.get(tool) for tool in tools}
