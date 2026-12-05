# EasyCI product specification (draft 3)

Date: 2026-12-05. Status: draft, awaiting the owner's approval. Draft 2 (2026-11-07) was the build
specification for the MVP and Phases 1-4. All of it has been built; [docs/status.md](../status.md)
records what was delivered and how each exit check was met. This draft describes EasyCI as it is
today and sets the direction for what comes next. Where draft 2 and the code disagreed, the code
was taken as the truth and this text follows it.

What changed from draft 2:

- **Scope.** EasyCI is now described as a tool for any GitHub Actions repository on a Windows PC,
  not as a JuliaFlow runner. JuliaFlow is the origin story and the first adopter; Ithax is the
  second.
- **Delivered behaviour.** Sections 5-13 now describe what the code does: the wider expression
  language, matrices, local caches, artifacts between jobs, `setup:`/`cleanup:` hooks, services,
  the Podman backend (instead of Docker), `github_token`, `easyci register`, the dashboard, `watch`,
  the MCP server, PR comments, `target_url` and machine labels.
- **Three new sections and a scope.** A compatibility contract (section 14), environment
  provisioning (section 15) and runner-label mapping with a secrets policy (section 16), built on a
  survey of 20 popular public repositories run on 2026-12-05. EasyCI targets core CI jobs (tests,
  builds, lint, docs, benchmarks: about 60% of surveyed job definitions); release, security-upload,
  automation and coverage jobs stay on GitHub. Section 3.1 compares EasyCI honestly with a
  self-hosted runner, and positioning is the owner's first open question.
- **Roadmap.** The MVP and Phases 1-4 are marked delivered. Phase 5, "Broad compatibility", is new
  and has a measurable exit condition on core CI jobs. PR #17 (any version or SHA pin of mapped
  actions, case-insensitive functions) is open; the behaviour it brings is marked "(PR #17)" and
  applies once it is merged.

Sections 1-13 keep their numbers and the MVP acceptance criteria keep theirs (1-18), so references
in code and tests stay valid. Draft 2's sections 14 (MVP acceptance) and 16 (roadmap), which
`docs/status.md` cites, are now sections 17 and 19.

EasyCI is a local-first CI tool for a developer, or a small team, with a Windows PC. It reads the
GitHub Actions workflows a repository already has, runs them on that PC (inside WSL, directly on
Windows, or in Podman containers inside WSL), keeps every run alive under a detached supervisor
until it ends, writes tamper-evident evidence to disk, and posts the result back onto the commit on
GitHub, so pull requests show green or red checks. It is a single Python command, `easyci`, that an
AI coding agent can drive through JSON or MCP and that a non-programmer can drive through a Desktop
launcher, a local web page and plain sentences.

---

## 1. The problem

Hosted CI is metered. A private repository on GitHub's free plan gets a monthly allowance of runner
minutes; once it is used up, jobs stop starting until the next month unless someone raises the
spending limit. Projects with long test suites (data science, compiled languages, desktop
packaging, end-to-end browser tests) can use a month's allowance in a week. Raising the limit means
paying to wait on someone else's machine, while the developer's own PC, which is often faster and
already has the toolchains, sits idle.

Running the tests locally is the obvious answer, and most developers already do it by hand. What is
lost is everything that makes CI useful beyond "the tests pass on my machine": a run that is not
tied to a terminal, a clean copy of an exact commit, a record that can be checked later, and, above
all, a mark on the commit that a pull request reviewer (human or AI) can see. Self-hosted runners
and Actions emulators exist (section 3), but each brings a server, a registration secret, Docker,
or a second copy of the workflow.

EasyCI's problem statement is therefore general: **run a repository's own GitHub Actions workflows
on the developer's Windows PC, unattended and honestly, and report the result on the commit as if
CI had run it.**

### 1.1 Origin: JuliaFlow

EasyCI was built for JuliaFlow (Gravelaw/LowcodeMLtoolkit.jl), a private repository whose hosted
jobs stopped starting when its monthly minutes ran out with a spending limit of zero. One pull
request cost two to four runner-hours (web about 15 minutes, Julia 30-60 minutes cold, a release
gate 60-180 minutes). Before EasyCI, the owner had two half-solutions:

1. A hardened Jenkins scaffold that could not start on the PC (broken Docker Desktop, no Java) and
   needed a person to paste a 64-character hash for every build.
2. JuliaFlow's own WSL runner script, which worked but died whenever the terminal or agent session
   that launched it ended, left runs stuck at `running`, kept a second hand-maintained copy of the
   workflow, and never reported to GitHub.

The root causes EasyCI was built to remove remain its design rules: (a) a run's lifetime must not
depend on the caller's session; (b) a supervisor must notice stuck or orphaned runs; (c) there must
be no second copy of the workflow; (d) results must be visible on GitHub; (e) nothing may be
hardcoded to one project or distro; (f) the tooling must be operable by an AI agent and by someone
who is not a DevOps specialist.

JuliaFlow now runs every job from its own workflow steps through EasyCI, and its own runner script
has been retired (Gravelaw/LowcodeMLtoolkit.jl#69).

### 1.2 Second adopter: Ithax

Ithax (Gravelaw/Ithax: Python, a TypeScript interface and a Tauri desktop shell) was onboarded in
November 2026 without changing its workflow. All six of its code jobs gave the same verdict as
GitHub on the same commit, and reporting is now on. Onboarding showed where the real cost of
adopting EasyCI lies: not in the workflow import, but in preparing a Linux environment with the
right toolchains (section 15).

### 1.3 How far the general claim holds today

A read-only survey on 2026-12-05 ran EasyCI's planner, unchanged and without any `easyci.yml`, over
the workflows of 20 popular public repositories (requests, flask, fastapi, pytest, scikit-learn,
ruff, express, axios, vite, got, tokio, ripgrep, gin, cobra, junit5, spring-petclinic,
Newtonsoft.Json, DataFrames.jl, rails, laravel): 559 planned jobs from 438 job definitions in the
workflow files. As they stand, 11 jobs (2%) would run. If any version or commit-SHA pin of the core
actions were accepted, 63 (11%) would. The blockers are listed in section 14.4.

Not every job is a candidate. Classified by purpose (by keyword, so approximate), about 60% of the
438 job definitions are "core CI": tests, builds, linting, docs and benchmarks. About 37% are
release and publishing, security scans, repository automation and coverage uploads, which need
secrets, GitHub services or GitHub-only events and belong on GitHub (section 14.6). Of the 264 core
job definitions, 18 (about 7%) plan as runnable even with the action version fix of PR #17.

The product is sound for repositories shaped like JuliaFlow and Ithax; it is not yet a general
tool. Phase 5 (section 19) is the plan to close that gap for core CI jobs, and whether to go further
is the owner's first open question (section 20.2).

## 2. Target users and personas

| Persona | Who | What they need from EasyCI | What they must never need |
|---|---|---|---|
| **The agent** (Claude Code, Codex, other coding agents) | Writes code, pushes a branch, wants to know whether checks pass before asking a person to merge | `--json` on every command or the MCP tools, stable exit codes, a run id to poll, a failure summary it can quote, and a run that keeps going after its session ends | Knowledge of WSL internals, interactive prompts, secrets |
| **The owner** | A developer with a Windows 10/11 PC and WSL2 who maintains one or more GitHub repositories and is not a DevOps specialist | One button or one command; a status sentence in English; `easyci doctor` saying what is wrong and how to fix it; green or red marks on the pull request | Editing YAML beyond a short `easyci.yml`, reading stack traces, administering a server |
| **The small team** (2-5 people) | Several people or PCs reporting on the same repository | Shared settings in `easyci.yml`, per-PC settings outside the repository, statuses that say which machine ran what | A central server they have to host and secure |

The agent remains the primary user: it types most commands. The owner is served by the setup
command, launchers and dashboard. The team persona is served by machine labels and the team guide
([docs/guide/team.md](../guide/team.md)) and otherwise constrains design (nothing machine-specific
in the repository).

## 3. Positioning: why not an existing tool

The landscape was compared on 2026-11-07. The conclusions still hold:

| Option | Why not, for this kind of user | What EasyCI takes from it |
|---|---|---|
| **GitHub-hosted runners** | Metered minutes; with a zero spending limit jobs silently never start, and with a raised one the cost is paid to wait on someone else's machine | The workflow YAML itself; the commit-status contract |
| **Self-hosted `actions/runner`** | The strongest alternative; see section 3.1 | Run the real YAML, not a copy |
| **nektos/act** | Runs before a push, but needs Docker; its images approximate the hosted runners; services and some actions behave differently; reports nothing to GitHub. See section 3.1 | Read `.github/workflows` directly |
| **Jenkins** | A Java controller, plugins, Groovy and an admin UI for one person; see section 4 | Commit-pinned snapshots, sha256 inventories, fail-closed locks, never-overwrite promotion, localhost-only |
| **Woodpecker / Drone** | A server plus agents, Docker, and a forge webhook reaching the PC | A simple pipeline model |
| **Gitea / Forgejo Actions** | Actions-compatible YAML, but requires hosting a forge | Compatibility target for the YAML subset |
| **Dagger / Earthly** | Pipelines in their own SDK or format on a container engine; neither reads Actions YAML nor reports. See `docs/evaluations/container-backends.md` | Nothing; a job can delegate to `dagger call` through `command:` |
| **Buildkite** | Your agents, their paid control plane | The agent/control-plane split, kept local |
| **pre-commit / lefthook** | Seconds-long hooks, not hour-long suites | Complementary |
| **DVC / MLflow / CML** | Data and experiment tooling, not CI | `easyci-metrics.json`, an artifact store outside Git, data hashes in the reproducibility record |

EasyCI's position: **the control plane is a folder on your own disk, the engine is one Python
process per run, the workflow definition is the one GitHub already reads, and the only external
contact is posting statuses (and optionally one comment) on your own commit through the `gh` login
you already have.** No server, no new secret, no inbound network, no Docker.

### 3.1 Does an existing tool make EasyCI redundant?

The owner asked this directly, and the honest answer is: partly.

**A self-hosted GitHub Actions runner** (`actions/runner`) installed in WSL on the same PC runs the
real workflows with near-full compatibility: any marketplace action, secrets, reusable workflows,
composite actions and every event GitHub supports. Its minutes are not billed today. For the
original JuliaFlow problem (hosted minutes used up, spending limit zero) it would have worked. Its
costs are:

- Actions must stay enabled on the repository, and the runner must be registered with a
  registration token and kept online as a service.
- Jobs start only from GitHub events, that is after a push. There is no "check this local commit
  before I push" and no run an agent can start on an arbitrary commit.
- GitHub remains the control plane, so a future pricing change for self-hosted minutes (one was
  proposed and then postponed) or an outage affects it.
- On a public repository, pull requests from forks can run code on the PC unless the repository is
  configured carefully.
- It provides no sealed evidence, no promotion, no JSON contract for agents, no failure explanation
  and no plain-language status. Logs live on GitHub.

**nektos/act** runs workflows locally before a push, which EasyCI also does, but in Docker images
that approximate the hosted runners, with known differences in services and some actions, and it
reports nothing to GitHub. It answers "does my workflow roughly work", not "is this commit green".

**What EasyCI offers that neither does:** runs on any local commit, before or without a push,
started by a person or an agent; no GitHub-side setup beyond the `gh` login; a detached supervisor
with heartbeat, stall detection and orphan reaping; sealed, verifiable evidence and never-overwrite
promotion; `explain`, the status sentence and the dashboard; the same result posted on the commit.

**EasyCI's main weakness:** compatibility. It re-implements GitHub Actions semantics itself, so
every action, key and expression it supports is code to write and keep in step with GitHub. Today
only about 7% of core CI job definitions in popular repositories plan as runnable (section 1.3), and
some job types (secrets, hosted services, GitHub-only events) will never be. A self-hosted runner
has none of this cost.

How EasyCI should position itself against these tools (stay a focused local-verification layer,
hand unsupported jobs to a self-hosted runner or act, or pursue broad compatibility) is not decided
here. It is the first open question for the owner (section 20.2).

## 4. Decision: Jenkins off the critical path (done)

Draft 2 decided to replace the Jenkins scaffold rather than keep it. That was done in Phase 1: the
scaffold lives under `legacy/jenkins/` with a status note, its tests are outside the default suite,
and it is not maintained. Its ideas survive as design rules in EasyCI: commit-pinned git-bundle
snapshots with a verified tree id; a sha256 inventory written last; a fail-closed directory lock;
promotion that never overwrites; no command taken from untrusted parameters; localhost-only
listening.

## 5. Architecture

### 5.1 Components

EasyCI is one Python package (`easyci/`, Python 3.11 or newer, standard library plus PyYAML) with
one console script.

| Component | Responsibility |
|---|---|
| **CLI** (`cli.py`) | Parses commands, prints plain text or `--json`, maps outcomes to exit codes. Never does long work itself |
| **Importer** (`workflow.py`, `expr.py`) | Reads `.github/workflows/*.yml` and `easyci.yml`, evaluates triggers, expands matrices and produces a *plan*: ordered jobs, mapped steps, a backend per job, and the exact reason for anything unsupported |
| **Snapshot** (`snapshot.py`) | Bundles the tested commit and its base, verifies the tree id, clones it cleanly with hardened Git settings |
| **Launcher** (`launch.py`, `_launch.py`) | Starts the supervisor detached from the caller, with a Task Scheduler fallback (section 5.3) |
| **Supervisor** (`supervisor.py`) | One detached process per run: queue lock, snapshot, jobs through a backend, logs, heartbeat, timeouts, stalls, caches, artifacts, services, reporting, evidence. The only writer of `run.json` |
| **Backends** (`backends/native.py`, `wsl.py`, `podman.py`) | Turn "run this script with this environment in this folder" into a process; probe toolchains; kill process trees; translate paths (section 9) |
| **Cache** (`cache.py`) | Local `actions/cache` store with size limits |
| **Reporter** (`github.py`) | Commit statuses and the optional PR comment through `gh api`; idempotent; retried by `easyci report` |
| **Store** (`store.py`) | On-disk layout, run ids, queue lock, reaper, inventories, retention, artifact store, data hashes |
| **Explainer** (`explain.py`) | Status sentences and failure summaries in plain English |
| **Doctor** (`doctor.py`) | Host and repository checks, each with a fix sentence |
| **Onboarding** (`onboard.py`) | `easyci setup`: detects stacks, picks a backend, writes a starter workflow and `easyci.yml` on request |
| **Dashboard** (`dashboard.py`) | A local web page on 127.0.0.1: runs, live log, Run checks and Cancel |
| **Watch** (`watch.py`) | Polls GitHub for new heads of the user's own open pull requests and queues runs |
| **MCP server** (`mcp.py`) | The same operations as tools for AI agents over stdio |
| **Promotion** (`promote.py`) | Copies a passed run's artifact into a never-overwritten release folder with a receipt |

There is no daemon. Every `easyci` command is short-lived except the supervisor, which lives
exactly as long as its run, and the dashboard and `watch`, which run only while the user keeps them
open.

### 5.2 Run lifecycle

A run is created by `easyci run` (or the dashboard, launcher, `watch` or MCP). The CLI writes
`request.json`, spawns the supervisor detached, waits briefly for the first heartbeat and returns
the run id.

```
                 easyci run
                     |
                     v
   +----------+   lock   +-----------+  snapshot  +---------+
   |  queued  | -------> | preparing | ---------> | running | --+--> passed
   +----------+          +-----------+            +---------+   +--> failed
        |                      |                     |  ^        +--> unsupported
        |                      |                     |  |        +--> timed_out
        |                      |                     v  |        +--> cancelled
        |                      |               (stalled flag)    +--> interrupted
        |                      |                     |
        +----------------------+---------------------+---- any live state whose
                                                           heartbeat goes stale and
                                                           whose supervisor PID is dead
                                                           is reaped to: interrupted
```

| State | Meaning |
|---|---|
| `queued` | Waiting for the machine's queue lock |
| `preparing` | Lock held; bundling, cloning, probing toolchains; or waiting for a project's `busy_paths` |
| `running` | Jobs executing; sub-fields name the current job and step and whether it is `stalled` |
| `passed` | Every selected job passed |
| `failed` | A step failed, or a stalled job was killed |
| `unsupported` | The plan contained something EasyCI cannot honestly run; nothing of that job ran |
| `timed_out` | A job exceeded its time limit; its process tree was killed |
| `cancelled` | `easyci cancel` (or the dashboard) stopped it |
| `interrupted` | The supervisor died; set by the reaper in a later command |

The rules from draft 2 are unchanged and delivered: terminal runs are never modified except for
GitHub reporting retries; `stalled` is a flag, not a state (default `stall_minutes` 20, default
action `mark`); the heartbeat is rewritten every 10 seconds and a run whose heartbeat is older than
60 seconds with a dead supervisor is reaped at the start of the next command; one run uses the
machine at a time, others wait in order (or exit 5 with `--no-queue`); Windows is kept awake while
a run is live. Jobs within a run execute one after another in `needs:` order.

### 5.3 Supervisor detachment on Windows

The supervisor survives the closing of the console, the end of the agent session, the killing of
the parent process and the end of a scheduled task. It is spawned with `DETACHED_PROCESS |
CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB`, its standard streams go to files in the run
folder, and when the caller sits in a Job object that forbids breakaway, it is started through a
one-off Task Scheduler task instead. The launch path is recorded in `run.json.launch`. It ignores
console control events and is cancelled only through a `cancel` file. Acceptance criterion 3
tests this against a real closed console and a session that kills its Job object.

### 5.4 On-disk layout

Everything lives under `EASYCI_HOME`, default `%USERPROFILE%\EasyCI` (visible in Explorer), never
inside a repository.

```
%USERPROFILE%\EasyCI\
  config.yml                      this PC's settings: backend, machine_name, machine_label,
                                  dashboard_url, cache_limit_gb, retention
  easyci.log                      engine log
  queue.lock\owner.json           present only while a run holds the machine
  cache\<project>\                actions/cache store for native jobs (WSL jobs: ~/.easyci/cache/<project>)
  artifacts\<project>\<run>\...   artifacts over artifact_threshold_mb, with a pointer in the run
  projects\<slug>\
    project.json                  repo path, remote, registered config and profile
    runs\<run-id>\                run-id = YYYYMMDD-HHMMSS-xxxx
      request.json  run.json  heartbeat.json  plan.json  report.json
      source.bundle               the tested commit and its base
      jobs\<job>\                 job.json, log.txt (redacted), artifacts\, metrics.json
      sha256.json                 inventory of every file, written last; the run is sealed
```

WSL jobs run in a clean clone on the distro's own ext4 filesystem (`~/.easyci/work/<run-id>/`), not
on `/mnt/<drive>`, because package managers and compilers are several times slower on the Windows
mount. Logs are streamed back; the WSL workspace is removed at the end unless `--keep`.

## 6. Agent interface

Every command accepts `--json`: stdout then holds exactly one JSON document with `"schema":
"easyci/1"`, and anything for humans goes to stderr. `easyci mcp` serves the same operations as MCP
tools over stdio (`easyci_setup`, `easyci_plan`, `easyci_run`, `easyci_status`, `easyci_wait`,
`easyci_logs`, `easyci_explain`, `easyci_cancel`, `easyci_list`, `easyci_doctor`,
`easyci_verify`), with the same JSON shapes.

### 6.1 Commands

| Command | Does |
|---|---|
| `easyci run [--repo] [--commit\|--ref] [--base] [--base-ref] [--profile\|--event push\|pull_request\|workflow_dispatch] [--job ...] [--workflow] [--backend] [--config] [--wait] [--no-queue] [--no-report] [--keep]` | Creates a run and starts the detached supervisor; returns at once unless `--wait` |
| `easyci status [RUN-ID] [--watch]` | State of a run (default: the latest for this repository) |
| `easyci list [--limit N] [--state S]` | Recent runs |
| `easyci logs RUN-ID [--job] [--tail N] [--follow]` | Job log |
| `easyci wait RUN-ID [--timeout MIN]` | Blocks until the run ends; the exit code is the result |
| `easyci cancel RUN-ID` | Stops a run within 30 seconds |
| `easyci explain RUN-ID` | Plain-language failure summary with the failing step's last lines |
| `easyci plan` (same selection options as `run`) | Imports without running: jobs, steps, mapping decisions, unsupported reasons |
| `easyci doctor [--repo] [--config]` | Host and repository checks, each failure with a fix |
| `easyci report RUN-ID` | Re-posts GitHub statuses |
| `easyci verify RUN-ID` or a release folder | Recomputes sha256 inventories; exit 1 on any mismatch |
| `easyci clean [--keep N]` | Deletes runs beyond retention, never the latest passed run of a profile |
| `easyci setup [--write\|--commit] [--desktop] [--run]` | Detects the project and proposes a backend, a starter workflow and `easyci.yml` |
| `easyci register [--config] [--profile] [--clear] [--desktop]` | Remembers a config kept outside the repository and a default profile |
| `easyci watch [--interval MIN] [--once] [--profile] [--config] [--all-authors] [--no-report]` | Queues runs for new heads of open pull requests |
| `easyci dashboard [--port 8765] [--open]` | Local web page |
| `easyci promote RUN-ID --artifact NAME --to DIR [--version]` | Durable release copy with a receipt |
| `easyci compare [RUN ...]` | Metrics of two runs side by side (default: the last two passed) |
| `easyci mcp` | MCP server over stdio |

`RUN-ID` may be a unique prefix. [docs/usage.md](../usage.md) is the user-facing reference.

### 6.2 JSON shapes and exit codes

The run object carries `run_id`, `project`, `repo`, `commit`, `tree`, `base`, `event`, `profile`,
`state`, `stalled`, `launch`, timestamps, `elapsed_s`, `jobs[]` (each with `name`, `state`,
`backend`, step counts, `exit_code`, `reason`), `github` (contexts and their posted states),
`paths.run_dir` and `plain`, the one-sentence status. Errors carry `error.code`, `error.message`
and `error.fix`. Job states: `pending`, `running`, `passed`, `failed`, `unsupported`, `skipped`,
`timed_out`, `cancelled`, `interrupted`; `reason` is a short machine string such as `step_failed`,
`stalled`, `unsupported_uses:docker/build-push-action@v5` or `toolchain_mismatch:node 26.3.0 != 25`.

| Code | Meaning |
|---|---|
| 0 | Success; for `wait` and `run --wait`, the run passed |
| 1 | The run failed, or `verify` found a change |
| 2 | Usage or configuration error |
| 3 | Environment problem (missing tool, distro, `gh` login) |
| 4 | Unsupported workflow content and no override |
| 5 | Machine busy and `--no-queue` given |
| 6 | The run did not complete (`cancelled`, `interrupted`, `timed_out`), or `wait --timeout` ran out |
| 7 | Run id, job, repository or commit not found |
| 10 | Internal error; details in `easyci.log` |

Agents branch on `data.state`, not on the exit code of `status`.

## 7. Non-programmer interface

The same engine in plain words. Every problem comes with a fix sentence, and nothing shows a stack
trace by default. All of the following is delivered.

| Need | How |
|---|---|
| "Is my computer ready?" | `easyci doctor`: a checklist in English, each failed line ending with "Fix: ..." |
| "Get my project ready" | `easyci setup` detects Node, Python, Julia, Go, Rust, Java (Maven, Gradle) and .NET, picks a backend that has the tools, and shows what it would write: a starter `.github/workflows/ci.yml` only if the project has none (ordinary Actions YAML that GitHub can also run) and an `easyci.yml`. Nothing is written without `--write` or `--commit`, and nothing is overwritten |
| "Run my checks" | `easyci run`; the **Run checks** Desktop launcher (a window that waits and ends with a one-line verdict); the dashboard's button |
| "What is happening?" | `easyci status` and the dashboard show one sentence, e.g. "Your tests are running: julia (job 2 of 3), step 2 of 2, 12 minutes so far." |
| "Why did it fail?" | `easyci explain`, the dashboard, and the optional PR comment |
| "Did it reach GitHub?" | The sentence ends with whether GitHub shows the result, or says to run `easyci report` |

The state sentences are those of draft 2 (for example "Waiting for the previous run to finish",
"Getting a clean copy of your code ready", "All checks passed in M minutes. GitHub shows green on
commit abc1234."), plus "Waiting for another test run on this project to finish" while a project's
`busy_paths` say its own runner is busy. A project with its configuration kept outside its
repository is registered once (`easyci register --config ... --profile ... --desktop`), after which
the launcher and dashboard use that configuration with no flags. The owner's Phase 2 exit check
(starting a run and reading its result with no terminal) was met this way.

## 8. Workflow reuse: reading `.github/workflows`

EasyCI reads the repository's real workflow files at the tested commit (from the bundle, not the
working folder). There is no second copy of the workflow to keep in sync.

### 8.1 Import rules

1. Every `*.yml`/`*.yaml` under `.github/workflows/` is parsed with PyYAML's safe loader. The `on:`
   block selects the workflows for the requested event: `push` and `pull_request` with `branches`,
   `branches-ignore`, `paths` and `paths-ignore` filters honoured (paths against the files changed
   between base and commit, with ordered `!` patterns); a push filter that only matches tags never
   applies; `workflow_dispatch` workflows are selected by name only (`--workflow` or a profile's
   `workflow:`). Other events are not run (section 14.2).
2. Jobs are ordered by `needs:`; cycles are a configuration error. Jobs run one after another. A
   job whose dependency did not pass is `skipped` unless its `if:` says otherwise.
3. `runs-on` selects the backend (section 14.3); `easyci.yml` can override it per job.
4. `run:` steps use GitHub's shell semantics: `bash --noprofile --norc -eo pipefail` for bash (Git
   Bash on `native`, real bash in WSL and Podman), `sh`, and `pwsh`, `powershell` and `cmd` on
   `native` only. The default shell is `pwsh` for `windows-*` jobs on `native` and bash elsewhere,
   as on GitHub. `defaults.run`, `env` (workflow, job, step), `working-directory`,
   `continue-on-error` (a literal on a step), `timeout-minutes` (job and step; default 360) are
   honoured.
5. Step `id` with `$GITHUB_OUTPUT`, `$GITHUB_ENV`, `$GITHUB_PATH` and `$GITHUB_STEP_SUMMARY` work,
   so `steps.<id>.outputs`, job `outputs:` and `needs.<job>.outputs` work.
6. `strategy.matrix` is expanded with `include`, `exclude`, `fail-fast` (default true) and
   `fromJSON` of literal values; `runs-on: ${{ matrix.os }}` is resolved per combination. Each
   combination is its own job (id `build-ubuntu-20`, context `easyci/build-ubuntu-20`), and
   `needs: build` waits for all of them. Matrices built from `needs` outputs are unsupported.
7. Variables set for every step: `CI=true`, `EASYCI=1`, `EASYCI_RUN_ID`, `EASYCI_SHA`,
   `EASYCI_BASE`, `EASYCI_EVENT`, `EASYCI_PROFILE`, `EASYCI_JOB`, and the usual `GITHUB_*` and
   `RUNNER_*` variables. `GITHUB_ACTIONS` is deliberately **not** set: code that checks it should
   learn the truth.
8. Anything the importer does not understand makes the *job* `unsupported` with a precise reason.
   It is never skipped as a pass and never guessed.

### 8.2 `uses:` mapping

Entries marked "(PR #17)" describe that pull request, which is open at the time of writing: until
it is merged, the earlier limits below still apply.

| Action | Versions accepted | EasyCI behaviour |
|---|---|---|
| `actions/checkout` | Any tag or commit-SHA pin (PR #17) | Clean clone of the tested commit from the bundle (`path:` honoured). `ref:` must be empty or name the tested commit or ref; `repository:` must be this repository; `submodules` is unsupported. `fetch-depth` is ignored: the bundle holds the commit and its base |
| `actions/setup-node`, `actions/setup-python`, `julia-actions/setup-julia`, `actions/setup-java`, `actions/setup-go` | Any ref | **Verification, not installation.** The backend is probed and the requested version must match by the components given (`25` matches 25.9.0, `1.12.7` must be exact; `x` and `*` are wildcards). A version taken from a matrix is resolved first. Version files (`*-file` inputs) are unsupported. A mismatch makes the job unsupported with `toolchain_mismatch:...` and a fix sentence. A setup step with an `if:` is only checked when it runs. `cache:` inputs are ignored |
| `astral-sh/setup-uv` | Any ref | Verification as above. Without a `version` input, the pin setup-uv itself would use is checked: `required-version` in `uv.toml`, else `[tool.uv]` in `pyproject.toml`, at the tested commit (a range is unsupported). `version: latest` accepts any installed uv. Download and cache inputs are ignored; inputs that change the environment (`python-version`, `activate-environment`, `tool-dir`, ...) are unsupported. The `uv-version` output comes from the probe; reading `uv-path` or `uvx-path` is unsupported |
| `actions/cache`, `actions/cache/restore`, `actions/cache/save` | Any tag or commit-SHA pin (PR #17) | **Local cache.** Exact key first, then the newest entry for each `restore-keys` prefix; `actions/cache` saves after the job passes. Outputs `cache-hit`, `cache-primary-key`, `cache-matched-key`. Native jobs cache under `%EASYCI_HOME%\cache\<project>`, WSL jobs inside the distro; each project's cache is capped by `cache_limit_gb` (default 10). Glob or `!` paths and `lookup-only` are unsupported; inside job containers the cache is always a miss |
| `actions/upload-artifact` | Any tag or commit-SHA pin (PR #17) | Copies `path:` into the run's evidence; `if-no-files-found` honoured; large artifacts go to the artifact store |
| `actions/download-artifact` | Any tag or commit-SHA pin (PR #17) | Copies an artifact uploaded earlier in the same run (`name` and `path` only) |
| anything else | | `unsupported`, naming the action. `skip_steps`, `command:` or `skip: true` are the escape hatches (section 14.5) |

Without PR #17, checkout is accepted only at `v3`-`v5` and cache and artifacts only at `v3`/`v4`.
With it, any non-empty ref of a mapped action is accepted, because EasyCI carries out the action itself
and never downloads it; a mapped action with no version at all is unsupported. Section 14.4 states
the policy and what still has to follow it.

### 8.3 `${{ }}` expressions

Supported in `if:`, `with:`, `env:`, `run:`, `name:`, `runs-on`, matrices, outputs and container
settings:

- Literals (strings, numbers, booleans, null); operators `== != < <= > >= && || !`; parentheses;
  property access `a.b`, `a['b']`, `a[0]`, and `*` filters.
- Status functions `always()`, `success()`, `failure()`, `cancelled()`.
- Functions `contains`, `startsWith`, `endsWith`, `format`, `join`, `toJSON`, `fromJSON` and
  `hashFiles`. Function names are case-insensitive, as on GitHub (`toJson` works; PR #17).
- Contexts: `github` (`sha`, `ref`, `ref_name`, `ref_type`, `head_ref`, `base_ref`, `repository`,
  `repository_owner`, `event_name`, `server_url`, `event.pull_request.head.sha`,
  `event.pull_request.base.sha`, `event.repository.default_branch`, and `event.before` on a push,
  which is the run's base commit); `env`; `needs.<job>.outputs.*` and `.result`;
  `steps.<id>.outputs.*`, `.outcome`, `.conclusion`; `matrix`; `strategy` (`job-index`,
  `job-total`, `fail-fast`, `max-parallel`); `job.status` and `job.services`; `runner` (`os`,
  `arch`, `temp`, `name`).
- `github.token` only when `easyci.yml` sets `github_token` (section 16.2).

Values EasyCI cannot know (`secrets.*`, `vars.*`, `inputs.*`, `github.actor`, pull-request numbers
and titles, other `github.event` fields) make the job unsupported rather than reading as empty,
with the expression in the reason. An `env:` given as one expression instead of a mapping (for
example `env: ${{ fromJSON(...) }}`) at workflow, job or step level is reported as
`unsupported_expression:<where> env as one expression` (PR #17).

### 8.4 `easyci.yml`

Optional. It lives at the repository root and is read from the tested commit, or it is kept outside
the repository and passed with `--config` or saved with `easyci register` (its sha256 is recorded
in the run either way). Unknown keys are a configuration error.

Top-level keys:

| Key | Meaning |
|---|---|
| `version` | `1` |
| `backend` | Where `ubuntu-*` jobs run: `native`, `wsl`, `wsl:<distro>` or `podman:<distro>` |
| `container_backend` | `podman:<distro>` for jobs with `container:` or `services:` |
| `report` | Post commit statuses (default `true`; `--no-report` or `report: false` in the PC's `config.yml` turn it off) |
| `pr_comment` | Keep one EasyCI comment on the pull request |
| `machine_label` | Contexts `easyci/<job>@<machine>` for several PCs |
| `profiles` | Named selections: `event`, `jobs`, optional `workflow` |
| `jobs` | Per-job overrides (below) |
| `github_token` | `none` or `env` (section 16.2) |
| `busy_paths`, `busy_stale_minutes`, `busy_wait_minutes` | Wait while a project's own runner reports `running` |
| `gpu` | `required` or `optional` (`nvidia-smi` on the backend) |
| `data` | Paths or globs hashed into the reproducibility record |
| `artifact_threshold_mb` | Artifacts above this go to the artifact store (default 100) |
| `retention` | Runs kept per project by `easyci clean` |

Per-job keys: `skip`, `when: always|workflow`, `backend`, `command` (replaces every step),
`timeout_minutes`, `stall_minutes`, `stall_action: mark|kill`, `skip_steps` (1-based indexes or
names), `evidence` (globs copied into the evidence), `required_env` (host variables passed through
and masked), `toolchains: {<tool>: ignore}`, `env` (extra job variables, evaluated last), `services:
{postgres: {version: N}}`, `setup` (runs as step 0; may write `$GITHUB_PATH` and `$GITHUB_ENV`; a
failure fails the job), `cleanup` and `cleanup_minutes` (always run after the steps, never change
the result), `on_kill` and `on_kill_minutes` (run only when EasyCI itself stops a step).

Two worked examples live in this repository:

- [`examples/juliaflow/easyci.yml`](../../examples/juliaflow/easyci.yml): every JuliaFlow job run
  natively from its workflow steps in `wsl:juliaflow-ci-ubuntu24`, a private PostgreSQL per job,
  `setup:`/`cleanup:` for Julia's heap-size hint and a temporary swap file, `-cold` profiles for
  empty caches, and a `release-candidate` profile on `workflow_dispatch`. `skip: true` and `when:
  always` replace JuliaFlow's hosted-only `execution-policy` gate. The configuration that delegated
  each job to JuliaFlow's old runner is kept in `legacy/juliaflow/`.
- [`examples/ithax/easyci.yml`](../../examples/ithax/easyci.yml): a Python version matrix, a
  Playwright interface and a Tauri desktop shell in `wsl:ithax-ci-ubuntu24`, two hosted-only jobs
  skipped, `github_token: none`, and a `setup:` hook that puts the matrix's Python first on PATH.

Both are kept outside their repositories and registered with `easyci register`.

## 9. Execution backends

| Backend id | How a step runs | Kill | Label in evidence |
|---|---|---|---|
| `native` | Git for Windows `bash.exe` for bash steps; `pwsh`, `powershell` or `cmd` when declared; workspace under the run folder | The step's Windows Job object and process tree | Windows edition and `native` |
| `wsl:<distro>` | `wsl -d <distro> --exec setsid bash <script>`, workspace on the distro's ext4; output streamed to `log.txt` | `kill -TERM` then `-KILL` on the process group; `wsl.exe` tree killed | `wsl:<distro>` and its `/etc/os-release` |
| `podman:<distro>` | Like `wsl`, plus GitHub's `container:` and `services:` through rootful Podman inside a dedicated distro: a network per job, service containers under their names with `env`, published `ports` on 127.0.0.1 and health-check waits; steps run in the job container via `podman exec` when there is one | As `wsl`, then containers and network removed | `podman:<distro>` and the image |

The `wsl` id without a distro means the WSL default distro. Common contract: probe toolchains,
prepare a workspace, execute a step with an environment, kill, clean up, translate paths. Backends
never decide pass or fail; the supervisor does.

Services: on `wsl`, `services: {postgres: {}}` in `easyci.yml` starts a private PostgreSQL inside
the distro (its `postgresql` package) on a random port with a random password, exports
`DATABASE_URL` and the `PG*` variables, and deletes it when the job ends. Workflow `services:` and
`container:` need the Podman backend (`container_backend:`). Container and service settings may
only use `github` and `matrix` values, because containers start before any step; Podman `volumes`,
registry `credentials` and `options` other than health checks are unsupported.

Podman, not Docker, is the container engine. Docker Desktop was broken on the reference PC, and
Podman inside a WSL distro needs no Windows service, no licence and no daemon of EasyCI's own
(`docs/evaluations/container-backends.md`). Dagger was evaluated and not adopted.

GPU: `gpu: required` makes `doctor` and `preparing` check `nvidia-smi` on the backend and mark the
run unsupported with a fix if it is missing. GPUs are not scheduled beyond the one-run queue.

## 10. GitHub integration

Commit statuses, and optionally one PR comment, through the user's existing `gh` login. No new
token, no GitHub App, no webhook, no inbound port.

- **Contexts.** `easyci` (overall) and `easyci/<job>` per selected job (matrix combinations each
  get their own). With `machine_label: true`, `easyci@<machine>` and `easyci/<job>@<machine>`, so
  two PCs never overwrite each other; the machine name is `machine_name` in the PC's `config.yml`
  or the Windows computer name. Contexts can be required checks in branch protection (for private
  repositories that needs a paid plan).
- **Transitions.** Contexts are `pending` while the run is queued or running (the description says
  "queued on", "waiting on" or "running on" the host); each job context becomes `success` or
  `failure` when the job ends, `error` for unsupported, timed-out, cancelled and interrupted jobs;
  the overall context is posted last. A skipped job's context says why.
- **Descriptions** (140 characters at most) name the result, the duration or failing step, the run
  id, and the backend or host, e.g. "passed in 14m 02s · run 20261107-141205-7f3a ·
  wsl:juliaflow-ci-ubuntu24".
- **`target_url`.** When the PC's `config.yml` sets `dashboard_url` to a `http://127.0.0.1` or
  `http://localhost` address, each status links to that run on the dashboard. The link only works
  on the PC that ran it, by design; without the setting there is no link.
- **PR comment** (`pr_comment: true`). One comment per open pull request whose head is the tested
  commit, created once and then edited: the verdict sentence, one line per job, the failure summary
  and log excerpt when a run fails, and a metrics table against the last passed run. It never
  comments on other pull requests.
- **Posting rules.** Statuses go only to the exact tested commit; owner and repository come from the
  `origin` remote. A failure to post never fails the run: it is recorded in `report.json` and
  retried by `easyci report`. `doctor` checks `gh auth status` and the `repo` scope.
- **`easyci watch`** polls every few minutes (default 5) for new heads of open pull requests in the
  same repository and queues a run for each. By default only the logged-in user's own pull requests
  are considered; `--all-authors` adds other people's. Fork pull requests are never run. `--once`
  is meant for Task Scheduler.
- **Hosted jobs** stay the project's business. A project can keep hosted Actions off (JuliaFlow's
  `execution-policy` job) or run both side by side (Ithax, whose EasyCI contexts sit next to its
  hosted checks and are not required).

## 11. Security model

- **Trusted code only.** EasyCI runs the owner's own repositories and branches. It never runs fork
  pull requests, and commands come only from the workflow files and `easyci.yml` at the tested
  commit (or the registered config file), never from CLI arguments or GitHub API responses.
- **No secrets stored.** EasyCI holds no tokens; `gh` holds the GitHub credential. The policy on
  host values is in section 16.2.
- **Redaction.** Values of passed-through variables whose names contain `TOKEN`, `SECRET`,
  `PASSWORD` or `KEY`, the host's `GH_TOKEN`/`GITHUB_TOKEN`, service passwords, and anything shaped
  like a GitHub token are replaced by `***` before logs reach disk, including values split across
  lines.
- **Localhost only.** The dashboard listens on 127.0.0.1, refuses requests whose Host header is not
  local, and requires a per-start random token for anything that starts or cancels a run. Published
  service ports bind 127.0.0.1.
- **Evidence integrity.** Runs are sealed with `sha256.json`; `easyci verify` detects changes. This
  proves byte identity, not trust.
- **Git hygiene.** Git runs with system and global configuration disabled, hooks and credential
  helpers cleared and prompts off; tracked symlinks and submodules are rejected.
- **Isolation is per run, not per user.** Steps run with the user's privileges, or the distro's
  user (often root in a dedicated distro). EasyCI is not a sandbox; that is the trusted-code
  assumption made explicit.

## 12. Evidence and artifacts

A run folder is the complete record. `report.json` holds the result and per-job results with
durations and exit codes; the plan with every mapping decision; backend ids and labels; probed
toolchain versions; the **reproducibility record** (commit, tree, base, sha256 of each workflow
file and of `easyci.yml`, sha256 of `package-lock.json`, `Project.toml`, `Manifest.toml`,
`uv.lock` and `poetry.lock` when present, `data:` hashes, EasyCI version, host); the GitHub statuses
posted; and the launch path.

Rules: evidence is written once and sealed; retention keeps the newest 20 runs per project (or
`retention`) and always the latest passed run of each profile; `easyci clean` is the only deleter;
nothing in a repository's working folder is modified by a run.

Artifacts larger than `artifact_threshold_mb` (default 100) move to
`%EASYCI_HOME%\artifacts\<project>\<run>\<job>\<name>`, leaving a pointer with every file's sha256
in the run, so run folders stay small and the store can serve as a DVC remote. `easyci verify`
checks the stored files too.

`easyci promote` copies a passed run's artifact into a release folder that is never overwritten,
under a fail-closed lock, with a `receipt.json`; `easyci verify <folder>` checks it. JuliaFlow's
release candidate was promoted this way in Phase 3.

## 13. Data science and long jobs

Long jobs are the normal case: a 6-hour default timeout, stall marking with per-job limits, sleep
prevention, and a supervisor that outlives any session. Julia specifics: precompilation is quiet
for many minutes (JuliaFlow uses `stall_minutes: 45`); the Julia depot is probed;
`Project.toml`/`Manifest.toml` hashes are recorded; `setup-julia` is verified, not installed.
Memory is a real limit on small WSL VMs, which every distro shares; `setup:`/`cleanup:` hooks can
add swap or heap hints for one job.

Metrics: a job may write `easyci-metrics.json` (a flat object of numbers and strings, at most 64 KB)
anywhere in its workspace. It is copied to `jobs/<job>/metrics.json`, named in the status sentence,
compared with `easyci compare`, and shown in the PR comment against the last passed run.

## 14. Compatibility contract

This section states what a repository needs in order to run on EasyCI, and what EasyCI promises in
return. It is the contract Phase 5 widens. It covers **core CI jobs** (section 14.6); jobs that are
GitHub-hosted by nature stay on GitHub.

### 14.1 What a repository needs

1. It is a Git repository with an `origin` remote on GitHub (for reporting; runs without
   reporting work for any Git repository).
2. Its checks are GitHub Actions workflows under `.github/workflows/`, triggered by `push`,
   `pull_request` or `workflow_dispatch`.
3. The jobs to run use `ubuntu-*` or `windows-*` runner labels (section 14.3), or are mapped to a
   backend in `easyci.yml`.
4. Their steps are `run:` steps or mapped actions (section 8.2) at an accepted version
   (section 14.4).
5. They do not need GitHub secrets, variables or workflow inputs (section 16.2).
6. The PC has the toolchains the setup actions ask for, in the backend the job runs on
   (section 15). EasyCI checks them; it does not install them.

In return EasyCI promises: every job is either run faithfully, skipped by an explicit rule, or
reported `unsupported` with the exact reason before anything of it runs. Nothing is guessed and
nothing unknown counts as passed. `easyci plan` shows all of this without running anything.

### 14.2 Events

| Event | Supported | How |
|---|---|---|
| `push` (71 workflows in the survey) | Yes | Default on the default branch. The base is `--base` or the merge-base; `github.event.before` is that base |
| `pull_request` (71) | Yes | Default on other branches. Base is the merge-base with the target branch (`--base-ref`, default the default branch); head and base SHAs available, the PR number and title are not |
| `workflow_dispatch` (56) | Yes, by name | Selected with `--workflow` or a profile's `workflow:`; `inputs.*` is unsupported |
| `schedule` (43), `pull_request_target` (19), `issues` (13), `issue_comment`, `merge_group`, `release`, `workflow_run` and others | No | Such workflows are simply not selected. They are mostly repository automation and releases, which stay on GitHub (section 14.6). `pull_request_target` exists to run with secrets on fork code, which EasyCI never does. A scheduled workflow's jobs can still be run by hand through a profile if they are also triggered by `workflow_dispatch` |
| `workflow_call` (25) | Not as an event | Marks a reusable workflow; calling one is reported `unsupported_reusable_workflow` today (section 14.4, Phase 5) |

### 14.3 Runner labels

| Label | Today | Phase 5 |
|---|---|---|
| `ubuntu-*` (including `ubuntu-latest`, `ubuntu-24.04`) | The project's `backend`, else the PC's default, else `wsl` | Unchanged. `*-arm` variants should become unsupported, because the WSL backends are x64 and would run them silently on the wrong architecture |
| `windows-*` | `native` | Unchanged |
| `macos-*` | Unsupported | Unsupported; EasyCI has no macOS host (section 18) |
| `self-hosted` and third-party labels (`depot-*`, `namespace-*`, `blacksmith-*`, `buildjet-*`) | Unsupported unless `easyci.yml` sets the job's `backend` | `runner_labels` mapping (section 16.1) |
| An expression other than a matrix value | Unsupported | Unchanged |

A job's `backend` in `easyci.yml` always wins over its label.

### 14.4 Action version policy and what is honestly unsupported

Without PR #17 the mapped actions are accepted only at the major versions EasyCI was written
against: checkout `v3`-`v5`, cache and artifacts `v3`/`v4` (the setup actions already accepted any
ref). Popular repositories have moved on: they use `checkout@v5`/`v6`, `upload-artifact@v5`-`v7`,
and many pin every action to a full commit SHA for supply-chain safety. In the survey this policy
blocked 174 action uses.

**Policy.** Points 1 and 2 come with PR #17 (open; they apply once it is merged); points 3 and 4 are
Phase 5.

1. Any tag (`v4`, `v4.2.1`, `v7`) or commit-SHA pin of a mapped action is accepted. EasyCI carries
   out the action itself and never downloads it, so the ref does not change what runs. In practice
   any non-empty ref is accepted, branch refs (`@main`) included; whether that is right for branch
   refs is open question 4. A mapped action with no version at all is unsupported.
2. The `uses:` text, ref included, is recorded in `plan.json`, so the evidence shows what the
   workflow asked for.
3. The safety net moves from the version to the **inputs**: every `with:` input of a mapped action
   is either implemented, explicitly ignored (with a note in the plan) or unsupported, as setup-uv
   already does. An input added in a newer major version that EasyCI does not know is then
   reported, never dropped silently. Today checkout, cache and the artifact actions still check only
   the inputs they know to be unsupported.
4. Where major versions differ in behaviour EasyCI implements (for example upload-artifact v4's
   rule that names are unique within a run), EasyCI follows the newest behaviour and says so in the
   plan.

What remains unsupported, measured by the survey (jobs affected out of 559; a job can have several
blockers):

| Blocker | Jobs | Status |
|---|---|---|
| Action version policy (checkout/cache/artifact versions, SHA pins) | 174 uses | Comes with PR #17 (open) |
| `dtolnay/rust-toolchain` | 69 | Phase 5: verify like the other setup actions (toolchain name, components, targets) |
| macOS runners | about 48 | Out of scope (no macOS host) |
| Job-level `continue-on-error` | 42 | Phase 5. Needs a design first: how a failed but allowed job shows in the overall result, in its GitHub context and to the jobs that `need` it |
| Reusable workflow calls (`jobs.<id>.uses`) | 40 | Reported as `unsupported_reusable_workflow:<ref>` (PR #17). Phase 5: expand local `./.github/workflows/x.yml` |
| Third-party runner labels (`depot-*`, `namespace-*`) | several repos | Phase 5: `runner_labels` |
| Function name case (`toJson`, `fromJson`) | several repos | Comes with PR #17 (open) |
| `pnpm/action-setup`, `ruby/setup-ruby`, `actions/setup-dotnet` | several repos | Phase 5: verification |
| Local composite actions (`uses: ./.github/actions/x`) | several repos | Phase 5: expand their `run:` and mapped steps inline |
| `secrets.*` | 5 repos | Not planned (section 16.2) |
| `docker/setup-*`, `docker/build-push-action` | several repos | Not planned; Podman covers `container:`/`services:` only |
| `codecov/codecov-action`, `github/codeql-action` | several repos | Not planned: they upload to hosted services and need tokens. `skip_steps` is the answer |
| Service `options` other than health checks, service `volumes` | several repos | Revisit after Phase 5 |
| `env:` as one expression (workflow, job or step) | a few repos | Reported precisely since PR #17; supporting it is not planned |

### 14.5 Escape hatches

A job that cannot run as written can still be brought under EasyCI without changing the workflow:

| Hatch | Use it when |
|---|---|
| `skip: true` | The job only makes sense on hosted Actions (a gate, a title check, an "all green" aggregate) |
| `skip_steps: [index or name]` | One step uploads to a hosted service (coverage, CodeQL) and the rest of the job is useful |
| `command:` | The job is better run by the project's own script; every step is replaced |
| `when: always` | The workflow's `if:` depends on something only hosted Actions decide |
| `toolchains: {<tool>: ignore}` | The version is chosen another way (a matrix selected by a `setup:` hook) |
| `setup:` / `cleanup:` | The environment needs preparing per job (PATH, swap, cold caches) |
| `backend:` | The job's label is not one EasyCI maps |
| `github_token: none` | A step reads `github.token` only for rate limits |

Every hatch is recorded in the plan and the evidence, so a reader can see exactly what was not run
as GitHub would have run it.

### 14.6 Core CI jobs and what stays on GitHub

The survey's 438 job definitions were classified by purpose, by keywords in their names, steps and
triggers. The counts are approximate.

| Purpose | Job definitions | EasyCI's target? |
|---|---|---|
| Tests | 135 (in 18 of the 20 repositories) | Yes: core CI |
| Build and packaging | 53 | Yes: core CI |
| Lint, formatting, type checks | 52 | Yes: core CI |
| Documentation builds | 12 | Yes: core CI |
| Benchmarks | 12 | Yes: core CI |
| **Core CI together** | **about 264 (about 60%)** | |
| Release and publishing | 99 | No: needs registry or release secrets |
| Security scans (CodeQL, zizmor, Scorecard) | 25 | No: upload to GitHub's code-scanning service |
| Repository automation (labels, stale issues, triage, Dependabot, issue and PR comments) | 39 | No: triggered by `issues`, `issue_comment`, `pull_request_target` or `schedule`, and acts on GitHub itself |
| Coverage upload | 5 | No: needs a hosted service and its token |
| **GitHub-hosted by nature** | **about 168 (about 37%)** | |

The remaining few percent did not fit a category. Because the classification is by keyword, the
category counts are approximate; the core-CI set (the five core rows) has 264 job definitions, and
that is the figure used in section 19.1.

**Core CI is what EasyCI is for:** the checks a developer wants answered before or right after a
push, which run the project's own code with its own toolchains. Jobs that are GitHub-hosted by
nature need secrets, GitHub services or GitHub-only events, and gain nothing from running on the
developer's PC. They are out of scope and stay on GitHub, next to EasyCI's statuses, as Ithax's
`pr-title` job and JuliaFlow's hosted gate already do.

With PR #17's version fix, 18 of the 264 core job definitions plan as runnable (about 7%).
Phase 5 aims at this group.

## 15. Environment provisioning

### 15.1 What onboarding taught

EasyCI verifies toolchains; it does not install them. Onboarding Ithax showed that this is where
almost all the effort of adopting EasyCI goes. The workflow imported with two small changes; the
distro took most of a day:

- **One WSL distro per project.** Projects need different and conflicting versions (Ithax: Python
  3.11 and 3.13, uv, Node 22, Rust with rustfmt and clippy, Tauri's Linux packages, WebKitWebDriver,
  Xvfb; JuliaFlow: Node 25, Julia 1.12, PostgreSQL 16). A distro per project keeps them apart and
  can be thrown away and rebuilt.
- **Keep Windows off the PATH.** WSL appends Windows' folders to PATH by default, so a Windows
  `python` or `npm` can be picked up instead of the distro's. `[interop] appendWindowsPath=false` in
  the distro's `/etc/wsl.conf` prevents it.
- **WSLg breaks Xvfb.** WSLg mounts `/tmp/.X11-unix` read-only in every distro, so tests that start
  Xvfb fail with "Xvfb did not start". A distro that needs no WSLg display can remove the mount at
  start with a `[boot] command` in `/etc/wsl.conf`.
- **A version matrix on one distro.** One `python3` cannot be both 3.11 and 3.13. `setup-python`
  puts the requested version first on PATH on GitHub; on EasyCI this needed a `setup:` hook and
  `toolchains: {python: ignore}`.
- **Memory is shared.** Every distro runs in one WSL VM whose size is set globally in
  `.wslconfig`; heavy jobs may need swap through `setup:`.

### 15.2 Proposed: `easyci setup --provision` (designed, not built)

`easyci setup` already detects stacks and picks a backend. The proposal extends it to generate a
**provisioning script** for a project's distro from what the workflows ask for:

1. **Inputs.** The plan of every selected job: the setup actions and their versions (every value of
   a matrix, not only the first), `rust-toolchain.toml` and similar pin files, services, and a small
   table of known system packages keyed by what the steps run (for example `xvfb-run` → `xvfb`;
   Playwright → its `install-deps` list; Tauri → `libwebkit2gtk-4.1-dev` and friends;
   `services: postgres` → `postgresql`). `apt-get install` lines already in the workflow's steps are
   collected too, because they will otherwise need root or passwordless `sudo` at run time.
2. **Output.** A readable shell script, `provision-<distro>.sh`, written next to the project's
   `easyci.yml` (or under `%EASYCI_HOME%` for a registered config), plus the `/etc/wsl.conf` it
   installs, plus the exact Windows command that creates the distro (`wsl --install` of a named
   Ubuntu release, or `wsl --import` from a downloaded image). Each tool comes from its standard
   installer (uv for Python versions, NodeSource or a Node tarball, rustup with the listed
   components, juliaup, the Go tarball, Temurin for Java).
3. **WSL settings by default:** `appendWindowsPath=false`; the `/tmp/.X11-unix` fix when Xvfb is
   needed; `systemd` only when a service needs it; the default user recorded.
4. **Safety.** EasyCI shows the script and never runs it without an explicit `--apply`. The script
   is idempotent (it can be run again after the workflow changes), downloads only from the tools'
   official sources, and logs what it installed. `easyci doctor --repo` then checks the distro
   against the plan, and the run's toolchain probe records the versions as now.
5. **Matrix selection in EasyCI itself.** Instead of a `setup:` hook, `setup-python` and
   `setup-node` with a version that is installed alongside others (for example `python3.11` next
   to `python3.13`) are satisfied by EasyCI putting that version first on PATH for the job:
   "select, do not install". Ithax's hook then disappears.

This is a Phase 5 item. Its success measure is the third adopter (section 19): the distro should
be built from the generated script with at most small hand edits, which are then fed back into the
package table.

## 16. Runner-label mapping and secrets

### 16.1 Runner-label mapping (proposed)

Many repositories run on third-party hosted runners with their own labels (`depot-ubuntu-24.04`,
`namespace-profile-default`, `blacksmith-4vcpu-ubuntu-2404`) or on `self-hosted` labels. Today
each such job needs a `backend:` override in `easyci.yml`. The proposal is one top-level key that
maps label patterns to backends:

```yaml
runner_labels:
  depot-ubuntu-*: wsl                        # the project's default WSL distro
  blacksmith-*-ubuntu-*: wsl:my-project-ci
  namespace-profile-*: wsl
  [self-hosted, gpu]: wsl:gpu-distro         # all of these labels must be present
  depot-macos-*: unsupported                 # say so explicitly
```

Rules: patterns are matched in order against a job's labels, first match wins; a list entry
matches when the job has all of its labels; the values are backend ids or `unsupported`; the
built-in rules for `ubuntu-*`, `windows-*` and `macos-*` apply after the mapping; a job's own
`backend:` override still wins. The chosen mapping is recorded in the plan. The PC's `config.yml`
may hold the same key for labels that describe the PC rather than the project.

### 16.2 Secrets policy

EasyCI never reads GitHub secrets, variables or tokens, and never asks for them.

- `secrets.*`, `vars.*` and `inputs.*` stay unsupported. A job that needs a secret (a deploy, a
  coverage upload, a registry push) is skipped, has the step skipped, or is replaced by a command.
- Two host values may be passed into a job, both by the project's explicit choice and both masked
  in logs: variables named in `required_env` (the run refuses to start if one is missing), and the
  host's `GITHUB_TOKEN` as `github.token` when `github_token: env` is set. `github_token: none`
  makes `github.token` an empty string for scripts that only use it for rate limits. Without either
  setting, a job that reads `github.token` is unsupported.
- The token is added by the supervisor at run time and is never stored in the plan or the
  evidence. Container and service settings cannot read it, because they are resolved before the
  run has one.
- Nothing else from the host environment reaches a step: the environment is constructed, not
  inherited.

## 17. Delivered scope and acceptance criteria

The MVP and Phases 1-4 are complete. The 18 MVP acceptance criteria of draft 2 all pass; evidence
for each is in [docs/status.md](../status.md). The numbering is kept because tests cite it.

| # | Criterion (short) | Result |
|---|---|---|
| 1 | Doctor reports the host and gives fixes | Passed |
| 2 | `run` returns a run id fast | Passed |
| 3 | The run survives its launcher (closed console, killed agent session) | Passed |
| 4 | Unattended JuliaFlow PR profile | Passed |
| 5 | Statuses on the commit | Passed |
| 6 | Orphan reaping | Passed |
| 7 | Queue and `--no-queue` | Passed |
| 8 | Stall marking and stall kill | Passed |
| 9 | Timeout kills the process group | Passed |
| 10 | Cancel | Passed |
| 11 | Plan import of JuliaFlow | Passed |
| 12 | Unsupported is honest | Passed |
| 13 | Toolchain verification | Passed |
| 14 | Evidence sealed and verified | Passed |
| 15 | JSON discipline | Passed |
| 16 | Plain status sentence | Passed |
| 17 | Redaction | Passed |
| 18 | Unit tests under 60 seconds without WSL or `gh` | Passed (about 35 s) |

Known limitations of what was delivered are listed in docs/status.md and are reflected in
sections 14-16 above.

## 18. Non-goals

- **No fork pull requests**, ever, automatically: their code would run on the owner's PC.
- **No server**, no multi-machine scheduling, no fleet. Each PC runs its own queue, one run at a
  time.
- **No macOS or Linux host.** EasyCI runs on Windows; Linux jobs run in WSL. macOS jobs stay
  unsupported.
- **Not a sandbox** for untrusted code.
- **No GitHub secrets** (section 16.2), and no actions that only make sense with them
  (deployments, registry pushes, hosted coverage and code-scanning uploads).
- **Not a full Actions emulator.** EasyCI implements the actions and keys it maps; it never
  downloads and executes marketplace JavaScript or Docker actions.
- **No GitHub App, no Check Runs, no webhooks** (the owner's decision; statuses through `gh` need no
  app, no private key and no inbound network).
- **No deployment.** Promotion into a local release folder is the end of the line.
- **Jobs that are GitHub-hosted by nature stay on GitHub:** release and publishing, security scans
  that upload to GitHub, repository automation (labels, stale issues, triage, comments) and coverage
  uploads, about 37% of the surveyed job definitions (section 14.6). EasyCI does not aim to run
  them, and its compatibility target excludes them.
- Not a replacement for pre-commit hooks or a project's own test runner; not a Jenkins migration
  tool.

Draft 2 listed reusable workflows and composite actions as non-goals. Local ones
(`./.github/workflows/x.yml`, `./.github/actions/x`) are now roadmap items (Phase 5), because they
are common in real repositories and EasyCI can expand them from the tested commit without fetching
anything. Reusable workflows and actions from other repositories remain out of scope.

## 19. Roadmap

| Phase | Goal | Result |
|---|---|---|
| **MVP** | JuliaFlow's PR profile runs unattended and reports | Delivered. Criteria 1-18 pass; three consecutive unattended PR runs on real commits (5484bf6, ed7ec11, 846a025) |
| **Phase 1: Native import** | Run JuliaFlow's jobs from their own steps | Delivered. Native `web` and `julia` gave the same verdicts as the delegated runner on 5 commits; JuliaFlow's own runner was retired |
| **Phase 2: Humans and agents** | Setup, launchers, dashboard, watch, PR comment, MCP | Delivered. The owner started a run from the dashboard and read the result there (run 20261115-192555-9ef9, 72 minutes, all green) |
| **Phase 3: Data science and releases** | Containers, services, artifact store, data hashes, promotion | Delivered with Podman instead of Docker. JuliaFlow's release candidate ran natively in 56 minutes and was promoted with a verified receipt |
| **Phase 4: Team** | Machine labels, team guide, container evaluation | Delivered, with two simulated machines (the real second-PC check was skipped by the owner). GitHub App declined by the owner |
| **Phase 5: Broad compatibility** | Most core CI jobs (tests, builds, lint, docs, benchmarks) of ordinary repositories on Linux and Windows run without hand work | Proposed (below). Its first items come early with PR #17 (open) |

### 19.1 Phase 5: Broad compatibility

Coming with PR #17 (open at the time of writing, branch `claude/compat-quick-fixes`):
any tag or commit-SHA pin of checkout, cache and the artifact actions; case-insensitive function
names; precise reasons for `jobs.<id>.uses` (`unsupported_reusable_workflow`) and for `env:` given
as one expression.

Remaining contents, in the order of jobs unblocked per unit of work:

1. **Inputs as the safety net** for checkout, cache and the artifact actions (section 14.4,
   points 3 and 4).
2. **Job-level `continue-on-error`**, literal or from a matrix value. This needs a short design
   before code: on GitHub a failed job that is allowed to fail leaves the workflow green, its
   dependants see `needs.<job>.result == 'failure'`, and its own check shows as failed. EasyCI must
   decide what the job's `easyci/<job>` context, the overall `easyci` context, the status sentence
   and the jobs that `need` it show, and say so in the plan.
3. **More setup actions, verified not installed:** `dtolnay/rust-toolchain` (toolchain, components,
   targets, also `rust-toolchain.toml`), `pnpm/action-setup`, `ruby/setup-ruby` (with
   `.ruby-version`), `actions/setup-dotnet`. Version-file inputs for the existing setup actions
   (`.nvmrc`, `.python-version`) where the file is read at the tested commit.
4. **Reusable workflows from the same repository** (`jobs.<id>.uses: ./.github/workflows/x.yml`):
   the called workflow's jobs are expanded inline with its `with:` values as `inputs.*` (literals
   and known contexts only); `secrets: inherit` makes the jobs unsupported only if they read a
   secret.
5. **Local composite actions** (`uses: ./.github/actions/x`): their `run:` and mapped steps are
   expanded inline, with `inputs.*` from `with:` and outputs mapped back.
6. **`runner_labels`** (section 16.1) and `*-arm` labels made explicitly unsupported.
7. **Provisioning generator and matrix selection** (section 15.2).

**Exit condition.** Both of the following:

1. **Survey share of core CI jobs.** The 20-repository planner survey of 2026-12-05 is run again
   on the same repositories (the script is in the owner's notes, not in this repository; the
   repositories' current default branches are used and the date recorded). A job counts as
   *runnable* when the planner reports no unsupported reason for it with no `easyci.yml` other than
   a default backend. **The denominator is core CI job definitions only** (tests, build and
   packaging, lint and formatting, docs, benchmarks; section 14.6), minus jobs on macOS runners and
   minus jobs that read `secrets.*`. Release and publishing, security uploads, repository automation
   and coverage-upload jobs are excluded because they stay on GitHub by design. **Target: at least
   40% of that denominator runnable, and at least 15 of the 20 repositories with at least one
   runnable test job.** The starting point, with PR #17, is 18 of 264 core job definitions
   (about 7%) before macOS and secrets jobs are removed from the denominator.
2. **A third real project.** A third repository, not JuliaFlow or Ithax and chosen by the owner,
   runs green on EasyCI with reporting on: three consecutive unattended runs whose verdicts match
   its hosted CI on the same commits, with its distro built from the generated provisioning script.

Why 40%. Restricting the denominator to core CI removes most of the jobs whose blockers Phase 5
will never address (secrets, hosted uploads, GitHub-only events), so what remains is dominated by
the blockers Phase 5 does address: rust-toolchain (69 jobs across the whole survey), job-level
`continue-on-error` (42), reusable workflows (40), the smaller setup actions, local composite
actions and third-party labels. Many core jobs have more than one of these, which is why only 7%
plan today, and the survey did not count blockers per category, so the gain cannot be added up
exactly. 40% (roughly 90-100 job definitions) means clearing most of these blockers for test, build
and lint jobs, which is the substance of Phase 5; a lower bar could be met by a few special cases.
As a checkpoint, the survey is re-run after items 2 and 3; if it shows less than 20%, the target is
revised once, with the owner's agreement and the measured numbers written into this section, rather
than quietly.

A planner-runnable job is not a passing job: toolchains are verified at run time. That is why the
exit condition also needs a real third project, end to end.

## 20. Risks, open questions and decisions

### 20.1 Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Wider version acceptance (PR #17) hides a behaviour change in a newer action version | A job passes locally that fails hosted | Inputs as the safety net (section 14.4, Phase 5); unknown inputs reported; newest behaviour followed and noted |
| Expanding reusable workflows and composite actions grows the importer's surface | Subtle semantic drift | Local files only; expansion recorded in the plan; unsupported for anything not literal |
| Provisioning scripts install software on the user's PC | A broken or surprising distro | Script shown before running, `--apply` required, one disposable distro per project, official sources only |
| Semantic drift from real Actions (shells, env, expression edge cases) | "Passes locally, fails hosted" | `unsupported` instead of guesses; compare with hosted CI before turning reporting on (adoption guide) |
| Windows detachment fails in a new harness | Runs die with their caller | Two launch paths; `launch` recorded; criterion 3 tests |
| Stall false positives on quiet phases | Alarming status, or a killed run with `kill` | Default `mark`; per-job limits |
| WSL VM memory shared by all distros | Out-of-memory kills in heavy jobs | Swap and heap hints through `setup:`; documented in the adoption guide |
| `gh` token scope or expiry | No statuses | `doctor` checks scope; posting never fails a run; `easyci report` retries |
| Disk growth (bundles, logs, caches, artifacts) | Full drive | Retention, `cache_limit_gb`, the artifact store, `easyci clean` |
| Single PC: sleep, reboots, updates | Interrupted runs | Sleep prevention; reaper; re-run, or `watch` queues the next head |
| Only one real machine verified | A two-PC setup may surprise | Simulated two-machine tests; machine labels keep contexts apart |

### 20.2 Open questions for the owner

1. **Positioning against a self-hosted runner and act.** Section 3.1 sets out what the
   alternatives do better and what only EasyCI does. Which role should EasyCI take?
   - **(a) A focused local-verification layer for core CI jobs.** Run tests, builds and lint on any
     local commit, before or after a push, with evidence and reporting; leave everything else to
     GitHub. Smallest ongoing cost of re-implementing Actions semantics; keeps EasyCI's distinct
     value (pre-push and agent runs, sealed evidence, explain). Accepts that some repositories'
     core jobs will need hatches for a long time.
   - **(b) Add a backend that hands unsupported jobs to a self-hosted runner or act.** Covers the
     long tail (any action, reusable workflows from other repositories) without re-implementing it.
     Brings back what EasyCI set out to avoid for those jobs: a registered runner and Actions kept
     enabled (runner), or Docker and approximate images (act); and those jobs lose EasyCI's
     guarantees (honest `unsupported`, sealed evidence of each step).
   - **(c) Pursue broad Actions compatibility.** Keep implementing actions, keys and events until
     most workflows run as written. Highest ongoing cost, a moving target as GitHub and popular
     actions change, and it still cannot cover secrets or GitHub-only events.

   What the data favours: about 60% of surveyed job definitions are core CI and about 37% are
   GitHub-hosted by nature, which points to (a) as the scope where EasyCI's value is clearest, with
   (b) as a possible later escape hatch rather than (c). Phase 5 as written serves (a) and does not
   preclude (b). This is a decision for the owner.
2. **Phase 5 target.** Is 40% of core CI job definitions on Linux and Windows (and 15 of 20
   repositories with a runnable test job) the right bar, or should Phase 5 aim lower and ship
   sooner?
3. **Third project.** Which repository should be the third adopter? A public one with a Rust or
   Node matrix would exercise the most Phase 5 items.
4. **Branch refs.** PR #17 accepts any non-empty ref of a mapped action, branch refs (`@main`)
   included. Should branch refs stay accepted, or be reported unsupported because they change under
   the project's feet?
5. **Provisioning.** Should `easyci setup --provision --apply` be allowed to run the script, or
   should it only ever be shown, with the owner running it by hand?
6. **Secrets.** Should a step that reads `secrets.NAME` be satisfiable from a host variable the
   project lists in `required_env` (masked, never stored), or stay unsupported as today?

`docs/status.md` cites draft 2's section numbers 14 and 16; they become 17 and 19 and will be
updated there separately.

### 20.3 Decisions taken

| Decision | When | Note |
|---|---|---|
| Jenkins frozen under `legacy/jenkins/`, not converted | Phase 1 | Section 4 |
| `EASYCI_HOME` visible at `%USERPROFILE%\EasyCI` | MVP | Draft 2 open question 1 |
| Runs always detached; `--wait` opt-in; the Desktop launcher waits | MVP | Draft 2 open question 2 |
| Retention 20 runs per project, configurable | MVP | Draft 2 open question 3 |
| `watch` runs PR heads only, own PRs by default, never forks | Phase 2 | Draft 2 open question 4 |
| PR comment exists but is opt-in (`pr_comment`) | Phase 2 | Draft 2 open question 5 |
| Promotion built into EasyCI (`easyci promote`) | Phase 3 | Draft 2 open question 6 |
| Machine name shown in status descriptions; labels opt-in | MVP, Phase 4 | Draft 2 open question 7 |
| Stall marks by default, does not kill | MVP | Julia precompilation is legitimately quiet |
| `GITHUB_ACTIONS` not set | MVP | Honest platform labels |
| Podman, not Docker, for containers; Dagger not adopted | Phase 3-4 | `docs/evaluations/container-backends.md` |
| Native translation over delegation for JuliaFlow | Phase 1 | JuliaFlow's runner retired |
| No GitHub App or Check Runs | Phase 4 | Owner's decision |
| Second real PC check skipped | Phase 4 | Owner's decision; simulated instead |
| `github.token` only by opt-in (`none` or `env`), never stored | After Phase 4 | For Ithax's `package` job |
| Mapped actions accepted at any version tag or SHA pin | 2026-12 | PR #17; inputs checks follow in Phase 5 |
| Jobs that are GitHub-hosted by nature stay on GitHub | Draft 3 | Section 14.6 |
| Ithax reporting turned on | 2026-12 | Every code job matched GitHub on 62abe60 |
