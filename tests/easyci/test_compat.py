"""Compatibility with workflows as popular repositories write them today (a planner survey of 20
public repositories, 2026-12-05): any version or SHA pin of the actions EasyCI carries out itself,
case-insensitive function names, and honest reasons instead of a crash or a wrong one."""
import unittest

import ecsupport  # noqa: F401 - puts the repository on sys.path, as for the other tests
from easyci import expr, workflow

SHA, BASE = 'a' * 40, 'b' * 40
INP = {'event': 'pull_request', 'ref_name': 'feature', 'default_branch': 'main', 'commit': SHA, 'base': BASE,
       'repository': 'owner/repo'}


def plan(text):
    return {j['id']: j for j in workflow.build_plan([('.github/workflows/ci.yml', text.encode())], {}, dict(INP))['jobs']}


def job_with(steps, extra=''):
    return 'on: pull_request\njobs:\n  j:\n    runs-on: ubuntu-latest\n' + extra + '    steps:\n' + steps


class ActionVersions(unittest.TestCase):
    def test_any_tag_or_sha_pin_of_the_mapped_actions(self):
        pin = '11bd71901bbe5b1630ceea73d27597364c9af683'
        for uses in ('actions/checkout@v4', 'actions/checkout@v7', 'actions/checkout@v7.0.1',
                     f'actions/checkout@{pin}', 'actions/checkout@main'):
            with self.subTest(uses=uses):
                j = plan(job_with(f'      - uses: {uses}\n      - run: echo hi\n'))['j']
                self.assertEqual((j['predicted'], j['steps'][0]['kind']), ('run', 'checkout'))
        for uses, kind in ((f'actions/upload-artifact@{pin}', 'upload-artifact'),
                           ('actions/upload-artifact@v6', 'upload-artifact'),
                           ('actions/download-artifact@v7', 'download-artifact'),
                           ('actions/cache@v5', 'cache'), (f'actions/cache/restore@{pin}', 'cache')):
            with self.subTest(uses=uses):
                with_ = ('        with: {name: out, path: out.txt}\n' if 'artifact' in uses
                         else '        with: {path: x, key: k}\n')
                j = plan(job_with(f'      - uses: {uses}\n{with_}      - run: echo hi\n'))['j']
                self.assertEqual((j['predicted'], j['steps'][0]['kind']), ('run', kind), j.get('predicted_reason'))

    def test_a_mapped_action_without_a_version_is_still_refused(self):
        j = plan(job_with('      - uses: actions/checkout\n      - run: echo hi\n'))['j']
        self.assertEqual(j['predicted_reason'], 'unsupported_uses:actions/checkout (no version)')


class Expressions(unittest.TestCase):
    def test_function_names_are_case_insensitive(self):
        ctx = {'github': {'event_name': 'push'}, 'env': {}}
        self.assertEqual(expr.evaluate(expr.parse("toJson(github.event_name)"), ctx), '"push"')
        self.assertEqual(expr.evaluate(expr.parse("Contains('abc', 'B')"), ctx), True)
        self.assertEqual(expr.evaluate(expr.parse("STARTSWITH('abc', 'a')"), ctx), True)
        self.assertTrue(expr.condition('Always()', {**ctx, 'status': 'failure'}))
        with self.assertRaises(expr.Unsupported):
            expr.parse('toYaml(github)')  # still only the functions EasyCI knows


class HonestReasons(unittest.TestCase):
    def test_env_given_as_one_expression_is_unsupported_not_a_crash(self):
        # scikit-learn's unit-tests.yml crashed planning with AttributeError.
        cases = {'job env': ('    env: ${{ fromJSON(needs.x.outputs.env) }}\n', ''),
                 'workflow env': ('', 'env: ${{ fromJSON(vars.ENV) }}\n')}
        for where, (job_extra, wf_extra) in cases.items():
            with self.subTest(where=where):
                text = ('on: pull_request\n' + wf_extra + 'jobs:\n  j:\n    runs-on: ubuntu-latest\n' + job_extra +
                        '    steps:\n      - run: echo hi\n')
                j = plan(text)['j']
                self.assertEqual(j['predicted'], 'unsupported')
                self.assertTrue(j['predicted_reason'].startswith(f'unsupported_expression:{where} as one expression'),
                                j['predicted_reason'])
        j = plan(job_with('      - run: echo hi\n        env: ${{ fromJSON(x) }}\n'))['j']
        self.assertTrue(j['predicted_reason'].startswith('unsupported_expression:step env as one expression'))

    def test_a_reusable_workflow_call_says_so(self):
        text = ('on: pull_request\njobs:\n  j:\n    uses: ./.github/workflows/build.yml\n'
                '    with: {target: linux}\n')
        j = plan(text)['j']
        self.assertEqual((j['predicted'], j['predicted_reason']),
                         ('unsupported', 'unsupported_reusable_workflow:./.github/workflows/build.yml'))
        # An easyci.yml command replaces the job's steps, so the reusable workflow is never needed
        # and the override keeps working (review finding).
        cfg = workflow.load_config('jobs:\n  j:\n    backend: native\n    command: make test\n')
        j = {x['id']: x for x in workflow.build_plan([('.github/workflows/ci.yml', text.encode())], cfg,
                                                     dict(INP))['jobs']}['j']
        self.assertEqual((j['predicted'], j.get('predicted_reason')), ('run', None))
        self.assertEqual([s['run'] for s in j['steps']], ['make test'])


if __name__ == '__main__':
    unittest.main()
