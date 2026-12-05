'use strict';
const { observe, appendOrder } = require('./observe.js');
const label = process.env.INPUT_LABEL || 'unlabelled';
appendOrder(`${label}:post`);
observe(`js-${label}-post`, { dirname: __dirname });
