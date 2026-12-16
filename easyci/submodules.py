"""Git submodules for `actions/checkout` with `submodules: true` or `recursive` (spec section 19.1, item 3).

The tested commit pins each submodule to one commit. That commit is fetched once from the URL in
`.gitmodules` and kept under `%EASYCI_HOME%/submodules/<name>-<url hash>/<commit>[-full|-depth<n>]/`:

- `git.tar`: a Git folder holding the commit, put at `.git/modules/<name>` of a workspace, where
  `git submodule update` finds it and only has to check the files out (no network in the job).
- `entry.json`: its URL, commit and sha256 (checked once in every run that uses it), and its own submodules.

Like actions/checkout, only the commit itself is fetched, unless the step asks for more with
`fetch-depth` (0: the whole history). The fetch uses no credentials of the user: GitHub's runner has none
of them, so a submodule that needs one must not look fine here.
"""
import hashlib
import math
import os
import pathlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import time

from easyci import github, snapshot, store

SCHEMA = 'easyci-submodule/1'
MAX_DEPTH = 10
FETCH_S = 1800
CONFIG = """\
[core]
\trepositoryformatversion = 0
\tbare = false
\tlogallrefupdates = true
[remote "origin"]
\turl = {url}
\tfetch = +refs/heads/*:refs/remotes/origin/*
"""


class SubmoduleError(RuntimeError):
    """`reason` is the job's reason: EasyCI could not provide what the checkout asks for."""

    def __init__(self, path, message):
        super().__init__(shown(f'submodule {path}: {message}'))
        self.reason = f'submodule_unavailable:{path}'


class NoAnswer(snapshot.GitError):
    pass


def mode(value):
    """What actions/checkout makes of its `submodules` input: 'recursive', 'true' or None."""
    text = str(value if value is not None else '').strip().lower()
    return text if text in ('true', 'recursive') else None


def depth(value):
    """What actions/checkout makes of `fetch-depth`: the number of commits, 0 for all of them."""
    text = str(value if value is not None else '').strip() or '1'
    try:
        return max(math.floor(float(text)), 0)
    except (ValueError, OverflowError):  # also an expression, whose value is not known when planning
        return 0


def listed(repo, commit):
    """[{path, commit, name, url, update}] of the submodules a commit pins, in path order. `name` and
    `url` are None for one that .gitmodules does not describe."""
    tree = snapshot.git(['ls-tree', '-r', '-z', commit], repo, binary=True).decode('utf-8', errors='surrogateescape')
    pinned = {line.split('\t', 1)[1]: line.split()[2] for line in tree.split('\0') if line.startswith('160000 ')}
    if not pinned:
        return []
    raw = snapshot.git(['config', '--blob', f'{commit}:.gitmodules', '-z', '--list'], repo, check=False, binary=True) or b''
    found = {}
    for item in raw.decode('utf-8', errors='surrogateescape').split('\0'):
        key, _, value = item.partition('\n')
        match = re.fullmatch(r'submodule\.(.*)\.([^.]+)', key, re.S)
        if match:
            found.setdefault(match.group(1), {})[match.group(2).lower()] = value
    by_path = {str(v.get('path', '')).rstrip('/'): (name, v) for name, v in found.items()}
    out = []
    for path in sorted(pinned):
        name, values = by_path.get(path, (None, {}))
        out.append({'path': path, 'commit': pinned[path], 'name': name, 'url': values.get('url') or None,
                    'update': values.get('update')})
    return out


def base_url(repo):
    """What relative submodule URLs are relative to: the repository's address as GitHub's runner has it."""
    origin = snapshot.origin_url(repo)
    name = github.parse_remote(origin)
    return f'https://github.com/{name}' if name else shown(origin or str(repo)).replace('\\', '/')


def resolve_url(url, base):
    """(absolute URL, whether it is a place on this PC that the repository's own address led to)."""
    relative = url.startswith(('./', '../'))
    if relative:
        base, rest = base.rstrip('/'), url
        while rest.startswith(('./', '../')):
            if rest.startswith('./'):
                rest = rest[2:]
                continue
            cut = max(base.rfind('/'), base.rfind(':'))
            if cut < 0 or base[:cut + 1].endswith('://'):
                raise ValueError(f'{url} climbs above {base}')
            base, rest = base[:cut] if base[cut] == '/' else base[:cut + 1], rest[3:]
        url = f'{base}{"" if base.endswith(":") else "/"}{rest}'.rstrip('/')
    if url.startswith('git@github.com:'):  # actions/checkout fetches this form (no other) through https
        url = 'https://github.com/' + url[len('git@github.com:'):]
    return url, relative and not re.match(r'(https?|git|ssh)://|[^/\\]{2,}:(?!//)', url)  # `host:path` is remote, `C:/path` is not


def shown(url):
    """Text without the user names and passwords its URLs may hold."""
    return re.sub(r'(://)[^/\s]*@', r'\1', url)


def valid_name(name):
    """Names become folders below .git/modules (Git itself refuses `..`)."""
    return bool(name) and not re.search(r'[\\\n\r\0:]', name) and not name.startswith('/') and \
        not any(part in ('', '.', '..') for part in name.split('/'))


def folder(url, commit, commits):
    slug = re.sub(r'[^A-Za-z0-9._-]+', '-', re.sub(r'\.git$', '', url.rstrip('/').replace('\\', '/').rsplit('/', 1)[-1]))
    return store.home() / 'submodules' / f'{slug[:40] or "x"}-{hashlib.sha256(url.encode("utf-8", "surrogateescape")).hexdigest()[:12]}' \
        / (commit + {0: '-full', 1: ''}.get(commits, f'-depth{commits}'))


def fetch(item, url, local, commits, stop):
    """The cache entry of a submodule's commit, fetched if needed."""
    place, path = folder(url, item['commit'], commits), item['path']
    entry = store.read_json(place / 'entry.json')
    if entry and entry.get('schema') == SCHEMA and (place / 'git.tar').is_file():
        if store.digest(place / 'git.tar') != entry['sha256']:
            raise SubmoduleError(path, f'its cached copy was changed. Delete {place} so EasyCI fetches it again')
        return place, entry
    place.parent.mkdir(parents=True, exist_ok=True)
    staging = pathlib.Path(tempfile.mkdtemp(prefix='.fetch-', dir=place.parent))
    try:
        gitdir = staging / 'git'
        download(gitdir, url, local, item['commit'], commits, path, stop)
        tree = snapshot.git(['ls-tree', '-r', '-z', item['commit']], gitdir, binary=True)
        entry = {'schema': SCHEMA, 'url': shown(url), 'commit': item['commit'], 'fetch_depth': commits,
                 'symlinks': sum(line.startswith(b'120000 ') for line in tree.split(b'\0')),
                 'submodules': listed(gitdir, item['commit']), 'fetched_at': store.iso()}
        (gitdir / 'config').write_text(CONFIG.format(url=quoted(shown(url))), encoding='utf-8', newline='\n')
        ready = staging / 'ready'
        ready.mkdir()
        pack(gitdir, ready / 'git.tar')
        entry['sha256'] = store.digest(ready / 'git.tar')
        store.write_json(ready / 'entry.json', entry)
        if place.exists():  # an interrupted fetch
            store.make_writable_and_remove(place)
        os.replace(ready, place)
        return place, entry
    except (snapshot.GitError, OSError) as error:
        raise SubmoduleError(path, str(error)) from None
    finally:
        for _ in range(20):  # a Git process that was just stopped may hold a file for a moment
            try:
                store.make_writable_and_remove(staging)
                break
            except OSError:
                time.sleep(0.1)


def run_git(args, cwd, env, stop):
    """Git in a process tree of its own, so that a server that never answers can be given up on: after
    FETCH_S, or when `stop` raises (cancel). Its output goes to a file, as a child of Git that is still
    alive would keep a pipe open."""
    from easyci.backends import WinJob, kill_tree
    windows = os.name == 'nt'
    flags = {'creationflags': snapshot.NO_WINDOW | 0x4} if windows else {'start_new_session': True}  # 0x4: suspended
    tree = WinJob() if windows else None
    deadline = time.monotonic() + FETCH_S
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(snapshot.git_command(args), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=errors, **flags)
        try:
            if tree:
                tree.adopt(process)
            while process.poll() is None:
                stop()
                if time.monotonic() > deadline:
                    raise NoAnswer(f'no answer within {FETCH_S / 60:g} minutes')
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                tree.terminate() if tree else None
                kill_tree(process.pid)
                process.wait(timeout=30)
            if tree:
                tree.close()
        if process.returncode != 0:
            errors.seek(0)
            raise snapshot.GitError(errors.read().decode('utf-8', errors='replace').strip()[-300:])


def network_env(home, local):
    """Git without anything of the user's that could log in somewhere: no helpers (snapshot.git_command),
    prompts, .netrc (found through HOME), settings handed over in variables, or SSH keys (no ssh at all)."""
    env = {k: v for k, v in snapshot.git_env().items()
           if not re.match(r'(GIT_CONFIG_(COUNT|KEY_|VALUE_|PARAMETERS)|GIT_SSH|SSH_)', k, re.I)}
    # Only these transports: never `ext::` commands, and a place on this PC only for a relative URL.
    return {**env, 'GIT_ASKPASS': '', 'HOME': str(home), 'USERPROFILE': str(home),
            'GIT_ALLOW_PROTOCOL': 'http:https:git' + (':file' if local else '')}


def download(gitdir, url, local, commit, commits, path, stop):
    snapshot.git(['init', '--quiet', '--bare', '--template=', str(gitdir)], gitdir.parent,
                 env={'GIT_DEFAULT_REF_FORMAT': 'files', 'GIT_DEFAULT_HASH': 'sha1'})
    home = gitdir.parent / 'home'
    home.mkdir()

    def get(args):
        run_git(['-c', 'gc.auto=0', '-c', 'http.emptyAuth=false', 'fetch', '--quiet', *args], gitdir,
                network_env(home, local), stop)

    def have():
        return snapshot.git(['cat-file', '-e', f'{commit}^{{commit}}'], gitdir, check=False) is not None
    everything = ['--', url, '+refs/heads/*:refs/remotes/origin/*', '+refs/tags/*:refs/tags/*']
    try:
        if commits:
            try:
                get(['--no-tags', f'--depth={commits}', '--', url, commit])
            except NoAnswer:
                raise
            except snapshot.GitError:  # some servers only hand out branches and tags
                get(everything)
        else:
            get(everything)
            if not have():  # pinned to a commit that no branch holds any more
                get(['--', url, commit])
        if not have():
            raise SubmoduleError(path, f'{url} does not have the pinned commit {commit}')
    except snapshot.GitError as error:
        raise SubmoduleError(path, f'could not fetch {commit[:12]} from {url}. EasyCI fetches submodules without your GitHub '
                                   f'login or SSH keys, so a private one fails here. {error}') from None
    snapshot.git(['update-ref', '--no-deref', 'HEAD', commit], gitdir)
    store.remove_file(gitdir / 'FETCH_HEAD')


def quoted(url):
    return '"' + url.replace('\\', '\\\\').replace('"', '\\"') + '"'


def pack(gitdir, dest):
    """The Git folder as a tar that is the same on every PC (no owners, times or Windows modes)."""
    def plain(info):
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ''
        info.mode = 0o755 if info.isdir() else 0o644
        return info
    with tarfile.open(dest, 'w', format=tarfile.PAX_FORMAT) as tar:
        for item in sorted(gitdir.iterdir()):
            tar.add(item, item.name, filter=plain)


def unpack(archive, dest):
    """Not extractall: it joins names with `/`, which Windows refuses in its long-path form."""
    dest = store.long_path(dest)
    with tarfile.open(archive) as tar:
        for member in tar:
            target = dest.joinpath(*member.name.split('/'))
            (target if member.isdir() else target.parent).mkdir(parents=True, exist_ok=True)
            if member.isfile():
                with tar.extractfile(member) as source, open(target, 'wb') as out:
                    shutil.copyfileobj(source, out)


def gather(repo, commit, recursive, commits, stop=lambda: None):
    """Fetch the submodules of a commit: [{name, path, url, commit, tar, sha256, symlinks, fetch_depth,
    modules: [...]}], nested ones under `modules` with recursive. `stop` may raise, to cancel."""
    return gather_listed(listed(repo, commit), base_url(repo), recursive, commits, stop, '', 0)


def gather_listed(items, base, recursive, commits, stop, prefix, level):
    out = []
    for item in items:
        stop()
        where = f'{prefix}{item["path"]}'
        if item['update'] == 'none':  # `git submodule update` leaves it alone
            continue
        if not item['name'] or not item['url']:
            raise SubmoduleError(where, '.gitmodules has no url for it')
        if not valid_name(item['name']):
            raise SubmoduleError(where, f'its name {item["name"]!r} in .gitmodules is not allowed')
        if level >= MAX_DEPTH:
            raise SubmoduleError(where, f'more than {MAX_DEPTH} submodules in one another')
        try:
            url, local = resolve_url(item['url'], base)
        except ValueError as error:
            raise SubmoduleError(where, str(error)) from None
        place, entry = fetch({**item, 'path': where}, url, local, commits, stop)
        out.append({'name': item['name'], 'path': item['path'], 'url': shown(url), 'commit': item['commit'],
                    'tar': str(place / 'git.tar'), 'sha256': entry['sha256'], 'symlinks': entry['symlinks'],
                    'fetch_depth': commits,
                    'modules': gather_listed(entry['submodules'], url, recursive, commits, stop, f'{where}/', level + 1)
                    if recursive else []})
    return out


def flat(modules, prefix=''):
    """(path from the top, module) of every submodule, outer ones first."""
    for module in modules:
        yield prefix + module['path'], module
        yield from flat(module['modules'], f'{prefix}{module["path"]}/')


def checkout(workspace, modules):
    """Check the submodules out into a clone on this PC (the native backend)."""
    for module in modules:
        gitdir = pathlib.Path(snapshot.git(['rev-parse', '--absolute-git-dir'], workspace))
        target = gitdir.joinpath('modules', *module['name'].split('/'))
        unpack(module['tar'], target)
        for key in ('core.filemode', 'core.symlinks', 'core.ignorecase'):  # as Git found this file system to be
            value = snapshot.git(['config', key], workspace, check=False)
            if value:
                snapshot.git(['--git-dir', str(target), 'config', key, value], workspace)
        snapshot.git(['--git-dir', str(target), 'config', 'core.longpaths', 'true'], workspace)
        snapshot.git(['config', f'submodule.{module["name"]}.url', module['url']], workspace)
        snapshot.git(['submodule', '--quiet', 'update', '--init', '--force', '--', module['path']], workspace, timeout=FETCH_S)
        inside = pathlib.Path(workspace, *module['path'].split('/'))
        if snapshot.git(['rev-parse', 'HEAD'], inside, check=False) != module['commit']:
            raise snapshot.GitError(f'submodule {module["path"]} is not at {module["commit"]}')
        checkout(inside, module['modules'])


SCRIPT = """\
sub() {  # folder, name, path, url, commit, tar
  cd "$1"
  d="$(git rev-parse --absolute-git-dir)/modules/$2"
  mkdir -p "$d"
  tar -xf "$6" -C "$d" --no-same-owner
  for k in filemode symlinks ignorecase; do
    v="$(git config "core.$k" || true)"
    [ -z "$v" ] || git --git-dir="$d" config "core.$k" "$v"
  done
  git config "submodule.$2.url" "$4"
  git -c core.hooksPath= -c credential.helper= submodule --quiet update --init --force -- "$3"
  test "$(git -C "$3" rev-parse HEAD)" = "$5" || { echo "submodule $3 is not at $5"; exit 1; }
}
"""


def script(workspace, modules, quote, to_linux):
    """The same as `checkout`, as shell text for a clone inside a Linux distro."""
    lines = []

    def add(folder_, items):
        for m in items:
            lines.append('sub ' + ' '.join(quote(v) for v in (folder_, m['name'], m['path'], m['url'], m['commit'],
                                                               to_linux(m['tar']))))
            add(f'{folder_}/{m["path"]}', m['modules'])
    add(workspace, modules)
    return SCRIPT + '\n'.join(lines) + '\n' if lines else ''
