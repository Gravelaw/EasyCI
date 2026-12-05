'use strict';
const fs = require('fs');
const { observe, appendOrder } = require('./observe.js');
const label = process.env.INPUT_LABEL || 'unlabelled';
appendOrder(`${label}:pre`);
fs.appendFileSync(process.env.GITHUB_STATE, 'from-pre=pre-value\n');
observe(`js-${label}-pre`, { dirname: __dirname });
