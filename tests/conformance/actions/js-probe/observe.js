// EasyCI conformance observer (docs/spec/RUNTIME.md, section 6).
// Writes what a step can see as JSON into $RUNNER_TEMP/observations/<name>.json, so a run on
// GitHub and a run on EasyCI can be compared. Every observation, and every line of order.txt, is
// also printed to the log as one marker line (MARKER, the name, base64 JSON), because an action's
// post hook runs at the end of the job, after the artifact upload; record.py reads them back.
// Copies of this file live in the test actions that
// need it; tests/easyci/test_conformance_files.py keeps them identical.
// usage: node observe.js <name>
// Extra values: every CONF_* variable is recorded as given (a step can pass JSON through it).
'use strict';
const fs = require('fs');
const path = require('path');

const VALUE_PREFIXES = ['GITHUB_', 'RUNNER_', 'INPUT_', 'STATE_', 'CONF_'];
const NAME_ONLY_PREFIXES = ['ACTIONS_'];
const SECRET_WORDS = ['TOKEN', 'SECRET', 'PASSWORD', 'KEY'];
const MARKER = 'EASYCI-CONFORMANCE-OBSERVATION';

function toLog(name, value) {
  console.log(`${MARKER} ${name} ${Buffer.from(JSON.stringify(value)).toString('base64')}`);
}

function observe(name, extra) {
  const env = {};
  const names = [];
  for (const k of Object.keys(process.env).sort()) {
    const upper = k.toUpperCase();
    if (SECRET_WORDS.some((w) => upper.includes(w))) {
      if (VALUE_PREFIXES.concat(NAME_ONLY_PREFIXES).some((p) => upper.startsWith(p))) names.push(k);
      continue;
    }
    if (VALUE_PREFIXES.some((p) => upper.startsWith(p))) env[k] = process.env[k];
    else if (NAME_ONLY_PREFIXES.some((p) => upper.startsWith(p))) names.push(k);
  }
  for (const k of ['CI', 'NODE_OPTIONS']) if (k in process.env) env[k] = process.env[k];
  const record = {
    name,
    platform: process.platform,
    node: process.version,
    cwd: process.cwd(),
    path: (process.env.PATH || '').split(path.delimiter),
    env,
    names_only: names,
    ...(extra || {}),
  };
  const dir = path.join(process.env.RUNNER_TEMP || '.', 'observations');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, `${name}.json`), JSON.stringify(record, null, 1) + '\n');
  toLog(name, record);
  return record;
}

function appendOrder(line) {
  const dir = path.join(process.env.RUNNER_TEMP || '.', 'observations');
  fs.mkdirSync(dir, { recursive: true });
  fs.appendFileSync(path.join(dir, 'order.txt'), line + '\n');
  toLog('order', line);
}

module.exports = { observe, appendOrder };

if (require.main === module) {
  if (!process.argv[2]) {
    console.error('usage: node observe.js <name>');
    process.exit(2);
  }
  observe(process.argv[2]);
}
