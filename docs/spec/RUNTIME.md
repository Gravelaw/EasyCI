# EasyCI action runtime specification (draft 1)

Date: 2026-12-05. Status: draft 1, written after the runtime engine trial
([docs/evaluations/action-runtime-engines.md](../evaluations/action-runtime-engines.md)). It
details Phase 5, item 2 of the product specification ([PRODUCT.md](PRODUCT.md), section 19.1):
the general action runtime. The product specification still governs everything else: safeguards
for downloaded code (section 11.1), secrets (section 16.2), provisioning (section 15) and the exit
condition (section 19.1).

Nothing in this document is built yet. Every behaviour clause below is a draft until its
conformance test has been recorded on GitHub (section 6); where the recording disagrees with the
draft text, the recording wins and the text is corrected. The first recording was made on
2026-12-05 (runner 2.338.2, section 6.1); clauses it covers say so, and the ones it corrected say
what changed.

---

## 1. Purpose and scope

The runtime lets EasyCI run a step that says `uses:` for any action, not only the ones it maps
today. It covers:

- **Resolving** an action reference to code on disk: remote (`owner/repo[/path]@ref`), local
  (`./path`), same-repository (`$/path`) and Docker images (`docker://image`).
- **Running** the three kinds of action GitHub supports: JavaScript (`runs.using: node20`,
  `node24`), composite (`runs.using: composite`) and Docker container (`runs.using: docker`).
- **The protocol between a step and the runner:** inputs, environment variables, the
  `GITHUB_OUTPUT`/`GITHUB_ENV`/`GITHUB_PATH`/`GITHUB_STATE`/`GITHUB_STEP_SUMMARY` files, workflow
  commands such as `::add-mask::`, and masking.
- **Runtime services** that actions reach over HTTP: the cache and artifact services, served
  locally by EasyCI.

It does not cover reading workflows, planning, scheduling jobs, submodules, reusable workflows or
posting statuses. Those exist in EasyCI already or are other Phase 5 items, and the runtime plugs
into them.

The four mapped actions (checkout, cache, upload-artifact, download-artifact) and the mapped setup
actions keep their current EasyCI behaviour (product specification, section 19.1, item 2). The
runtime runs every other action.

## 2. Where the rules come from

EasyCI's runtime has to behave the way GitHub's does, so its rules are taken from what GitHub
publishes, not invented. In order of authority:

| # | Source | What it settles |
|---|---|---|
| 1 | **A recorded run on GitHub's hosted runners** (section 6) | The final word on any behaviour a conformance test covers |
| 2 | **GitHub's documentation**: workflow syntax, contexts, expressions, metadata syntax for actions (`action.yml`), workflow commands, environment variables | The documented contract |
| 3 | **`actions/runner`** (MIT, C#), GitHub's own runner, at the release named in the clause | Behaviour the documentation leaves out: the order of `pre` and `post` steps, how the file commands are parsed, which variables are set, how Node versions are chosen |
| 4 | **`actions/languageservices`** (MIT, TypeScript), GitHub's workflow parser and schema | The grammar of workflows and expressions, including new syntax such as `$/` |
| 5 | **`actions/toolkit`** (MIT, TypeScript), the library most actions are written with | The protocol as an action sees it: how `getInput`, `setOutput`, `exportVariable`, `addPath` and `saveState` read and write |
| 6 | **runner.server and act** (both MIT) | Not authorities. They show edge cases and how others solved the same problem. runner.server, which runs the official runner, is a quick local way to observe GitHub's behaviour before a recording |

When sources 2 and 3 disagree, the runner's behaviour wins, because that is what users' workflows
experience, and a conformance test records it. Code from these projects may be reused only as
their MIT licences allow, with attribution in the file that uses it; in practice EasyCI
reimplements behaviour in Python rather than copying.

## 3. How clauses are written

Each rule of the runtime is one numbered clause, so code, tests and reviews can refer to it:

- **ID:** `RT-<AREA>-<n>`, for example `RT-FILE-2`. IDs are never reused.
- **Words:** MUST, MUST NOT, SHOULD and MAY have their usual meaning in specifications (RFC 2119).
- **Source:** each clause names the document page or runner source it comes from (section 2).
- **Test:** each clause names the conformance test that checks it (section 6). A clause without a
  recorded test is marked *draft*, and code for it is not merged until the test exists.
- **Unsupported, never guessed:** anything the runtime cannot do faithfully makes the step, and so
  the job, `unsupported` with an exact reason and a fix sentence, as everywhere else in EasyCI.

## 4. Architecture

EasyCI already works like a language implementation: it **parses** workflows (`workflow.py`),
**checks** them (the planner's unsupported reasons), and **plans** them (`plan.json`), and the
supervisor **runs** the plan one step after another. The runtime extends the last two stages; it
adds no new process model.

```
plan time (workflow.py)                         run time (supervisor, in the job's backend)
---------------------------------------------   -----------------------------------------------
resolve action ref -> commit SHA                fetch into the action cache, verify digest
read action.yml -> inputs, outputs, runs        build step environment (INPUT_*, GITHUB_*)
check runs.using, inputs, nesting -> plan       run: node | composite | docker (Podman)
record ref, SHA, digest in plan.json            read file commands, parse workflow commands
                                                mask, log, record outputs, run post steps
                                                local runtime service (cache, artifacts)
```

Components (Python modules, names provisional):

| Component | Job |
|---|---|
| `actions/resolve.py` | Turn a `uses:` value into a commit SHA and a folder in the action cache (`%EASYCI_HOME%\actions\<owner>\<repo>\<sha>\`); record the ref, SHA and sha256 digest (product specification, section 11.1). Local `./` actions are never downloaded: they are read from `GITHUB_WORKSPACE` when the step starts (RT-RES-2), because an earlier step may have checked out other code or created or changed the action. `$/` actions follow RT-RES-3 once it is recorded |
| `actions/metadata.py` | Load and validate `action.yml` or `action.yaml` against GitHub's metadata schema; reject unknown `runs.using` values with a precise reason |
| `actions/protocol.py` | Build a step's environment; read and apply the file commands after the step; parse workflow commands from its output; apply masks |
| `actions/node.py` | Run a JavaScript action's `pre`, `main` and `post` with an EasyCI-provided Node |
| `actions/composite.py` | Expand a composite action's steps with their own `inputs`, `steps` and `env` contexts, and map its outputs back |
| `actions/docker.py` | Build or pull a Docker action's image and run it through the existing Podman backend |
| `actions/service.py` | The per-run local runtime service (cache and artifacts) on 127.0.0.1, and the backend-local relay that reaches it (RT-SVC-3) |

**The plan stays as complete as it can be.** Remote actions are resolved and their metadata read
at plan time, so `easyci plan` can say before any run whether every step is supported, and remote
composite actions are expanded into the plan. That keeps `explain` and the dashboard able to show
exactly what will run. A local `./` action can only be known for certain when its step starts, so
the plan shows what the tested commit's copy would do, marked as a preview, and the runtime loads
the action's metadata again from the workspace at run time. If it differs from the preview (or the
action did not exist at plan time), the run follows the workspace copy, as GitHub does, and the
evidence records both.

## 5. Behaviour clauses (first set)

These are the clauses the first slices need. Each has, or will gain, a recorded conformance test
before its code is merged. A clause marked *Recorded* was checked by the first recording
(section 6.1); the others are still *draft*.

### 5.1 Resolving actions

- **RT-RES-1.** `uses: owner/repo@ref` and `owner/repo/path@ref` MUST run the action found in
  `path` (or the repository root) of `owner/repo` at `ref`, where `ref` is a branch, a tag or a
  full commit SHA. The resolved SHA and a sha256 digest of the action's files MUST be recorded in
  the plan and the evidence. *Source: docs, workflow syntax `jobs.<id>.steps[*].uses`.* *Recorded 2026-12-05, runner 2.338.2.*
  GitHub fetches every remote action of a job before its first step and logs the commit each ref
  resolved to (`Download action repository 'owner/repo@main' (SHA:...)`).
- **RT-RES-2.** `uses: ./path` MUST run the action in `path` relative to `GITHUB_WORKSPACE` as it
  is when the step starts, so it needs an earlier checkout, as on GitHub. An action that an
  earlier step changed or created is run as it is then. `GITHUB_ACTION_PATH` is the workspace path
  joined with the path as written (on GitHub, literally `<workspace>/./path`). *Source: docs.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-RES-3.** `uses: $/path` names an action (or, in `jobs.<id>.uses`, a reusable workflow) in
  the workflow's own repository, and takes no `@ref`. It MUST behave as the remote action
  `owner/repo/path@<GITHUB_SHA>`: the workflow's repository at the commit being run, fetched with
  the job's other actions before the first step. It needs no checkout, and it reads the committed
  files, not the workspace (a file changed in the workspace is not seen). For EasyCI, that commit is
  the tested commit, so the action is read from the run's snapshot and needs no download. *Source:
  GitHub docs (workflow syntax, "self repository reference"); recorded.* *Recorded 2026-12-05, runner 2.338.2.* It is in 5 of
  the 21 surveyed repositories already (section 7). Reusable workflows through `$/` are not yet
  recorded.
- **RT-RES-4.** `uses: docker://image[:tag]` MUST run the image directly as a container step, in
  Linux jobs only. *Source: docs.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-RES-5.** Metadata MUST be read from `action.yml`, or `action.yaml` when there is no
  `action.yml`. An action whose `runs.using` is not a Node version (RT-NODE-1, RT-NODE-2),
  `composite` or `docker` is `unsupported` (`unsupported_action_runtime:<value>`). *Source: docs,
  metadata syntax.*

### 5.2 Inputs and environment

- **RT-IN-1.** Each input MUST reach a JavaScript or Docker action as the variable
  `INPUT_<NAME>`, where `<NAME>` is the input's name in upper case with spaces replaced by `_`
  (hyphens are kept: `INPUT_PYTHON-VERSION`). *Source: actions/toolkit `getInput`; actions/runner.*
  *Recorded 2026-12-05, runner 2.338.2.*
- **RT-IN-2.** An input missing from `with:` MUST take its `default` from `action.yml`; a default
  may be an expression (for example `${{ github.token }}`) and is evaluated in the step's context.
  *Source: docs.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-IN-3.** An input in `with:` that `action.yml` does not declare MUST produce the warning
  "Unexpected input(s) '<names>', valid inputs are [...]" and MUST NOT fail the step; the input is
  still passed to the action as `INPUT_<NAME>`. `required: true` is not enforced by the runner: a
  required input that is not given arrives as an empty `INPUT_<NAME>`, and the action enforces it
  itself. *Source: actions/runner.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-ENV-1.** Every step MUST see the `GITHUB_*` and `RUNNER_*` variables GitHub documents
  that EasyCI can provide truthfully, including `GITHUB_WORKSPACE`, `GITHUB_EVENT_PATH` (a
  synthesized event file), `RUNNER_TEMP`, `RUNNER_TOOL_CACHE` and `RUNNER_OS`. `GITHUB_ACTIONS` is
  still not set (product specification, section 20.3), unless a conformance test shows a mapped
  core action refuses to run without it, in which case the decision is revisited.
  `GITHUB_ACTION` is the step's `id`, or `__run_<n>` for a `run:` step without one; inside a
  composite action's steps it is the calling step's `id`. `GITHUB_ACTION_REPOSITORY` and
  `GITHUB_ACTION_REF` are set for a remote JavaScript action and are empty for local, `$/` and
  composite steps. `GITHUB_ACTION_PATH` is not set for JavaScript actions. *Source: docs, default
  environment variables.* *Recorded 2026-12-05, runner 2.338.2.* The recording lists every variable a hosted step sees,
  which is the checklist for this clause (on GitHub `GITHUB_ACTIONS` is `true`).

### 5.3 File commands

- **RT-FILE-1.** Before each step the runtime MUST create empty files and point
  `GITHUB_OUTPUT`, `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_STATE` and `GITHUB_STEP_SUMMARY` at them.
  *Source: docs, workflow commands.*
- **RT-FILE-2.** After the step, `GITHUB_OUTPUT` and `GITHUB_ENV` MUST be parsed as lines of
  `name=value` or as `name<<DELIMITER`, value lines, `DELIMITER`. Outputs become
  `steps.<id>.outputs.<name>`; variables apply to every later step of the job, not to the step
  that wrote them. A value may itself contain `=` (`with-equals=a=b=c` gives `a=b=c`). *Source:
  docs; actions/runner file-command handling.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-FILE-3.** Each line of `GITHUB_PATH` MUST be put in front of `PATH` for every later step,
  the latest line first. *Source: docs.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-FILE-4.** Values written to `GITHUB_STATE` by an action's `pre` or `main` MUST reach the
  same action's later phases as `STATE_<name>`, and no other step: a value from `pre` is seen by
  `main` and `post`, one from `main` by `post`. *Source: docs; actions/toolkit `saveState`.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-FILE-5.** The runner refuses some variables through `GITHUB_ENV`, such as `NODE_OPTIONS`.
  The runtime MUST refuse the same set with the same message (for `NODE_OPTIONS`: "Can't store
  NODE_OPTIONS output parameter using '$GITHUB_ENV' command.") as an error annotation, without
  failing the step: on GitHub the step still succeeds and the variable is not set. *Source:
  actions/runner.* *Recorded 2026-12-05, runner 2.338.2.* (`NODE_OPTIONS` is the only refused name recorded so far.)
- **RT-FILE-6.** `GITHUB_STEP_SUMMARY` content MUST be kept in the run's evidence and shown on the
  run page of the dashboard. *Source: docs; EasyCI evidence rules.*

### 5.4 Workflow commands and masking

- **RT-CMD-1.** Lines a step prints of the form `::command key=value,...::message` MUST be
  recognised for `add-mask`, `group`, `endgroup`, `error`, `warning`, `notice`, `debug` and
  `stop-commands`. `error`, `warning` and `notice` are kept as annotations in the evidence; `debug`
  lines are shown only when the job sets `ACTIONS_STEP_DEBUG`. An `::error::` line does not fail
  the step. After `::stop-commands::<token>`, command lines are printed as plain text until
  `::<token>::`, and the token itself is masked in the log. The deprecated `set-output` and
  `save-state` commands still work on GitHub, each with a deprecation warning, so the runtime MUST
  accept them the same way until GitHub disables them. *Source: docs, workflow commands.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-MASK-1.** A value registered with `::add-mask::`, every `secrets.*` value (product
  specification, section 16.2) and the job's token MUST be replaced by `***` in logs, step
  summaries and every evidence file, from the moment it is registered. Output printed before then
  is not changed: on GitHub, the script shown at the top of the step that registers a mask still
  shows the value. *Source: docs.* *Recorded 2026-12-05, runner 2.338.2.* (log lines; masking in step summaries is not
  recorded)

### 5.5 JavaScript actions

- **RT-NODE-1.** A JavaScript action MUST run with the Node version GitHub's runner uses for its
  `runs.using`, provided by EasyCI inside the job's backend (for example under
  `/opt/easyci/node/<version>` in a WSL distro), never with the project's own Node from `PATH`. On
  the recorded runner, that is Node 24 for both `node24` and `node20`: GitHub forces `node20`
  actions onto Node 24 with the warning "Node.js 20 is deprecated. The following actions target
  Node.js 20 but are being forced to run on Node.js 24: <actions>". So today EasyCI needs only Node
  24 for JavaScript actions. *Source: docs; actions/runner; GitHub changelog, 2025-09-19
  (deprecation of Node 20).* *Recorded 2026-12-05, runner 2.338.2.* *Corrected:* the draft said each action runs on the
  version it names.
- **RT-NODE-2.** An action that names a Node version GitHub has retired (for example `node16`)
  MUST run on the version GitHub's runner uses in its place, with a warning, as long as GitHub's
  runner does so. On the recorded runner a `node16` action is treated as `node20` and so runs on
  Node 24, with the same warning as RT-NODE-1, and the step succeeds. *Source: actions/runner.*
  *Recorded 2026-12-05, runner 2.338.2.* (In the survey, one action used in 4 jobs still names `node16`.)
- **RT-NODE-3.** `runs.pre` MUST run at the start of the job, before the first step, for each
  step that uses such an action, in step order, under `runs.pre-if` (default `always()`). Local
  (`./`) actions are the exception: GitHub does not support `runs.pre` for them, so their `pre`
  MUST NOT run, and the runner warns "`pre` execution is not supported for local action from
  '<path>'". A `$/` action is fetched like a remote action (RT-RES-3), so its `pre` is expected to
  run; that is not yet recorded.
  `runs.post` MUST run after the job's last step, in reverse step order, under `runs.post-if`
  (default `always()`). *Source: docs, metadata syntax ("`runs.pre` is not supported for local
  actions"); actions/runner.* *Recorded 2026-12-05, runner 2.338.2.* Two remote uses and one local use gave the order
  `a:pre, b:pre, a:main, b:main, c:main, c:post, b:post, a:post` on Linux and Windows.
- **RT-NODE-4.** A non-zero exit code of `main` fails the step; `continue-on-error` and `if:`
  apply as for any step. *Source: docs.*

### 5.6 Composite actions

- **RT-COMP-1.** A composite action's steps MUST run as nested steps of the calling step, with
  the `inputs` context taken from `with:` and `action.yml` defaults, and `GITHUB_ACTION_PATH` set
  to the action's folder. *Source: docs (`GITHUB_ACTION_PATH` is documented for composite actions
  only).* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-COMP-2.** `run:` steps in a composite action MUST name a `shell:`. For a local action, a
  step without one fails the calling step when it starts, with "Required property is missing:
  shell" (the action's metadata is loaded then), and earlier steps have already run; with
  `continue-on-error` the job goes on. EasyCI's planner MAY also report it at plan time from the
  tested commit's copy, as a preview (section 4). *Source: docs, metadata syntax.* *Recorded 2026-12-05, runner 2.338.2.*
- **RT-COMP-3.** The action's `outputs.<id>.value` expressions MUST be evaluated over its own
  `steps` context after its last step, and become the calling step's outputs. *Source: docs.*
  *Recorded 2026-12-05, runner 2.338.2.*
- **RT-COMP-4.** Composite actions MAY use other actions; nesting deeper than GitHub allows MUST be
  refused with the same limit. *Source: docs; recording pending for the limit.*

### 5.7 Docker container actions

- **RT-DOCK-1.** A Docker action (`runs.image: Dockerfile` or `docker://...`) MUST run only in a
  Linux job and only when the project has a Podman backend; otherwise the job is `unsupported` with
  a fix sentence that says how to add one. *Source: docs; EasyCI backends.*
- **RT-DOCK-2.** The container MUST get what GitHub gives it: the mounts `/github/workspace`
  (also the working directory and `GITHUB_WORKSPACE`), `/github/file_commands` (where
  `GITHUB_OUTPUT`, `GITHUB_ENV` and `GITHUB_PATH` point), `/github/workflow` (with `event.json`),
  `/github/home` (`HOME`) and `/github/runner_temp` (`RUNNER_TEMP`); the action's `args`,
  `entrypoint` and `env`; and the `INPUT_*` variables. `RUNNER_TOOL_CACHE` keeps the host's path
  and is not mounted. A Dockerfile action is built from the action's folder. For a `docker://`
  step, `with: entrypoint` and `with: args` set the container's entrypoint and arguments and also
  arrive as `INPUT_ENTRYPOINT` and `INPUT_ARGS`. `pre-entrypoint` and `post-entrypoint` run as
  GitHub runs them (not yet recorded). *Source: docs; actions/runner.* *Recorded 2026-12-05, runner 2.338.2.*

### 5.8 Runtime services

- **RT-SVC-1.** Actions that use GitHub's cache or artifact services through actions/toolkit (in
  the survey, chiefly `Swatinem/rust-cache`, 70 jobs) MUST find a compatible local service:
  EasyCI starts one per run on the Windows host's 127.0.0.1, with a per-run token in
  `ACTIONS_RUNTIME_TOKEN`, and the service URLs in `ACTIONS_CACHE_URL`, `ACTIONS_RUNTIME_URL` and
  `ACTIONS_RESULTS_URL` as the toolkit version in use expects. It stores entries in EasyCI's
  existing cache and artifact stores. *Source: actions/toolkit cache and artifact packages; act and
  runner.server as worked examples. These protocols are internal to GitHub and change, so each
  supported version gets its own conformance test.*
- **RT-SVC-3.** The service URLs MUST work from inside every backend, whatever its networking. A
  listener on the Windows loopback is reachable only from the `native` backend: under WSL2's
  default NAT networking a distro reaches Windows only through the host's address, and Podman
  jobs sit on a private network as well. So for `wsl` and `podman` jobs EasyCI MUST start a
  backend-local relay: a small process inside the distro, or in the job's network namespace for
  container jobs and Docker actions, that listens on that backend's own 127.0.0.1 and carries
  each connection to the supervisor over the standard input and output of the process the
  backend launched (`wsl.exe`, `podman exec`). The URLs the job sees name the relay. Nothing
  listens beyond the Windows loopback, no firewall rule is needed, and it works the same under
  NAT and mirrored networking. The relay runs on the Node 24 EasyCI already provides per backend
  (RT-NODE-1), so it needs nothing new in the distro or image. *Source: [WSL networking](https://learn.microsoft.com/windows/wsl/networking);
  EasyCI's existing backends. Slice R3's exit test runs from a WSL NAT distro and from a Podman
  container job, not only from `native`.*
- **RT-SVC-2.** OIDC (`ACTIONS_ID_TOKEN_REQUEST_URL`) is not provided: a token clouds trust can
  only come from GitHub. A step that requests one fails with a clear message, and a job whose
  workflow asks for `permissions: id-token: write` is reported as needing a GitHub-only service.

## 6. Conformance method

The runtime is checked by **differential testing**: the same small workflows run on GitHub's
hosted runners and on EasyCI, and their observable results are compared.

**Conformance workflows.** Each tests one clause or a few related ones, and writes what it
observes as JSON into `$RUNNER_TEMP/observations/`: step outputs, chosen environment variables,
`PATH` order, file-command effects, the step's conclusion, and log lines after masking. A final
step uploads the folder as an artifact. A small set of test actions (one JavaScript, one
composite, one Docker) lives next to them, so the tests do not depend on third-party actions.

**Where they live.** In this repository: workflows in `.github/workflows/conformance-*.yml`,
started only by `workflow_dispatch` so they never run on pull requests, and the test actions under
`tests/conformance/actions/`. The repository is public, so GitHub's standard hosted runners cost
nothing to record on. Adding these workflows is the first change that turns on GitHub Actions in
this repository; the owner agreed on 2026-12-05.

**Recording.** The owner, or an agent with the owner's OK, starts the conformance workflows on
GitHub (`ubuntu-24.04` and `windows-2025`), downloads the observation artifacts, and commits them
under `tests/conformance/golden/<date>-runner-<version>/`, with the runner version read from the
run's log (`tests/conformance/record.py` does all of this). They are re-recorded when GitHub releases a runner that changes a recorded behaviour, or
at least once a quarter.

**Comparing.** `tests/conformance/compare.py` runs each conformance workflow through EasyCI and
compares its observations with the golden ones after documented normalisations (absolute paths,
run ids, times, host names, temporary folder names). A difference fails the test and names the
clause. The comparison runs in EasyCI's own test suite on the developer's PC, against the WSL
backend for the Linux recordings and the native backend for the Windows ones.

**A local tie-breaker.** Before a recording exists, the trial distro's runner.server (GitHub's
own runner) can show how GitHub behaves. Its observations are never committed as golden: only a
recording from GitHub is.

**Real projects.** Small workflows cannot show everything, so real projects are fidelity tests
too. A slice is done only when they still match GitHub on the same commits:

| Project | Check |
|---|---|
| sindresorhus/got | All 3 Node jobs pass, with the same test counts as GitHub (from the trial) |
| numpy/numpy `smoke_test` | Builds and tests without the `$/` workaround; same verdict as numpy's hosted CI (from the trial; needs provisioning, product specification section 15) |
| Ithax | Every reported job keeps matching GitHub (reporting is on) |
| JuliaFlow | The PR profile stays green (the original project) |

**Survey.** The 21-repository planner survey (the 20 of product specification section 1.3, plus
numpy) is re-run after each slice, and the runnable share of the Phase 5 denominator is written
into the product specification.

### 6.1 First recording (2026-12-05)

The three conformance workflows were recorded from `main` at 8713a5c with
`tests/conformance/record.py`: GitHub runner 2.338.2, runner image 20261111.635, on
`ubuntu-24.04` and `windows-2025` (Docker on Ubuntu only). All jobs succeeded, and Linux and
Windows agreed on every recorded behaviour. The expected answers are in
`tests/conformance/golden/2026-12-05-runner-2.338.2/`.

| Clause | Result |
|---|---|
| RT-RES-1, RT-RES-2, RT-RES-4 | Confirmed. A local action changed or created by an earlier step is run as it is then |
| RT-RES-3 (`$/`) | Settled: the workflow's repository at the commit being run, fetched like a remote action, no checkout needed, workspace changes not seen |
| RT-IN-1, RT-IN-2 | Confirmed |
| RT-IN-3 | Refined: an undeclared input warns but still reaches the action as `INPUT_<NAME>`; a missing required input is an empty `INPUT_<NAME>` |
| RT-ENV-1 | Refined: what `GITHUB_ACTION`, `GITHUB_ACTION_REPOSITORY`, `GITHUB_ACTION_REF` and `GITHUB_ACTION_PATH` hold for each kind of step |
| RT-FILE-2, RT-FILE-3, RT-FILE-4 | Confirmed |
| RT-FILE-5 | Refined: `NODE_OPTIONS` is refused with an error annotation, but the step succeeds |
| RT-CMD-1 | Refined: `::error::` does not fail a step; the `stop-commands` token is masked; `set-output` and `save-state` still work, with a deprecation warning |
| RT-MASK-1 | Confirmed for log lines, from the moment a mask is registered |
| RT-NODE-1, RT-NODE-2 | **Corrected:** GitHub runs `node20` and `node16` actions on Node 24, with a deprecation warning, so EasyCI needs only Node 24 today |
| RT-NODE-3 | Confirmed, including no `pre` for local actions (with a warning) |
| RT-COMP-1, RT-COMP-3 | Confirmed |
| RT-COMP-2 | Refined: a local composite action without a `shell:` fails its step when the step starts, not before the job |
| RT-DOCK-2 | Settled: the five `/github/*` mounts, `HOME` and `RUNNER_TEMP` inside the container, and `INPUT_ENTRYPOINT`/`INPUT_ARGS` for `docker://` steps |

Not yet recorded: `pre` for `$/` actions, reusable workflows through `$/`, the composite nesting
limit (RT-COMP-4), `pre-entrypoint`/`post-entrypoint`, masking in step summaries, `debug` lines
with `ACTIONS_STEP_DEBUG`, and the runtime services (RT-SVC-1, slice R3). They are added to the
conformance workflows with the slices that need them.

## 7. What the survey says to build first

The workflows of the 21 surveyed repositories were scanned on 2026-12-05 (493 job definitions;
data only, nothing run). The unmapped actions used by 3 or more jobs were looked up on GitHub to
read their `runs.using`:

| Kind | Job uses | Most used |
|---|---|---|
| Local and same-repository actions (`./`, `$/`; almost all composite) | 105 (78 `$/` in 5 repositories, 27 `./` in 1) | ruff `setup-ruff-workspace` 47, junit5 `run-gradle` 8, numpy `meson_actions` 5 |
| Remote composite actions | 130 | `dtolnay/rust-toolchain` 53, `taiki-e/install-action` 25, `codecov/codecov-action` 9, `zizmorcore/zizmor-action` 7 |
| Remote JavaScript actions (`node24`, one `node16`) | 193, of which about 60 are GitHub-only by nature (CodeQL, attestations, SARIF uploads, stale and label bots, bots that push or open pull requests, token services) | `Swatinem/rust-cache` 70 (uses the cache service), `actions/github-script` 13, `PyO3/maturin-action` 10, `conda-incubator/setup-miniconda` 7, `pnpm/setup` 7 |
| Docker actions | 8 | `ossf/scorecard-action` 3 (GitHub-only), a PR-submission bot 5 |
| Reusable workflows (`jobs.<id>.uses`) | 39 jobs (32 in other repositories, 4 `./`, 3 `$/`) | Product specification section 19.1, item 5 |

Two things follow. Composite actions, local and remote, are used by more core jobs than any other
kind and are the cheapest to run (their steps are shell steps EasyCI already runs), so they come
first. JavaScript actions come next, and the cache service must come with them, because the most
used JavaScript action (`Swatinem/rust-cache`) depends on it. Docker actions matter least for core
CI.

## 8. Build order

Each slice ends with its clauses' conformance tests passing, the real projects of section 6
still matching GitHub, and a survey re-run. The other Phase 5 items (submodules, job-level
`continue-on-error`, reusable workflows, contexts, secrets) are not part of the runtime; their
place in the order is shown so the whole phase reads as one sequence.

| Slice | Contents | Clauses | Exit check |
|---|---|---|---|
| R0. Foundations | Conformance harness (`compare.py`, normalisations); first recording on GitHub (done 2026-12-05, section 6.1); Node 24 provisioning in `easyci setup` and `easyci doctor` (downloads from nodejs.org, checked against its published SHA256 sums, with the user's consent); action cache and resolver | RT-RES-1, 3, 5; RT-NODE-1 (provisioning only) | Harness runs against the recordings; golden files committed (done); `doctor` reports Node per backend |
| R1. Composite actions | Local, `$/` and remote composite actions; the protocol layer (inputs, file commands, workflow commands, masking) used by their steps | RT-RES-2, 3; RT-IN-1-3; RT-ENV-1; RT-FILE-1-6; RT-CMD-1; RT-MASK-1; RT-COMP-1-4 | Composite conformance tests pass; the `$/` and `./` actions of numpy, ruff and junit5 resolve and expand in the plan (their jobs may still wait on other items) |
| Phase 5 item 3 | Git submodules (numpy runs are refused today without it) | Product specification | numpy `smoke_test` runs end to end |
| R2. JavaScript actions | Node runner with `pre`/`main`/`post`, state, retired Node versions | RT-NODE-1-4 | JavaScript conformance tests pass; `actions/github-script` and `PyO3/maturin-action` run in real jobs; got still matches GitHub |
| R3. Runtime services | Local cache and artifact services for toolkit-based actions, with the backend-local relay | RT-SVC-1, 2, 3 | `Swatinem/rust-cache` saves and restores across two runs, from `native`, a WSL NAT distro and a Podman job; artifact round trip |
| Phase 5 items 4-7 | Job-level `continue-on-error`, reusable workflows (including `$/` workflows), container options and contexts, secrets | Product specification | Survey re-run |
| R4. Docker actions | Dockerfile and `docker://` actions through Podman | RT-RES-4; RT-DOCK-1, 2 | Docker conformance test on the Podman backend |

## 9. Tech stack

| Part | Choice | Why |
|---|---|---|
| Language | Python, as EasyCI is | One code base; the runtime is a step executor inside the existing supervisor, not a new process model |
| Python dependencies | None new; PyYAML as today | EasyCI stays a single small install |
| JavaScript actions | Official Node.js 24 binaries, per backend, managed by `easyci setup` | GitHub runs every JavaScript action on Node 24 today (RT-NODE-1); independent of the project's own Node |
| Docker actions | The existing Podman backend | Already used for `container:` and `services:`; no Docker Desktop |
| Runtime services | A small HTTP server in the run's supervisor (standard library), bound to 127.0.0.1, with a backend-local relay for `wsl` and `podman` jobs (RT-SVC-3) | No extra process to manage on Windows; it lives and dies with the run, and the relay reaches it over the backend's own standard input and output, so no port or firewall rule is opened |
| Action downloads | `git` or GitHub's tarball endpoint through the existing `gh` login, into `%EASYCI_HOME%\actions` | Resolves refs to SHAs; no new credential |
| Tests | pytest for units; the conformance harness of section 6 | The suite EasyCI already has, plus GitHub recordings as the expected answers |

## 10. Ideas borrowed from elsewhere

GitHub's documentation and runner define what the runtime must do, so its rules do not come from
research papers. A few well-known ideas do shape how it is built and checked:

| Idea | Source | Used for |
|---|---|---|
| Differential testing: run the same input through two implementations and compare | W. McKeeman, "Differential Testing for Software", Digital Technical Journal, 1998 | The conformance method (section 6) |
| A conformance suite of small tests, each tied to a clause, run against every implementation | Test262 (the JavaScript conformance suite), the WebAssembly specification tests | Clause IDs and one test per clause (sections 3 and 6) |
| An interpreter's stages: parse, check, plan, run | Standard language-implementation practice, for example R. Nystrom, *Crafting Interpreters* | The architecture of section 4 |
| Caching keyed on exact inputs, and a clear split between scheduler and rebuilder | A. Mokhov, N. Mitchell, S. Peyton Jones, "Build Systems à la Carte", ICFP 2018 | Action cache keyed by SHA and digest; later, reuse of unchanged jobs |
| A machine's software described completely, so builds cannot pick up stray files | E. Dolstra, "The Purely Functional Software Deployment Model" (Nix), 2006 | Provisioning (product specification, section 15): the numpy trial failed on stray Python headers |

## 11. Risks and open questions

| Risk | Mitigation |
|---|---|
| GitHub's runtime-service protocols are internal and change | One conformance test per supported toolkit version; act and runner.server as worked examples; unsupported with a reason for unknown versions |
| New syntax appears (as `$/` did) | Track `actions/languageservices` and runner releases; the clause-and-test process makes a new feature a small, checkable change |
| Node versions are retired on GitHub's schedule | RT-NODE-2; `easyci doctor` warns when a provisioned Node is no longer GitHub's |
| Third-party action code runs on the PC | Product specification, section 11.1: inside the job's backend, SHA and digest recorded, optional pin policy, no GitHub secrets |
| Recordings drift from GitHub between re-recordings | Quarterly re-recording; the real-project checks of section 6 catch drift first |

Questions for the owner:

1. **Conformance workflows in this repository.** Answered on 2026-12-05: yes. They were added
   (PR #20) and recorded (section 6.1).
2. **Node downloads.** `easyci setup` would download official Node.js 24 binaries into each backend,
   checked against nodejs.org's published sums, after asking the user. Is that the right default,
   or should Node come only from the provisioning script (product specification, section 15.2)?
