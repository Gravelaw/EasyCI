# Conformance tests for the action runtime

These files check EasyCI's action runtime against GitHub's own behaviour by differential testing
([docs/spec/RUNTIME.md](../../docs/spec/RUNTIME.md), section 6). The same small workflows run on
GitHub's hosted runners and, once the runtime exists, on EasyCI, and their observations are
compared.

| Path | What it is |
|---|---|
| `.github/workflows/conformance-*.yml` | The conformance workflows. They start only by hand (`workflow_dispatch`), with read-only permissions, and use no secrets |
| `actions/` | Test actions: a JavaScript probe (with `pre`, `main` and `post`), a probe that declares the retired `node16`, a composite probe, a composite action without a shell, and a Docker probe |
| `observe.js` | Writes what a step can see (selected environment variables, `PATH`, outputs and outcomes passed in as `CONF_*`) to `$RUNNER_TEMP/observations/<name>.json`. It also prints each observation to the log as one marker line, because an action's `post` hook runs after the job's artifact upload Values of variables whose names contain TOKEN, SECRET, PASSWORD or KEY are never written, only their names |
| `record.py` | Starts the workflows on GitHub, waits, and saves each job's observations, log (without timestamps), annotations and step results under `golden/<date>-runner-<version>/`, with the observations from both the artifact and the log |
| `golden/` | The recorded answers, committed after reading them |

Each workflow step names the clause it checks (`RT-...`). To record again, with the `gh` login:

```
python tests/conformance/record.py
```

The remote uses in `conformance-actions.yml` name this repository at `main`, so a recording
reads the test actions as they are on `main`.
