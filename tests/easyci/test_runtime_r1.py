"""Slice R1 of the action runtime (docs/spec/RUNTIME.md, section 8): the step protocol, and local, `$/`
and remote composite actions, planned and run on the native backend. `gh` is a stand-in."""
import os
import tempfile
import unittest
from unittest import mock

import ecsupport
from easyci import dashboard, expr, store, supervisor
from easyci.actions import composite, plan, protocol

COMPOSITE = "name: x\nruns:\n  using: composite\n  steps:\n"


def greet(name='greet'):
    return f"""\
name: {name}
inputs:
  who: {{required: true}}
  greeting: {{default: hello}}
  flag: {{default: true}}
outputs:
  said: {{value: '${{{{ steps.say.outputs.text }}}}'}}
runs:
  using: composite
  steps:
    - id: say
      shell: bash
      run: |
        echo "text=${{{{ inputs.greeting }}}} ${{{{ inputs.WHO }}}} ${{{{ inputs.flag }}}}" >> "$GITHUB_OUTPUT"
        echo "GREETED=${{{{ inputs.who }}}}" >> "$GITHUB_ENV"
        echo "{name} action=$GITHUB_ACTION outer=$OUTER path=$(basename "$GITHUB_ACTION_PATH")"
        cat "$GITHUB_ACTION_PATH/marker.txt"
"""


class Protocol(unittest.TestCase):
    def test_name_value_lines_and_blocks(self):
        text = 'a=1\r\n\nmulti<<EOF\nline1\n\nline2\nEOF\nb=x=y<<z\nempty=\n'
        self.assertEqual(dict(protocol.pairs(text)), {'a': '1', 'multi': 'line1\n\nline2', 'b': 'x=y<<z', 'empty': ''})
        for bad, part in (('novalue\n', 'Invalid format'), ('x<<EOF\nunfinished\n', 'Matching delimiter not found'),
                          ('=v\n', 'must not be empty'), ('<<EOF\nEOF\n', 'must not be empty')):
            with self.subTest(bad=bad), self.assertRaisesRegex(protocol.FileCommandError, part):
                list(protocol.pairs(bad))

    def test_files_are_created_read_and_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = protocol.create_files(tmp)
            self.assertEqual(set(files), set(protocol.FILES))
            files['GITHUB_ENV'].write_bytes(b'node_options=--x\nGOOD=1\n')
            files['GITHUB_PATH'].write_bytes(b' /a \n\n/b\n')
            files['GITHUB_OUTPUT'].write_bytes('v=ü\r\n'.encode('utf-16'))  # Windows PowerShell 5.1 `>>`
            files['GITHUB_STATE'].write_bytes(b'broken\n')
            got = protocol.collect(files)
            self.assertEqual((got['env'], got['path'], got['outputs']), ({'GOOD': '1'}, ['/a', '/b'], {'v': 'ü'}))
            self.assertIn("Can't store node_options", got['errors'][0])
            self.assertTrue(got['failed'])  # for the unreadable state line, not for the refused variable
            self.assertFalse(any(p.exists() for p in files.values()))

    def test_workflow_commands(self):
        masks, notes = [], []
        cmd = protocol.Commands(masks.append, notes.append)
        self.assertEqual(cmd.feed('plain ::error::x'), ['plain ::error::x'])
        self.assertEqual(cmd.feed('::add-mask::s3cret'), [])
        self.assertEqual(cmd.feed('::group::G'), ['##[group]G'])
        self.assertEqual(cmd.feed('  ::ERROR file=a%2Cb.py,line=3,col=2,title=T%3A::one%0Atwo %25'), ['##[error]one\ntwo %'])
        self.assertEqual(cmd.feed('::unknown::x'), ['::unknown::x'])
        self.assertEqual(cmd.feed('::stop-commands::token-123'), ['::stop-commands::token-123'])
        self.assertEqual(cmd.feed('::warning::no'), ['::warning::no'])
        cmd.feed('::token-123::')
        self.assertIn('deprecated', cmd.feed('::set-output name=o::v=1')[0])
        cmd.feed('::save-state name=s::t')
        self.assertEqual((cmd.outputs, cmd.state, masks), ({'o': 'v=1'}, {'s': 't'}, ['s3cret', 'token-123']))
        self.assertEqual({k: notes[0][k] for k in ('path', 'start_line', 'start_column', 'title', 'annotation_level')},
                         {'path': 'a,b.py', 'start_line': 3, 'start_column': 2, 'title': 'T:',
                          'annotation_level': 'failure'})
        self.assertEqual(len(notes), 3)

    def test_action_names_count_like_the_runner(self):
        steps = [{'index': 0, 'kind': 'run'}, {'index': 1, 'uses': 'actions/checkout@v4'}, {'index': 2}, {'index': 3, 'id': 'x'},
                 {'index': 4}, {'index': 5, 'uses': './a'}, {'index': 6}]
        self.assertEqual(protocol.action_names(steps), ['__easyci_setup', '__actions_checkout', '__run', 'x', '__run_2',
                                                        '__self', '__run_3'])

    def test_run_id_is_a_number(self):
        self.assertEqual(protocol.run_number('20261216-103015-ab12'), '20261216103015' + f'{0xab12 % 100:02d}')

    def test_inputs(self):
        values, warnings = composite.inputs({'a': {'default': '${{ github.sha }}'}, 'b': {'default': None}},
                                            {'B': 'x', 'extra': 'y'}, {'github': {'sha': 'abc'}})
        self.assertEqual(values, {'a': 'abc', 'b': 'x', 'extra': 'y'})
        self.assertEqual(warnings, ["Unexpected input(s) 'extra', valid inputs are ['a', 'b']"])

    def test_artifact_patterns(self):
        f = supervisor.artifact_patterns
        self.assertEqual(f(['a/*', '!a/b'], '/ws', '/t/tmp'), (False, ['a/*', '!a/b']))
        self.assertEqual(f(['/t/tmp/obs', '!/t/tmp/obs/x'], '/ws', '/t/tmp'), (True, ['obs', '!obs/x']))
        self.assertEqual(f(['c:\\Runs\\tmp/obs'], 'D:\\ws', 'C:\\runs\\tmp'), (True, ['obs']))
        self.assertEqual(f(['/ws'], '/ws', '/t'), (False, ['**']))
        for bad in (['/etc/passwd'], ['/wsx/a'], ['/t/tmp/a', 'b']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                f(bad, '/ws', '/t/tmp')

    def test_inputs_exist_only_inside_an_action(self):
        with self.assertRaises(expr.Unsupported):
            expr.interpolate('${{ inputs.a }}', {'github': {}})
        self.assertEqual(expr.interpolate('${{ inputs.a }}', {'inputs': {'a': 'v'}}), 'v')
        with self.assertRaisesRegex(expr.Unsupported, 'github.run_id'):
            expr.interpolate('${{ github.run_id }}', {'github': {}})


class ActionTest(ecsupport.EasyCITest):
    def setUp(self):
        super().setUp()
        self.actions = self.tmp / 'actions'
        patcher = mock.patch.dict(os.environ, FAKE_GH_ACTIONS=str(self.actions))
        patcher.start()
        self.addCleanup(patcher.stop)

    def remote(self, path, text, repo='acme/tools'):
        file = self.actions / repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text.encode())


class Planning(ActionTest):
    def plan(self, steps, files=None, name='repo', extra=''):
        repo = self.make_repo(f'on: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n{extra}    steps:\n{steps}', files, name=name)
        _, doc, _ = self.call('plan', '--repo', repo, '--backend', 'native')
        data = doc.get('data') or doc['error'].get('data')
        return repo, data, data['jobs'][0]

    def test_kinds_are_expanded_and_pinned(self):
        self.remote('sub/action.yml', greet())
        steps = ('      - uses: actions/checkout@v4\n      - uses: ./.github/actions/a\n        with: {who: me}\n'
                 '      - uses: $/.github/actions/a\n      - uses: acme/tools/sub@v1\n      - uses: acme/tools/sub@v1\n'
                 '      - uses: ./made-later\n')
        _, data, job = self.plan(steps, {'.github/actions/a/action.yml': greet()})
        self.assertEqual(job['predicted'], 'run', job)
        kinds = [(s['kind'], s.get('action', {}).get('kind'), [x['index'] for x in s.get('steps', [])]) for s in job['steps']]
        self.assertEqual(kinds, [('checkout', None, []), ('composite', 'local', ['2.1']), ('composite', 'self', ['3.1']),
                                 ('composite', 'remote', ['4.1']), ('composite', 'remote', ['5.1']),
                                 ('composite', 'local', [])])
        self.assertEqual(job['run_steps'], 4)
        self.assertIn('no action.yml', job['steps'][5]['action']['preview'])
        self.assertEqual([(p['owner'], p['repo'], p['ref'], p['sha']) for p in data['actions']],
                         [('acme', 'tools', 'v1', job['steps'][3]['action']['sha'])])
        self.assertEqual(sum('commits/v1' in ' '.join(c) for c in self.gh_calls()), 1)  # one lookup per ref

    def test_a_local_path_is_read_below_the_checkout(self):
        files = {'a/action.yml': greet()}
        _, _, job = self.plan('      - uses: actions/checkout@v4\n        with: {path: src}\n      - uses: ./src/a\n', files)
        self.assertEqual(job['steps'][1]['action']['preview'], 'the tested commit')
        _, _, job = self.plan('      - uses: ./a\n', files, name='nocheckout')
        self.assertIn('no earlier checkout', job['steps'][0]['action']['preview'])

    def test_what_cannot_run_is_named(self):
        self.remote('action.yml', COMPOSITE + '    - uses: acme/js@v2\n')
        loop = COMPOSITE + '    - uses: $/loop\n'
        for number, (uses, reason) in enumerate((
                ('acme/js@v1', 'unsupported_uses:acme/js@v1'),
                ('acme/tools@v1', 'unsupported_uses:acme/js@v2 (used by acme/tools@v1)'),
                ('missing/repo@v1', 'action_not_found:missing/repo@v1'),
                ('acme/tools/nowhere@v1', 'action_not_found:acme/tools/nowhere@v1'),
                ('docker://alpine:3', 'unsupported_uses:docker://alpine:3'),
                ('$/none', 'action_metadata_missing:$/none'),
                ('$/loop', 'unsupported_action_nesting:$/loop'))):
            with self.subTest(uses=uses):
                _, _, job = self.plan(f'      - uses: {uses}\n', {'loop/action.yml': loop}, name=f'r{number}')
                self.assertTrue(job['predicted_reason'].startswith(reason), job['predicted_reason'])

    def test_self_inside_a_remote_action_is_that_actions_repository(self):
        self.remote('outer/action.yml', COMPOSITE + '    - uses: $/inner\n')
        self.remote('inner/action.yml', greet())
        _, _, job = self.plan('      - uses: acme/tools/outer@v1\n')
        action = job['steps'][0]['steps'][0]['action']
        self.assertEqual((job['predicted'], action['kind'], action['repo'], action['path'], action['ref']),
                         ('run', 'remote', 'tools', 'inner', 'v1'))

    def test_the_plan_shows_the_whole_action_around_a_step_that_cannot_run(self):
        action = COMPOSITE + '    - {run: echo, shell: bash}\n    - uses: acme/js@v1\n'
        _, _, job = self.plan('      - uses: $/a\n', {'a/action.yml': action})
        self.assertEqual([s['kind'] for s in job['steps'][0]['steps']], ['run', 'unsupported'])
        self.assertEqual(job['unsupported'], ['unsupported_uses:acme/js@v1 (used by $/a)'])

    def test_setup_steps_inside_an_action(self):
        action = ("inputs:\n  node: {default: '25'}\nruns:\n  using: composite\n  steps:\n"
                  "    - uses: actions/setup-node@v4\n      with: {node-version: '${{ inputs.node }}'}\n"
                  "    - uses: actions/setup-python@v5\n      with: {python-version: '3.12'}\n")
        _, _, job = self.plan('      - uses: $/a\n', {'a/action.yml': action})
        self.assertEqual(job['toolchains'], [
            {'tool': 'node', 'requested': None, 'step': '1.1', 'if': "needs the action's inputs"},
            {'tool': 'python', 'requested': '3.12', 'step': '1.2', 'if': None}])

    def test_a_job_condition_cannot_use_run_time_values(self):
        _, _, job = self.plan('      - run: echo\n', extra="    if: github.run_id != ''\n")
        self.assertIn('github.run_id in a job if', job['predicted_reason'])

    def test_pins_win_over_a_moved_ref(self):
        self.remote('action.yml', greet())
        first = plan.Loader(None, 'c' * 40)
        parsed = {'kind': 'remote', 'text': 'acme/tools@v1', 'owner': 'acme', 'repo': 'tools', 'path': '', 'ref': 'v1',
                  'is_sha': False}
        sha = first.remote(parsed)['sha']
        before = len(self.gh_calls())
        again = plan.Loader(None, 'c' * 40, pins=first.records.values()).remote(parsed)
        self.assertEqual((again['sha'], again['ref'], len(self.gh_calls())), (sha, 'v1', before))


class Running(ActionTest):
    def go(self, steps, files=None, extra='', name='repo', config=None):
        if config:
            files = {**(files or {}), 'easyci.yml': config}
        repo = self.make_repo(f'on: push\njobs:\n  j:\n    runs-on: ubuntu-latest\n{extra}    steps:\n{steps}', files, name=name)
        run = self.start(repo, '--no-report')
        _, data = self.wait(run['run_id'])
        folder = self.run_dir(run['run_id']) / 'jobs' / 'j'
        log = (folder / 'log.txt').read_text(encoding='utf-8')
        return data, log, store.read_json(folder / 'job.json'), folder

    def test_local_self_and_remote_actions(self):
        self.remote('act/action.yml', greet('remote'))
        self.remote('act/marker.txt', 'from-remote\n')
        self.remote('wrap/action.yml', "inputs: {who: {}, flag: {}}\noutputs:\n  said: {value: '${{ steps.w.outputs.said }}'}\n"
                    "runs:\n  using: composite\n  steps:\n    - uses: $/act\n      id: w\n"
                    "      with: {who: '${{ inputs.who }}', flag: '${{ inputs.flag }}'}\n")
        steps = """\
      - uses: actions/checkout@v4
      - run: echo changed > act/marker.txt
      - uses: ./act
        id: one
        env: {OUTER: seen}
        with: {who: local, surprise: 1}
      - uses: $/act
        id: two
        with: {who: self, greeting: hi}
      - uses: acme/tools/wrap@v1
        id: three
        with: {who: remote, flag: false}
      - run: |
          test "${{ steps.one.outputs.said }}" = "hello local true"
          test "${{ steps.two.outputs.said }}" = "hi self true"
          test "${{ steps.three.outputs.said }}" = "hello remote false"
          test "$GREETED" = remote
          test "$GITHUB_ACTION" = __run_2
          test -z "${OUTER:-}${GITHUB_ACTION_PATH:-}"
          test -n "$GITHUB_RUN_ID" && test "$GITHUB_JOB" = j && test -f "$GITHUB_EVENT_PATH"
"""
        data, log, job, folder = self.go(steps, {'act/action.yml': greet(), 'act/marker.txt': 'committed\n'})
        self.assertEqual(data['state'], 'passed', log)
        self.assertIn('greet action=one outer=seen path=act\nchanged\n', log)  # the workspace's copy
        self.assertIn('greet action=two outer= path=act\ncommitted\n', log)  # the tested commit's copy
        self.assertIn('remote action=three outer= path=act\nfrom-remote\n', log)
        self.assertIn("##[warning]Unexpected input(s) 'surprise', valid inputs are ['who', 'greeting', 'flag']", log)
        records = job['steps']
        self.assertEqual([s.get('kind') for s in records[2:5]], ['composite'] * 3)
        self.assertEqual(records[2]['steps'][0]['index'], '3.1')
        self.assertTrue(records[2]['action']['same_as_plan'])
        self.assertEqual(store.read_json(folder / 'annotations.json')[0]['annotation_level'], 'warning')

    def test_failure_inside_an_action(self):
        action = ("outputs:\n  got: {value: '${{ steps.late.outputs.x }}'}\nruns:\n  using: composite\n  steps:\n"
                  "    - {run: exit 4, shell: bash, continue-on-error: true}\n"
                  "    - {name: breaks, run: exit 3, shell: bash}\n"
                  "    - {run: echo never-shown-a, shell: bash}\n"
                  "    - {id: late, if: failure(), run: 'echo x=cleanup >> \"$GITHUB_OUTPUT\"', shell: bash}\n")
        steps = ('      - run: exit 1\n        continue-on-error: true\n      - uses: $/a\n        id: a\n'
                 '      - run: echo never-shown-b\n'
                 '      - if: always()\n        run: echo "after ${{ steps.a.outcome }} ${{ steps.a.outputs.got }}"\n'
                 # an action that runs after a failure starts afresh: its plain steps run
                 '      - if: always()\n        uses: $/b\n')
        data, log, job, _ = self.go(steps, {'a/action.yml': action,
                                            'b/action.yml': COMPOSITE + '    - {run: echo b-ran, shell: bash}\n'})
        self.assertEqual(data['state'], 'failed')
        self.assertIn('after failure cleanup', log)
        self.assertIn('b-ran', log)
        self.assertNotIn('\nnever-shown', log)
        failed = data['jobs'][0]['failed_step']
        self.assertEqual((failed['index'], failed['exit_code'], failed['inner']['index']), (2, 3, '2.2'))
        code, doc, _ = self.call('explain', data['run_id'])
        self.assertIn('exit 3', doc['data']['summary'])

    def test_nested_actions_share_exports_not_contexts(self):
        outer = ("inputs: {v: {default: deep}}\noutputs:\n  r: {value: '${{ steps.in.outputs.r }}'}\nruns:\n  using: composite\n"
                 "  steps:\n    - {uses: $/inner, id: in, with: {v: '${{ inputs.v }}-er'}}\n"
                 "    - {run: 'test \"$FROM_INNER\" = yes && which made-tool', shell: bash}\n")
        inner = ("inputs: {v: {}}\noutputs:\n  r: {value: '${{ steps.s.outputs.r }}'}\nruns:\n  using: composite\n  steps:\n"
                 "    - id: s\n      shell: bash\n      run: |\n"
                 "        echo 'r=${{ inputs.v }}' >> \"$GITHUB_OUTPUT\"; echo FROM_INNER=yes >> \"$GITHUB_ENV\"\n"
                 "        mkdir -p \"$RUNNER_TEMP/bin\"; printf '#!/bin/sh\\n' > \"$RUNNER_TEMP/bin/made-tool\"\n"
                 "        chmod +x \"$RUNNER_TEMP/bin/made-tool\"; echo \"$RUNNER_TEMP/bin\" >> \"$GITHUB_PATH\"\n")
        steps = ("      - {uses: $/outer, id: o}\n      - run: test '${{ steps.o.outputs.r }}${{ steps.s.outcome }}' = deep-er\n"
                 "      - env: {ALL: '${{ toJSON(steps) }}'}\n        run: echo \"$ALL\"\n")
        data, log, job, _ = self.go(steps, {'outer/action.yml': outer, 'inner/action.yml': inner})
        self.assertEqual(data['state'], 'passed', log)
        self.assertIn('{\n  "o": {\n    "outputs": {\n      "r": "deep-er"', log)
        self.assertEqual(job['steps'][0]['steps'][0]['steps'][0]['index'], '1.1.1')

    def test_commands_masks_and_summary(self):
        steps = """\
      - id: s
        name: commands
        run: |
          echo "::add-mask::hide-me-7"
          echo "value hide-me-7"
          echo "::error file=a.py,line=2::bad hide-me-7"
          echo "::set-output name=old::way"
          echo "::debug::not shown"
          echo "summary hide-me-7" >> "$GITHUB_STEP_SUMMARY"
      - run: test "${{ steps.s.outputs.old }}" = way
      - run: echo "not a pair" >> "$GITHUB_OUTPUT"
        continue-on-error: true
"""
        data, log, job, folder = self.go(steps)
        self.assertEqual(data['state'], 'passed', log)
        for path in folder.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'hide-me-7', path.read_bytes(), path)
        self.assertIn('##[error]bad ***', log)
        self.assertNotIn('not shown', log)
        self.assertEqual(job['steps'][2]['outcome'], 'failure')  # a line the runner cannot read fails the step
        shown = dashboard.run_detail(data['run_id'])['summaries'][0]
        self.assertEqual((shown['summary'], shown['annotations'][0]['message']), ('summary ***\n', 'bad ***'))

    def test_local_actions_that_cannot_start(self):
        noshell = COMPOSITE + '    - run: echo\n'
        steps = ('      - uses: actions/checkout@v4\n      - {uses: ./noshell, id: a, continue-on-error: true}\n'
                 '      - {uses: ./nothing, continue-on-error: true}\n'
                 '      - run: test "${{ steps.a.outcome }}-${{ steps.a.conclusion }}" = failure-success\n')
        data, log, _, _ = self.go(steps, {'noshell/action.yml': noshell})
        self.assertEqual(data['state'], 'passed', log)
        self.assertIn('action.yml (Line: 5, Col: 7): Required property is missing: shell', log)
        self.assertIn("##[error]Can't find 'action.yml', 'action.yaml' or 'Dockerfile' under", log)

    def test_an_action_that_became_unsupported_fails_the_job(self):
        # continue-on-error must not turn "EasyCI cannot run this" into a pass.
        steps = ('      - uses: actions/checkout@v4\n'
                 "      - run: |\n          printf 'runs:\\n  using: node24\\n  main: x.js\\n' > act/action.yml\n"
                 '      - {uses: ./act, continue-on-error: true}\n      - run: echo not-reached\n')
        data, log, _, _ = self.go(steps, {'act/action.yml': greet(), 'act/marker.txt': ''})
        self.assertEqual((data['state'], data['jobs'][0]['reason']), ('failed', 'unsupported_uses:./act'))
        self.assertNotIn('\nnot-reached', log)

    def test_the_calling_steps_timeout_covers_the_action(self):
        action = COMPOSITE + '    - {run: sleep 30, shell: bash}\n    - {if: always(), run: echo too-late, shell: bash}\n'
        data, log, _, _ = self.go('      - {uses: $/a, timeout-minutes: 0.03}\n', {'a/action.yml': action})
        self.assertEqual(data['state'], 'failed', log)
        self.assertIn('step exceeded its timeout', log)
        self.assertNotIn('\ntoo-late', log)

    def test_a_setup_step_with_an_input_is_checked_when_it_runs(self):
        action = ("inputs: {node: {}}\nruns:\n  using: composite\n  steps:\n"
                  "    - uses: actions/setup-node@v4\n      with: {node-version: '${{ inputs.node }}'}\n")
        data, log, _, _ = self.go('      - uses: $/a\n        with: {node: 3}\n', {'a/action.yml': action})
        self.assertEqual(data['state'], 'failed')
        self.assertRegex(log, 'toolchain_(mismatch|missing):node')
        data, log, _, _ = self.go('      - uses: $/a\n        with: {node: 3}\n', {'a/action.yml': action}, name='off',
                                  config='jobs:\n  j:\n    toolchains: {node: ignore}\n')
        self.assertEqual(data['state'], 'passed', log)


if __name__ == '__main__':
    unittest.main()
