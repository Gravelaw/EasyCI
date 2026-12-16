"""Resolve remote actions to a commit and keep them in the action cache (RT-RES-1; spec 11.1).

A remote action `owner/repo[/path]@ref` is resolved to the commit SHA its ref names, downloaded
once as GitHub's tarball of that commit through the user's own `gh` login, and kept under
`%EASYCI_HOME%/actions/<owner>/<repo>/<sha>/`. A manifest next to the folder
(`<sha>.json`) records where it came from and a sha256 digest of its files, and the digest is
checked again every time the folder is used, so a changed cache is never run. The archive itself
(`<sha>.tar.gz`) is kept too: a Linux job unpacks its own copy from it, because a Windows folder
does not keep executable bits or symbolic links.

A `$/` action is the workflow's own repository at the tested commit (RT-RES-3): it is read from
the run's snapshot, so nothing is downloaded. A local `./` action is read from the workspace when
its step starts (RT-RES-2), so it is not resolved here.
"""
import hashlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import tarfile
import tempfile

from easyci import github, store

MANIFEST_SCHEMA = 'easyci-action/2'  # 2: the archive is kept next to the folder


class ResolveError(RuntimeError):
    def __init__(self, reason, message, fix):
        super().__init__(message)
        self.reason, self.fix = reason, fix


def cache_root():
    return store.home() / 'actions'


def action_dir(owner, repo, sha):
    return cache_root() / owner.lower() / repo.lower() / sha


class GhSource:
    """Reads commits and tarballs through the `gh` CLI the user is already logged in with."""

    def commit_sha(self, owner, repo, ref):
        data = github.gh_json(['api', f'repos/{owner}/{repo}/commits/{ref}'], timeout=60)
        sha = (data or {}).get('sha') if isinstance(data, dict) else None
        if not sha:
            raise ResolveError(f'action_not_found:{owner}/{repo}@{ref}',
                               f'GitHub has no commit for {owner}/{repo}@{ref}, or it could not be reached',
                               'Check the name and ref in the workflow, and that `gh auth status` works.')
        return sha

    def tarball(self, owner, repo, sha):
        try:
            result = subprocess.run([*github.gh_command(), 'api', f'repos/{owner}/{repo}/tarball/{sha}'],
                                    capture_output=True, timeout=600, stdin=subprocess.DEVNULL,
                                    creationflags=0x08000000 if os.name == 'nt' else 0)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ResolveError(f'action_download_failed:{owner}/{repo}@{sha}', f'download failed: {error}',
                               'Check the network and `gh auth status`, then run again.') from None
        if result.returncode != 0:
            message = result.stderr.decode('utf-8', errors='replace').strip()
            raise ResolveError(f'action_download_failed:{owner}/{repo}@{sha}', f'download failed: {message}',
                               'Check the network and `gh auth status`, then run again.')
        return result.stdout


def tree_digest(folder):
    """sha256 over every file's relative path and content, in a fixed order. Empty folders and
    the files' modes are not part of it."""
    folder = store.long_path(folder)
    lines = []
    for path in sorted(p for p in folder.rglob('*') if p.is_file()):
        rel = path.relative_to(folder).as_posix()
        lines.append(f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {rel}\n')
    return hashlib.sha256(''.join(lines).encode('utf-8')).hexdigest()


def inside(path, folder):
    """True when path, once made absolute, is folder or below it."""
    try:
        pathlib.Path(os.path.abspath(path)).relative_to(os.path.abspath(folder))
        return True
    except ValueError:
        return False


def extract(data, dest):
    """Unpack GitHub's tarball into dest, dropping its top folder. Only regular files and folders
    are written; anything that would land outside dest is refused. Symbolic links are not
    written (Windows needs special rights for them) and are listed in the result instead."""
    dest = store.long_path(dest)
    skipped = []
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as tar:
        for member in tar.getmembers():
            parts = member.name.replace('\\', '/').split('/')[1:]  # drop "<owner>-<repo>-<sha7>/"
            parts = [p for p in parts if p not in ('', '.')]
            if not parts:
                continue
            # A colon anywhere could make a Windows drive-relative path (`sub/D:x` joins to `D:x`).
            target = dest.joinpath(*parts)
            if ('..' in parts or member.name.startswith('/') or any(':' in p for p in parts)
                    or not inside(target, dest)):
                raise ResolveError('action_unsafe_archive', f'the action archive has an unsafe path: {member.name}',
                                   'This action cannot be used; report it to its authors.')
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as source, open(target, 'wb') as out:
                    shutil.copyfileobj(source, out)
                if member.mode & 0o111 and os.name != 'nt':
                    target.chmod(0o755)
            elif member.issym() or member.islnk():
                skipped.append('/'.join(parts))
    return skipped


def manifest_path(owner, repo, sha):
    return action_dir(owner, repo, sha).with_name(f'{sha}.json')


def archive_path(owner, repo, sha):
    return action_dir(owner, repo, sha).with_name(f'{sha}.tar.gz')


def fetch(owner, repo, sha, source=None, ref=None):
    """The cache folder of owner/repo at sha, downloading it if needed. Returns the manifest."""
    folder, mpath = action_dir(owner, repo, sha), manifest_path(owner, repo, sha)
    archive, manifest = archive_path(owner, repo, sha), store.read_json(mpath)
    if folder.is_dir() and archive.is_file() and manifest and manifest.get('schema') == MANIFEST_SCHEMA:
        if tree_digest(folder) != manifest.get('digest') or store.digest(archive) != manifest.get('archive_sha256'):
            raise ResolveError(f'action_cache_changed:{owner}/{repo}@{sha}',
                               f'the cached copy of {owner}/{repo}@{sha[:12]} no longer matches its digest',
                               f'Delete {folder} (and {archive.name} and {mpath.name} next to it) so EasyCI downloads it again.')
        if ref and ref not in manifest.get('refs', []):
            manifest['refs'] = sorted({*manifest.get('refs', []), ref})
            store.write_json(mpath, manifest)
        return manifest
    data = (source or GhSource()).tarball(owner, repo, sha)
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = pathlib.Path(tempfile.mkdtemp(prefix=f'.{sha[:12]}-', dir=folder.parent))
    try:
        skipped = extract(data, staging)
        digest = tree_digest(staging)
        if folder.exists():  # an interrupted earlier download left a folder without a manifest
            store.make_writable_and_remove(folder)
        staging.rename(folder)
        archive.write_bytes(data)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    manifest = {'schema': MANIFEST_SCHEMA, 'owner': owner, 'repo': repo, 'sha': sha, 'refs': [ref] if ref else [],
                'digest': digest, 'archive_sha256': hashlib.sha256(data).hexdigest(),
                'skipped_links': skipped, 'fetched_at': store.iso()}
    store.write_json(mpath, manifest)
    return manifest


def resolve(parsed, source=None):
    """Resolve a parsed remote reference (refs.parse) to {sha, digest, dir, ...}, fetching it into
    the cache. `dir` is the action's own folder (the repository folder joined with its path)."""
    if parsed['kind'] != 'remote':
        raise ValueError(f'resolve() takes a remote action, not {parsed["kind"]}')
    source = source or GhSource()
    owner, repo, ref = parsed['owner'], parsed['repo'], parsed['ref']
    sha = ref if parsed['is_sha'] else source.commit_sha(owner, repo, ref)
    manifest = fetch(owner, repo, sha, source, ref=ref)
    folder = action_dir(owner, repo, sha)
    action = folder.joinpath(*parsed['path'].split('/')) if parsed['path'] else folder
    if not action.is_dir():
        raise ResolveError(f'action_not_found:{parsed["text"]}',
                           f'{owner}/{repo}@{ref} has no folder {parsed["path"]}',
                           'Check the action path in the workflow.')
    return {'kind': 'remote', 'text': parsed['text'], 'owner': owner, 'repo': repo, 'path': parsed['path'],
            'ref': ref, 'sha': sha, 'digest': manifest['digest'], 'dir': str(action),
            'skipped_links': manifest.get('skipped_links', [])}


def resolve_self(parsed, snapshot_dir, commit):
    """A `$/` action: the folder in the run's snapshot of the tested commit (RT-RES-3)."""
    if parsed['kind'] != 'self':
        raise ValueError(f'resolve_self() takes a $/ action, not {parsed["kind"]}')
    action = pathlib.Path(snapshot_dir).joinpath(*parsed['path'].split('/')) if parsed['path'] else pathlib.Path(snapshot_dir)
    if not action.is_dir():
        raise ResolveError(f'action_not_found:{parsed["text"]}', f'the tested commit has no folder {parsed["path"]}',
                           'Check the path after $/ in the workflow.')
    return {'kind': 'self', 'text': parsed['text'], 'path': parsed['path'], 'sha': commit,
            'digest': tree_digest(action), 'dir': str(action)}


def describe(resolved):
    """One line for the plan and the evidence."""
    if resolved['kind'] == 'remote':
        return f'{resolved["text"]} -> {resolved["sha"]} (sha256 {resolved["digest"][:16]})'
    return f'{resolved["text"]} at {resolved["sha"]} (sha256 {resolved["digest"][:16]})'


def manifests():
    """Every cached action's manifest (for `doctor` and cleaning)."""
    root = cache_root()
    return [json.loads(p.read_text(encoding='utf-8')) for p in sorted(root.glob('*/*/*.json'))] if root.is_dir() else []
