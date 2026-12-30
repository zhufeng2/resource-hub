'use strict';
const fs = require('node:fs');
const path = require('node:path');

// Flush intent before a mutation. A damaged record fails closed on the next read.
// The runner owns the exclusive operation lock for the complete workflow.
function fsyncDir(dir) {
  if (process.platform === 'win32') return;
  const directory = fs.openSync(dir, 'r');
  try { fs.fsyncSync(directory); } finally { fs.closeSync(directory); }
}

function writeJournal(file, record, create = false) {
  const dir = path.dirname(file);
  const tmp = path.join(dir, `.${path.basename(file)}.${process.pid}.${Date.now()}.${Math.random().toString(16).slice(2)}.tmp`);
  let tmpExists = false;
  try {
    const fd = fs.openSync(tmp, 'wx', 0o600);
    tmpExists = true;
    try {
      fs.writeFileSync(fd, JSON.stringify(record, null, 2));
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    if (create) {
      fs.linkSync(tmp, file);
      fs.unlinkSync(tmp);
      tmpExists = false;
    } else {
      fs.renameSync(tmp, file);
      tmpExists = false;
    }
  } finally {
    if (tmpExists) {
      try { fs.unlinkSync(tmp); } catch (cleanupError) { void cleanupError; }
    }
  }
  fsyncDir(dir);
}
module.exports = {writeJournal};
