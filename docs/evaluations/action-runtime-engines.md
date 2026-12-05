# Evaluation: open-source engines for the action runtime (spec Phase 5, item 1)

Written 2026-12-05 for Phase 5, item 1 of the product specification (the runtime engine trial).
The question: can EasyCI run JavaScript, composite and Docker actions by embedding an existing
open-source engine, or should it write its own runtime?

## Decision

**EasyCI writes its own action runtime in Python.** The two engines tried stay in use as
references. GitHub's official runner, driven by runner.server, is the tie-breaker when GitHub's
behaviour is unclear, and both engines' trial runs are kept as fidelity tests. The runtime's
specification and build order are in [docs/spec/RUNTIME.md](../spec/RUNTIME.md).

The reasons, in short:

- **Both engines lag GitHub.** numpy, ruff, pytest, vite and junit5 already use a GitHub syntax
  (`uses: $/...`) that neither engine supports. EasyCI would wait on another project to catch up.
- **The rest of numpy's failures were provisioning,** which EasyCI must solve whatever engine runs
  the actions.
- **The most faithful engine is the riskiest to depend on.** runner.server has one main
  maintainer, is written in C#, bundles .NET (68 MB), and its last release was in January 2026. act
  is large and active but its host environment differed from GitHub's in ways that failed real
  tests.
- **EasyCI already has most of a runtime:** it reads workflows, evaluates expressions, plans jobs,
  runs steps in real distros under a supervisor, and seals the evidence. What is missing is
  executing actions, which is a bounded piece of work.

## What was tried

The trial ran in a WSL distro made only for it (`easyci-trial-ubuntu24`, Ubuntu 24.04), with both
engines in host mode (no Docker), so actions ran directly in the distro as EasyCI's jobs do:

- **runner.server v3.14.0** (ChristopherHX/runner.server, MIT), which bundles GitHub's official
  `actions/runner`, run with `-P <label>=-self-hosted`.
- **act v0.2.99** (nektos/act, MIT), run with `-P <label>=-self-hosted`.

Both downloads were checked against their published checksums. The repositories were cloned
read-only, and nothing was pushed anywhere.

## Results

### sindresorhus/got: 3 Node jobs (22, 24, 26), about 3 minutes on GitHub

| Engine | Result | Time |
|---|---|---|
| runner.server with the official runner | All 3 jobs passed, as on GitHub | 625 s |
| act, jobs in parallel | All 3 failed, with the same 5 of about 3,700 tests in each (size-limit example downloads, DNS-cache callbacks, an HTTPS timeout) | 320 s |
| act, one job at a time | The same 5 failures | 326 s |

The official runner matched GitHub; act's host environment differs from it.

### numpy `smoke_test` (linux.yml, Python 3.13, no BLAS)

1. **The workflow as written** (numpy main at c8fa8d8b9a) uses `uses: $/.github/meson_actions`, an
   action in the same repository written in a syntax GitHub added recently (numpy adopted it on
   2026-12-02). act rejected it ("Expected format {org}/{repo}[/path]@ref"). runner.server crashed
   with a NullReferenceException in its server-side template converter, which is runner.server's
   own code, not GitHub's runner.
2. **A local trial commit with `$/` replaced by `./`** (never pushed). Both engines checked out the
   submodules, ran the composite action, built numpy and ran its tests:
   - act: 48,888 passed, 2 failed, 41 errors, 1,197 skipped (job 178 s);
   - runner.server: the same kind of failures (job 168 s).

   In both, the test-time C and Cython builds compiled against the distro's Python 3.12 headers
   (`-I/usr/include/python3.12`) instead of the Python 3.13 that `setup-python` installed. That
   comes from how the machine was provisioned, not from the engines: GitHub's runner image has
   matching headers for every Python it provides.
3. **Branch filters.** numpy's workflow is filtered to `branches: [main]`. runner.server applied
   the filter as GitHub does (the job was skipped until the trial commit sat on a branch named
   `main`); act ignored it.

## Takeaways for EasyCI's own runtime

- The official runner is the behaviour to match, so it becomes the reference implementation for
  the runtime's specification, and runner.server is kept as a cheap way to observe it locally.
- New GitHub syntax must be supported quickly. `$/` was in 5 of the 21 surveyed repositories (78
  job definitions) within days of appearing.
- Provisioning has to give each tool the files it expects (here, Python headers matching the
  interpreter `setup-python` provides). That is part of section 15 of the product specification,
  and the numpy trial is its first test case.
- The trial's two projects become the runtime's first fidelity tests: got's 3 jobs must pass with
  the same test counts as GitHub, and numpy's `smoke_test` must build and test without the `$/`
  workaround.
