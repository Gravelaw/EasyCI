# Using EasyCI

EasyCI runs the checks in your project's `.github/workflows` on your own Windows PC, keeps each
run alive in the background until it ends, saves tamper-evident evidence, and puts green or red
marks on the commit on GitHub. This page lists every command in plain words. The design is in
[the product spec](spec/PRODUCT.md).

## Install

```powershell
cd D:\EasyCI
python -m pip install -e .
easyci doctor
```

You need Python 3.11 or newer, Git for Windows, and (for GitHub marks) the GitHub CLI logged in
with `gh auth login`. WSL is needed only for jobs that run on a `wsl:` backend. Docker is not
needed. Without installing, `python -m easyci ...` works from this folder.

## The everyday commands

| You want to... | Type | What you get |
|---|---|---|
| Check the PC is ready | `easyci doctor` | A checklist; every problem ends with `Fix: ...` |
| See what would run | `easyci plan` | Jobs, steps, and anything EasyCI cannot run (and why). Nothing is executed |
| Run the checks | `easyci run` | A run id, straight away. The run keeps going after you close the window |
| See how it is going | `easyci status` | One sentence, e.g. "Your tests are running: web (job 1 of 3), step 3 of 8, 4 minutes so far." |
| Wait for the verdict | `easyci wait RUN-ID` | Blocks until the run ends; the exit code is the result |
| Know why it failed | `easyci explain RUN-ID` | The failing job and step, the last lines it printed, and a suggestion |
| Read a log | `easyci logs RUN-ID [--job NAME] [--tail N] [--follow]` | The job's output (step markers start with `##[easyci]`) |
| Stop a run | `easyci cancel RUN-ID` | Stops it within 30 seconds and marks the GitHub checks as `error` |
| See recent runs | `easyci list [--state S] [--limit N]` | One line per run |
| Re-send GitHub marks | `easyci report RUN-ID` | Posts the run's statuses again (use after a network or login problem) |
| Check evidence is untouched | `easyci verify RUN-ID` | Recomputes every sha256; exit 1 and the file name if anything changed |
| Remember a config kept outside the repo | `easyci register --config PATH [--profile NAME] [--desktop]` | Later runs use them without flags (see below) |
| Free disk space | `easyci clean [--keep N]` | Deletes old runs beyond the newest N per project (default 20); never the latest passed run of a profile |

`RUN-ID` looks like `20261107-141205-7f3a`. A unique prefix is enough, and `status`, `logs`,
`explain` and `wait` use the latest run of the current repository when you leave it out.

## `easyci run` options

```
easyci run [--repo DIR] [--commit SHA | --ref REF] [--base REF]
           [--profile NAME | --event push|pull_request] [--job NAME ...] [--workflow FILE]
           [--backend native|wsl|wsl:DISTRO] [--config PATH]
           [--wait] [--no-queue] [--no-report] [--keep]
```

- **What is tested** is always a commit, never your working folder: `HEAD` by default. Uncommitted
  changes are ignored. EasyCI copies the commit (and the base) into a bundle and runs in a clean
  clone, so your checkout is never touched.
- `--base` defaults to the merge-base with the default branch. The event defaults to `push` on the
  default branch and `pull_request` elsewhere. A `--profile` from `easyci.yml` sets both the event
  and the job list.
- `--job` may be repeated; jobs they `need` are included automatically.
- `--config PATH` uses an `easyci.yml` kept outside the repository (its sha256 is recorded in the
  run). Otherwise `easyci.yml` is read from the tested commit.
- `--wait` blocks and returns the result exit code. `--no-queue` refuses (exit 5) instead of
  waiting when another run holds the machine. `--no-report` posts nothing to GitHub. `--keep` keeps
  the clean workspace after the run (it is then not part of the sealed evidence).

Only one run uses the PC at a time. Later runs wait in `queued` and start by themselves, oldest
first.

## `easyci register`: a config kept outside the repository

```
easyci register [--repo DIR] [--config PATH] [--profile NAME] [--clear] [--desktop]
```

Some projects keep their `easyci.yml` outside the repository (JuliaFlow's lives in this repository,
under `examples/juliaflow/`). `register` saves its path and a profile in the project's
`project.json` under `%USERPROFILE%\EasyCI`; nothing is written into the repository. From then on:

- `easyci run`, `plan` and `watch` without `--config` use the saved config.
- Without `--profile`, `--job` or `--workflow` they use the saved profile, unless `--event` asks
  for a different event than the profile's.
- The dashboard's **Run checks** button and the Desktop launcher do the same, so they work for
  such a project too. `--desktop` makes the two launchers. They run this copy of EasyCI, so they
  work even if EasyCI was not installed with pip.

`register` checks that the config is valid and that the profile is defined in it (or, with no saved
config, in `easyci.yml` at `HEAD`). `--profile ""` forgets the profile, and `--clear` forgets both.
If the saved file moves, runs stop with `CONFIG_NOT_FOUND` and say how to fix it.

## For AI agents: the JSON contract

Add `--json` to any command. Stdout then holds exactly one JSON document; anything for humans
goes to stderr.

```json
{"schema": "easyci/1", "ok": true, "data": {"run_id": "...", "state": "running", "plain": "...", "jobs": [...]}}
{"schema": "easyci/1", "ok": false, "error": {"code": "BUSY", "message": "...", "fix": "..."}}
```

A typical agent loop:

```powershell
easyci run --repo D:\proj --json            # returns at once with data.run_id
easyci wait 20261107-141205-7f3a --json     # exit 0 passed, 1 failed, 4 unsupported, 6 did not complete
easyci explain 20261107-141205-7f3a --json  # data.summary is safe to quote to a person
```

Branch on `data.state` (`queued`, `preparing`, `running`, `passed`, `failed`, `unsupported`,
`timed_out`, `cancelled`, `interrupted`), not on the exit code of `status`.

| Exit code | Meaning |
|---|---|
| 0 | Success (for `wait` and `run --wait`: the run passed) |
| 1 | The run failed, or `verify` found changed evidence |
| 2 | Usage or configuration error (bad arguments, invalid `easyci.yml`) |
| 3 | Environment problem: missing tool, distro not found, `gh` not logged in |
| 4 | The workflow uses something EasyCI cannot run and nothing overrides it (`plan`, `run`, `wait`) |
| 5 | Machine busy and `--no-queue` given |
| 6 | The run did not complete (`cancelled`, `interrupted`, `timed_out`), or `wait --timeout` ran out |
| 7 | Run id, job, repository or commit not found |
| 10 | Internal error; details in `%USERPROFILE%\EasyCI\easyci.log` |

## What EasyCI understands in a workflow

- `run:` steps with `bash` semantics (Git Bash on `native`, real bash in WSL), `pwsh`,
  `powershell`, `cmd` on `native`, `python`, or a command of your own with `{0}` for the script's file
  (`shell: bash -l {0}`); `env`, `working-directory`, `continue-on-error`,
  `timeout-minutes`, `id` with `$GITHUB_OUTPUT`, `$GITHUB_ENV`, `$GITHUB_PATH`,
  `$GITHUB_STEP_SUMMARY`, job `outputs`, `needs`.
- Composite actions, as on GitHub: from the workspace (`uses: ./path`, read when the step starts),
  from the tested commit (`uses: $/path`, no checkout needed) and from other repositories
  (`uses: owner/repo/path@ref`), with inputs, outputs and actions inside actions (up to 10 deep).
  `easyci plan --json` shows every step of them. See "Actions" below.
- Lines a step prints such as `::error file=a.py,line=3::text`, `::warning::`, `::notice::`,
  `::group::`, `::add-mask::value` and `::stop-commands::token`. Errors, warnings and notices are kept
  in the run's evidence (`jobs/<job>/annotations.json`) and shown, with the step summaries, on the
  run's page of the dashboard. `::add-mask::` replaces the value by `***` from then on.
- `actions/checkout` (clean clone of the tested commit, with `submodules: true` or `recursive`; see
  "Submodules" below), `actions/setup-node`,
  `setup-python`, `setup-julia`, `setup-java`, `setup-go` and `astral-sh/setup-uv` (the installed
  version is **checked**, not installed; a setup step with an `if:` is checked only when it runs),
  `actions/upload-artifact` (from the workspace or `${{ runner.temp }}`) and
  `actions/download-artifact` (between jobs of the same run). EasyCI
  carries out checkout, cache and the artifact actions itself, so any version tag or commit-SHA pin
  of them is accepted (`@v7`, `@11bd719...`); without a version the step is unsupported.
  For `setup-uv`, `version: latest` accepts any installed uv. Without a `version` input, the pin
  setup-uv itself would use is checked: `required-version` in `uv.toml`, else `[tool.uv]` in
  `pyproject.toml` (in its `working-directory`, at the tested commit); a range there is reported
  unsupported. The cache and download inputs (`enable-cache`, `cache-dependency-glob`,
  `github-token`, ...) are ignored; inputs that change the job's environment (`python-version`,
  `activate-environment`, `tool-dir`, `cache-local-path`, ...) are reported unsupported. Its
  `uv-version` output is the installed version; a job that reads `uv-path` or `uvx-path` is reported
  unsupported.
- `actions/cache`, `actions/cache/restore`, `actions/cache/save` (any version) with a **local** cache:
  the exact key first, then the newest entry for each `restore-keys` prefix; `actions/cache` saves
  after the job passes. Outputs `cache-hit`, `cache-primary-key`, `cache-matched-key`. Native jobs
  cache under `%EASYCI_HOME%\cache\<project>`, WSL jobs inside the distro under
  `~/.easyci/cache/<project>`. Each project's cache is capped by `cache_limit_gb` in
  `%EASYCI_HOME%\config.yml` (default 10), oldest entries first.
- `strategy.matrix` with `include`/`exclude`, `fail-fast` (default true), `matrix: ${{ fromJSON(...) }}`
  of literal values and `runs-on: ${{ matrix.os }}`. Each combination is its own job (id
  `build-ubuntu-20`, name `build (ubuntu, 20)`, GitHub context `easyci/build-ubuntu-20`);
  `needs: build` waits for all of them. Matrices built from `needs` outputs are unsupported.
- Expressions: literals, `== != < <= > >= && || !`, parentheses, `a.b`, `a['b']`, `a[0]`;
  function names in any case, as on GitHub (`toJson` is `toJSON`):
  `always() success() failure() cancelled()`, `contains startsWith endsWith format join toJSON
  fromJSON hashFiles`; contexts `github` (`sha ref ref_name ref_type head_ref base_ref repository
  repository_owner event_name server_url`, the pull-request head and base sha,
  `event.repository.default_branch`, `event.before` on a push, which is the run's base commit, and
  `token` with the `github_token` setting below), `env`, `needs`, `steps` (`outputs`, `outcome`,
  `conclusion`), `matrix`, `strategy`, `job.status`, `runner` (`os arch temp tool_cache`), `inputs`
  inside a composite action, and in steps `github` (`workspace event_path job workflow run_id action
  action_path`, ...). Values EasyCI cannot know (`github.actor`, a PR number, `secrets.*`, `vars.*`,
  a workflow's own `inputs.*`) make the job unsupported instead of reading as empty.
- `github.token`: EasyCI has no token of GitHub's, so a job that reads it is unsupported unless
  `easyci.yml` sets `github_token: none` (it is empty; for projects that only use it for rate
  limits) or `github_token: env` (your own `GITHUB_TOKEN` from the environment of `easyci run`,
  masked in logs and never stored in the run's plan or evidence; the run refuses to start without
  it). Container and service settings cannot use it: they are resolved before the run has a token.
- `runs-on: ubuntu-*` runs on the default WSL backend, `windows-*` on `native`; `macos-*` is
  unsupported.

Anything else makes that job `unsupported` with the exact reason (for example
`unsupported_uses:docker/build-push-action@v5`). Nothing of that job is run, and its GitHub check is
`error`. EasyCI never guesses and never counts an unknown step as passed.

EasyCI sets `CI=true`, `EASYCI=1`, `EASYCI_RUN_ID`, `EASYCI_SHA`, `EASYCI_BASE`, `EASYCI_EVENT`,
`EASYCI_PROFILE` and the usual `GITHUB_*`/`RUNNER_*` variables. It does **not** set
`GITHUB_ACTIONS`, because this is not GitHub Actions, nor those only GitHub knows the value of:
`GITHUB_ACTOR`, `GITHUB_ACTOR_ID`, `GITHUB_TRIGGERING_ACTOR`, `GITHUB_REPOSITORY_ID`,
`GITHUB_REPOSITORY_OWNER_ID`, `GITHUB_REF_PROTECTED` and `GITHUB_RUN_NUMBER`. `GITHUB_RUN_ID` is
EasyCI's own run id as a number.

### Actions

A remote action is downloaded once, through your `gh` login, when a plan first needs it. The plan
records the commit its tag or branch named, and the run uses exactly that commit. Copies are kept in
`%EASYCI_HOME%\actions\` and checked against their sha256 before every use.

A `./` action is read from the workspace when its step starts, so a step may create or change it; the
plan shows the tested commit's copy as a preview, and the evidence says whether the two were the same.
If the workspace's copy turns out to be something EasyCI cannot run, the job fails there, even with
`continue-on-error`.

An `actions/setup-*` step inside a composite action is checked like any other: before the job when its
version is written out, and when it runs when the version comes from an input.
A setup step checked while the job runs (these, and those with an `if:`) fails the job when the tool
is missing or has another version, even with `continue-on-error`.

### Submodules

With `submodules: true` (or `recursive`, for submodules of submodules), EasyCI fetches each
submodule at the commit your project pins, before the first job starts. Like GitHub it takes only that
commit, or as much history as `fetch-depth` says (0 is all of it). Copies are kept in
`%EASYCI_HOME%\submodules\` and checked against their sha256 in every run, so later runs need no network
for them. The run's
evidence lists every submodule with its address, commit and sha256. Without `submodules:`, the folders
stay empty, as on GitHub.

- EasyCI fetches submodules without your GitHub login, saved passwords or SSH keys, so a private one, or one
  with an `ssh://` address, cannot be fetched. The job then fails with `submodule_unavailable:<path>`, even with `continue-on-error`.
- A job with its own `command:` in `easyci.yml` gets the submodules its workflow's checkout step asks for.
- On `native`, symbolic links inside a submodule become small text files; the log says so. A symbolic link
  in your project itself still stops the run (`unsupported_tree:symlink <path>`).

### JavaScript actions

Most actions on GitHub's Marketplace are JavaScript, for example `actions/github-script`. EasyCI runs
them as GitHub does: `pre` before the first step, `main` in its place and `post` after the last step, on
Node.js 24 (GitHub runs every JavaScript action on Node 24 today). That Node is EasyCI's own, apart from
any Node your project uses, and is installed once for each backend:

```
easyci setup --node            # for the backends the project's jobs use; asks before downloading
easyci setup --node --backend wsl:my-distro --yes
```

It downloads the official build from nodejs.org (about 30 MB), checks it against the SHA256 sum
nodejs.org publishes, and installs it in `/opt/easyci/node/` in a WSL distro or in
`%EASYCI_HOME%\node\` for `native`. `easyci doctor --repo .` shows whether each backend has it.

Without it, a job that uses a JavaScript action is unsupported (`action_node_missing:<backend>`).

- **GitHub's token.** Many actions read `github.token` unless you give them another one. Such a job needs the
  `github_token` setting below. With `github_token: env` the action gets your own token and can do on
  GitHub whatever that token allows, such as posting comments, so use it only with actions you trust to.
- **GitHub's services.** There is no cache or artifact service for actions yet. An action that only speeds
  things up with the cache goes on without it; one that uploads artifacts itself fails. A few that do nothing
  but talk to such a service (`github/codeql-action`, `actions/attest`, `actions/deploy-pages`, ...) are
  reported unsupported.
- **After a cancel or time limit** no `post` runs; EasyCI stops everything the job left running.
- **Job containers.** The action runs inside the image, which must be able to run the official Node.js build.
  Images based on Alpine cannot, and the job then fails with `action_node_missing`.

Docker actions are not run yet: they make a job unsupported, also when a composite action uses them.

## `easyci.yml`

Optional. Lives at the repository root (or is passed with `--config`).

```yaml
version: 1
backend: wsl:my-distro        # where ubuntu-* jobs run (native, wsl, wsl:<distro>)
report: true                  # post GitHub commit statuses
pr_comment: false             # keep one EasyCI comment on the pull request
machine_label: false          # contexts easyci/<job>@<machine>, for teams with several PCs
container_backend: podman:easyci-containers  # where jobs with container:/services: run
artifact_threshold_mb: 100    # bigger artifacts go to the artifact store
data: [data/*.csv, '*.dvc']  # hashed into the reproducibility record
retention: 20                 # runs kept per project by `easyci clean`
gpu: optional                 # or required: nvidia-smi must exist on the backend
busy_paths: [artifacts/local-ci/*/summary.json]  # wait while another runner is busy on this repo
busy_stale_minutes: 15        # a 'running' summary whose folder is older than this does not block
busy_wait_minutes: 120        # give up (run cancelled, reason busy_timeout) after this long
github_token: none            # what github.token is: none (empty) or env (your GITHUB_TOKEN, masked)
profiles:
  pr:   {event: pull_request, jobs: [web, julia]}
jobs:
  some-gate: {skip: true}     # never run this job
  web:
    when: always              # ignore the workflow's `if:`
    backend: native
    timeout_minutes: 360      # hard limit; the job is stopped and marked timed_out
    stall_minutes: 30         # no output this long marks the run "stalled"
    stall_action: mark        # or kill: stop the job as failed (reason stalled)
    command: npm test         # replace every step of the job with this (Git Bash on native)
    on_kill: ./release.sh     # runs if EasyCI stops the job (cancel, timeout, stall kill); see below
    on_kill_minutes: 10       # time limit for on_kill
    setup: ./prepare.sh       # runs first, as step 0; a failure fails the job; see below
    cleanup: ./release.sh     # always runs after the steps (pass, fail, cancel, timeout)
    cleanup_minutes: 10       # time limit for cleanup
    skip_steps: [3, "Upload coverage"]   # by 1-based index or by name
    evidence: [reports/**]    # copied into the run's evidence after the job
    required_env: [MY_TOKEN]  # host variables passed through; masked as *** in logs only when the
                              # name contains TOKEN, SECRET, PASSWORD or KEY
    toolchains: {node: ignore}           # do not check this setup-* version
    services: {postgres: {version: 16}}  # a private PostgreSQL for this job (wsl backend)
    env: {APP_DB: "${{ env.DATABASE_URL }}"}  # extra job variables, evaluated last
```

`services: {postgres: {}}` starts a PostgreSQL server just for that job inside the WSL distro (it
needs the distro's `postgresql` package), on a random port with a random password, and exports
`DATABASE_URL`, `PGHOST`, `PGPORT`, `PGUSER`, `PGPASSWORD` and `PGDATABASE`. It is stopped and
deleted when the job ends; the password is masked in logs. `env:` adds job variables on top of the
workflow's own, so a project can rename those values for its tests.

`on_kill` is for jobs that start things outside EasyCI's own process tree, such as a delegated
runner that sets up a database or swap file inside WSL. When EasyCI stops a step because of a
cancel, a timeout or `stall_action: kill`, it kills the step's process tree first and then runs
`on_kill` in the same workspace with the same environment, plus `EASYCI_KILL_REASON` (`cancelled`,
`timed_out`, `step_timeout` or `stalled`). That happens before evidence is collected and before
the workspace is removed. It never runs when a job passes or fails on its own. Its output goes to
the job log, its exit code is recorded as `on_kill` on the job in `easyci status --json`, and it
never changes the job's result. Every step also sees `EASYCI_JOB` (the job id).

`setup` and `cleanup` let a project prepare the machine the way its own runner does, without
changing the workflow. `setup` runs as step 0 (`easyci.yml setup`) with the job's environment, so
it can add a folder to `$GITHUB_PATH` or a variable to `$GITHUB_ENV` for the steps that follow; if
it fails, the job fails there. `cleanup` runs after the steps in every case, including cancel and
timeout, with the same environment plus `EASYCI_JOB_STATE` (`passed`, `failed`, `cancelled`,
`timed_out`). It has its own time limit, its exit code is recorded as `cleanup` on the job, and it
never changes the job's result. The JuliaFlow native example uses them to give Julia the same
heap-size hint and temporary swap file that JuliaFlow's own runner uses on a 4 GiB WSL VM.

`busy_paths` is for projects that also have a runner of their own. A matching file counts as busy
when it is JSON with `"status": "running"` and something in its folder changed within
`busy_stale_minutes`; the run then waits in `preparing` and `easyci status` says what it waits for.

Workflow `paths:` and `paths-ignore:` filters are evaluated against the files changed between the
base and the tested commit (with ordered `!` patterns, as on GitHub). When there is nothing to
compare with (base equals the commit), the workflow is included and the plan says so.

Worked example for JuliaFlow: [`examples/juliaflow/easyci.yml`](../examples/juliaflow/easyci.yml)
runs every JuliaFlow job natively from the workflow's own steps, with `setup:`/`cleanup:` for Julia's
memory settings and the `-cold` profiles for empty caches. Register it once
(`easyci register --repo "D:\Julia Project" --config examples\juliaflow\easyci.yml --profile pr --desktop`)
and the dashboard and launcher run it. The earlier configuration that delegated
each job to JuliaFlow's own runner is kept in
[`legacy/juliaflow/easyci.delegated.yml`](../legacy/juliaflow/easyci.delegated.yml); it only works
on JuliaFlow commits that still have that runner.

Worked example for Ithax: [`examples/ithax/easyci.yml`](../examples/ithax/easyci.yml) runs a Python
version matrix, a Playwright interface and a Tauri desktop shell in a distro of its own, with a
`setup:` hook that puts the matrix's Python on `$GITHUB_PATH` (see the adoption guide).

## Where things are kept

Everything lives under `%USERPROFILE%\EasyCI` (set `EASYCI_HOME` to move it), never inside your
repository. Each run has its own folder `projects\<project>\runs\<run-id>\` with `run.json`
(state), `heartbeat.json` (rewritten every 10 seconds while the run is alive), `plan.json`,
`report.json` (results and the reproducibility record), one folder per job with `log.txt` and
artifacts, and `sha256.json`, written last, which seals the run.

Actions EasyCI downloads are kept in `actions\<owner>\<repo>\<commit>\`, each with a
`<commit>.json` next to it that records where it came from and a sha256 digest of its files; the
digest is checked every time the action is used.

## When things go wrong

- **"The run was interrupted"**: the PC restarted or the EasyCI process was killed. The next
  `easyci` command notices within about a minute, marks the run `interrupted`, releases the
  machine, and sets its GitHub checks to `error`. Start it again with `easyci run`.
- **"Reported to GitHub: not yet"**: posting failed (offline, logged out). Fix the login and run
  `easyci report RUN-ID`; the run itself is unaffected.
- **Stalled**: a job printed nothing for `stall_minutes`. By default that is only a label (Julia
  precompilation is often silent for a long time); `timeout_minutes` is what stops a job.
