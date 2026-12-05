"""Read a step's `uses:` value (docs/spec/RUNTIME.md, RT-RES-1 to RT-RES-4).

Four kinds, as GitHub reads them:

- remote: `owner/repo@ref` or `owner/repo/path@ref`;
- local:  `./path`, relative to the workspace when the step starts (RT-RES-2);
- self:   `$/path`, the workflow's own repository at the commit being run, with no `@ref`
          (RT-RES-3, recorded on GitHub 2026-12-05);
- docker: `docker://image[:tag]`.

`parse` returns a dict, or raises `RefError` whose `reason` is an EasyCI unsupported reason.
"""
import re

NAME = re.compile(r'[A-Za-z0-9_.-]+\Z')
SHA = re.compile(r'[0-9a-f]{40}\Z')


class RefError(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def _clean_path(path, text):
    """A path inside a repository: no empty parts, no `..`, no absolute or drive paths."""
    parts = [p for p in path.replace('\\', '/').split('/') if p not in ('', '.')]
    if any(p == '..' for p in parts) or path.startswith('/') or re.match(r'[A-Za-z]:', path):
        raise RefError(f'unsupported_uses:{text}', f'`uses: {text}` points outside the repository')
    return '/'.join(parts)


def parse(text):
    """{'kind', 'text', ...}: remote adds owner, repo, path, ref (and is_sha); local and self add
    path; docker adds image."""
    text = str(text or '').strip()
    if not text:
        raise RefError('unsupported_uses:', '`uses:` is empty')
    if text.startswith('docker://'):
        image = text[len('docker://'):]
        if not image or any(c.isspace() for c in image):
            raise RefError(f'unsupported_uses:{text}', f'`uses: {text}` names no image')
        return {'kind': 'docker', 'text': text, 'image': image}
    if text.startswith('./'):
        if '@' in text:
            raise RefError(f'unsupported_uses:{text}', f'`uses: {text}`: a local action takes no @ref')
        return {'kind': 'local', 'text': text, 'path': _clean_path(text[2:], text)}
    if text.startswith('$/'):
        if '@' in text:
            raise RefError(f'unsupported_uses:{text}', f'`uses: {text}`: a $/ action takes no @ref')
        return {'kind': 'self', 'text': text, 'path': _clean_path(text[2:], text)}
    name, at, ref = text.partition('@')
    parts = name.split('/')
    if not at or not ref or len(parts) < 2 or not all(NAME.match(p) for p in parts[:2]):
        raise RefError(f'unsupported_uses:{text}',
                       f'`uses: {text}` is not owner/repo[/path]@ref, ./path, $/path or docker://image')
    if any(c.isspace() for c in ref):
        raise RefError(f'unsupported_uses:{text}', f'`uses: {text}` has a space in its ref')
    return {'kind': 'remote', 'text': text, 'owner': parts[0], 'repo': parts[1],
            'path': _clean_path('/'.join(parts[2:]), text), 'ref': ref, 'is_sha': bool(SHA.match(ref))}
