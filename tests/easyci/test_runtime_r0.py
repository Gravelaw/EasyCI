"""Slice R0 of the action runtime (docs/spec/RUNTIME.md, section 8): reading `uses:`, resolving and
caching remote actions, loading action.yml, installing Node 24, and the conformance comparison.
No network and no WSL: GitHub, nodejs.org and the distro are stand-ins."""
import hashlib
import importlib.util
import io
import json
import pathlib
import shutil
import tarfile
import tempfile
import unittest
from unittest import mock

import ecsupport
from easyci import doctor
from easyci.actions import metadata, node, refs, resolve

ROOT = ecsupport.ROOT
GOLDEN = ROOT / 'tests' / 'conformance' / 'golden' / '2026-12-05-runner-2.338.2'
SHA = 'a' * 40


def tarball(files, links=(), top='owner-repo-aaaaaaa'):
    """GitHub-style tarball bytes: every path under one top folder."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f'{top}/{name}')
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in links:
            info = tarfile.TarInfo(f'{top}/{name}')
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
    return buf.getvalue()


class FakeSource:
    def __init__(self, files, links=(), sha=SHA):
        self.data, self.sha, self.calls = tarball(files, links), sha, []

    def commit_sha(self, owner, repo, ref):
        self.calls.append(('commit', owner, repo, ref))
        return self.sha

    def tarball(self, owner, repo, sha):
        self.calls.append(('tarball', owner, repo, sha))
        return self.data


class Refs(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(refs.parse('actions/checkout@v7'),
                         {'kind': 'remote', 'text': 'actions/checkout@v7', 'owner': 'actions', 'repo': 'checkout',
                          'path': '', 'ref': 'v7', 'is_sha': False})
        r = refs.parse(f'github/codeql-action/upload-sarif@{SHA}')
        self.assertEqual((r['path'], r['is_sha']), ('upload-sarif', True))
        self.assertEqual(refs.parse('./.github/actions/x')['path'], '.github/actions/x')
        self.assertEqual(refs.parse('$/.github/meson_actions'),
                         {'kind': 'self', 'text': '$/.github/meson_actions', 'path': '.github/meson_actions'})
        self.assertEqual(refs.parse('docker://alpine:3.20')['image'], 'alpine:3.20')

    def test_refused(self):
        for text in ('', 'actions/checkout', 'checkout@v4', '$/x@main', './x@v1', 'a/b/../../c@v1',
                     'docker://', 'a b/c@v1', 'o/r@v 1'):
            with self.subTest(text=text), self.assertRaises(refs.RefError) as caught:
                refs.parse(text)
            self.assertTrue(caught.exception.reason.startswith('unsupported_uses:'))


class Metadata(unittest.TestCase):
    def write(self, text, name='action.yml'):
        folder = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / name).write_text(text, encoding='utf-8')
        return folder

    def test_node_versions_run_on_node24(self):
        # Recorded on GitHub 2026-12-05: node20 and node16 actions are forced onto Node 24.
        for using, warned in (('node24', False), ('node20', True), ('node16', True), ('Node20', True)):
            with self.subTest(using=using):
                meta = metadata.load(self.write(f'runs:\n  using: {using}\n  main: index.js\n'), label='o/r@v1')
                self.assertEqual((meta['kind'], meta['runtime']), ('node', 'node24'))
                self.assertEqual(bool(meta['warnings']), warned)
                if warned:
                    self.assertIn('being forced to run on Node.js 24: o/r@v1', meta['warnings'][0])

    def test_inputs_and_variables(self):
        meta = metadata.load(self.write(
            'inputs:\n  python-version:\n    default: "3.13"\n  flag:\n    default: true\n  must:\n    required: true\n'
            'runs:\n  using: node24\n  main: i.js\n', name='action.yaml'))
        self.assertEqual(meta['inputs'], {'python-version': {'default': '3.13', 'required': False, 'order': 0},
                                          'flag': {'default': 'true', 'required': False, 'order': 1},
                                          'must': {'default': None, 'required': True, 'order': 2}})
        self.assertEqual(metadata.input_variable('python-version'), 'INPUT_PYTHON-VERSION')
        self.assertEqual(metadata.input_variable('my input'), 'INPUT_MY_INPUT')

    def test_composite_needs_shell(self):
        ok = metadata.load(self.write('runs:\n  using: composite\n  steps:\n    - run: echo\n      shell: bash\n'))
        self.assertEqual(ok['kind'], 'composite')
        with self.assertRaises(metadata.MetadataError) as caught:
            metadata.load(self.write('runs:\n  using: composite\n  steps:\n    - run: echo\n'))
        self.assertIn('Required property is missing: shell', str(caught.exception))

    def test_other_kinds_and_errors(self):
        self.assertEqual(metadata.load(self.write('runs:\n  using: docker\n  image: Dockerfile\n'))['kind'], 'docker')
        cases = {'runs:\n  using: deno2\n  main: x\n': 'unsupported_action_runtime:deno2',
                 'name: x\n': 'action_metadata_invalid:', 'runs:\n  using: node24\n': 'action_metadata_invalid:',
                 'runs: [\n': 'action_metadata_invalid:'}
        for text, reason in cases.items():
            with self.subTest(text=text), self.assertRaises(metadata.MetadataError) as caught:
                metadata.load(self.write(text))
            self.assertTrue(caught.exception.reason.startswith(reason), caught.exception.reason)
        empty = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, empty, True)
        with self.assertRaises(metadata.MetadataError) as caught:
            metadata.load(empty)
        self.assertTrue(caught.exception.reason.startswith('action_metadata_missing:'))


class Resolve(ecsupport.EasyCITest):
    FILES = {'action.yml': 'runs:\n  using: composite\n  steps: []\n',
             'sub/action.yml': 'runs:\n  using: node24\n  main: main.js\n', 'sub/main.js': 'console.log(1)\n'}

    def test_resolves_fetches_once_and_records(self):
        source = FakeSource(self.FILES, links=[('sub/link.js', 'main.js')])
        first = resolve.resolve(refs.parse('Owner/Repo/sub@v2'), source)
        self.assertEqual((first['sha'], first['path']), (SHA, 'sub'))
        folder = self.home / 'actions' / 'owner' / 'repo' / SHA
        self.assertEqual(pathlib.Path(first['dir']), folder / 'sub')
        self.assertTrue((folder / 'sub' / 'main.js').is_file())
        self.assertEqual(first['skipped_links'], ['sub/link.js'])
        self.assertEqual(first['digest'], resolve.tree_digest(folder))
        manifest = json.loads((folder.parent / f'{SHA}.json').read_text())
        self.assertEqual((manifest['refs'], manifest['archive_sha256']),
                         (['v2'], hashlib.sha256(source.data).hexdigest()))
        again = resolve.resolve(refs.parse(f'Owner/Repo@{SHA}'), source)  # a SHA pin: no lookup, no download
        self.assertEqual(again['digest'], first['digest'])
        self.assertEqual([c[0] for c in source.calls], ['commit', 'tarball'])
        self.assertIn(f'-> {SHA}', resolve.describe(first))
        self.assertEqual(len(resolve.manifests()), 1)

    def test_changed_cache_is_refused(self):
        source = FakeSource(self.FILES)
        resolve.resolve(refs.parse('o/r@v1'), source)
        (self.home / 'actions' / 'o' / 'r' / SHA / 'action.yml').write_text('changed')
        with self.assertRaises(resolve.ResolveError) as caught:
            resolve.resolve(refs.parse('o/r@v1'), source)
        self.assertTrue(caught.exception.reason.startswith('action_cache_changed:'))

    def test_missing_path_and_unsafe_archive(self):
        with self.assertRaises(resolve.ResolveError) as caught:
            resolve.resolve(refs.parse('o/r/nope@v1'), FakeSource(self.FILES))
        self.assertTrue(caught.exception.reason.startswith('action_not_found:'))
        bad = FakeSource({'../evil': 'x'}, sha='b' * 40)
        with self.assertRaises(resolve.ResolveError) as caught:
            resolve.resolve(refs.parse('o/bad@v1'), bad)
        self.assertEqual(caught.exception.reason, 'action_unsafe_archive')
        self.assertFalse((self.home / 'actions' / 'o' / 'bad' / ('b' * 40)).exists())
        # A drive-qualified name below the top folder would be a drive-relative path on Windows.
        for name in ('sub/D:escaped.txt', 'D:x/y.txt'):
            with self.subTest(name=name), self.assertRaises(resolve.ResolveError) as caught:
                resolve.extract(tarball({name: 'x'}), self.tmp / 'out')
            self.assertEqual(caught.exception.reason, 'action_unsafe_archive')
        self.assertFalse(resolve.inside(self.tmp / 'a' / '..' / '..' / 'b', self.tmp / 'a'))
        self.assertTrue(resolve.inside(self.tmp / 'a' / 'b', self.tmp / 'a'))

    def test_self_reads_the_snapshot(self):
        snap = self.tmp / 'snap'
        (snap / '.github' / 'meson_actions').mkdir(parents=True)
        (snap / '.github' / 'meson_actions' / 'action.yml').write_text('runs:\n  using: composite\n  steps: []\n')
        got = resolve.resolve_self(refs.parse('$/.github/meson_actions'), snap, SHA)
        self.assertEqual((got['sha'], pathlib.Path(got['dir'])), (SHA, snap / '.github' / 'meson_actions'))
        with self.assertRaises(resolve.ResolveError):
            resolve.resolve_self(refs.parse('$/missing'), snap, SHA)


def fake_fetch(files):
    def fetch(url, timeout=0):
        return files[url]
    return fetch


INDEX = json.dumps([{'version': 'v25.1.0'}, {'version': 'v24.22.1'}, {'version': 'v24.22.0'}]).encode()


class Node(ecsupport.EasyCITest):
    def test_release_and_checksum(self):
        sums = ('0' * 64 + '  node-v24.22.1-linux-x64.tar.xz\n' + '1' * 64 + '  node-v24.22.1-win-x64.zip\n').encode()
        fetch = fake_fetch({f'{node.DIST}/index.json': INDEX, f'{node.DIST}/v24.22.1/SHASUMS256.txt': sums})
        self.assertEqual(node.latest_release(fetch=fetch), 'v24.22.1')
        self.assertEqual(node.expected_sha256('v24.22.1', 'node-v24.22.1-win-x64.zip', fetch=fetch), '1' * 64)
        with self.assertRaises(node.NodeError):
            node.expected_sha256('v24.22.1', 'node-v24.22.1-aix.tar.gz', fetch=fetch)

    def test_wsl_install_outcomes(self):
        sums = ('c' * 64 + '  node-v24.22.1-linux-x64.tar.xz\n').encode()
        fetch = fake_fetch({f'{node.DIST}/index.json': INDEX, f'{node.DIST}/v24.22.1/SHASUMS256.txt': sums})
        script = node.wsl_install_script('v24.22.1', 'x64', 'c' * 64)
        self.assertIn('node-v24.22.1-linux-x64.tar.xz', script)
        self.assertIn('ln -sfn "$root/$version" "$root/24"', script)
        for result, error in (((3, 'MISSING xz'), 'apt-get install -y xz-utils'),
                              ((4, 'CHECKSUM c d'), 'Nothing was installed'),
                              ((0, 'v24.22.1'), None)):
            calls = []

            def runner(distro, text, timeout=0, result=result):
                calls.append(text)
                return (0, 'x86_64') if text == 'uname -m' else result
            with self.subTest(result=result):
                if error:
                    with self.assertRaises(node.NodeError) as caught:
                        node.install_wsl('d', fetch=fetch, runner=runner)
                    self.assertIn(error, caught.exception.fix)
                else:
                    done = node.install_wsl('d', fetch=fetch, runner=runner)
                    self.assertEqual((done['backend'], done['version'], done['sha256']), ('wsl:d', 'v24.22.1', 'c' * 64))
                self.assertIn("[ \"$got\" = " + 'c' * 64, calls[-1])

    def test_setup_node_asks_first(self):
        with mock.patch.object(node, 'probe', return_value=None), \
                mock.patch.object(node, 'install', return_value={'backend': 'wsl:d', 'version': 'v24.22.1',
                                                                 'path': '/opt/easyci/node/v24.22.1', 'sha256': 'c'}) as inst:
            code, doc, _ = self.call('setup', '--node', '--backend', 'wsl:d')
            self.assertEqual((code, doc['error']['code']), (2, 'CONSENT_NEEDED'))
            self.assertIn('--yes', doc['error']['fix'])
            inst.assert_not_called()
            code, doc, _ = self.call('setup', '--node', '--backend', 'wsl:d', '--yes')
            self.assertEqual(code, 0, doc)
            self.assertEqual(doc['data']['node'][0]['version'], 'v24.22.1')
            inst.assert_called_once_with('wsl:d')
        with mock.patch.object(node, 'probe', return_value='v24.22.1'), mock.patch.object(node, 'install') as inst:
            code, doc, _ = self.call('setup', '--node', '--backend', 'wsl:d')
            self.assertEqual((code, doc['data']['node'][0]['installed']), (0, False))
            inst.assert_not_called()
        done = {'backend': 'podman:x', 'version': 'v24.22.1', 'path': '/opt/easyci/node/v24.22.1', 'sha256': 'c'}
        with mock.patch.object(node, 'probe', return_value=None), mock.patch.object(node, 'install_wsl', return_value=done) as inst:
            code, doc, _ = self.call('setup', '--node', '--backend', 'podman:x', '--yes')
            self.assertEqual((code, inst.call_args.args, inst.call_args.kwargs['kind']), (0, ('x',), 'podman'))

    def test_no_default_distro_gives_the_fix_not_an_internal_error(self):
        with mock.patch.object(node.wsl, 'default_distro', return_value=None), \
                mock.patch.object(node.wsl, 'wsl_run') as run:
            self.assertIsNone(node.probe('wsl'))
            run.assert_not_called()
            code, doc, _ = self.call('setup', '--node', '--backend', 'wsl', '--yes')
        self.assertEqual((code, doc['error']['code']), (3, 'NODE_INSTALL_FAILED'), doc)
        self.assertIn('--backend wsl:<distro>', doc['error']['fix'])

    def test_doctor_reports_node_per_backend(self):
        found = [{'name': 'd', 'state': 'Running', 'version': '2', 'default': True}]
        with mock.patch.object(node, 'probe', side_effect=lambda b: 'v24.22.1' if b == 'wsl:d' else None):
            checks = doctor.node_checks(['wsl:d', 'native', 'wsl:gone'], found)
        self.assertEqual([(c['id'], c['ok'], c['required']) for c in checks],
                         [('node-runtime:wsl:d', True, False), ('node-runtime:native', False, False)])
        self.assertIn('easyci setup --node --backend native', checks[1]['fix'])


class Compare(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('compare', ROOT / 'tests' / 'conformance' / 'compare.py')
        cls.compare = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.compare)

    def test_linux_and_windows_recordings_agree_once_normalised(self):
        # The recording found the same behaviour on both; the normalisation must not hide or invent any.
        for workflow, job in (('conformance-protocol', 'protocol'), ('conformance-actions', 'javascript'),
                              ('conformance-actions', 'composite')):
            with self.subTest(job=job):
                diffs = self.compare.compare(GOLDEN / workflow / f'{job}-ubuntu-24.04',
                                             GOLDEN / workflow / f'{job}-windows-2025',
                                             ignore=('env.RUNNER_OS', 'platform'))
                self.assertEqual(diffs, [])

    def test_differences_name_their_clauses(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        actual = tmp / 'javascript'
        shutil.copytree(GOLDEN / 'conformance-actions' / 'javascript-ubuntu-24.04', actual)
        logged = actual / 'observations-from-log'
        (logged / 'order.txt').write_text('a:pre\nb:pre\nc:pre\n')
        main = json.loads((logged / 'js-b-main.json').read_text())
        main['env'].pop('INPUT_NOT-DECLARED')  # as if undeclared inputs were dropped
        main['env']['GITHUB_ACTIONS'] = 'true'  # a known difference: never reported
        (logged / 'js-b-main.json').write_text(json.dumps(main))
        (logged / 'js-c-post.json').unlink()
        diffs = self.compare.compare(GOLDEN / 'conformance-actions' / 'javascript-ubuntu-24.04', actual)
        found = {(d['observation'], d['field']): d['clauses'] for d in diffs}
        self.assertEqual(set(found), {('order.txt', '(content)'), ('js-b-main', 'env.INPUT_NOT-DECLARED'),
                                      ('js-c-post', '(observation)')})
        self.assertIn('RT-NODE-3', found[('order.txt', '(content)')])
        self.assertIn('RT-IN-3', found[('js-b-main', 'env.INPUT_NOT-DECLARED')])


if __name__ == '__main__':
    unittest.main()
