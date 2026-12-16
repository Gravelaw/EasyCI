"""Git access with hygiene settings, repository facts and commit-pinned snapshots.

The bundle/clone/tree-check logic is re-implemented from scripts/ci.py (ingest/prepare).
"""
import os
import pathlib
import re
import shutil
import subprocess
import tempfile

NO_WINDOW = 0x08000000 if os.name == 'nt' else 0  # no console window from a detached parent
SHA = re.compile(r'[0-9a-f]{40}\Z')


class GitError(Exception):
    pass


def git_env():
    env = dict(os.environ)
    env.update({'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_TERMINAL_PROMPT': '0',
                'GIT_OPTIONAL_LOCKS': '0'})
    for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
        env.pop(name, None)
    return env


def git_exe():
    return os.environ.get('EASYCI_GIT') or shutil.which('git') or 'git'


def git_command(args):
    return [git_exe(), '-c', 'core.hooksPath=', '-c', 'credential.helper=', '-c', 'core.autocrlf=false',
            '-c', 'core.longpaths=true', *args]  # paths over 260 characters, as on GitHub's Windows runners


def git(args, cwd, check=True, binary=False, timeout=300, env=None):
    result = subprocess.run(git_command(args), cwd=cwd, env={**git_env(), **(env or {})}, capture_output=True, timeout=timeout,
                            stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if check and result.returncode != 0:
        raise GitError(f'git {args[0]} failed: {result.stderr.decode(errors="replace").strip()[:300]}')
    if binary:
        return result.stdout if result.returncode == 0 else None
    return result.stdout.decode('utf-8', errors='replace').strip() if result.returncode == 0 else None


def repo_root(path):
    out = git(['rev-parse', '--show-toplevel'], path, check=False)
    return pathlib.Path(out).resolve() if out else None


def resolve(repo, ref):
    out = git(['rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}'], repo, check=False)
    return out if out and SHA.fullmatch(out) else None


def current_branch(repo):
    return git(['symbolic-ref', '--quiet', '--short', 'HEAD'], repo, check=False)


def default_branch(repo):
    head = git(['symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD'], repo, check=False)
    if head and '/' in head:
        return head.split('/', 1)[1]
    for name in ('main', 'master'):
        if resolve(repo, f'refs/remotes/origin/{name}') or resolve(repo, f'refs/heads/{name}'):
            return name
    return current_branch(repo) or 'main'


def origin_url(repo):
    return git(['remote', 'get-url', 'origin'], repo, check=False)


def merge_base(repo, commit, branch):
    for ref in (f'refs/remotes/origin/{branch}', f'refs/heads/{branch}'):
        if resolve(repo, ref):
            out = git(['merge-base', commit, ref], repo, check=False)
            if out:
                return out
    return commit


def changed_files(repo, base, commit):
    """Paths changed between base and commit (for workflow `paths:` filters), or None."""
    # -z gives raw NUL-separated names; the default output quotes non-ASCII names in C style.
    out = git(['diff', '--name-only', '--no-renames', '-z', base, commit], repo, check=False, binary=True)
    return None if out is None else [name for name in out.decode('utf-8', errors='replace').split('\0') if name]


def show(repo, commit, path):
    """File bytes at a commit, or None."""
    return git(['show', f'{commit}:{path}'], repo, check=False, binary=True)


def list_tree(repo, commit, path=None):
    # -z: raw names; the default output quotes non-ASCII names ("donn\303\251es.csv").
    args = ['ls-tree', '-r', '--name-only', '-z', commit] + ([path] if path else [])
    out = git(args, repo, check=False, binary=True)
    return [name for name in out.decode('utf-8', errors='replace').split('\0') if name] if out else []


def make_bundle(repo, commit, base, dest):
    """Write a bundle holding exactly commit (refs/heads/candidate) and base; return its tree id."""
    dest = pathlib.Path(dest)
    with tempfile.TemporaryDirectory(prefix='.bundle-', dir=dest.parent) as staging:
        bare = pathlib.Path(staging) / 'source.git'
        git(['init', '--bare', '--quiet', str(bare)], staging)
        git(['fetch', '--quiet', '--no-tags', str(repo), f'{commit}:refs/heads/candidate',
             f'{base}:refs/heads/baseline'], bare)
        git(['bundle', 'create', '--quiet', str(dest), 'refs/heads/candidate', 'refs/heads/baseline'], bare)
        return git(['rev-parse', f'{commit}^{{tree}}'], bare)


def archive(repo, commit, dest):
    """The files of a commit as a .tar.gz with one top folder, like GitHub's own archives."""
    git(['archive', '--format=tar.gz', '--prefix=repository/', '-o', str(dest), commit], repo)


def clone_bundle(bundle, dest, commit, tree, refs=None):
    """Clean clone of the bundle at commit; verifies identity. Submodule folders are left empty.

    `refs` ({ref: sha}) are created after the clone, e.g. refs/remotes/origin/main at the base, so
    scripts that compare with `origin/<default branch>` work as after a full checkout on GitHub."""
    dest = pathlib.Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    git(['clone', '--quiet', '--no-hardlinks', '--no-checkout', '--config', 'core.longpaths=true', str(bundle), str(dest)],
        dest.parent)
    git(['checkout', '--quiet', '--detach', commit], dest)
    if git(['rev-parse', 'HEAD'], dest) != commit or git(['rev-parse', 'HEAD^{tree}'], dest) != tree:
        raise GitError('checkout identity mismatch')
    for ref, sha in (refs or {}).items():
        git(['update-ref', ref, sha], dest)
    return dest


def links_in_tree(repo, commit):
    """Paths of tracked symlinks (120000) at commit."""
    out = git(['ls-tree', '-r', commit], repo, check=False) or ''
    return [line.split('\t', 1)[1] for line in out.splitlines() if line.startswith('120000 ')]
