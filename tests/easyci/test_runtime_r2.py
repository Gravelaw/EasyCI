"""Slice R2 of the action runtime (docs/spec/RUNTIME.md, RT-NODE): JavaScript actions with their `pre`,
`main` and `post`, on the native backend with this PC's own Node. `gh` is a stand-in."""
import json
import os
import shutil
import unittest
from unittest import mock

from test_runtime_r1 import ActionTest, COMPOSITE
from easyci import explain, store
from easyci.actions import node, plan

NODE = shutil.which('node')
# Prints `<phase> <name>` with what it sees, and does what INPUT_DO says.
SCRIPT = """\
const fs = require('fs');
const env = process.env, phase = __filename.split(/[\\\\/]/).pop().replace('.js', '');
const state = Object.keys(env).filter(k => k.startsWith('STATE_')).map(k => k.slice(6) + '=' + env[k]).sort();
console.log(`${phase} ${env.INPUT_NAME} [${state}] status=${env.INPUT_STATUS} action=${env.GITHUB_ACTION}`);
fs.appendFileSync(env.GITHUB_STATE, `${phase}=${env.INPUT_NAME}\\n`);
if (phase === 'main') fs.appendFileSync(env.GITHUB_OUTPUT, `out=${env.INPUT_NAME}-out\\n`);
if (phase === 'main') fs.appendFileSync(env.GITHUB_ENV, `FROM_MAIN=${env.INPUT_NAME}\\n`);
if ((env.INPUT_FAIL || '').split(' ').includes(phase)) process.exit(7);
"""
INPUTS = "inputs: {name: {required: true}, fail: {}, status: {default: '${{ job.status }}'}}\n"


def action(*phases, extra=''):
    return INPUTS + 'runs:\n  using: node24\n' + ''.join(f'  {p}: {p}.js\n' for p in phases) + extra


class JsTest(ActionTest):
    def js(self, path, *phases, extra='', repo='acme/tools'):
        self.remote(f'{path}/action.yml', action(*phases, extra=extra), repo)
        for phase in phases:
            self.remote(f'{path}/{phase}.js', SCRIPT, repo)

    def local_js(self, path, *phases, extra=''):
        return {f'{path}/action.yml': action(*phases, extra=extra), **{f'{path}/{p}.js': SCRIPT for p in phases}}

    def make(self, steps, files=None, name='repo', config=None):
        files = {**(files or {}), **({'easyci.yml': config} if config else {})}
        return self.make_repo(f'on: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n{steps}', files, name=name)


class Planning(JsTest):
    def plan(self, *args, **kwargs):
        _, doc, _ = self.call('plan', '--repo', self.make(*args, **kwargs), '--backend', 'native')
        data = doc.get('data') or doc['error'].get('data')
        return data['jobs'][0]

    def test_the_plan_names_the_files_of_every_phase(self):
        self.js('a', 'pre', 'main', 'post', extra='  post-if: success()\n')
        job = self.plan('      - {uses: acme/tools/a@v1, with: {name: x}}\n')
        step = job['steps'][0]
        self.assertEqual((job['predicted'], step['kind'], step['runs']),
                         ('run', 'javascript', {'pre': 'pre.js', 'main': 'main.js', 'post': 'post.js',
                                                'post-if': 'success()', 'deprecated': False}))

    def test_a_default_that_is_not_used_is_not_checked(self):
        self.remote('a/action.yml', "inputs: {token: {default: '${{ github.token }}'}}\nruns: {using: node24, main: m.js}\n")
        job = self.plan('      - {uses: acme/tools/a@v1, with: {TOKEN: x}}\n')
        self.assertEqual(job['predicted'], 'run', job['unsupported'])
        job = self.plan('      - {uses: acme/tools/a@v1}\n', name='used')
        self.assertEqual(job['unsupported'], ['unsupported_expression:github.token (used by acme/tools/a@v1)'])
        job = self.plan('      - {uses: acme/tools/a@v1}\n', name='none', config='github_token: none\n')
        self.assertEqual(job['predicted'], 'run', job['unsupported'])

    def test_actions_that_need_a_service_of_github(self):
        for n, uses in enumerate(('actions/upload-artifact/merge@v4', 'github/codeql-action/init@v3', 'actions/attest-sbom@v2')):
            job = self.plan(f'      - uses: {uses}\n', name=f'r{n}')
            self.assertEqual(job['unsupported'], [f'unsupported_uses:{uses} (it needs a service only GitHub has)'])

    def test_phases_of_nested_actions(self):
        js = {'runs': {'pre': 'x', 'main': 'y'}, 'action': {'kind': 'remote'}}
        outer = {'steps': [js], 'action': {'kind': 'remote'}}
        self.assertTrue(plan.has_phase(outer, 'pre'))
        self.assertFalse(plan.has_phase(outer, 'post'))
        self.assertFalse(plan.has_phase({**outer, 'action': {'kind': 'local'}}, 'pre'))


@unittest.skipUnless(NODE, 'needs node')
class Running(JsTest):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, EASYCI_NODE=NODE)
        patcher.start()
        self.addCleanup(patcher.stop)

    def go(self, steps, files=None, name='repo', config=None):
        run = self.start(self.make(steps, files, name, config), '--no-report')
        _, data = self.wait(run['run_id'])
        folder = self.run_dir(run['run_id']) / 'jobs' / 'j'
        log = (folder / 'log.txt').read_text(encoding='utf-8') if (folder / 'log.txt').exists() else ''
        return data, log, store.read_json(folder / 'job.json')

    def phases(self, log):
        return [line.split(' status')[0] for line in log.splitlines() if line.startswith(('pre ', 'main ', 'post '))]

    def test_order_state_and_contexts(self):
        self.js('all', 'pre', 'main', 'post')
        self.js('late', 'main', 'post')
        steps = ('      - {uses: acme/tools/late@v1, id: l, with: {name: l}}\n'
                 '      - {uses: acme/tools/all@v1, id: a, with: {name: a}}\n'
                 '      - {uses: $/own, if: false, with: {name: s}}\n'
                 '      - run: test "${{ steps.a.outputs.out }}$FROM_MAIN" = a-outa && echo steps-ran\n')
        data, log, job = self.go(steps, self.local_js('own', 'pre', 'main', 'post'))
        self.assertEqual(data['state'], 'passed', log)
        # `pre` runs even for a step that is skipped; `post` in the opposite order of each action's first phase
        self.assertEqual(self.phases(log), ['pre a []', 'pre s []', 'main l []', 'main a [pre=a]', 'post l [main=l]',
                                            'post s [pre=s]', 'post a [main=a,pre=a]'])
        self.assertIn('post a [main=a,pre=a] status=success action=a', log)
        self.assertLess(log.index('steps-ran'), log.index('post l'))
        self.assertEqual([s['index'] for s in job['steps']], ['pre-2', 'pre-3', 1, 2, 3, 4, 'post-1', 'post-3', 'post-2'])

    def test_a_failing_main_still_gets_its_post(self):
        self.js('a', 'main', 'post')
        self.js('b', 'main', 'post', extra="  post-if: success()\n")
        self.js('c', 'main', 'post', extra="  post-if: failure()\n")
        steps = ('      - {uses: acme/tools/b@v1, with: {name: b}}\n      - {uses: acme/tools/c@v1, with: {name: c}}\n'
                 '      - {uses: acme/tools/a@v1, with: {name: a, fail: main}}\n      - run: echo not-reached\n')
        data, log, _ = self.go(steps)
        self.assertEqual(self.phases(log), ['main b []', 'main c []', 'main a []', 'post a [main=a]', 'post c [main=c]'])
        self.assertIn('post a [main=a] status=failure', log)
        self.assertEqual((data['state'], data['jobs'][0]['failed_step']['index']), ('failed', 3))
        self.assertNotIn('\nnot-reached', log)

    def test_a_failing_pre_or_post_fails_the_job(self):
        self.js('a', 'pre', 'main', 'post')
        data, log, _ = self.go('      - {uses: acme/tools/a@v1, with: {name: a, fail: pre}}\n      - run: echo not-reached\n')
        self.assertEqual((data['state'], data['jobs'][0]['failed_step']['index']), ('failed', 'pre-1'), log)
        self.assertEqual(self.phases(log), ['pre a []', 'post a [pre=a]'])
        _, doc, _ = self.call('explain', data['run_id'])
        self.assertIn('failed before the first step (`Pre Run acme/tools/a@v1`)', doc['data']['summary'])
        self.assertTrue(any('pre a' in line for line in doc['data']['excerpt']), doc['data'])
        data, log, _ = self.go('      - {uses: acme/tools/a@v1, with: {name: a, fail: post}}\n', name='post')
        self.assertEqual((data['state'], data['jobs'][0]['failed_step']['index']), ('failed', 'post-1'), log)
        self.assertIn('stopped after the last step', explain.plain(store.read_json(self.run_dir(data['run_id']) / 'run.json')))
        data, log, _ = self.go('      - {uses: acme/tools/a@v1, continue-on-error: true, with: {name: a, fail: pre main post}}\n',
                               name='allowed')
        self.assertEqual(data['state'], 'passed', log)
        self.assertEqual(len(self.phases(log)), 3)

    def test_conditions_see_the_steps_own_env(self):
        self.js('a', 'main', 'post', extra="  post-if: env.KEEP == 'true'\n")
        data, log, _ = self.go("      - {uses: acme/tools/a@v1, env: {KEEP: 'true'}, with: {name: a, fail: post}}\n"
                               '      - {uses: acme/tools/a@v1, with: {name: b, fail: post}}\n')
        self.assertEqual((data['state'], data['jobs'][0]['failed_step']['index']), ('failed', 'post-1'), log)
        self.assertEqual(self.phases(log)[2:], ['post a [main=a]'])

    def test_no_post_without_an_earlier_phase(self):
        self.js('a', 'main', 'post')
        self.js('never', 'pre', 'main', 'post', extra="  pre-if: runner.os == 'Plan9'\n")
        data, log, _ = self.go('      - {uses: acme/tools/a@v1, with: {name: a}}\n'
                               '      - {uses: acme/tools/never@v1, with: {name: n}}\n'
                               '      - {uses: acme/tools/never@v1, if: false, with: {name: skipped}}\n')
        self.assertEqual(data['state'], 'passed', log)
        # a skipped `pre` does not give the action an earlier turn either
        self.assertEqual(self.phases(log), ['main a []', 'main n []', 'post n [main=n]', 'post a [main=a]'])

    def test_a_composite_action_is_worked_out_again_in_each_phase(self):
        self.js('js', 'pre', 'main', 'post')
        self.remote('outer/action.yml', "inputs: {who: {}, st: {default: '${{ job.status }}'}}\nruns:\n  using: composite\n"
                    "  steps:\n    - {uses: $/js, with: {name: '${{ inputs.who }}-${{ inputs.st }}'}}\n")
        steps = ("      - {uses: acme/tools/outer@v1, timeout-minutes: 0.05, with: {who: '${{ env.V }}'}}\n"
                 '      - run: sleep 4; exit 1\n')
        repo = self.make_repo(f'on: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n    env: {{V: jobval}}\n    steps:\n{steps}')
        run = self.start(repo, '--no-report')
        _, data = self.wait(run['run_id'])
        log = (self.run_dir(run['run_id']) / 'jobs' / 'j' / 'log.txt').read_text(encoding='utf-8')
        self.assertEqual([line.split(' [')[0] for line in self.phases(log)],
                         ['pre jobval-success', 'main jobval-success', 'post jobval-failure'], log)
        self.assertNotIn('exceeded its timeout', log)  # `post` has a limit of its own

    def test_github_script_can_be_planned(self):
        self.remote('a/action.yml', "inputs: {debug: {default: \"${{ runner.debug == '1' }}\"}}\nruns: {using: node24, main: m.js}\n")
        self.remote('a/m.js', "console.log('debug=' + process.env.INPUT_DEBUG)\n")
        data, log, _ = self.go('      - uses: acme/tools/a@v1\n')
        self.assertIn('\ndebug=false\n', log)

    def test_inside_composite_actions(self):
        self.js('js', 'pre', 'main', 'post')
        self.remote('outer/action.yml', "inputs: {who: {}}\noutputs: {o: {value: '${{ steps.in.outputs.out }}'}}\nruns:\n"
                    "  using: composite\n  steps:\n    - {uses: $/js, id: in, with: {name: '${{ inputs.who }}1'}}\n"
                    "    - {uses: acme/tools/js@v1, with: {name: '${{ inputs.who }}2'}}\n")
        files = {**self.local_js('mine', 'pre', 'main', 'post'),
                 'wrap/action.yml': COMPOSITE + '    - {uses: acme/tools/js@v1, with: {name: w}}\n'}
        steps = ('      - uses: actions/checkout@v4\n      - {uses: acme/tools/outer@v1, id: o, with: {who: x}}\n'
                 '      - {uses: ./wrap}\n      - {uses: ./mine, with: {name: m}}\n'
                 '      - run: test "${{ steps.o.outputs.o }}" = x1-out\n')
        data, log, _ = self.go(steps, files)
        self.assertEqual(data['state'], 'passed', log)
        self.assertEqual(self.phases(log), [
            'pre x1 []', 'pre x2 []', 'main x1 [pre=x1]', 'main x2 [pre=x2]', 'main w []', 'main m []',
            'post m [main=m]', 'post w [main=w]', 'post x2 [main=x2,pre=x2]', 'post x1 [main=x1,pre=x1]'])
        for name in ('./wrap', './mine'):
            self.assertIn(f"`pre` execution is not supported for local action from '{name}'", log)

    def test_a_local_action_made_by_an_earlier_step(self):
        steps = ('      - uses: actions/checkout@v4\n      - run: mv later made\n      - {uses: ./made, with: {name: m}}\n')
        data, log, job = self.go(steps, self.local_js('later', 'main', 'post'))
        self.assertEqual(data['state'], 'passed', log)
        self.assertEqual(self.phases(log), ['main m []', 'post m [main=m]'])
        self.assertEqual(job['steps'][2]['kind'], 'javascript')

    def test_odd_input_names_and_values(self):
        self.remote('a/action.yml', "inputs: {'two words': {}, with-hyphen: {}}\nruns: {using: node20, main: m.js}\n")
        self.remote('a/m.js', "console.log(JSON.stringify([process.env['INPUT_TWO_WORDS'], process.env['INPUT_WITH-HYPHEN'], "
                              "process.env['INPUT_EXTRA'], process.argv.length]))\n")
        value = 'a "b" \'c\' $HOME `x` %PATH%\nsecond ü line'
        steps = f"      - uses: acme/tools/a@v1\n        with: {json.dumps({'two words': value, 'with-hyphen': '', 'extra': 'e'})}\n"
        data, log, _ = self.go(steps)
        self.assertEqual(data['state'], 'passed', log)
        self.assertIn('\n' + json.dumps([value, '', 'e', 2], ensure_ascii=False, separators=(',', ':')), log)
        self.assertEqual(log.count('Node.js 20 is deprecated'), 1)

    def test_easyci_setup_comes_before_pre(self):
        self.js('a', 'pre', 'main')
        data, log, _ = self.go('      - {uses: acme/tools/a@v1, with: {name: a}}\n',
                               config='jobs:\n  j:\n    setup: echo machine-ready\n')
        self.assertEqual(data['state'], 'passed', log)
        self.assertLess(log.index('\nmachine-ready'), log.index('\npre a'))

    def test_without_node_the_job_is_unsupported(self):
        self.js('a', 'main')
        with mock.patch.dict(os.environ, EASYCI_NODE=''):
            data, _, _ = self.go('      - run: echo\n      - {uses: acme/tools/a@v1, with: {name: a}}\n')
            job = data['jobs'][0]
            self.assertEqual((data['state'], job['reason']), ('unsupported', 'action_node_missing:native'))
            self.assertIn('easyci setup --node', job['fix'])
            # A local action is only known once its step starts, and continue-on-error must not hide it.
            steps = ('      - uses: actions/checkout@v4\n      - run: mv later made\n'
                     '      - {uses: ./made, continue-on-error: true, with: {name: m}}\n')
            data, _, _ = self.go(steps, self.local_js('later', 'main'), name='local')
            self.assertEqual((data['state'], data['jobs'][0]['reason']), ('failed', 'action_node_missing:native'))

    def test_executable(self):
        with mock.patch.object(node, 'probe', lambda b: 'v24.1.0'):
            self.assertEqual(node.executable('podman:d'), '/opt/easyci/node/24/bin/node')
        with mock.patch.object(node, 'probe', lambda b: 'v22.1.0'):
            self.assertIsNone(node.executable('wsl:d'))


if __name__ == '__main__':
    unittest.main()
