'use strict';
const fs = require('fs');
const { observe, appendOrder } = require('./observe.js');
const label = process.env.INPUT_LABEL || 'unlabelled';
appendOrder(`${label}:main`);
fs.appendFileSync(process.env.GITHUB_STATE, 'from-main=main-value\n');
fs.appendFileSync(process.env.GITHUB_OUTPUT, `label-out=${label}\n`);
fs.appendFileSync(process.env.GITHUB_OUTPUT, 'multi-out<<CONF_EOF\nline one\nline two\nCONF_EOF\n');
// Deprecated commands: recorded so RT-CMD-1 can say what GitHub does with them today.
console.log(`::save-state name=from-command::command-value`);
console.log(`::set-output name=legacy-out::legacy-${label}`);
observe(`js-${label}-main`, { dirname: __dirname });
