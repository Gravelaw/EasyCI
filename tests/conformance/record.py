"""Record the conformance workflows on GitHub's hosted runners (docs/spec/RUNTIME.md, section 6).

usage: python tests/conformance/record.py [--repo Gravelaw/EasyCI] [--ref main] [workflow ...]

Starts each conformance workflow with `gh workflow run`, waits for it, and writes into
tests/conformance/golden/<date>-runner-<version>/<workflow>/<job>/:
  - the observation artifacts the job uploaded (observations/), and the same observations read
    back from the log (observations-from-log/), which also hold those of actions' post hooks;
  - log.txt, the job's log with the timestamp at the start of each line removed;
  - annotations.json, the job's annotations (from ::error::, ::warning:: and ::notice::);
  - job.json, the job's name, conclusion and its steps' names and conclusions.
and meta.json at the top: repository, ref, commit, runner version and image versions, run ids.

It needs the `gh` login and only reads from GitHub after starting the workflows. Commit the
folder it prints, after reading it, as the expected answers for EasyCI.
"""
import argparse
import base64
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
WORKFLOWS = ['conformance-protocol.yml', 'conformance-actions.yml', 'conformance-docker.yml']
TIMESTAMP = re.compile(r'^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ?')
RUNNER_VERSION = re.compile(r"Current runner version: '([^']+)'")
IMAGE_VERSION = re.compile(r'^Version: (\S+)', re.M)
MARKER = re.compile(r'EASYCI-CONFORMANCE-OBSERVATION (\S+) ([A-Za-z0-9+/=]+)\s*$')


def gh(*args, text=True):
    r = subprocess.run(['gh', *args], capture_output=True, text=text, encoding='utf-8' if text else None)
    if r.returncode != 0:
        raise SystemExit(f"gh {' '.join(args)} failed: {r.stderr if text else r.stderr.decode()}")
    return r.stdout


def start(repo, ref, wf):
    before = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=5)
    gh('workflow', 'run', wf, '--repo', repo, '--ref', ref)
    for _ in range(60):
        time.sleep(5)
        runs = json.loads(gh('run', 'list', '--repo', repo, '--workflow', wf, '--event', 'workflow_dispatch',
                             '--limit', '5', '--json', 'databaseId,createdAt,headSha'))
        for run in runs:
            created = datetime.datetime.fromisoformat(run['createdAt'].replace('Z', '+00:00'))
            if created >= before:
                return run['databaseId'], run['headSha']
    raise SystemExit(f'{wf}: the started run did not appear')


def wait(repo, run_id):
    while True:
        run = json.loads(gh('run', 'view', str(run_id), '--repo', repo, '--json', 'status,conclusion'))
        if run['status'] == 'completed':
            return run['conclusion']
        time.sleep(15)


def safe(name):
    return re.sub(r'[^A-Za-z0-9._-]+', '-', name).strip('-')


def write_logged_observations(lines, folder):
    """Write the observations observe.js printed as marker lines. They include those of actions'
    post hooks, which run after the job's artifact upload. Returns the names written."""
    observations, order = {}, []
    for line in lines:
        m = MARKER.search(line)
        if not m:
            continue
        value = json.loads(base64.b64decode(m.group(2)).decode('utf-8'))
        if m.group(1) == 'order':
            order.append(value)
        else:
            observations[m.group(1)] = value
    if observations or order:
        folder.mkdir(parents=True, exist_ok=True)
    for name, value in observations.items():
        (folder / f'{safe(name)}.json').write_text(json.dumps(value, indent=1) + '\n', encoding='utf-8',
                                                   newline='\n')
    if order:
        (folder / 'order.txt').write_text('\n'.join(order) + '\n', encoding='utf-8', newline='\n')
    return sorted(observations) + (['order'] if order else [])


def record(repo, run_id, wf, out):
    wf_dir = out / wf.removesuffix('.yml')
    jobs = json.loads(gh('api', f'repos/{repo}/actions/runs/{run_id}/jobs', '--paginate', '--jq', '.jobs'))
    meta = {'run_id': run_id, 'jobs': {}}
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(['gh', 'run', 'download', str(run_id), '--repo', repo, '--dir', tmp], check=False)
        artifacts = {p.name: p for p in pathlib.Path(tmp).iterdir() if p.is_dir()}
        for job in jobs:
            job_dir = wf_dir / safe(job['name'])
            job_dir.mkdir(parents=True, exist_ok=True)
            log = gh('api', f'repos/{repo}/actions/jobs/{job["id"]}/logs')
            lines = [TIMESTAMP.sub('', line) for line in log.splitlines()]
            (job_dir / 'log.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
            write_logged_observations(lines, job_dir / 'observations-from-log')
            notes = json.loads(gh('api', f'repos/{repo}/check-runs/{job["id"]}/annotations'))
            for n in notes:
                n.pop('blob_href', None)
            (job_dir / 'annotations.json').write_text(json.dumps(notes, indent=1) + '\n', encoding='utf-8',
                                                      newline='\n')
            steps = [{'name': s['name'], 'conclusion': s['conclusion']} for s in job.get('steps', [])]
            (job_dir / 'job.json').write_text(
                json.dumps({'name': job['name'], 'conclusion': job['conclusion'], 'steps': steps}, indent=1) + '\n',
                encoding='utf-8', newline='\n')
            runner = RUNNER_VERSION.search(log)
            image = IMAGE_VERSION.search('\n'.join(lines))
            meta['jobs'][job['name']] = {'runner': runner.group(1) if runner else None,
                                         'image': image.group(1) if image else None,
                                         'labels': job.get('labels')}
            # A job "protocol (ubuntu-24.04)" uploads "observations-protocol-ubuntu-24.04"; a job
            # without a matrix, "docker", uploads "observations-docker".
            artifact = 'observations-' + job['name'].replace(' (', '-').rstrip(')')
            if artifact in artifacts:
                shutil.copytree(artifacts[artifact], job_dir / 'observations', dirs_exist_ok=True)
            meta['jobs'][job['name']]['artifact'] = artifact if artifact in artifacts else None
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--repo', default='Gravelaw/EasyCI')
    ap.add_argument('--ref', default='main')
    ap.add_argument('workflows', nargs='*', default=WORKFLOWS)
    args = ap.parse_args(argv)
    started = [(wf, *start(args.repo, args.ref, wf)) for wf in args.workflows]
    for wf, run_id, sha in started:
        print(f'{wf}: run {run_id} on {sha[:10]}', flush=True)
    results = {}
    for wf, run_id, sha in started:
        results[wf] = {'run_id': run_id, 'commit': sha, 'conclusion': wait(args.repo, run_id)}
        print(f"{wf}: {results[wf]['conclusion']}", flush=True)
    staging = HERE / 'golden' / '.staging'
    shutil.rmtree(staging, ignore_errors=True)
    meta = {'repository': args.repo, 'ref': args.ref,
            'recorded': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'workflows': {}}
    for wf, run_id, sha in started:
        meta['workflows'][wf] = {**results[wf], **record(args.repo, run_id, wf, staging)}
    versions = sorted({j['runner'] for w in meta['workflows'].values() for j in w['jobs'].values() if j['runner']})
    out = HERE / 'golden' / f"{meta['recorded'][:10]}-runner-{'+'.join(versions) or 'unknown'}"
    if out.exists():
        shutil.rmtree(out)
    staging.rename(out)
    (out / 'meta.json').write_text(json.dumps(meta, indent=1) + '\n', encoding='utf-8', newline='\n')
    print(f'Recorded into {out.relative_to(HERE.parent.parent)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
