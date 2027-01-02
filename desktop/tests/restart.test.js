// node --test desktop/tests: a part that stops comes back by itself, and logs stop growing.
const assert = require("node:assert");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const { LogFile, turnFullLog } = require("../src/log-file");
const { Services, withPlainPath } = require("../src/services");

const folder = () => fs.mkdtempSync(path.join(os.tmpdir(), "kortes-test-"));
const until = async (check, seconds = 15) => {
  for (let i = 0; i < seconds * 20; i++) {
    if (check()) return;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  throw new Error("took too long");
};

test("a full log turns over once", async () => {
  const file = path.join(folder(), "x.log");
  const log = new LogFile(file, 100);
  for (let i = 0; i < 20; i++) {
    log.write(`line ${i} ${"-".repeat(20)}\n`);
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
  await until(() => fs.readFileSync(file, "utf8").includes("line 19"));
  assert.ok(fs.statSync(file).size < 200);
  assert.ok(fs.statSync(file.replace(".log", ".1.log")).size < 200);
  turnFullLog(file, 10);
  assert.ok(!fs.existsSync(file));
});

test("a part that stops is started again, told why, and given up on when it keeps stopping", async () => {
  const dir = folder();
  const services = new Services({ logsDir: dir });
  const lines = [];
  services.log = (line) => lines.push(line);
  let gaveUp = "";
  services.onCrash = (name) => (gaveUp = name);
  const marks = path.join(dir, "marks");
  const program = `const fs=require("fs");fs.appendFileSync(${JSON.stringify(marks)},(process.env.KORTES_RESTARTED||"first")+"\\n");
    if(fs.readFileSync(${JSON.stringify(marks)},"utf8").split("\\n").length<3){console.error("out of memory");process.exit(3)}setInterval(()=>{},1000)`;
  services.spawnService("worker", process.execPath, ["-e", program]);
  await until(() => fs.existsSync(marks) && fs.readFileSync(marks, "utf8").split("\n").length > 2);
  assert.deepStrictEqual(fs.readFileSync(marks, "utf8").trim().split("\n"), [
    "first", "worker parou (código 3): out of memory ",
  ].map((line) => line.trim()));
  assert.equal(services.children.length, 1);
  const entry = services.children[0];
  entry.falls = Array(5).fill(Date.now());
  entry.child.kill();
  await until(() => gaveUp);
  assert.equal(gaveUp, "worker");
});

test("closing Kortes does not start anything again", async () => {
  const services = new Services({ logsDir: folder() });
  services.log = () => {};
  const child = services.spawnService("worker", process.execPath, ["-e", "setInterval(()=>{},1000)"]);
  services.stopping = true;
  child.kill();
  await until(() => child.exitCode !== null || child.signalCode !== null);
  await new Promise((resolve) => setTimeout(resolve, 1500));
  assert.equal(services.children[0].child, child);
});

test("a folder with an accent is reached by a plain path, only while it is needed", { skip: process.platform !== "win32" }, async () => {
  const plain = folder();
  assert.equal(await withPlainPath(plain, async (place) => place), plain);

  const accented = path.join(plain, "Márcio Ávila", "share");
  fs.mkdirSync(accented, { recursive: true });
  fs.writeFileSync(path.join(accented, "postgres.bki"), "here");
  let link = "";
  const read = await withPlainPath(accented, async (place) => {
    link = place;
    return fs.readFileSync(path.join(place, "postgres.bki"), "utf8");
  });
  assert.equal(read, "here");
  assert.match(link, /^[\x20-\x7e]+$/);
  await assert.rejects(withPlainPath(accented, async (place) => {
    link = place;
    throw new Error("initdb failed");
  }), /initdb failed/);
  assert.ok(!fs.existsSync(path.dirname(link)));
  assert.equal(fs.readFileSync(path.join(accented, "postgres.bki"), "utf8"), "here");
});
