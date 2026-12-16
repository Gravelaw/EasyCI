"""The Node runtime JavaScript actions run on (docs/spec/RUNTIME.md, RT-NODE-1).

GitHub's runner runs every JavaScript action on Node 24 today (recorded 2026-12-05), so EasyCI
provides one Node 24 per backend, separate from any Node the project itself uses:

- `wsl:<distro>`: `/opt/easyci/node/<version>`, with `/opt/easyci/node/24` pointing at it;
- `podman:<distro>`: the same as in `wsl:<distro>`; job containers see the folder read-only;
- `native`: `%EASYCI_HOME%/node/<version>-win-<arch>`, named by `%EASYCI_HOME%/node/24.json`, or the
  executable named by the variable `EASYCI_NODE` (for tests).

Installing downloads the official build from nodejs.org and checks it against the SHA256 sum
nodejs.org publishes for that release before unpacking it. It is only done when the user agrees
(`easyci setup --node`, which asks, or `--yes`).
"""
import hashlib
import json
import os
import pathlib
import platform
import shlex
import shutil
import tempfile
import urllib.request
import zipfile

from easyci import store
from easyci.actions import resolve
from easyci.backends import run_quiet, wsl

MAJOR = '24'
DIST = 'https://nodejs.org/dist'
WSL_ROOT = '/opt/easyci/node'
USER_AGENT = 'easyci'


class NodeError(RuntimeError):
    def __init__(self, message, fix):
        super().__init__(message)
        self.fix = fix


def http_get(url, timeout=120):
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https host
        return response.read()


def latest_release(major=MAJOR, fetch=http_get):
    """The newest vMAJOR.x.y release in nodejs.org's index (which lists newest first)."""
    try:
        index = json.loads(fetch(f'{DIST}/index.json', 60))
    except (OSError, ValueError) as error:
        raise NodeError(f'cannot read the Node.js release list from nodejs.org: {error}',
                        'Check the internet connection, then run again.') from None
    for release in index:
        if str(release.get('version', '')).startswith(f'v{major}.'):
            return release['version']
    raise NodeError(f'nodejs.org lists no Node.js {major} release', 'Run again later, or report this to EasyCI.')


def expected_sha256(version, filename, fetch=http_get):
    """The sum nodejs.org publishes for one file of a release, from its SHASUMS256.txt."""
    try:
        sums = fetch(f'{DIST}/{version}/SHASUMS256.txt', 60).decode('utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise NodeError(f'cannot read the checksums of Node.js {version}: {error}',
                        'Check the internet connection, then run again.') from None
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == filename and len(parts[0]) == 64:
            return parts[0]
    raise NodeError(f'nodejs.org publishes no checksum for {filename}', 'Report this to EasyCI.')


def linux_arch(machine):
    return {'x86_64': 'x64', 'amd64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(machine.strip().lower())


def windows_arch():
    return {'amd64': 'x64', 'x86_64': 'x64', 'arm64': 'arm64'}.get(platform.machine().lower())


# ---- probing -----------------------------------------------------------------------------------

def pointer_path():
    return store.home() / 'node' / f'{MAJOR}.json'


def native_node():
    """Path of the native Node 24 executable EasyCI installed, or None."""
    if os.environ.get('EASYCI_NODE'):
        return pathlib.Path(os.environ['EASYCI_NODE'])
    info = store.read_json(pointer_path())
    exe = pathlib.Path(info['path']) / ('node.exe' if os.name == 'nt' else 'bin/node') if info else None
    return exe if exe and exe.is_file() else None


def probe(backend_id):
    """The Node version (`v24.x.y`) EasyCI provides in a backend, or None."""
    kind, _, distro = backend_id.partition(':')
    if kind in ('wsl', 'podman'):
        distro = distro or wsl.default_distro()
        if not distro:
            return None  # setup then reaches install(), which says how to name a distro
        code, text = wsl.wsl_run(distro, f'{WSL_ROOT}/{MAJOR}/bin/node --version', timeout=60)
        return text.strip() if code == 0 and text.strip().startswith('v') else None
    if kind == 'native':
        exe = native_node()
        if not exe:
            return None
        code, text = run_quiet([str(exe), '--version'], timeout=30)
        return text.strip() if code == 0 else None
    return None


def executable(backend_id):
    """The path, in a backend, of the Node that runs its JavaScript actions, or None."""
    if backend_id in ('native', 'fake'):
        return str(native_node() or '') or None
    version = probe(backend_id)
    return f'{WSL_ROOT}/{MAJOR}/bin/node' if version and version.startswith(f'v{MAJOR}.') else None


def supported(backend_id):
    return backend_id.partition(':')[0] in ('wsl', 'podman', 'native')


# ---- installing ----------------------------------------------------------------------------------

def wsl_install_script(version, arch, sha256):
    """A bash script for the distro: download, check the sum, unpack, point MAJOR at it. It prints
    `MISSING <tool>` (exit 3) or `CHECKSUM <want> <got>` (exit 4) on the two expected failures."""
    name = f'node-{version}-linux-{arch}.tar.xz'
    q = shlex.quote
    return '\n'.join([
        'set -eu',
        'for tool in curl tar xz sha256sum; do command -v "$tool" >/dev/null || { echo "MISSING $tool"; exit 3; }; done',
        f'root={q(WSL_ROOT)}; version={q(version)}',
        'mkdir -p "$root"; tmp=$(mktemp -d); trap \'rm -rf "$tmp"\' EXIT',
        f'curl -fsSL --retry 3 -o "$tmp/node.tar.xz" {q(f"{DIST}/{version}/{name}")}',
        'got=$(sha256sum "$tmp/node.tar.xz" | cut -d" " -f1)',
        f'[ "$got" = {q(sha256)} ] || {{ echo "CHECKSUM {sha256} $got"; exit 4; }}',
        'rm -rf "$root/$version.partial"; mkdir "$root/$version.partial"',
        'tar -xJf "$tmp/node.tar.xz" -C "$root/$version.partial" --strip-components=1',
        'rm -rf "$root/$version"; mv "$root/$version.partial" "$root/$version"',
        f'ln -sfn "$root/$version" "$root/{MAJOR}"',
        f'"$root/{MAJOR}/bin/node" --version',
    ])


def install_wsl(distro, fetch=http_get, runner=None, kind='wsl'):
    runner = runner or wsl.wsl_run
    code, machine = runner(distro, 'uname -m', timeout=60)
    arch = linux_arch(machine) if code == 0 else None
    if not arch:
        raise NodeError(f'WSL distro {distro} is not reachable or has an unknown CPU ({machine.strip()})',
                        f'Check that `wsl -d {distro}` starts.')
    version = latest_release(fetch=fetch)
    sha = expected_sha256(version, f'node-{version}-linux-{arch}.tar.xz', fetch=fetch)
    code, text = runner(distro, wsl_install_script(version, arch, sha), timeout=900)
    last = (text or '').strip().splitlines()[-1:] or ['']
    if code == 3:
        tool = last[0].removeprefix('MISSING ').strip()
        package = 'xz-utils' if tool == 'xz' else 'coreutils' if tool == 'sha256sum' else tool
        raise NodeError(f'WSL distro {distro} has no {tool}, which the Node download needs',
                        f'Run: wsl -d {distro} -u root -- apt-get install -y {package}')
    if code == 4:
        raise NodeError(f'the Node.js download did not match the checksum nodejs.org publishes ({last[0]})',
                        'Nothing was installed. Run again; if it keeps failing, report it.')
    if code != 0 or not last[0].startswith('v'):
        raise NodeError(f'installing Node.js {version} in {distro} failed: {(text or "").strip()[-400:]}',
                        f'Check that {WSL_ROOT} is writable in {distro} (EasyCI distros run as root), then run again.')
    return {'backend': f'{kind}:{distro}', 'version': last[0], 'path': f'{WSL_ROOT}/{version}', 'sha256': sha}


def install_native(fetch=http_get):
    arch = windows_arch()
    if os.name != 'nt' or not arch:
        raise NodeError('the native backend\'s Node is installed on Windows x64 or arm64 only',
                        'Use a wsl backend for this job.')
    version = latest_release(fetch=fetch)
    name = f'node-{version}-win-{arch}.zip'
    sha = expected_sha256(version, name, fetch=fetch)
    root = store.home() / 'node'
    root.mkdir(parents=True, exist_ok=True)
    target = root / f'{version}-win-{arch}'
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        archive = pathlib.Path(tmp) / name
        archive.write_bytes(fetch(f'{DIST}/{version}/{name}', 600))
        got = hashlib.sha256(archive.read_bytes()).hexdigest()
        if got != sha:
            raise NodeError(f'the Node.js download did not match the checksum nodejs.org publishes ({sha} != {got})',
                            'Nothing was installed. Run again; if it keeps failing, report it.')
        unpacked = pathlib.Path(tmp) / 'unpacked'
        with zipfile.ZipFile(archive) as zf:
            for member in zf.namelist():
                parts = member.replace('\\', '/').split('/')
                if (member.startswith('/') or '..' in parts or any(':' in p for p in parts)
                        or not resolve.inside(unpacked / member, unpacked)):
                    raise NodeError(f'the Node.js archive has an unsafe path: {member}', 'Report this to EasyCI.')
            zf.extractall(unpacked)
        inner = unpacked / f'node-{version}-win-{arch}'
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(inner), str(target))
    store.write_json(pointer_path(), {'version': version, 'path': str(target), 'sha256': sha, 'installed_at': store.iso()})
    exe = target / 'node.exe'
    code, text = run_quiet([str(exe), '--version'], timeout=30)
    return {'backend': 'native', 'version': text.strip() if code == 0 else version, 'path': str(target), 'sha256': sha}


def install(backend_id, fetch=http_get):
    kind, _, distro = backend_id.partition(':')
    if kind in ('wsl', 'podman'):
        distro = distro or wsl.default_distro()
        if not distro:
            raise NodeError('there is no default WSL distro', 'Name one: easyci setup --node --backend wsl:<distro>')
        return install_wsl(distro, fetch=fetch, kind=kind)
    if kind == 'native':
        return install_native(fetch=fetch)
    raise NodeError(f'Node for JavaScript actions is not provided for {backend_id} yet',
                    'Use a wsl or native backend for jobs that use JavaScript actions.')
