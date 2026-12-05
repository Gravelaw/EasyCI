"""Guards for the conformance workflows and test actions (docs/spec/RUNTIME.md, section 6).

They run on GitHub only when started by hand, with read-only permissions, and the observer copied
into the test actions stays identical to tests/conformance/observe.js."""
import pathlib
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


if __name__ == '__main__':
    unittest.main()
