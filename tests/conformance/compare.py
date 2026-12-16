"""Compare a job's conformance observations with the ones recorded on GitHub
(docs/spec/RUNTIME.md, section 6).

usage: python tests/conformance/compare.py <expected job folder> <actual job folder> [--json]

A job folder holds what record.py saves for a job: `observations-from-log/` (preferred, it has the
post hooks' observations too) or `observations/`, and `annotations.json`. The expected folder is a
recording on GitHub under tests/conformance/golden/; the actual one is the same job run by EasyCI.

Values that differ by nature (paths, run ids, the commit, file-command file names) are normalised
first; variables EasyCI deliberately does not set are listed in KNOWN_DIFFERENCES with the reason.
Each difference names the clauses the observation checks. Exit code 0 means no difference.
"""
import argparse
import json
import pathlib
import re
import sys

# Compared by value (after normalisation). Other GITHUB_*/RUNNER_* names are compared by presence.
VALUE_NAMES = {'GITHUB_ACTION', 'GITHUB_ACTION_PATH', 'GITHUB_ACTION_REF', 'GITHUB_ACTION_REPOSITORY',
               'GITHUB_EVENT_NAME', 'GITHUB_JOB', 'GITHUB_REF', 'GITHUB_REF_NAME', 'GITHUB_REF_TYPE',
               'GITHUB_REPOSITORY', 'GITHUB_REPOSITORY_OWNER', 'GITHUB_WORKFLOW', 'GITHUB_WORKSPACE',
               'GITHUB_EVENT_PATH', 'RUNNER_OS', 'RUNNER_ARCH', 'RUNNER_TEMP', 'CI', 'NODE_OPTIONS'}
VALUE_PREFIXES = ('INPUT_', 'STATE_', 'CONF_')
KNOWN_DIFFERENCES = {
    'GITHUB_ACTIONS': 'EasyCI does not claim to be GitHub Actions (product specification, section 20.3)',
    'RUNNER_ENVIRONMENT': 'describes GitHub\'s hosting ("github-hosted")',
    'RUNNER_NAME': 'the name of GitHub\'s machine',
    'RUNNER_TRACKING_ID': 'internal to GitHub\'s hosted runners',
    'GITHUB_RETENTION_DAYS': 'GitHub\'s artifact retention setting',
    'GITHUB_ARTIFACTS': 'an undocumented runner file; EasyCI does not set it',
    'GITHUB_ARTIFACTS_LIST': 'an undocumented runner file; EasyCI does not set it',
    # Facts of the GitHub repository, account or run that the local clone does not hold. EasyCI leaves
    # them out instead of making them up, and `github.actor` and the like are unsupported expressions.
    'GITHUB_ACTOR': 'who started the run on GitHub',
    'GITHUB_ACTOR_ID': 'who started the run on GitHub',
    'GITHUB_TRIGGERING_ACTOR': 'who started the run on GitHub',
    'GITHUB_REPOSITORY_ID': 'a number only GitHub knows',
    'GITHUB_REPOSITORY_OWNER_ID': 'a number only GitHub knows',
    'GITHUB_REF_PROTECTED': 'GitHub\'s branch protection settings',
    'GITHUB_RUN_NUMBER': 'GitHub\'s count of the workflow\'s runs',
    'ACTIONS_*': 'runtime services come in slice R3 (RT-SVC-1)',
}
CLAUSES = [  # observation name prefix -> clauses it checks
    ('env-start', ['RT-ENV-1']),
    ('env-after', ['RT-FILE-2', 'RT-FILE-3', 'RT-FILE-5', 'RT-CMD-1']),
    ('node16', ['RT-NODE-2']),
    ('js-', ['RT-IN-1', 'RT-IN-2', 'RT-IN-3', 'RT-FILE-4', 'RT-NODE-1', 'RT-NODE-3', 'RT-ENV-1']),
    ('javascript-after', ['RT-FILE-2', 'RT-CMD-1', 'RT-NODE-2', 'RT-RES-1']),
    ('comp-self', ['RT-RES-3', 'RT-COMP-1']),
    ('comp-', ['RT-RES-1', 'RT-RES-2', 'RT-COMP-1']),
    ('composite-after', ['RT-COMP-2', 'RT-COMP-3']),
    ('self-without-checkout', ['RT-RES-3']),
    ('order', ['RT-NODE-3']),
    ('docker', ['RT-DOCK-2', 'RT-RES-4']),
    ('annotations', ['RT-CMD-1', 'RT-IN-3', 'RT-FILE-5', 'RT-NODE-2', 'RT-NODE-3', 'RT-COMP-2']),
]
UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
# GitHub: <work>/_actions/<owner>/<repo>/<ref or sha>/...; EasyCI: <home>/actions/<owner>/<repo>/<sha>/...
ACTION_CACHE = re.compile(r'[^\s"\']*?/_?actions/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/[A-Za-z0-9_.-]+(?=/|$)')


def clauses_for(name):
    for prefix, clauses in CLAUSES:
        if name.startswith(prefix):
            return clauses
    return []


def known(name):
    return name in KNOWN_DIFFERENCES or (name.startswith('ACTIONS_') and 'ACTIONS_*' in KNOWN_DIFFERENCES)


class Normaliser:
    """Replaces the values that differ by nature with placeholders, using one observation's own
    environment to find them (its workspace, temp folder, commit and run ids)."""

    def __init__(self, env):
        pairs = [(env.get('GITHUB_WORKSPACE'), '<workspace>'), (env.get('RUNNER_WORKSPACE'), '<runner_workspace>'),
                 (env.get('RUNNER_TEMP'), '<temp>'), (env.get('RUNNER_TOOL_CACHE'), '<tool_cache>'),
                 (env.get('GITHUB_SHA'), '<sha>'), (env.get('GITHUB_RUN_ID'), '<run_id>')]
        self.pairs = sorted(((self.slashes(k), v) for k, v in pairs if k and len(k) > 3),
                            key=lambda kv: -len(kv[0]))

    @staticmethod
    def slashes(text):
        return text.replace('\\', '/')

    def text(self, value):
        value = self.slashes(value.replace('\r\n', '\n'))
        value = ACTION_CACHE.sub(lambda m: f'<actions>/{m.group(1).lower()}/{m.group(2).lower()}/<ref>', value)
        for raw, placeholder in self.pairs:
            value = value.replace(raw, placeholder)
        return UUID.sub('<id>', value)

    def any(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.any(v) for v in value]
        if isinstance(value, dict):
            return {k: self.any(v) for k, v in value.items()}
        return value


def comparable(record):
    """The parts of one observation that must match, normalised."""
    env = record.get('env', {})
    norm = Normaliser(env)
    values, names = {}, set()
    for key, value in env.items():
        if key in VALUE_NAMES or key.startswith(VALUE_PREFIXES):
            if key == 'CONF_STEPS':
                try:
                    value = json.loads(value)
                except ValueError:
                    pass
            values[key] = norm.any(value)
        elif not known(key):
            names.add(key)  # compared by presence; the names above are compared by value
    names |= {n for n in record.get('names_only', []) if not known(n)}
    out = {'env': values, 'names': sorted(names), 'platform': record.get('platform'),
           'node_major': (record.get('node') or '').split('.')[0],
           'path_added': [p for p in (norm.text(x) for x in record.get('path', [])) if p.startswith('<temp>')]}
    for key in ('dirname', 'cwd'):
        if key in record:
            out[key] = norm.text(record[key]) if record[key] else record[key]
    return out


def observations(job_dir):
    job_dir = pathlib.Path(job_dir)
    folder = job_dir / 'observations-from-log'
    if not folder.is_dir():
        folder = job_dir / 'observations'
    found = {}
    for path in sorted(folder.rglob('*')) if folder.is_dir() else []:
        rel = path.relative_to(folder).as_posix()
        if not path.is_file():
            continue
        if path.suffix == '.json':
            found[rel.removesuffix('.json')] = ('json', json.loads(path.read_text(encoding='utf-8')))
        else:
            found[rel] = ('text', path.read_text(encoding='utf-8'))
    # Container observations are only in the artifact (the container has no observer of its own).
    extra = job_dir / 'observations' / 'docker-container'
    if extra.is_dir() and folder.name == 'observations-from-log':
        for path in sorted(extra.iterdir()):
            found[f'docker-container/{path.name}'] = ('text', path.read_text(encoding='utf-8'))
    return found


def env_lines(text):
    return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)


def text_comparable(name, text, context_env):
    norm = Normaliser(context_env)
    if name.endswith('.env'):
        env = env_lines(text)
        return {'env': {k: norm.text(v) for k, v in env.items() if k in VALUE_NAMES or k.startswith(VALUE_PREFIXES)},
                'names': sorted(k for k in env if k.startswith(('GITHUB_', 'RUNNER_')) and not known(k))}
    return [norm.text(line) for line in text.splitlines()]


INTERNAL_ANNOTATION = 'GitHub.DistributedTask.'  # the runner's own .NET exception text


def annotations(job_dir, norm):
    """(level, first line of the message) for each annotation, without the runner's internal
    exception dumps (EasyCI reports the same problem in its own words, in the other annotations)."""
    path = pathlib.Path(job_dir) / 'annotations.json'
    items = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
    return sorted((x['annotation_level'], norm.text(x['message']).split('\n')[0]) for x in items
                  if not x['message'].startswith(INTERNAL_ANNOTATION))


def compare(expected_dir, actual_dir, ignore=()):
    """A list of differences: {'observation', 'field', 'expected', 'actual', 'clauses'}."""
    diffs = []

    def add(name, field, expected, actual):
        if field in ignore or f'{name}:{field}' in ignore:
            return
        diffs.append({'observation': name, 'field': field, 'expected': expected, 'actual': actual,
                      'clauses': clauses_for(name)})

    exp, act = observations(expected_dir), observations(actual_dir)
    context = {}
    for side, found in (('expected', exp), ('actual', act)):
        first = next((v for k, (kind, v) in sorted(found.items()) if kind == 'json' and 'env' in v), {})
        context[side] = first.get('env', {})
    for name in sorted(set(exp) | set(act)):
        if name not in act:
            add(name, '(observation)', 'present', 'missing')
            continue
        if name not in exp:
            add(name, '(observation)', 'missing', 'present')
            continue
        (kind_e, e), (kind_a, a) = exp[name], act[name]
        if kind_e == 'json' and isinstance(e, dict) and 'env' in e:
            ce, ca = comparable(e), comparable(a)
        elif kind_e == 'text':
            ce, ca = text_comparable(name, e, context['expected']), text_comparable(name, a, context['actual'])
        else:
            ce, ca = e, a
        if isinstance(ce, dict) and isinstance(ca, dict):
            for field in sorted(set(ce) | set(ca)):
                if field == 'env':
                    for key in sorted(set(ce['env']) | set(ca.get('env', {}))):
                        if ce['env'].get(key) != ca.get('env', {}).get(key):
                            add(name, f'env.{key}', ce['env'].get(key), ca.get('env', {}).get(key))
                elif field == 'names':
                    missing = sorted(set(ce['names']) - set(ca.get('names', [])))
                    extra = sorted(set(ca.get('names', [])) - set(ce['names']))
                    if missing or extra:
                        add(name, 'names', {'missing': missing}, {'extra': extra})
                elif ce.get(field) != ca.get(field):
                    add(name, field, ce.get(field), ca.get(field))
        elif ce != ca:
            add(name, '(content)', ce, ca)
    ann_e = annotations(expected_dir, Normaliser(context['expected']))
    ann_a = annotations(actual_dir, Normaliser(context['actual']))
    if ann_e != ann_a:
        add('annotations', '(list)', [a for a in ann_e if a not in ann_a], [a for a in ann_a if a not in ann_e])
    return diffs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('expected')
    ap.add_argument('actual')
    ap.add_argument('--ignore', action='append', default=[], help='a field (or observation:field) not to compare')
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)
    diffs = compare(args.expected, args.actual, ignore=args.ignore)
    if args.json:
        print(json.dumps(diffs, indent=1))
    else:
        for d in diffs:
            print(f'{d["observation"]} {d["field"]} [{", ".join(d["clauses"]) or "-"}]\n'
                  f'  expected: {json.dumps(d["expected"])[:300]}\n  actual:   {json.dumps(d["actual"])[:300]}')
        print(f'{len(diffs)} difference(s).')
    return 1 if diffs else 0


if __name__ == '__main__':
    sys.exit(main())
