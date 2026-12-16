"""Run the conformance workflows through EasyCI and compare them with the recording on GitHub
(docs/spec/RUNTIME.md, section 6).

usage: python tests/conformance/run_easyci.py [--linux wsl:<distro>] [--only linux|windows] [--keep <folder>]
                                             [--job <job> ...] [--golden <folder>]

Runs the jobs listed in JOBS at the `main` commit of this repository with a private EASYCI_HOME, never
reports to GitHub, and prints every difference compare.py finds. The remote action the workflows use
is downloaded through `gh`. The observer needs a `node`: on Linux the one `easyci setup --node` installs is
put on PATH, on Windows the machine's own is used, also for the actions themselves (EASYCI_NODE). Its
version is not compared.
Exit code 0 means no difference.
"""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import compare  # noqa: E402
import record  # noqa: E402

# workflow -> the jobs EasyCI's runtime covers so far (Docker actions: slice R4)
JOBS = {'conformance-protocol.yml': ['protocol'],
        'conformance-actions.yml': ['javascript', 'composite', 'self-without-checkout']}
IGNORED = ['node_major']
CONFIG = '''version: 1
backend: {linux}
report: false
jobs:
'''
SETUP = '''  {job}:
    setup: |
      for d in /opt/easyci/node/bin /opt/easyci/node/*/bin; do
        if [ -x "$d/node" ]; then echo "$d" >> "$GITHUB_PATH"; fi
      done
'''


def easyci(home, *args):
    result = subprocess.run([sys.executable, '-m', 'easyci', *args, '--json'], cwd=ROOT, capture_output=True,
                            text=True, encoding='utf-8', env={'EASYCI_NODE': shutil.which('node') or '', **os.environ, 'EASYCI_HOME': str(home),
                                                           'PYTHONPATH': str(ROOT)})
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise SystemExit(f'easyci {" ".join(args)} failed:\n{result.stdout}\n{result.stderr}') from None


def job_folder(run_dir, job, out):
    """The shape record.py gives a job, from an EasyCI run's evidence."""
    source, folder = run_dir / 'jobs' / job, out / job
    folder.mkdir(parents=True, exist_ok=True)
    log = (source / 'log.txt').read_text(encoding='utf-8', errors='replace') if (source / 'log.txt').exists() else ''
    record.write_logged_observations(log.splitlines(), folder / 'observations-from-log')
    notes = source / 'annotations.json'
    (folder / 'annotations.json').write_text(notes.read_text(encoding='utf-8') if notes.exists() else '[]', encoding='utf-8')
    return folder


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--linux', default='wsl', help='the backend for ubuntu jobs')
    ap.add_argument('--only', choices=['linux', 'windows'])
    ap.add_argument('--job', action='append')
    ap.add_argument('--keep', help='a folder for the runs, instead of a temporary one')
    ap.add_argument('--golden', default=str(sorted((HERE / 'golden').iterdir())[-1]))
    args = ap.parse_args(argv)
    work = pathlib.Path(args.keep or tempfile.mkdtemp(prefix='easyci-conformance-')).resolve()
    work.mkdir(parents=True, exist_ok=True)
    total = 0
    for wf, jobs in JOBS.items():
        jobs = [j for j in jobs if not args.job or j in args.job]
        if not jobs:
            continue
        config = work / f'{wf}.easyci.yml'
        config.write_text(CONFIG.format(linux=args.linux) + ''.join(SETUP.format(job=j) for j in jobs), encoding='utf-8')
        doc = easyci(work / 'home', 'run', '--repo', str(ROOT), '--ref', 'main', '--event', 'workflow_dispatch',
                     '--workflow', wf, '--config', str(config), '--no-report', '--wait',
                     *(x for j in jobs for x in ('--job', j)))
        run = doc.get('data') or {}
        if not run.get('run_id'):
            raise SystemExit(json.dumps(doc, indent=1))
        print(f'{wf}: {run["state"]} ({run["run_id"]})')
        run_dir = next((work / 'home').rglob(f'{run["run_id"]}/plan.json')).parent
        for job in run['jobs']:
            windows = 'windows' in job['name']
            golden = pathlib.Path(args.golden) / wf.removesuffix('.yml') / job['name']
            if (args.only and windows != (args.only == 'windows')) or not golden.is_dir():
                continue
            if job['state'] not in ('passed', 'failed'):
                print(f'== {job["name"]}: {job["state"]} ({job.get("reason")})')
                total += 1
                continue
            diffs = compare.compare(golden, job_folder(run_dir, job['name'], work / 'recorded'), ignore=IGNORED)
            wanted = json.loads((golden / 'job.json').read_text(encoding='utf-8'))['conclusion']
            if (wanted == 'success') != (job['state'] == 'passed'):
                diffs.append({'observation': 'job', 'field': 'conclusion', 'expected': wanted,
                              'actual': f'{job["state"]} ({job.get("reason")})', 'clauses': []})
            total += len(diffs)
            print(f'== {job["name"]}: {job["state"]}, {len(diffs)} difference(s)')
            for d in diffs:
                print(f'   {d["observation"]} {d["field"]} [{", ".join(d["clauses"]) or "-"}]\n'
                      f'     expected: {json.dumps(d["expected"])[:400]}\n     actual:   {json.dumps(d["actual"])[:400]}')
    print(f'{total} difference(s). Runs are in {work}')
    return 1 if total else 0


if __name__ == '__main__':
    sys.exit(main())
