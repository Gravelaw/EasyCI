# EasyCI status: spec vs delivered

The final state at the close of development (November 2026), measured against
[spec/PRODUCT.md](spec/PRODUCT.md) sections 17 (delivered scope and acceptance criteria) and 19 (roadmap). Evidence names refer
to tests under `tests/easyci/` and to real runs on the owner's PC against JuliaFlow
(Gravelaw/LowcodeMLtoolkit.jl).

## MVP acceptance criteria (section 17)

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Doctor | Done | `RealHost.test_doctor_on_this_host`; `test_cli_json.test_doctor` |
| 2 | Start returns fast | Done | Live runs return the run id at once |
| 3 | Survives the launcher | Done | `RealHost.test_run_survives_a_session_that_kills_its_job` (a session that kills its job object on close); a closed cmd window, tested live |
| 4 | Unattended JuliaFlow PR profile | Done | Exit runs below |
| 5 | Statuses on the commit | Done | Four `easyci` contexts on each exit-run commit, each with the run id |
| 6 | Orphan reaping | Done | `test_killed_supervisor_is_reaped`; `Reaper.*` |
| 7 | Queue | Done | `test_detached_supervisor_outlives_its_launcher`; `busy_paths` for a project's own runner |
| 8 | Stall | Done | `RealWsl.test_stall_kill_and_cancel` |
| 9 | Timeout | Done | `RealWsl.test_timeout_kills_the_process_group` |
| 10 | Cancel | Done | `RealWsl.test_stall_kill_and_cancel`; native cancel tests |
| 11 | Plan import | Done | `test_workflow.JuliaFlowImport` |
| 12 | Unsupported is honest | Done | `test_unsupported_and_toolchain_mismatch_run_nothing` |
| 13 | Toolchain verification | Done | `RealWsl.test_toolchain_verified_in_distro`; Julia depot probed |
| 14 | Evidence sealed | Done | `SealAndVerify` |
| 15 | JSON discipline | Done | `test_cli_json` |
| 16 | Plain status | Done | `Sentences`; metrics named in the sentence |
| 17 | Redaction | Done | redaction tests, including multi-line and split secrets |
| 18 | Tests under 60 s | Done | About 35 s for the whole suite (parallel worker processes) |

**MVP exit condition, three consecutive unattended PR runs on real commits: met.** The heads of
JuliaFlow PRs #65, #64 and #63 ran back to back without anyone watching, and each reported to GitHub.

- `5484bf6`: passed, 89 min.
- `ed7ec11`: failed, 81 min. This is JuliaFlow's own verdict, not an EasyCI error: the Dependabot
  bump changes `package.json` without the control-doc updates JuliaFlow's rule requires.
- `846a025`: passed, 80 min.

## Roadmap (section 19)

| Phase | Item | Status |
|---|---|---|
| 1 | Expressions (comparisons, functions, `hashFiles`, contexts) | Done |
| 1 | `strategy.matrix` with include/exclude, fail-fast, `needs` aggregation | Done |
| 1 | Local caches for `actions/cache` | Done |
| 1 | `download-artifact` between jobs | Done |
| 1 | PostgreSQL service and job `env` on WSL | Done (real-WSL test passes) |
| 1 | Jenkins scaffold moved to `legacy/jenkins/` | Done |
| 1 | `setup:` / `cleanup:` hooks (added at close-out) | Done |
| 1 | Retire JuliaFlow's `workflows.json` parity check | Done: Gravelaw/LowcodeMLtoolkit.jl#69 (closes #67) removed JuliaFlow's own runner and the check; EasyCI's native config is JuliaFlow's default |
| 1 | **Exit: native `web`/`julia` match delegated on 5 commits** | Met: same verdicts on 5484bf6, ed7ec11, 846a025, 019f15c and 3f0da7d (details below) |
| 2 | `easyci setup` for Node, Python, Julia, Go, Rust, Java, .NET | Done |
| 2 | Desktop launchers, localhost dashboard | Done; `easyci register` lets them use a config kept outside the project (JuliaFlow's) |
| 2 | `easyci watch`, PR comment, `target_url`, `easyci mcp` | Done |
| 2 | **Exit: the owner runs and reads a result without a terminal** | Met: the owner started run 20261115-192555-9ef9 from the dashboard and read the result there (details below) |
| 3 | Container backend (`podman:<distro>`, services, job containers) | Done; Podman instead of Docker (owner's choice) |
| 3 | Artifact store, `data:` hashes, `compare`, GPU check | Done |
| 3 | `promote` with receipt and fail-closed lock | Done |
| 3 | **Exit: release candidate runs natively and promotes** | Met: rc-native passed in 56 min on 019f15c; promoted with a verified receipt (details below) |
| 4 | Machine labels in status contexts | Done (two simulated machines; a check on two real PCs was skipped, owner's decision) |
| 4 | Team guide; Podman vs Dagger evaluation | Done |
| 4 | GitHub App for Check Runs | Not done: owner's decision |

## Known limitations

- **No fork PRs and no GitHub secrets.** EasyCI runs your own code on your own PC. `secrets`, `vars`,
  `inputs`, `github.actor` and PR numbers are unsupported in expressions rather than read as empty.
  `required_env` passes chosen host variables through; a value is masked in logs only when its
  name contains TOKEN, SECRET, PASSWORD or KEY. `github.token` is empty or your own
  `GITHUB_TOKEN` only when `easyci.yml` says so (`github_token: none` or `env`).
- **Windows host only.** Backends are `native` (Git Bash), `wsl:<distro>` and `podman:<distro>`.
  macOS and Linux hosts are not supported.
- **Process-based services only on `wsl`.** PostgreSQL is the only built-in service; anything else
  needs the Podman backend. Podman volumes, registry credentials and extra container options are
  reported unsupported.
- **JavaScript and Docker actions.** Actions other than composite ones, checkout, the setup actions for Node,
  Python, Julia, Java, Go and uv, cache, and upload/download-artifact are not run yet. A job that needs one must replace it with `command:`, `skip_steps` or a `run:` step.
- **Memory on small WSL VMs.** The WSL VM is shared by every distro. Heavy jobs may need what the
  project's own runner gives them (JuliaFlow: a heap-size hint and temporary swap, through
  `setup:`/`cleanup:`).
- **Commit statuses, not Check Runs.** No annotations on files; the failure excerpt is in the status
  description, `easyci explain` and the optional PR comment.
- **One machine verified.** Two-machine reporting is tested with two simulated EasyCI homes, not two
  real PCs. The owner chose to skip a check on a real second PC.
- **Python 3.11:** everything passes except the legacy Jenkins scaffold's jsonschema test, which is
  outside the default suite.
- **`actions/cache` inside job containers** is always a miss and is never saved. The cache store
  lives in the WSL distro, not in the image, so the install steps simply run.
- **Container and service settings** may only use `github` and `matrix` values. Values from `needs`,
  `env` or `steps` are refused with a reason, because containers start before any step.

## Exit checks in detail

**Phase 1, native vs delegated.** JuliaFlow's `web` and `julia` jobs ran from their own workflow
steps (then `examples/juliaflow/easyci.native.yml`, profile `pr-native`; now the default
`examples/juliaflow/easyci.yml`, profile `pr`) and through JuliaFlow's runner (now
`legacy/juliaflow/easyci.delegated.yml`). All of these were cold-cache runs with no GitHub reporting.

| Commit | `web` native / delegated | `julia` native / delegated |
|---|---|---|
| 5484bf6 | passed / passed | passed (15 min) / passed (32 min) |
| ed7ec11 | failed at the control-doc rule / same | passed (14 min) / passed |
| 846a025 | passed / passed | passed (21 min) / passed (28 min) |
| 019f15c | passed / passed | passed (22 min) / passed (29 min) |
| 3f0da7d | failed at the control-doc rule / same | passed / passed (35 min) |

The first round of native `julia` runs was killed for lack of memory. The native profile now gives
Julia the same heap-size hint and temporary swap as JuliaFlow's own runner, through the new
`setup:` and `cleanup:` keys.

**Phase 3, release candidate.** Run 20261111-194855-4d2e (`rc-native`, commit 019f15c) passed in
56 minutes, with its `cleanup` hook releasing the swap file. `easyci promote --artifact
debian-release-verification` copied 23 files and a `receipt.json` into a release folder, and
`easyci verify` on that folder reports no mismatches.

**Phase 2, no terminal.** With JuliaFlow registered (`easyci register --config
examples\juliaflow\easyci.yml --profile pr --desktop`), the owner opened the dashboard from its
Desktop launcher, clicked **Run checks**, and read the result on the page. Run 20261115-192555-9ef9
tested JuliaFlow's main at 5239b21 with the `pr` profile and the registered config:

| Job | Result |
|---|---|
| `web` | passed, 39 s |
| `julia` | passed, 18 min |
| `debian-release-gate` | passed, 54 min |

"All checks passed in 72 minutes. GitHub shows green on commit 5239b21." GitHub shows the `easyci`
context and the three `easyci/<job>` contexts as success on that commit, and `easyci verify` reports
the evidence intact.

## Second project: Ithax

Ithax (Gravelaw/Ithax: Python, a TypeScript interface and a Tauri desktop shell) runs from
[`examples/ithax/easyci.yml`](../examples/ithax/easyci.yml) in its own distro, `ithax-ci-ubuntu24`.
Every code job now gives GitHub's verdict on Ithax's main at 62abe60 (`--no-report`):

| Job | EasyCI on this PC | GitHub |
|---|---|---|
| `checks` (3.11) | passed: 4654 tests, coverage 99.75%; 3 min | passed, 6.6 min |
| `checks` (3.13) | passed: 4654 tests, coverage 99.75%; 2.7 min | passed, 6.5 min |
| `interface` | passed: 49 Playwright tests; 4.7 min | passed, 6.2 min |
| `desktop` | passed: cargo fmt and clippy, 15 Rust tests, 2 shell tests under Xvfb; 3.6 min | passed, 6.9 min |
| `package` | passed: AppImage tools checked, package built, 14 package tests; 9.4 min | passed, 24.6 min |
| `decisions` | passed: `docs/DECISIONS.md` only appended to since 506e117; 3 s | passed, 7 s |

Runs: 20261130-232743-3a5d (profile `pr`: `checks`, `interface`), 20261130-234227-6427 (`desktop`)
and 20261130-234854-d412 (`package`, and `decisions` as a push with `--base` at the previous main
commit, which is GitHub's `github.event.before`). The first `desktop` attempt failed because WSLg
mounts a read-only `/tmp/.X11-unix`, where Xvfb must create its socket; the distro now removes that
mount at start (`[boot] command` in its `/etc/wsl.conf`). `package` reads `github.token`, which the
config sets to empty (`github_token: none`): the script only uses it for GitHub's rate limit.

An earlier `quick` run on 96d144f (20261115-230733-a3ce) matched GitHub too. With every job matching,
reporting is now on in the config (`report: true`): runs post `easyci` and `easyci/<job>` commit
statuses on Ithax's commits, next to its own GitHub Actions checks. They are not required checks.

**First reported run.** With reporting on and Ithax registered, run 20261205-170127-a560 tested
Ithax's main at ad7a164 the way its Desktop launcher does (no flags: the registered config and the
`pr` profile). Its Python matrix is now 3.12 and 3.13; 3.12 is the distro's own Python. Every job
passed and posted a green status on the commit, next to GitHub's own green run:

| Status on ad7a164 | EasyCI on this PC | GitHub |
|---|---|---|
| `easyci/checks-3.12` | success: 5678 tests, coverage 99.31%; 3.7 min | success, 9.6 min |
| `easyci/checks-3.13` | success: 5678 tests, coverage 99.31%; 3.3 min | success, 7.5 min |
| `easyci/interface` | success: 49 Playwright tests; 4.6 min | success, 5.2 min |
| `easyci/desktop` | success: 15 Rust tests, 2 shell tests under Xvfb; 3.3 min | success, 7.6 min |
| `easyci/package` | success: 14 package tests; 4.7 min | success, 8.2 min |
| `easyci/decisions` | success; 3 s | success, 6 s |
| `easyci` | success, 19.9 min in all (jobs run one after another) | `all-green` success |

An earlier reported run (20261201-004955-deff, on 62abe60) was cancelled on request after four jobs
had posted success; its `package`, `decisions` and `easyci` statuses on 62abe60 read "cancelled".

## JuliaFlow cache

JuliaFlow's default is now native (`examples/juliaflow/easyci.yml`). Its Julia depot, npm cache and
Playwright browsers stay in the distro between runs, which is the warm path; the `pr-cold`,
`push-cold` and `release-candidate-cold` profiles give each job empty ones through `setup:`.

Before the switch, the delegated configuration passed `--cache warm` to JuliaFlow's runner, which
keeps a locked, dependency-keyed cache in the distro. All the evidence above was gathered cold.

Timing of the delegated `julia` job on commit 019f15c:

| Cache | Run | `julia` job |
|---|---|---|
| cold | 20261108-185357-be24 | 29 min (cold runs on other commits: 28-35 min) |
| warm, first run (fills the cache) | 20261111-221035-1135 | 34 min |
| warm, second run | 20261111-221037-1bd1 | 13.6 min |

The second warm run reused the Julia depot under `/ci-cache/<key>`, so the job took less than half
the cold time. Native `julia` runs (14-22 min) keep their depot in the distro's home folder, which is
why they were already faster than cold delegated runs.

## Code review

Every phase was reviewed by Codex on GitHub, and each push was reviewed again. About 60 findings
were fixed, each with a test that fails without its fix, and every review thread is resolved.
