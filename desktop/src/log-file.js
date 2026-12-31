const fs = require("node:fs");

const LOG_MAX_BYTES = 5 * 1024 * 1024;

/** A log that does not grow forever: the full one becomes "<name>.1.log", replacing the one before it. */
class LogFile {
  constructor(file, maxBytes = LOG_MAX_BYTES) {
    this.file = file;
    this.maxBytes = maxBytes;
    try {
      this.size = fs.statSync(file).size;
    } catch {
      this.size = 0;
    }
    this.open();
  }

  open() {
    this.stream = fs.createWriteStream(this.file, { flags: "a" });
    this.stream.on("error", () => {}); // a full disk never stops the program
  }

  write(data) {
    if (this.size > this.maxBytes) this.turn();
    this.size += Buffer.byteLength(data);
    this.stream.write(data);
  }

  turn() {
    this.size = 0;
    try {
      fs.renameSync(this.file, this.file.replace(/\.log$/, ".1.log"));
    } catch {
      return; // open somewhere else: tried again after as much more
    }
    this.stream.end();
    this.open();
  }
}

/** The same, for a log another program writes: called while that program is stopped. */
function turnFullLog(file, maxBytes = LOG_MAX_BYTES) {
  try {
    if (fs.statSync(file).size > maxBytes) fs.renameSync(file, file.replace(/\.log$/, ".1.log"));
  } catch {
    // not there yet, or in use
  }
}

module.exports = { LogFile, turnFullLog };
