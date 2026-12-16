"""Git submodules in checkout (spec section 19.1, item 3), with repositories on this PC as the remotes."""
import os
import re
import unittest
from unittest import mock

import ecsupport
from easyci import store, submodules

JOB = 'on: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n'


class Urls(unittest.TestCase):
    def test_resolve_url(self):
        gh = 'https://github.com/o/r'
        for url, base, want in (
                ('https://x.org/a.git', gh, ('https://x.org/a.git', False)),
                ('git@github.com:o/lib.git', gh, ('https://github.com/o/lib.git', False)),
                ('ssh://git@github.com/o/lib', gh, ('https://github.com/o/lib', False)),
                ('../lib.git', gh, ('https://github.com/o/lib.git', False)),
                ('../../p/lib', gh, ('https://github.com/p/lib', False)),
                ('./nested', gh, ('https://github.com/o/r/nested', False)),
                ('../lib', 'git@host.org:o/r', ('git@host.org:o/lib', False)),
                ('../../lib', 'git@host.org:o/r', ('git@host.org:lib', False)),
                ('../lib', 'C:/work/repo', ('C:/work/lib', True)),
                ('../lib', '/work/repo/', ('/work/lib', True)),
                # a place on this PC that the repository names itself is not allowed (GitHub has none)
                ('C:/secret', 'C:/work/repo', ('C:/secret', False)), ('file:///secret', gh, ('file:///secret', False))):
            with self.subTest(url=url, base=base):
                self.assertEqual(submodules.resolve_url(url, base), want)
        with self.assertRaises(ValueError):
            submodules.resolve_url('../../../x', gh)

    def test_names_and_modes(self):
        self.assertTrue(submodules.valid_name('numpy/_core/src/highway'))
        for bad in ('', '../x', 'a/../b', '/a', 'a\\b', 'C:x', 'a//b', 'a\nb'):
            self.assertFalse(submodules.valid_name(bad), bad)
        self.assertEqual([submodules.mode(v) for v in (None, False, True, 'TRUE', 'recursive', 'no')],
                         [None, None, 'true', 'true', 'recursive', None])
        self.assertEqual(submodules.shown('https://me:pw@h.org/a'), 'https://h.org/a')


class SubmoduleTest(ecsupport.EasyCITest):
    def add(self, repo, url, path, name=None):
        """Pin the head of the repository at url (relative to this one) as a submodule."""
        head = self.git(self.tmp / url.rsplit('/', 1)[-1], 'rev-parse', 'HEAD')
        with open(repo / '.gitmodules', 'a', encoding='utf-8', newline='\n') as handle:
            handle.write(f'[submodule "{name or path}"]\n\tpath = {path}\n\turl = {url}\n')
        self.git(repo, 'add', '.gitmodules')
        self.git(repo, 'update-index', '--add', '--cacheinfo', f'160000,{head},{path}')
        self.git(repo, 'commit', '-q', '-m', f'add {path}')
        return head

    def library(self, name, files):
        repo = self.make_repo(None, files, name=name)
        (repo / 'second.txt').write_text('2\n')
        self.git(repo, 'add', '-A')
        self.git(repo, 'commit', '-q', '-m', 'second')
        return repo

    def project(self, steps, name='repo'):
        """A project with lib (which has `deep` as its own submodule) at third_party/lib."""
        if not (self.tmp / 'lib').exists():
            self.library('deep', {'deep.txt': 'deep\n'})
            lib = self.library('lib', {'lib.txt': 'lib\n', 'act/action.yml': 'runs: {using: composite, steps: ['
                                       '{run: echo from-lib-action, shell: bash}]}\n'})
            self.add(lib, '../deep', 'sub dir/deep', 'deep')
        repo = self.make_repo(JOB + steps, {'a.txt': 'a\n'}, name=name)
        self.add(repo, '../lib', 'third_party/lib')
        return repo

    def go(self, repo):
        run = self.start(repo, '--no-report')
        _, data = self.wait(run['run_id'])
        log = self.run_dir(run['run_id']) / 'jobs' / 'j' / 'log.txt'
        return data, log.read_text(encoding='utf-8') if log.exists() else ''


class Submodules(SubmoduleTest):
    def test_true_and_recursive(self):
        steps = """\
      - uses: actions/checkout@v4
        with: {submodules: %s}
      - run: |
          test "$(cat third_party/lib/lib.txt)" = lib
          test "$(git submodule status | cut -c1)" = " "
          test -z "$(git status --porcelain)"
          test "$(git -C third_party/lib rev-list --count HEAD)" = %s
          git -C third_party/lib log -1 --format=%%s
          if [ -e "third_party/lib/sub dir/deep/deep.txt" ]; then echo nested-is-there; else echo nested-is-empty; fi
      - uses: ./third_party/lib/act
"""
        for options, count, nested, number in (('true', 1, 'nested-is-empty', 1), ('recursive', 1, 'nested-is-there', 2),
                                               ('recursive, fetch-depth: 0', 3, 'nested-is-there', 2)):
            with self.subTest(options=options):
                data, log = self.go(self.project(steps % (options, count), name=re.sub(r'\W+', '-', options)))
                self.assertEqual(data['state'], 'passed', log)
                self.assertIn(f'\n{nested}\n', log)
                self.assertIn('\nfrom-lib-action\n', log)
                recorded = store.read_json(self.run_dir(data['run_id']) / 'run.json')['submodules']
                self.assertEqual([r['path'] for r in recorded], ['third_party/lib', 'third_party/lib/sub dir/deep'][:number])
                self.assertRegex(recorded[0]['commit'] + recorded[0]['sha256'], r'^[0-9a-f]{104}$')

    def test_without_submodules_the_folder_is_empty(self):
        data, log = self.go(self.project('      - uses: actions/checkout@v4\n'
                                         '      - run: test -d third_party/lib && test -z "$(ls -A third_party/lib)"\n'))
        self.assertEqual(data['state'], 'passed', log)
        self.assertFalse((store.home() / 'submodules').exists(), 'nothing was fetched')

    def test_the_second_run_needs_no_remote_and_checks_the_copy(self):
        steps = '      - uses: actions/checkout@v4\n        with: {submodules: true, path: src}\n      - run: cat src/third_party/lib/lib.txt\n'
        repo = self.project(steps)
        self.assertEqual(self.go(repo)[0]['state'], 'passed')
        store.make_writable_and_remove(self.tmp / 'lib')
        self.assertEqual(self.go(repo)[0]['state'], 'passed')
        tar = next((store.home() / 'submodules').rglob('git.tar'))
        tar.write_bytes(tar.read_bytes() + b'\0')
        data, log = self.go(repo)
        self.assertEqual(data['jobs'][0]['reason'], 'submodule_unavailable:third_party/lib', log)
        self.assertIn('its cached copy was changed', log)

    def test_what_cannot_be_fetched_never_passes(self):
        steps = '      - uses: actions/checkout@v4\n        continue-on-error: true\n        with: {submodules: true}\n'
        repo = self.project(steps)
        (repo / '.gitmodules').write_text('[submodule "x"]\n\tpath = third_party/lib\n\turl = ../nothing-here\n')
        self.git(repo, 'commit', '-q', '-m', 'wrong url', '.gitmodules')
        data, log = self.go(repo)
        self.assertEqual((data['state'], data['jobs'][0].get('reason')), ('failed', 'submodule_unavailable:third_party/lib'), log)
        self.assertIn('could not fetch', log)
        (repo / '.gitmodules').write_text('')
        self.git(repo, 'commit', '-q', '-m', 'no url', '.gitmodules')
        data, log = self.go(repo)
        self.assertIn('.gitmodules has no url for it', log)
        # an absolute path on this PC: Git itself must refuse the transport
        (repo / '.gitmodules').write_text(f'[submodule "x"]\n\tpath = third_party/lib\n\turl = {(self.tmp / "lib").as_posix()}\n')
        self.git(repo, 'commit', '-q', '-m', 'a path', '.gitmodules')
        data, log = self.go(repo)
        self.assertEqual(data['state'], 'failed')
        self.assertIn('not allowed', log)


@unittest.skipUnless(os.environ.get('EASYCI_INTEGRATION') and os.environ.get('EASYCI_TEST_DISTRO'),
                     'set EASYCI_INTEGRATION=1 and EASYCI_TEST_DISTRO=<a disposable distro>')
class RealWsl(SubmoduleTest):
    def test_recursive_in_a_distro(self):
        with mock.patch.dict(os.environ):
            os.environ.pop('EASYCI_WSL', None)
            repo = self.project("""\
      - uses: actions/checkout@v4
        with: {submodules: recursive}
      - run: |
          cat "third_party/lib/sub dir/deep/deep.txt"
          test -z "$(git status --porcelain)$(git -C third_party/lib status --porcelain)"
          git submodule status --recursive
          git submodule foreach --recursive 'git config core.filemode'
""")
            code, doc, _ = self.call('run', '--repo', repo, '--backend', f'wsl:{os.environ["EASYCI_TEST_DISTRO"]}', '--no-report')
            self.assertEqual(code, 0, doc)
            _, data = self.wait(doc['data']['run_id'], timeout=600)
            log = (self.run_dir(doc['data']['run_id']) / 'jobs/j/log.txt').read_text(encoding='utf-8')
            self.assertEqual(data['state'], 'passed', log)
            self.assertIn('\ndeep\n', log)


if __name__ == '__main__':
    unittest.main()
