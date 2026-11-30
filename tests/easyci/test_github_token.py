"""github.token, which EasyCI has none of, is refused unless easyci.yml says what to use
(github_token: none or env); github.event.before is the run's base commit on a push."""
import json
import os
import unittest
from unittest import mock

from ecsupport import EasyCITest
from easyci import workflow
from easyci.workflow import ConfigError

SHA, BASE = 'a' * 40, 'b' * 40
INP = {'event': 'pull_request', 'ref_name': 'feature', 'default_branch': 'main', 'commit': SHA, 'base': BASE,
       'repository': 'owner/repo'}
TOKEN_JOB = ('on: [push, pull_request]\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n'
             '      - run: echo "tok=[$T]"\n        env: {T: "${{ github.token }}"}\n')


def plan_job(text, cfg=None, **inp):
    plan = workflow.build_plan([('.github/workflows/ci.yml', text.encode())], cfg or {}, {**INP, **inp})
    return plan, {j['id']: j for j in plan['jobs']}['j']


class Planning(unittest.TestCase):
    def test_github_token_needs_a_setting(self):
        _, job = plan_job(TOKEN_JOB)
        self.assertEqual((job['predicted'], job['predicted_reason']), ('unsupported', 'unsupported_expression:github.token'))
        for mode in ('none', 'env'):
            with self.subTest(mode=mode):
                plan, job = plan_job(TOKEN_JOB, workflow.load_config(f'github_token: {mode}\n'))
                self.assertEqual(job['predicted'], 'run')
                self.assertEqual((plan['github_token'], plan['github']['token']), (mode, ''))  # never a real token
        # The index form counts too, and a name that only starts with "token" does not.
        _, job = plan_job(TOKEN_JOB.replace('github.token', "github['token']"))
        self.assertEqual(job['predicted_reason'], 'unsupported_expression:github.token')
        _, job = plan_job(TOKEN_JOB.replace('github.token', 'github.tokens'))
        self.assertEqual(job['predicted_reason'], 'unsupported_expression:github.tokens')

    def test_every_real_reference_counts_and_a_quoted_name_does_not(self):
        steps = '    steps:\n      - run: echo hi\n'
        head = 'on: [push, pull_request]\n'
        cases = {  # review findings: bare conditions and inherited env were missed; a string literal was not one
            'bare step if': head + 'jobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n'
                            "      - run: echo hi\n        if: github.token != ''\n",
            'bare job if': head + "jobs:\n  j:\n    runs-on: ubuntu-latest\n    if: github.token != ''\n" + steps,
            'workflow env': head + 'env: {T: "${{ github.token }}"}\njobs:\n  j:\n    runs-on: ubuntu-latest\n' + steps,
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                plan, job = plan_job(text)
                self.assertEqual((job['predicted'], job['predicted_reason']),
                                 ('unsupported', 'unsupported_expression:github.token'))
                plan, job = plan_job(text, workflow.load_config('github_token: none\n'))
                self.assertNotEqual(job['predicted'], 'unsupported')
                self.assertTrue(job['uses_github_token'])
        _, job = plan_job('on: [push, pull_request]\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n'
                          """      - run: echo "${{ 'github.token' }}"\n""")
        self.assertEqual((job['predicted'], job['uses_github_token']), ('run', False))

    def test_containers_and_services_cannot_take_the_token(self):
        # They are resolved while planning, before there is a token, so the value would be empty.
        cfg = workflow.load_config('github_token: env\ncontainer_backend: podman:pod\n')
        reason = ('unsupported_container:github.token in container or service settings '
                  '(they are resolved before the run has a token)')
        for spec in ('    container: {image: "alpine:3", env: {T: "${{ github.token }}"}}\n',
                     '    services: {db: {image: "postgres:16", env: {T: "${{ github.token }}"}}}\n'):
            with self.subTest(spec=spec.split(':')[0].strip()):
                text = ('on: [push, pull_request]\njobs:\n  j:\n    runs-on: ubuntu-latest\n' + spec +
                        '    steps:\n      - run: echo hi\n')
                _, job = plan_job(text, cfg)
                self.assertEqual((job['predicted'], job['predicted_reason']), ('unsupported', reason))
        # The steps of a container job may still read it: they are evaluated at run time.
        text = ('on: [push, pull_request]\njobs:\n  j:\n    runs-on: ubuntu-latest\n    container: alpine:3\n'
                '    steps:\n      - run: echo "$T"\n        env: {T: "${{ github.token }}"}\n')
        _, job = plan_job(text, cfg)
        self.assertEqual((job['predicted'], job['uses_github_token']), ('run', True))

    def test_the_supervisor_refuses_a_token_job_without_github_token(self):
        # A Task Scheduler launch passes only EASYCI_* settings, so the CLI's own check is not enough.
        from types import SimpleNamespace
        from easyci.supervisor import Supervisor
        fake = SimpleNamespace(plan={'github_token': 'env'})
        job = {'skip': False, 'unsupported': [], 'uses_github_token': True}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('GITHUB_TOKEN', None)
            self.assertEqual(Supervisor.check_job(fake, job, {}, {})[:2], ('unsupported', 'missing_env:GITHUB_TOKEN'))

    def test_github_token_setting_is_validated(self):
        for value in ('none', 'env'):
            workflow.load_config(f'github_token: {value}\n')
        for value in ('yes', 'true', '"ghp_x"'):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                workflow.load_config(f'github_token: {value}\n')

    def test_event_before_is_the_base_on_a_push(self):
        text = ('on: [push, pull_request]\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n'
                '      - run: git diff "$B" HEAD\n        env: {B: "${{ github.event.before }}"}\n')
        plan, job = plan_job(text, event='push', ref_name='main')
        self.assertEqual((job['predicted'], plan['github']['event']['before']), ('run', BASE))
        plan, job = plan_job(text)  # a pull request has no `before`: empty, as on GitHub's opened event
        self.assertEqual((job['predicted'], plan['github']['event'].get('before')), ('run', None))


class Runs(EasyCITest):
    def run_token_job(self, cfg):
        repo = self.make_repo(TOKEN_JOB, {'easyci.yml': cfg}, remote='https://github.com/owner/repo.git')
        os.environ['EASYCI_FAKE_PROBES'] = json.dumps({'git': 'git version 2.50'})
        return repo, self.call('run', '--repo', repo, '--backend', 'native', '--no-report', '--event', 'push')

    def test_none_gives_an_empty_token(self):
        os.environ['GITHUB_TOKEN'] = 'ghs_unused-host-token-123'
        _, (code, doc, err) = self.run_token_job('github_token: none\n')
        self.assertEqual(code, 0, (doc, err))
        code, data = self.wait(doc['data']['run_id'])
        self.assertEqual((code, data['state']), (0, 'passed'), data)
        log = (self.run_dir(data['run_id']) / 'jobs/j/log.txt').read_text()
        self.assertIn('tok=[]', log)

    def test_env_passes_the_host_token_masked_and_never_stores_it(self):
        secret = 'ghs_easyci-test-token-Q7'
        os.environ['GITHUB_TOKEN'] = secret
        _, (code, doc, err) = self.run_token_job('github_token: env\n')
        self.assertEqual(code, 0, (doc, err))
        code, data = self.wait(doc['data']['run_id'])
        self.assertEqual((code, data['state']), (0, 'passed'), data)
        rd = self.run_dir(data['run_id'])
        self.assertIn('tok=[***]', (rd / 'jobs/j/log.txt').read_text())  # the step got it; the log masks it
        for path in rd.rglob('*'):
            if path.is_file():
                self.assertNotIn(secret.encode(), path.read_bytes(), path)

    def test_env_without_a_token_refuses_to_start(self):
        os.environ.pop('GITHUB_TOKEN', None)
        _, (code, doc, _) = self.run_token_job('github_token: env\n')
        self.assertEqual((code, doc['error']['code']), (3, 'GITHUB_TOKEN_MISSING'))
        self.assertIn('github_token: none', doc['error']['fix'])


if __name__ == '__main__':
    unittest.main()
