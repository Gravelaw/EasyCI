# EasyCI product specification (draft 4)

Date: 2026-12-05. Status: draft 4, recording the decisions the owner made on 2026-12-05. Draft 2
(2026-11-07) was the build specification for the MVP and Phases 1-4. All of it has been built;
[docs/status.md](../status.md) records what was delivered and how each exit check was met. Draft 3
(also 2026-12-05) described EasyCI as it is today and proposed Phase 5. This draft keeps that
description and records the owner's answers to draft 3's open questions. Where a draft and the code
disagreed, the code was taken as the truth and this text follows it.

What changed from draft 3:

- **Positioning revised** (section 3.2). The owner rejected both handing unsupported jobs to another
  runner and limiting EasyCI to the jobs it already maps. EasyCI builds the missing GitHub Actions
  capability itself (part of EasyCI; after the engine trial, a runtime EasyCI writes itself), so
  that it can run what a GitHub-hosted Linux or Windows runner runs, while staying beginner friendly.
- **Phase 5 rewritten** (section 19.1): a trial to choose the action runtime's engine, then the
  runtime (JavaScript, composite and Docker actions), submodules, reusable workflows, job-level
  `continue-on-error`, more container options, more expression contexts and secrets. Its target is
  100% of a defined set of core CI jobs.
- **Third project: numpy/numpy** (section 19.2), with its measured blockers and a first milestone.
- **Security for downloaded action code** (section 11.1), **secrets from `required_env`** (section
  16.2), **two provisioning modes** (section 15.2), **branch refs accepted** (section 14.4).
- **Open questions closed** and moved to the decisions table (section 20).
- **Runtime engine chosen** (added after the trial, section 19.1 item 1): EasyCI writes its own
  action runtime in Python, with GitHub's runner and act kept as references. Its specification is
  a separate document, [RUNTIME.md](RUNTIME.md), and the trial is written up in
  [docs/evaluations/action-runtime-engines.md](../evaluations/action-runtime-engines.md).

Draft 3 added the compatibility contract, provisioning and secrets sections (14-16), built on a
survey of 20 popular public repositories. Behaviour delivered by the merged PR #17 is marked
"(PR #17)".

Sections 1-13 keep their numbers and the MVP acceptance criteria keep theirs (1-18), so references
in code and tests stay valid. Draft 2's sections 14 (MVP acceptance) and 16 (roadmap), which
`docs/status.md` cites, are sections 17 and 19 since draft 3.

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
secrets, GitHub services or GitHub-only events and stay on GitHub unless the owner later asks
otherwise (section 14.6). Of the 264 core job definitions, 18 (about 7%) plan as runnable even with
the action version fix of PR #17.

The product is sound for repositories shaped like JuliaFlow and Ithax; it is not yet a general
tool. The owner decided that EasyCI should close that gap by building the missing GitHub Actions
capability itself (section 3.2). Phase 5 (section 19) is the plan: every core CI job of the survey
that runs on a GitHub-hosted Linux or Windows runner and needs no GitHub-only service should become
runnable, with numpy as the third real project.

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
you already have.** No server, no new secret, no inbound network, no Docker. Phase 5 adds one more
kind of outbound contact: downloading the actions, submodules and reusable workflows a workflow
names, at the refs it names (section 19.1).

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
only about 7% of core CI job definitions in popular repositories plan as runnable (section 1.3). A
self-hosted runner has none of this cost, because it is GitHub's own runtime. This is why building
the capability in EasyCI is harder than handing jobs over, and why section 3.2 is a deliberate
choice.

### 3.2 Positioning (revised 2026-12-05)

Draft 3 recorded option (a), a focused local-verification layer for the jobs EasyCI already maps,
with no hand-off to another runner. The owner then revised it, rejecting both handing unsupported
jobs to a third-party runner (a self-hosted runner or act) and limiting EasyCI to the jobs it
already maps. In the owner's words: "Rather than handing over to 3rd party runners, why don't we
build that capability with EasyCI. The intent of EasyCI is to be beginner friendly without
compromising on features."

**EasyCI builds the capability itself.** In practice:

- **Aim:** run what a GitHub-hosted Linux or Windows runner runs, natively on the owner's PC, with
  EasyCI providing the GitHub Actions runtime: JavaScript, composite and Docker actions,
  submodules, reusable workflows, the remaining job keys and expression contexts, and secrets the
  project chooses to provide (Phase 5, section 19.1).
- **Provided by EasyCI.** The action runtime is part of EasyCI and is invisible to a beginner.
  It could have been built on an open-source engine (GitHub's own `actions/runner`, nektos/act);
  a time-boxed trial compared them, and EasyCI writes its own runtime in Python, using those
  engines as references (section 19.1, item 1, and [RUNTIME.md](RUNTIME.md)).
- **Beginner friendly without compromising features.** Every new capability keeps EasyCI's plain
  language: `easyci doctor` and `easyci setup` explain and prepare what it needs, the dashboard and
  status sentence describe it, and anything EasyCI still cannot run is reported `unsupported` with
  an exact reason and a fix sentence, never guessed.
- **No hand-off.** EasyCI does not hand jobs to a separate runner that the user has to install,
  register or operate (a self-hosted runner, or act run by hand). An engine EasyCI embeds and
  manages is part of EasyCI: EasyCI plans the job, runs it in the job's backend under its
  supervisor, applies its safeguards (section 11.1), and writes the evidence and statuses. The
  escape hatches of section 14.5 remain for a project's own choices, not as the plan for gaps.
- **Honest limits remain** (section 19.1): macOS runners, GitHub-only events and services, and the
  capacity of one PC. Jobs that are GitHub-hosted by nature (release publishing, repository
  automation, code-scanning uploads) stay on GitHub unless the owner later asks otherwise.
- **What only EasyCI provides stays central:** runs on any local commit before or without a push,
  started by a person or an agent; the detached supervisor; sealed evidence and promotion;
  `explain` and the plain-language status.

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

| Action | Versions accepted | EasyCI behaviour |
|---|---|---|
| `actions/checkout` | Any tag or commit-SHA pin (PR #17) | Clean clone of the tested commit from the bundle (`path:` honoured). `ref:` must be empty or name the tested commit or ref; `repository:` must be this repository; `submodules` is unsupported. `fetch-depth` is ignored: the bundle holds the commit and its base |
| `actions/setup-node`, `actions/setup-python`, `julia-actions/setup-julia`, `actions/setup-java`, `actions/setup-go` | Any ref | **Verification, not installation.** The backend is probed and the requested version must match by the components given (`25` matches 25.9.0, `1.12.7` must be exact; `x` and `*` are wildcards). A version taken from a matrix is resolved first. Version files (`*-file` inputs) are unsupported. A mismatch makes the job unsupported with `toolchain_mismatch:...` and a fix sentence. A setup step with an `if:` is only checked when it runs. `cache:` inputs are ignored |
| `astral-sh/setup-uv` | Any ref | Verification as above. Without a `version` input, the pin setup-uv itself would use is checked: `required-version` in `uv.toml`, else `[tool.uv]` in `pyproject.toml`, at the tested commit (a range is unsupported). `version: latest` accepts any installed uv. Download and cache inputs are ignored; inputs that change the environment (`python-version`, `activate-environment`, `tool-dir`, ...) are unsupported. The `uv-version` output comes from the probe; reading `uv-path` or `uvx-path` is unsupported |
| `actions/cache`, `actions/cache/restore`, `actions/cache/save` | Any tag or commit-SHA pin (PR #17) | **Local cache.** Exact key first, then the newest entry for each `restore-keys` prefix; `actions/cache` saves after the job passes. Outputs `cache-hit`, `cache-primary-key`, `cache-matched-key`. Native jobs cache under `%EASYCI_HOME%\cache\<project>`, WSL jobs inside the distro; each project's cache is capped by `cache_limit_gb` (default 10). Glob or `!` paths and `lookup-only` are unsupported; inside job containers the cache is always a miss |
| `actions/upload-artifact` | Any tag or commit-SHA pin (PR #17) | Copies `path:` into the run's evidence; `if-no-files-found` honoured; large artifacts go to the artifact store |
| `actions/download-artifact` | Any tag or commit-SHA pin (PR #17) | Copies an artifact uploaded earlier in the same run (`name` and `path` only) |
| anything else | | `unsupported`, naming the action. `skip_steps`, `command:` or `skip: true` are the escape hatches (section 14.5) |

Any non-empty ref of a mapped action is accepted (section 14.4). This table describes what is
built. Phase 5 changes its last row: an action EasyCI does not map will run through EasyCI's action
runtime (section 19.1, item 2) instead of being unsupported, and checkout will clone submodules
(item 3). The mapped actions stay carried out by EasyCI itself.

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
`unsupported_expression:<where> env as one expression` (PR #17). `GITHUB_WORKSPACE` is set as a
variable, but the `github.workspace` expression is not known yet. Phase 5 adds `github.workspace`,
more `github.event.*` fields from a synthesized event payload, and `secrets.NAME` from `required_env`
(section 19.1, items 6 and 7).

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

Proposed for Phase 5 and not built: `runner_labels` (section 16.1), `actions` (the pin and allowlist
policy for downloaded actions, section 11.1) and `provision` (the provisioning mode, section 15.2).

Per-job keys: `skip`, `when: always|workflow`, `backend`, `command` (replaces every step),
`timeout_minutes`, `stall_minutes`, `stall_action: mark|kill`, `skip_steps` (1-based indexes or
names), `evidence` (globs copied into the evidence), `required_env` (host variables passed through;
today each is masked in logs only when its name contains `TOKEN`, `SECRET`, `PASSWORD` or `KEY`;
Phase 5 masks every value bound to a secret, section 16.2), `toolchains: {<tool>: ignore}`, `env` (extra job variables, evaluated last), `services:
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
registry `credentials` and `options` other than health checks are unsupported today. Phase 5 maps
the options Podman understands in the same way (`--shm-size`, `--entrypoint`, volumes; section
19.1, item 6).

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
  commit (or the registered config file), never from CLI arguments or GitHub API responses. With
  Phase 5, code also comes from the actions, submodules and reusable workflows those files name;
  section 11.1 sets the rules for it.
- **No secrets stored.** EasyCI holds no tokens; `gh` holds the GitHub credential. The policy on
  host values is in section 16.2.
- **Redaction.** Values of passed-through variables whose names contain `TOKEN`, `SECRET`,
  `PASSWORD` or `KEY`, the host's `GH_TOKEN`/`GITHUB_TOKEN`, service passwords, and anything shaped
  like a GitHub token are replaced by `***` before logs reach disk, including values split across
  lines. Phase 5 adds every value bound to `secrets.NAME`, whatever its name (section 16.2), and
  values an action masks with the `::add-mask::` workflow command.
- **Localhost only.** The dashboard listens on 127.0.0.1, refuses requests whose Host header is not
  local, and requires a per-start random token for anything that starts or cancels a run. Published
  service ports bind 127.0.0.1.
- **Evidence integrity.** Runs are sealed with `sha256.json`; `easyci verify` detects changes. This
  proves byte identity, not trust.
- **Git hygiene.** Git runs with system and global configuration disabled, hooks and credential
  helpers cleared and prompts off. Today a commit whose tree holds a tracked symlink or a submodule
  is refused for the whole run (`unsupported_tree:symlink or submodule <path>`), whether or not a
  checkout asks for submodules. Phase 5 accepts submodules (section 19.1, item 3).
- **Isolation is per run, not per user.** Steps run with the user's privileges, or the distro's
  user (often root in a dedicated distro). EasyCI is not a sandbox; that is the trusted-code
  assumption made explicit.

### 11.1 Downloaded action code (Phase 5)

Running third-party action code downloaded from GitHub is a new trust step: until now EasyCI ran
only the project's own commands. The workflow author already trusts these actions on GitHub, so
EasyCI does not judge them, but it limits where they run and records exactly what ran:

| Safeguard | Rule |
|---|---|
| Where action code runs | Inside the job's backend: the project's WSL distro, or a Podman container for Docker actions. Never on the Windows host directly, unless the job itself is a `windows-*` job on `native` |
| What is recorded | For every action, reusable workflow and submodule: the ref the workflow named, the full commit SHA it resolved to, and a sha256 digest of the downloaded content, in `plan.json` and the sealed evidence |
| Pin policy (optional) | A top-level `actions:` key in `easyci.yml`, for example `actions: {require_sha_pins: third_party, allow: [actions/*, astral-sh/*]}`: require full-SHA pins for actions outside GitHub's own `actions/*`, or only allow listed owners. A violation makes the job `unsupported` with the rule in the reason. Without the key, any ref is accepted, as on GitHub |
| Secrets | Actions see no GitHub secrets. They see only the host values the project lists in `required_env` (section 16.2) and, by opt-in, `github.token` |
| Download cache | Downloaded actions and reusable workflows are cached under `%EASYCI_HOME%` (for example `%EASYCI_HOME%\actions\<owner>\<repo>\<sha>\`), keyed by commit SHA and checked against their digest before use, never inside a repository |
| Fork pull requests | Still never run (section 18) |

EasyCI's own runtime ([RUNTIME.md](RUNTIME.md)) applies these safeguards. They were also a
condition for adopting any engine in the trial (section 19.1, item 1).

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

This list describes what is built. Phase 5 removes most of it: points 4 and 5 give way to the action
runtime and to secrets from `required_env`, and point 6 is eased by the provisioning generator.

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
| `workflow_call` (25) | Not as an event | Marks a reusable workflow; calling one is reported `unsupported_reusable_workflow` today. Phase 5 expands calls to local and remote reusable workflows (section 19.1, item 5) |

### 14.3 Runner labels

| Label | Today | Phase 5 |
|---|---|---|
| `ubuntu-*` (including `ubuntu-latest`, `ubuntu-24.04`) | The project's `backend`, else the PC's default, else `wsl` | Unchanged. `*-arm` variants must not run silently on the wrong architecture: they become unsupported, or run under emulation if the owner chooses (open question 3) |
| `windows-*` | `native` | Unchanged |
| `macos-*` | Unsupported | Unsupported; EasyCI has no macOS host (section 18) |
| `self-hosted` and third-party labels (`depot-*`, `namespace-*`, `blacksmith-*`, `buildjet-*`) | Unsupported unless `easyci.yml` sets the job's `backend` | `runner_labels` mapping (section 16.1) |
| An expression other than a matrix value | Unsupported | Unchanged |

A job's `backend` in `easyci.yml` always wins over its label.

### 14.4 Action version policy and what is honestly unsupported

Before PR #17 checkout was accepted only at `v3`-`v5` and cache and artifacts only at `v3`/`v4`,
while popular repositories use `checkout@v6`, `upload-artifact@v7` or full commit-SHA pins. In the
survey this blocked 174 action uses.

**Policy.** Points 1 and 2 are delivered by PR #17; points 3 and 4 are Phase 5.

1. Any tag (`v4`, `v4.2.1`, `v7`) or commit-SHA pin of a mapped action is accepted. EasyCI carries
   out the action itself and never downloads it, so the ref does not change what runs. Any
   non-empty ref is accepted, branch refs (`@main`) included: the owner decided on 2026-12-05 that
   branch refs of mapped and core actions stay accepted. A mapped action with no version at all is
   unsupported.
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
5. Third-party actions run by the Phase 5 runtime are downloaded at the ref the workflow names, any
   ref accepted as on GitHub; the resolved commit SHA and a digest are recorded, and a project can
   require full-SHA pins or an allowlist with the `actions:` key (section 11.1).

What remains unsupported, measured by the survey (jobs affected out of 559; a job can have several
blockers):

| Blocker | Jobs | Status |
|---|---|---|
| Action version policy (checkout/cache/artifact versions, SHA pins) | 174 uses | Delivered by PR #17 |
| `dtolnay/rust-toolchain` | 69 | Phase 5: runs through the action runtime (item 2), or is verified like the other setup actions |
| macOS runners | about 48 | Hard limit: no macOS on a Windows PC |
| Job-level `continue-on-error` | 42 | Phase 5, item 4, with a short design first |
| Reusable workflow calls (`jobs.<id>.uses`) | 40 | Reported as `unsupported_reusable_workflow:<ref>` (PR #17). Phase 5, item 5: local and remote at a pinned ref |
| Third-party runner labels (`depot-*`, `namespace-*`) | several repos | Phase 5: `runner_labels` |
| Function name case (`toJson`, `fromJson`) | several repos | Delivered by PR #17 |
| `pnpm/action-setup`, `ruby/setup-ruby`, `actions/setup-dotnet` and other marketplace actions | several repos | Phase 5: the action runtime (item 2) |
| Composite actions, local (`uses: ./.github/actions/x`) or remote | several repos | Phase 5: the action runtime (item 2) |
| `secrets.*` | 5 repos | Phase 5, item 7: from `required_env` (section 16.2); jobs whose secrets the owner has not provided stay unsupported |
| `docker/setup-*`, `docker/build-push-action` | several repos | Phase 5: the action runtime; they need a Docker-compatible engine, which Podman's Docker-compatible API may provide. To be measured |
| `codecov/codecov-action` | several repos | Phase 5: runs through the runtime when the project lists its token in `required_env`; otherwise `skip_steps` |
| `github/codeql-action` and other code-scanning uploads | several repos | Hard limit: a GitHub-only service (section 19.1) |
| Service `options` other than health checks, service `volumes` | several repos | Phase 5, item 6: map what Podman understands |
| `env:` as one expression (workflow, job or step) | a few repos | Reported precisely since PR #17; Phase 5, after the items above |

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
| Coverage upload | 5 | Not in the measured target: needs a hosted service and its token. Runs through the Phase 5 runtime when the project lists the token in `required_env` |
| **GitHub-hosted by nature** | **about 168 (about 37%)** | |

The remaining few percent did not fit a category. The core-CI set (the five core rows) has 264 job
definitions, the figure used in section 19.1.

**Core CI is Phase 5's measured target:** the checks a developer wants answered before or right
after a push, which run the project's own code with its own toolchains. Jobs that are GitHub-hosted
by nature act on GitHub itself, publish releases or upload to GitHub-only services, and gain little
from running on the developer's PC. They stay on GitHub, next to EasyCI's statuses (as Ithax's
`pr-title` job and JuliaFlow's hosted gate already do), unless the owner later asks otherwise.
Publishing a release remains a non-goal (section 18).

With PR #17's version fix, 18 of the 264 core job definitions plan as runnable (about 7%). Phase 5
aims to make all of them runnable, apart from the exclusions it lists (section 19.1).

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
4. **Two modes; the developer chooses** (decided 2026-12-05):

   | Mode | What EasyCI does | Chosen by |
   |---|---|---|
   | **Generate and run** | Writes the script, creates a new distro for that project (for example `<project>-ci-ubuntu24`), runs the script in it, and records the distro as the project's backend | `easyci setup --provision --apply`, or `provision: run` in `easyci.yml` or in the PC's `config.yml` |
   | **Generate only** | Writes the script and the distro command, and stops. The developer, or an agent, reads the script and runs it | `easyci setup --provision --generate-only`, or `provision: generate` |

   A flag wins over the setting. When neither is given, EasyCI asks in an interactive terminal and,
   under `--json` or MCP, generates only and says how to run the script. Generate-only stays
   available to anyone who wants to review the script first. Generate-and-run only ever runs the
   script in a distro EasyCI has just created for that project, never in an existing distro and
   never on the Windows host.
5. **Safety.** The script is shown (or written) in full in both modes. It is idempotent (it can be
   run again after the workflow changes), downloads only from the tools' official sources, and logs
   what it installed. `easyci doctor --repo` then checks the distro against the plan, and the run's
   toolchain probe records the versions as now.
6. **Matrix selection in EasyCI itself.** Instead of a `setup:` hook, `setup-python` and
   `setup-node` with a version that is installed alongside others (for example `python3.11` next
   to `python3.13`) are satisfied by EasyCI putting that version first on PATH for the job:
   "select, do not install". Ithax's hook then disappears.

This is a Phase 5 item. Its success measure is the third adopter, numpy (section 19.2): the distro
should be built from the generated script with at most small hand edits, which are then fed back
into the package table.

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

EasyCI never reads GitHub's stored secrets, variables or tokens, and never asks for them. A secret's
value can only come from the PC, by the project's explicit choice.

**Decided 2026-12-05, to be built in Phase 5 (item 7):** `secrets.NAME` may be satisfied from a
host variable `NAME` that the job lists in `required_env`. Every value bound to a secret this way is
always masked in logs, whatever its name, and is never stored in the plan or the evidence (the plan
keeps only the expression text). A job that reads `secrets.NAME` without `NAME` in `required_env`
stays unsupported (`unsupported_expression:secrets.NAME`); one whose variable is missing on the PC is
`missing_env:<NAME>`. `secrets.GITHUB_TOKEN` follows the `github_token` setting below. A reusable
workflow called with `secrets: inherit` or named secrets gets the same values. `vars.*` stays
unsupported; `inputs.*` comes from reusable-workflow calls (item 5).

**Today (built):**

- `secrets.*`, `vars.*` and `inputs.*` are unsupported. A job that needs a secret (a deploy, a
  coverage upload, a registry push) is skipped, has the step skipped, or is replaced by a command.
- Two kinds of host value may be passed into a job, both by the project's explicit choice:
  variables named in `required_env` (a job whose variable is missing is marked unsupported,
  `missing_env:<NAME>`), and the host's `GITHUB_TOKEN` as `github.token` when `github_token: env` is
  set. The token is always masked in logs. A `required_env` value is masked in logs only when its
  name contains `TOKEN`, `SECRET`, `PASSWORD` or `KEY` (any case); values that look like GitHub
  tokens are masked whatever their name, so a credential passed under another name
  (`DATABASE_URL`, `AWS_CREDENTIALS`) is printed if a step prints it: name such variables
  accordingly. (Phase 5 changes this for values bound to `secrets.NAME`, above.) `github_token: none`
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
- **Windows host only.** EasyCI runs on Windows; Linux jobs run in WSL. There is no macOS or Linux
  host, so macOS jobs stay unsupported.
- **Not a sandbox** for untrusted code; downloaded action code runs under the rules of section 11.1.
- **No secrets read from GitHub.** A secret's value comes only from a host variable the project
  lists in `required_env` (section 16.2).
- **No GitHub App, no Check Runs, no webhooks** (the owner's decision; statuses through `gh` need no
  app, no private key and no inbound network).
- **No deployment.** Promotion into a local release folder is the end of the line; EasyCI does not
  publish releases or push to registries.
- **Jobs that are GitHub-hosted by nature stay on GitHub unless the owner later asks:** release
  publishing, security scans that upload to GitHub, and repository automation (labels, stale issues,
  triage, comments), triggered by GitHub-only events or acting on GitHub itself (section 14.6).
- Not a replacement for pre-commit hooks or a project's own test runner; not a Jenkins migration
  tool.

Earlier drafts listed downloading and running marketplace JavaScript or Docker actions, reusable
workflows and actions from other repositories, and the absence of a hand-off backend as non-goals.
After the owner's revision of 2026-12-05 (section 3.2), the first two are Phase 5 work, and handing
jobs to another runner is not a non-goal but a rejected approach: EasyCI provides the capability
itself.

## 19. Roadmap

| Phase | Goal | Result |
|---|---|---|
| **MVP** | JuliaFlow's PR profile runs unattended and reports | Delivered. Criteria 1-18 pass; three consecutive unattended PR runs on real commits (5484bf6, ed7ec11, 846a025) |
| **Phase 1: Native import** | Run JuliaFlow's jobs from their own steps | Delivered. Native `web` and `julia` gave the same verdicts as the delegated runner on 5 commits; JuliaFlow's own runner was retired |
| **Phase 2: Humans and agents** | Setup, launchers, dashboard, watch, PR comment, MCP | Delivered. The owner started a run from the dashboard and read the result there (run 20261115-192555-9ef9, 72 minutes, all green) |
| **Phase 3: Data science and releases** | Containers, services, artifact store, data hashes, promotion | Delivered with Podman instead of Docker. JuliaFlow's release candidate ran natively in 56 minutes and was promoted with a verified receipt |
| **Phase 4: Team** | Machine labels, team guide, container evaluation | Delivered, with two simulated machines (the real second-PC check was skipped by the owner). GitHub App declined by the owner |
| **Phase 5: The Actions runtime** | Every core CI job that runs on a GitHub-hosted Linux or Windows runner and needs no GitHub-only service runs on EasyCI; numpy is the third project | Proposed (below). Its first items were delivered early by PR #17 |

### 19.1 Phase 5: The Actions runtime

Phase 5 carries out the owner's positioning (section 3.2): EasyCI provides the GitHub Actions
capability itself, installed and managed by EasyCI, so a beginner never runs or registers a
separate runner. PR #17 already delivered any tag or SHA pin of the mapped actions,
case-insensitive function names and precise reasons for reusable workflows and `env:` given as one
expression. The remaining items are ordered by the jobs they unblock, counted in the 2026-12-05 survey (559
planned jobs) and in numpy (86 planned jobs, section 19.2). The survey did not count submodules,
so numpy's count is given for that item. Item 1 is a prerequisite for item 2.

| # | Item | Jobs blocked today (survey / numpy) | Risk |
|---|---|---|---|
| 1 | Runtime engine trial | Prerequisite | Done 2026-12-05: EasyCI writes its own runtime |
| 2 | General action runtime | Most action blockers: `dtolnay/rust-toolchain` 69, other setup and marketplace actions, composite and Docker actions / `upload-artifact/merge`, setup-uv's `activate-environment` | High |
| 3 | Git submodules in checkout | Not counted / 58, and every numpy run today (section 11) | Medium |
| 4 | Job-level `continue-on-error` | 42 / 6 | Low once designed |
| 5 | Reusable workflows | 40 / 0 | Medium |
| 6 | Container options and expression contexts | Several repositories / 2 (`--shm-size`), plus `github.workspace` and `github.event.pull_request` | Low |
| 7 | Secrets from `required_env` | 5 repositories / 0 | Low to medium |
| 8 | Kept from draft 3: input checks, setup actions, `runner_labels`, provisioning | Third-party labels in several repositories; distro preparation for every project | Low to medium |

**1. Runtime engine trial (spike).** EasyCI provides the runtime, but does not have to write it
from scratch: it may be built on an open-source engine where one fits. Before the runtime work, a
short, time-boxed trial chooses the engine. Candidates, all MIT licensed (facts checked on
2026-12-05):

| Candidate | Strengths | Risks |
|---|---|---|
| GitHub's official runner (`actions/runner`, C#, actively maintained) driven locally by `ChristopherHX/runner.server` (an unofficial local Actions emulator, C#, about 260 stars, one main maintainer, active) | Highest fidelity, because GitHub's own runner executes the actions. The Linux runner can live inside the project's WSL distro, as EasyCI's jobs already do | A .NET dependency; a small project with one main maintainer; coupling to an unofficial server protocol |
| nektos/act (Go, about 73,000 stars, active) | Complete JavaScript, composite and Docker action support, with local artifact and cache servers | It runs jobs in containers through the Docker API, with images that approximate the hosted runners. That conflicts with EasyCI's real-toolchain WSL distros; Podman's Docker-compatible socket could serve it |
| A thin runtime written in EasyCI (Python) for JavaScript and composite actions | Fits EasyCI's model exactly: Node runs the action's `runs.main` with `INPUT_*` variables and the `GITHUB_*` files, in the job's backend | More code to write and keep in step with GitHub; protocols and logic can be reused from the projects above, whose licences permit it with attribution |

The trial runs at least sindresorhus/got and one numpy Linux job through each viable option, and
compares fidelity (the same verdict and outputs as GitHub), speed, fit with Windows and WSL, and
maintenance risk.

**Result (2026-12-05).** Both engines ran in host mode in a WSL distro made for the trial
([docs/evaluations/action-runtime-engines.md](../evaluations/action-runtime-engines.md)). On got,
GitHub's runner (through runner.server) passed all 3 jobs as GitHub does, while act failed the
same 5 of about 3,700 tests in every job. On numpy's `smoke_test`, neither engine accepted
`uses: $/...`, a syntax GitHub added recently that 5 of the 21 surveyed repositories already use
(runner.server crashed on it); with a local `./` workaround both built numpy and ran its tests, and
both failed the same way because the distro's Python headers did not match the Python that
`setup-python` installed, a provisioning gap (section 15). runner.server applied numpy's branch
filter as GitHub does; act did not.

**Engine chosen: EasyCI's own runtime, in Python.** Both engines lag GitHub's syntax, the most
faithful one depends on a single maintainer and .NET, and EasyCI already reads, plans and runs
workflows, so what it lacks is executing actions. GitHub's runner is the reference implementation
for the runtime's rules, runner.server is kept as a local way to observe it, and the trial's two
projects become fidelity tests. The runtime is specified in [RUNTIME.md](RUNTIME.md): where its
rules come from, the behaviour clauses, the conformance method (each clause checked against a run
recorded on GitHub's hosted runners), the build order and the tech stack. EasyCI installs and
manages what the runtime needs (`easyci setup` prepares it, `easyci doctor` checks it), runs actions
inside the job's backend under the supervisor, keeps its own plan, evidence and statuses, and
applies the safeguards of section 11.1.

**2. General action runtime.** What it must do (detailed, with clause IDs and build order, in
[RUNTIME.md](RUNTIME.md)):

- **JavaScript actions.** Download the action at the ref the workflow names, resolve it to a commit
  SHA and record the SHA and a digest (section 11.1). Run its `runs.pre`, `runs.main` and
  `runs.post` with the Node version GitHub's runner uses for its `runs.using` (today Node 24 for
  `node24`, `node20` and `node16` alike, as recorded on GitHub; RUNTIME.md, RT-NODE-1), which
  EasyCI provides inside the backend separately from the project's own Node. Inputs arrive as `INPUT_<NAME>`
  variables with the defaults from `action.yml`; the `GITHUB_OUTPUT`, `GITHUB_ENV`, `GITHUB_PATH`
  and `GITHUB_STATE` files, `GITHUB_ACTION_PATH`, `GITHUB_EVENT_PATH` and `RUNNER_TOOL_CACHE` work
  as on GitHub, as do workflow commands such as `::add-mask::`, `::group::` and `::error::`.
  `post:` steps run after the job's steps, in reverse order, under their `post-if`.
- **Composite actions**, local (`./.github/actions/x`) or remote: their steps are expanded,
  `inputs.*` come from `with:` and defaults, and outputs are mapped back from step outputs.
- **Docker container actions** (`runs.using: docker`, a Dockerfile or a `docker://` image): built or
  pulled and run through the existing Podman backend, with the workspace mounted and the action's
  arguments, entrypoint and environment. As on GitHub, they run only in Linux jobs.
- **Runtime services.** Actions that use GitHub's cache, artifact or OIDC services read
  `ACTIONS_RUNTIME_URL`, `ACTIONS_RUNTIME_TOKEN`, `ACTIONS_RESULTS_URL` and
  `ACTIONS_ID_TOKEN_REQUEST_URL`. EasyCI must provide local equivalents: a per-run service on
  127.0.0.1, reachable from the backend, with a per-run token, backed by EasyCI's existing cache
  and artifact stores. OIDC tokens that cloud providers trust can only come from GitHub, so a job
  that needs OIDC is a hard limit (below).
- **Mapped actions stay EasyCI's own:** checkout, cache and the artifact actions keep their local
  behaviour and evidence. The mapped setup actions keep verification by default (they check the
  provisioned distro instead of installing); a setup action EasyCI does not map runs as a real
  action. Whether a project may let mapped setup actions install for real is open question 4.

Needs: the runtime of [RUNTIME.md](RUNTIME.md), Node runtimes in each backend, the local runtime service, and the
action cache under `%EASYCI_HOME%`. Risk: high. It is the largest item; GitHub's runtime-service
protocols are internal and change (artifacts moved to a new service in v4); Node versions are
retired on GitHub's schedule. Mitigation: conformance tests recorded on GitHub (RUNTIME.md, section 6),
a survey re-run after each part, and verdicts compared with hosted CI on real projects.

**3. Git submodules in checkout** (`submodules: true` or `recursive`). A commit whose tree holds
submodules is accepted instead of refused (section 11). Each submodule is cloned from the URL in
`.gitmodules` at the tested commit (relative URLs resolved against `origin`) and checked out at the
commit the tested commit pins; `recursive` repeats this at every level. The URL, path and commit of
each submodule are recorded in the evidence, and clones are cached under `%EASYCI_HOME%`. EasyCI's
Git hygiene settings apply. Without `submodules:`, the folders stay empty, as on GitHub. Risk:
medium: network access during the snapshot, large clones, and private submodules, which need a
credential; whether the `gh` login may be used for them is decided when a project needs it.

**4. Job-level `continue-on-error`**, literal or from a matrix value. This needs a short design
before code: on GitHub a failed job that is allowed to fail leaves the workflow green, and its
dependants see `needs.<job>.result == 'success'`, not `'failure'` (reported upstream in
actions/toolkit#581), so `if: needs.<job>.result == 'success'` still runs them; its own job shows
as failed in the run. Phase 5 first confirms this against a real GitHub run, because EasyCI must
match it exactly. EasyCI must
decide what the job's `easyci/<job>` context, the overall `easyci` context, the status sentence and
the jobs that `need` it show, and say so in the plan.

**5. Reusable workflows** (`jobs.<id>.uses`): local (`./.github/workflows/x.yml`, read from the
tested commit) and from other repositories at a pinned ref (downloaded, recorded and governed like
actions, section 11.1). The called workflow's jobs are expanded into the plan, `with:` values become
`inputs.*` (with their defaults and types), `secrets:` and `secrets: inherit` follow item 7, and the
called workflow's `outputs` reach the caller's `needs.<id>.outputs`. Risk: medium: a larger
importer surface, and job and status names that must stay stable and readable.

**6. Container options and expression contexts.** Service and container `options` that Podman
understands are mapped (`--shm-size`, `--entrypoint`, volumes); anything else stays unsupported with
the option named. The remaining contexts are added: `github.workspace`, `github.action_path`, and
more `github.event.*` fields from a synthesized event payload (also written to
`GITHUB_EVENT_PATH`): for a push the before and after commits and the ref, and for a pull request
the head and base refs and, when the tested commit is the head of an open pull request found
through `gh`, its number and title. Fields EasyCI cannot know truthfully stay unsupported.

**7. Secrets.** `secrets.NAME` from a host variable listed in `required_env`, always masked and
never stored (section 16.2).

**8. Kept from draft 3.** Input checks as the safety net for the mapped actions (section 14.4,
points 3 and 4). More setup actions: now largely covered by the runtime, with verification kept for
the mapped ones and version-file inputs (`.nvmrc`, `.python-version`) read at the tested commit.
`runner_labels` (section 16.1). The provisioning generator and matrix selection (section 15.2).

**Honest hard limits.** These remain after Phase 5:

| Limit | Why |
|---|---|
| macOS runners | There is no macOS on a Windows PC |
| GitHub-only events and services | Issue and label bots, `pull_request_target`, code-scanning uploads, dependency review against GitHub's dependency graph, OIDC tokens that clouds trust. They stay on GitHub unless the owner later wants them emulated (open question 2) |
| Parallel capacity of one PC | Jobs of a run execute one after another (section 5.2), so a workflow with many parallel jobs on GitHub takes the sum of their times on one PC |
| CPU architecture | `*-arm` runners on an x64 PC could only run under emulation, slowly (open question 3) |

**Exit condition.** The owner asked why the target should not be 100%. It is 100% of a defined
set:

1. **Survey target: 100%.** The 20-repository planner survey of 2026-12-05 is re-run on the same
   repositories after each item (the script is in the owner's notes, not in this repository; the
   repositories' current default branches are used and the date recorded), and the progress is
   written into this section. **The denominator** is every core CI job definition (section 14.6)
   that runs on a GitHub-hosted Linux or Windows runner and needs no GitHub-only service. Excluded,
   and listed in each re-run: macOS jobs; jobs that need GitHub-only services or events; jobs that
   need secrets the owner has not provided (the survey provides none). Jobs on third-party or
   self-hosted labels are not on GitHub-hosted runners and are reported separately; a
   `runner_labels` line makes them runnable. A job counts as *runnable* when the planner reports no
   unsupported reason for it with an `easyci.yml` that sets only a default backend and a container
   backend. **Target: every job in the denominator runnable.** The starting point, with PR #17, is
   18 of 264 core job definitions (about 7%) before the exclusions are removed.
2. **A third real project: numpy** (section 19.2). Its first milestone, the core Linux test jobs,
   runs green on EasyCI with reporting on: three consecutive unattended runs whose verdicts match
   numpy's hosted CI on the same commits, with its distro built from the generated provisioning
   script. Full numpy follows as a later milestone.

A planner-runnable job is not a passing job: toolchains are verified, and actions run, only at run
time. That is why the exit condition also needs a real third project, end to end.

### 19.2 Third project: numpy/numpy

The owner chose numpy/numpy as the third project. EasyCI's planner, run over it read-only on
2026-12-05, found 23 workflows and 86 planned jobs, of which 0 are runnable today:

| Blocker | Jobs | Phase 5 item |
|---|---|---|
| `actions/checkout` with `submodules` | 58 | 3 |
| macOS runners | 8 | Hard limit |
| Job-level `continue-on-error` | 6 | 4 |
| `container:`/`services:` without a container backend | 4 | Configuration: set `container_backend` |
| Container option `--shm-size` | 2 | 6 |
| setup-uv's `activate-environment` input | 1 | 2 |
| `github/codeql-action`, `actions/dependency-review-action`, Scorecard, zizmor, `actions/upload-artifact/merge` | several | 2; the code-scanning and dependency-review uploads are GitHub-only |
| `github.workspace`, `github.event.pull_request.*` expressions | several | 6 |

In addition, numpy's tree contains submodules, so today EasyCI refuses every numpy run at the
snapshot (section 11), even for a job whose checkout does not ask for submodules. Item 3 removes
that.

**Duration.** numpy's GitHub CI takes roughly 45-70 minutes per workflow, with many jobs in
parallel. On one PC, where jobs run one after another, a full local run takes many hours. Proposed
milestones:

1. **First milestone:** the core Linux test jobs of `linux.yml`, `linux_blas.yml` and
   `linux_simd.yml`. This is the exit condition's third project.
2. **Later:** every numpy job in the denominator.

**Reporting.** Posting statuses needs write access to the repository. The proposal is to run
numpy in a fork under the owner's account (Gravelaw/numpy), where EasyCI's statuses can be posted on
the fork's commits and compared with numpy's hosted CI on the same commits. Creating the fork waits
for the owner's OK (open question 5).

## 20. Risks, open questions and decisions

### 20.1 Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Wider version acceptance (PR #17) hides a behaviour change in a newer action version | A job passes locally that fails hosted | Inputs as the safety net (section 14.4, Phase 5); unknown inputs reported; newest behaviour followed and noted |
| Downloaded third-party action code (Phase 5) | Malicious or changed code runs on the PC | Section 11.1: runs in the job's backend, SHA and digest recorded, optional pin policy, no GitHub secrets, never fork pull requests |
| EasyCI's own runtime must track GitHub's syntax and internal protocols | Breakage when GitHub changes | Clauses tied to conformance tests recorded on GitHub and re-recorded regularly; GitHub's runner as the reference (RUNTIME.md, sections 6 and 11) |
| Expanding reusable workflows and composite actions grows the importer's surface | Subtle semantic drift | Expansion recorded in the plan; remote ones pinned and recorded; unsupported for anything EasyCI cannot evaluate |
| Submodules are fetched over the network | A snapshot depends on other repositories being reachable | Commits verified against the gitlinks; recorded in evidence; clones cached |
| Provisioning scripts install software on the user's PC | A broken or surprising distro | The developer chooses generate-only or generate-and-run; the latter only in a new distro EasyCI creates for the project; official sources only |
| Long runs for large projects such as numpy | Hours per run on one PC | A first milestone of core Linux jobs; profiles select jobs |
| Semantic drift from real Actions (shells, env, expression edge cases) | "Passes locally, fails hosted" | `unsupported` instead of guesses; compare with hosted CI before turning reporting on (adoption guide) |
| Windows detachment fails in a new harness | Runs die with their caller | Two launch paths; `launch` recorded; criterion 3 tests |
| Stall false positives on quiet phases | Alarming status, or a killed run with `kill` | Default `mark`; per-job limits |
| WSL VM memory shared by all distros | Out-of-memory kills in heavy jobs | Swap and heap hints through `setup:`; documented in the adoption guide |
| `gh` token scope or expiry | No statuses | `doctor` checks scope; posting never fails a run; `easyci report` retries |
| Disk growth (bundles, logs, caches, artifacts) | Full drive | Retention, `cache_limit_gb`, the artifact store, `easyci clean` |
| Single PC: sleep, reboots, updates | Interrupted runs | Sleep prevention; reaper; re-run, or `watch` queues the next head |
| Only one real machine verified | A two-PC setup may surprise | Simulated two-machine tests; machine labels keep contexts apart |

### 20.2 Open questions for the owner

Draft 3's five questions (target, third project, branch refs, provisioning, secrets) were answered
on 2026-12-05 and are in section 20.3. Still open:

1. **Conformance recordings on GitHub.** Answered on 2026-12-05: yes (section 20.3). (Draft 4's
   first question, the runtime engine, was answered by the trial and is also in section 20.3.)
2. **GitHub-only services and events.** Should EasyCI later emulate any of them (for example a local
   stand-in for code-scanning uploads), or do they stay on GitHub?
3. **Arm runners.** Should `*-arm` jobs count in the Phase 5 denominator and run under emulation on
   an x64 PC, or be excluded like macOS?
4. **Setup actions for real.** Should a project be able to let the mapped setup actions install
   their toolchain through the runtime, as on GitHub, instead of verifying the provisioned distro?
5. **numpy fork.** May EasyCI's work create Gravelaw/numpy as a fork, so statuses can be posted
   (section 19.2)?
6. **Node for JavaScript actions.** Should `easyci setup` download official Node.js 24 binaries into
   each backend (checked against nodejs.org's published sums, after asking the user), or should
   Node come only from the provisioning script of section 15.2 (RUNTIME.md, section 11)?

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
| Positioning revised: EasyCI builds the Actions capability itself (no hand-off to other runners); beginner friendly without compromising features | 2026-12-05 | Section 3.2; replaces draft 3's option (a) |
| The runtime is installed and managed by EasyCI, on open-source engines where they fit; the engine is chosen by a time-boxed trial | 2026-12-05 | Section 19.1, item 1 |
| Runtime engine: EasyCI writes its own action runtime in Python; GitHub's runner and act are references, not dependencies | 2026-12-05, after the trial | Section 19.1, item 1; [RUNTIME.md](RUNTIME.md). The owner asked for the runtime specification to be drafted on this basis |
| Conformance workflows added to this repository (started only by hand) and recorded on GitHub's hosted runners | 2026-12-05 | RUNTIME.md, sections 6 and 6.1; PR #20 and the recorded answers under `tests/conformance/golden/` |
| Phase 5 target: 100% of core CI jobs on GitHub-hosted Linux and Windows runners that need no GitHub-only service | 2026-12-05 | Section 19.1; replaces draft 3's 40% (draft 3 open question 1) |
| Third project: numpy/numpy; first milestone its core Linux test jobs | 2026-12-05 | Section 19.2 (draft 3 open question 2) |
| Branch refs (`@main`) of mapped and core actions stay accepted; third-party actions may be held to a pin policy | 2026-12-05 | Sections 14.4 and 11.1 (draft 3 open question 3) |
| Provisioning: the developer chooses generate-and-run or generate-only | 2026-12-05 | Section 15.2 (draft 3 open question 4) |
| `secrets.NAME` from a host variable listed in `required_env`; always masked, never stored | 2026-12-05 | Section 16.2 (draft 3 open question 5) |
| Jobs that are GitHub-hosted by nature stay on GitHub unless the owner later asks | Draft 3, kept 2026-12-05 | Section 14.6 |
| Ithax reporting turned on | 2026-12 | Every code job matched GitHub on 62abe60 |
