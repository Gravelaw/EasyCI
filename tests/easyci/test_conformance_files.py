"""Guards for the conformance workflows and test actions (docs/spec/RUNTIME.md, section 6).

They run on GitHub only when started by hand, with read-only permissions, and the observer copied
into the test actions stays identical to tests/conformance/observe.js."""
import base64
import importlib.util
import json
import pathlib
import tempfile
import unittest

import yaml

import ecsupport  # noqa: F401 - puts the repository on sys.path, as for the other tests

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / '.github' / 'workflows').glob('conformance-*.yml'))
ACTIONS = ROOT / 'tests' / 'conformance' / 'actions'


class ConformanceFiles(unittest.TestCase):
    def test_workflows_exist(self):
        self.assertEqual([p.name for p in WORKFLOWS],
                         ['conformance-actions.yml', 'conformance-docker.yml', 'conformance-protocol.yml'])

    def test_started_only_by_hand_with_read_only_permissions(self):
        for path in WORKFLOWS:
            doc = yaml.safe_load(path.read_text(encoding='utf-8'))
            # PyYAML reads the key `on` as True.
            self.assertEqual(doc.get(True, doc.get('on')), 'workflow_dispatch', path.name)
            self.assertEqual(doc['permissions'], {'contents': 'read'}, path.name)
            for job_id, job in doc['jobs'].items():
                self.assertNotIn('permissions', job, f'{path.name}: {job_id}')
                self.assertNotIn('secrets', yaml.safe_dump(job), f'{path.name}: {job_id}')

    def test_observer_copies_match(self):
        source = (ROOT / 'tests' / 'conformance' / 'observe.js').read_bytes()
        copies = sorted(ACTIONS.glob('*/observe.js'))
        self.assertEqual([p.parent.name for p in copies], ['composite-probe', 'js-probe', 'node16-probe'])
        for copy in copies:
            self.assertEqual(copy.read_bytes(), source, copy)

    def test_action_metadata_reads(self):
        kinds = {}
        for meta in sorted(ACTIONS.glob('*/action.yml')):
            kinds[meta.parent.name] = yaml.safe_load(meta.read_text(encoding='utf-8'))['runs']['using']
        self.assertEqual(kinds, {'composite-noshell': 'composite', 'composite-probe': 'composite',
                                 'docker-probe': 'docker', 'js-probe': 'node24', 'node16-probe': 'node16'})

    def test_post_hook_observations_are_read_back_from_the_log(self):
        # Post hooks run after the job's artifact upload, so record.py reads them from the log.
        spec = importlib.util.spec_from_file_location('record', ROOT / 'tests' / 'conformance' / 'record.py')
        record = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(record)

        def marker(name, value):
            data = base64.b64encode(json.dumps(value).encode()).decode()
            return f'EASYCI-CONFORMANCE-OBSERVATION {name} {data}'

        lines = ['##[group]Post Run probe', marker('order', 'a:post'), marker('js-a-post', {'env': {'STATE_X': '1'}}),
                 'echo EASYCI-CONFORMANCE-OBSERVATION not a marker']
        with tempfile.TemporaryDirectory() as tmp:
            folder = pathlib.Path(tmp) / 'observations-from-log'
            self.assertEqual(record.write_logged_observations(lines, folder), ['js-a-post', 'order'])
            self.assertEqual(json.loads((folder / 'js-a-post.json').read_text()), {'env': {'STATE_X': '1'}})
            self.assertEqual((folder / 'order.txt').read_text(), 'a:post' + chr(10))

    def test_docker_observations_are_not_in_a_hidden_folder(self):
        # upload-artifact leaves out hidden files and folders by default.
        text = (ROOT / '.github' / 'workflows' / 'conformance-docker.yml').read_text(encoding='utf-8')
        self.assertIn('"$RUNNER_TEMP/observations/docker-container"', text)


if __name__ == '__main__':
    unittest.main()
