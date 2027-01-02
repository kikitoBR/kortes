// Starts and stops what the Kortes window needs: Postgres, Redis, the backend
// API, the worker and the Next.js frontend. Everything listens on 127.0.0.1 on
// ports picked at start, so it never clashes with anything else on the PC. The
// page's own port stays the same between openings (see steadyPort).

const { spawn, execFile } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const http = require("node:http");
const { LogFile, turnFullLog } = require("./log-file");

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

// The page keeps what the person already saw or chose (messages read, news, caption style) in the browser's
// storage, which belongs to the address, port included: a new port at every start forgot all of it. Below 49152,
// so Windows does not hand these to other programs; the next one is used only while the first is taken.
const PAGE_PORTS = [41837, 41838, 41839, 41840, 41841];

function portFree(port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();
    server.on("error", () => resolve(false));
    server.listen(port, "127.0.0.1", () => server.close(() => resolve(true)));
  });
}

async function steadyPort(candidates = PAGE_PORTS) {
  for (const port of candidates) {
    // Windows may let us listen on a port another program holds on every address: ask it first.
    if (!(await portOpen(port)) && (await portFree(port))) return port;
  }
  return freePort();
}

function run(file, args, options = {}) {
  return new Promise((resolve, reject) => {
    execFile(file, args, { windowsHide: true, ...options }, (error, stdout, stderr) => {
      if (error) {
        error.message += `\n${stderr || stdout}`;
        reject(error);
      } else {
        resolve(stdout);
      }
    });
  });
}

/**
 * Runs a program that starts a background server and then exits (pg_ctl start).
 * Its output is not captured: on Windows the server it starts inherits those
 * handles and keeps them open, so waiting for them to close would never end.
 */
function runAndForget(file, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(file, args, { windowsHide: true, stdio: "ignore" });
    child.once("error", reject);
    child.once("exit", (code) => (code === 0 ? resolve() : reject(new Error(`${path.basename(file)} terminou com código ${code}`))));
  });
}

function waitFor(check, { timeoutMs, label }) {
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const attempt = async () => {
      try {
        if (await check()) return resolve();
      } catch {
        // not up yet
      }
      if (Date.now() - started > timeoutMs) return reject(new Error(`${label} não respondeu a tempo`));
      setTimeout(attempt, 500);
    };
    attempt();
  });
}

function httpOk(url, patienceMs = 10000) {
  return new Promise((resolve) => {
    const request = http.get(url, (response) => {
      response.resume();
      resolve(response.statusCode >= 200 && response.statusCode < 500);
    });
    request.on("error", () => resolve(false));
    request.setTimeout(patienceMs, () => {
      request.destroy();
      resolve(false);
    });
  });
}

function portOpen(port) {
  return new Promise((resolve) => {
    const socket = net.connect(port, "127.0.0.1");
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", () => resolve(false));
  });
}

/**
 * Calls `work` with `folder`, or, when its path has an accent ("C:\\Users\\Márcio\\..."), with a plain path to the
 * same folder that lasts only until `work` ends: initdb writes its files' path, in the PC's own encoding, into a
 * UTF-8 database and stops there, so Kortes never opened for that Windows user.
 */
async function withPlainPath(folder, work) {
  const plain = (text) => /^[\x20-\x7e]+$/.test(text || "");
  if (plain(folder)) return work(folder);
  for (const base of [process.env.ProgramData, process.env.PUBLIC].filter(plain)) {
    let place = "";
    let link = "";
    try {
      place = fs.mkdtempSync(path.join(base, "kortes-"));
      fs.symlinkSync(folder, path.join(place, "files"), "junction"); // needs no administrator
      link = path.join(place, "files");
    } catch {
      if (place) fs.rmdirSync(place);
      continue; // not allowed to write there
    }
    try {
      return await work(link);
    } finally {
      // Only the link: the folder it points at is the installed one.
      try {
        fs.unlinkSync(link);
        fs.rmdirSync(place);
      } catch {
        // an empty folder with a link left behind does no harm
      }
    }
  }
  return work(folder);
}

/** Secrets made once per install and kept in the data folder. */
function loadSecrets(dataDir) {
  const file = path.join(dataDir, "secrets.json");
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    const secrets = {
      postgresPassword: crypto.randomBytes(24).toString("hex"),
      redisPassword: crypto.randomBytes(24).toString("hex"),
      backendAuthSecret: crypto.randomBytes(32).toString("hex"),
      betterAuthSecret: crypto.randomBytes(32).toString("hex"),
      settingsKey: crypto.randomBytes(32).toString("hex"),
    };
    fs.mkdirSync(dataDir, { recursive: true });
    fs.writeFileSync(file, JSON.stringify(secrets, null, 2), { mode: 0o600 });
    return secrets;
  }
}

// How many modules the backend loads until it is ready (backend/src/desktop_boot.py); each opening keeps its own count.
const BOOT_MODULES = 3400;
// Where the opening's bar is when each part starts, from times measured on a PC: the backend is most of the wait.
const AT = { database: 3, queue: 12, backend: 15, answer: 86, frontend: 89, done: 100 };

// A part that stops is started again after these waits; one that keeps stopping (more times than
// this within RESTART_WINDOW_MS) is given up on, and the person is asked to reopen.
const RESTART_WAITS_MS = [1000, 3000, 8000, 20000, 30000];
const RESTART_WINDOW_MS = 10 * 60 * 1000;
// They keep their work in Redis: when it stops they start over with it.
const QUEUE_USERS = ["backend", "worker", "live-worker"];

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

class Services {
  /**
   * @param {object} layout  paths from paths.js
   * @param {(line: string) => void} log
   * @param {(step: {message?: string, at: number, until: number, note?: string}) => void} status
   *   what the splash screen shows
   */
  constructor(layout, log, status) {
    this.layout = layout;
    this.log = log;
    this.status = status;
    this.children = [];
    this.stopping = false;
    this.logs = {};
  }

  logStream(name) {
    fs.mkdirSync(this.layout.logsDir, { recursive: true });
    return (this.logs[name] ??= new LogFile(path.join(this.layout.logsDir, `${name}.log`)));
  }

  /** Starts a part of the app and keeps it running (see revive). */
  spawnService(name, file, args, { env, cwd } = {}, reason = "") {
    const out = this.logStream(name);
    const child = spawn(file, args, {
      cwd,
      // Said once at its start, so the site hears of it (backend desktop.report_restart).
      env: { ...process.env, ...env, ...(reason ? { KORTES_RESTARTED: reason } : {}) },
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let tail = "";
    child.stdout.on("data", (data) => out.write(data));
    child.stderr.on("data", (data) => {
      out.write(data);
      tail = (tail + data).slice(-600);
    });
    let gone = false;
    const over = (code) => {
      if (gone) return;
      gone = true;
      this.log(`${name} saiu (código ${code})`);
      if (!this.stopping) void this.revive(entry, code, tail);
    };
    child.on("exit", over);
    child.on("error", (error) => over(error.message)); // could not even start
    let entry = this.children.find((item) => item.name === name);
    if (!entry) this.children.push((entry = { name, falls: [] }));
    entry.child = child;
    entry.again = (why) => this.spawnService(name, file, args, { env, cwd }, why);
    return child;
  }

  /** A part stopped by itself: start it again, or give up when it keeps stopping. */
  async revive(entry, code, tail = "") {
    const now = Date.now();
    // Taken down on purpose, together with Redis: not a fault of its own.
    const asked = entry.asked;
    entry.asked = "";
    if (!asked) {
      entry.falls = [...entry.falls.filter((at) => now - at < RESTART_WINDOW_MS), now];
      if (entry.falls.length > RESTART_WAITS_MS.length) {
        this.onCrash?.(entry.name, code);
        return;
      }
      await this.endOrphans(entry.child.pid);
    }
    await sleep(asked ? RESTART_WAITS_MS[0] : RESTART_WAITS_MS[entry.falls.length - 1]);
    if (this.stopping) return;
    this.log(`religando ${entry.name}`);
    const why = asked || `${entry.name} parou (código ${code}): ${tail}`;
    entry.again(why.replace(/[\r\n\0]+/g, " ").slice(0, 700));
    if (entry.name !== "redis") return;
    await waitFor(() => portOpen(this.ports.redis), { timeoutMs: 20000, label: "Redis" }).catch(() => {});
    if (this.stopping) return;
    // The queue was only in its memory: the backend puts the unfinished videos back when it starts.
    for (const other of this.children.filter((item) => QUEUE_USERS.includes(item.name))) {
      if (other.child.exitCode !== null) continue;
      other.asked = `Redis parou (código ${code}): ${tail}`;
      await run("taskkill", ["/pid", String(other.child.pid), "/T", "/F"]).catch(() => (other.asked = ""));
    }
  }

  /** What a part left running when it stopped (ffmpeg goes on alone on Windows, writing the same files). */
  async endOrphans(pid) {
    if (!pid || process.platform !== "win32") return;
    const find = `Get-CimInstance Win32_Process -Filter "ParentProcessId=${pid} AND (Name='ffmpeg.exe' OR Name='ffprobe.exe')"`;
    await run("powershell.exe", [
      "-NoProfile", "-NonInteractive", "-Command", `${find} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }`,
    ]).catch((error) => this.log(`Restos de uma parte parada não fecharam: ${error.message}`));
  }

  async start() {
    const { layout } = this;
    for (const dir of [layout.dataDir, layout.mediaDir, layout.modelsDir, layout.logsDir]) {
      fs.mkdirSync(dir, { recursive: true });
    }
    for (const file of ["kortes.log", "postgres.log", "backend/backend.log", "backend/backend-error.log"]) {
      turnFullLog(path.join(layout.logsDir, file));
    }
    const secrets = loadSecrets(layout.dataDir);
    this.ports = {
      postgres: await freePort(),
      redis: await freePort(),
      backend: await freePort(),
      frontend: await steadyPort(),
    };

    const note = this.firstTimeNote();
    this.status({ message: "Preparando o banco de dados…", at: AT.database, until: AT.queue, note });
    await this.startPostgres(secrets);
    this.status({ message: "Preparando a fila de trabalho…", at: AT.queue, until: AT.backend });
    this.startRedis(secrets);
    await waitFor(() => portOpen(this.ports.redis), { timeoutMs: 20000, label: "Redis" });

    const env = this.backendEnv(secrets);
    this.status({ message: "Ligando o Kortes…", at: AT.backend, until: AT.backend + 3 });
    const backend = this.spawnService(
      "backend",
      layout.python,
      ["-m", "src.desktop_boot", "--port", String(this.ports.backend)],
      { env, cwd: layout.backendDir },
    );
    const modules = this.followBoot(backend);
    await waitFor(() => httpOk(`http://127.0.0.1:${this.ports.backend}/health`), {
      timeoutMs: 180000,
      label: "O backend",
    });
    this.status({ message: "Abrindo a tela…", at: AT.frontend, until: AT.done - 1 });
    // After the backend: it applies the database migrations the worker's jobs need.
    this.spawnService(
      "worker",
      layout.python,
      ["-c", "import sys; from arq.cli import cli; sys.argv=['arq','src.workers.tasks.WorkerSettings']; cli()"],
      { env, cwd: layout.backendDir },
    );
    // Lives have their own queue (supoclip_live): without this worker they wait in "Na fila" forever.
    this.spawnService(
      "live-worker",
      layout.python,
      ["-c", "import sys; from arq.cli import cli; sys.argv=['arq','src.workers.live.LiveWorkerSettings']; cli()"],
      { env, cwd: layout.backendDir },
    );

    this.spawnService("frontend", process.execPath, [layout.frontendServer], {
      cwd: path.dirname(layout.frontendServer),
      env: {
        ELECTRON_RUN_AS_NODE: "1",
        NODE_ENV: "production",
        PORT: String(this.ports.frontend),
        HOSTNAME: "127.0.0.1",
        DATABASE_URL: this.databaseUrl(secrets, "postgresql"),
        BACKEND_INTERNAL_URL: `http://127.0.0.1:${this.ports.backend}`,
        BACKEND_AUTH_SECRET: secrets.backendAuthSecret,
        BETTER_AUTH_SECRET: secrets.betterAuthSecret,
        BETTER_AUTH_URL: this.url,
        BETTER_AUTH_TRUSTED_ORIGINS: this.url,
        APP_SETTINGS_ENCRYPTION_KEY: secrets.settingsKey,
      },
    });
    // Goes through the page's server, its session and the backend, all on this PC. Never a route that asks the
    // internet something: /desktop/setup did, and with an account a slow answer kept Kortes from opening (1.0.22).
    await waitFor(() => httpOk(`${this.url}/api/desktop/version`), { timeoutMs: 120000, label: "A interface" });
    this.saveOpening(modules());
    this.status({ message: "Tudo pronto", at: AT.done, until: AT.done });
    return this.url;
  }

  get openingFile() {
    return path.join(this.layout.dataDir, "opening.json");
  }

  /** {version, modules} of the last opening that got to the end ({} when there is none). */
  lastOpening() {
    try {
      return JSON.parse(fs.readFileSync(this.openingFile, "utf8")) || {};
    } catch {
      return {};
    }
  }

  saveOpening(modules) {
    const version = require("electron").app.getVersion();
    try {
      fs.writeFileSync(this.openingFile, JSON.stringify({ version, modules }));
    } catch (error) {
      this.log(`Abertura não registrada: ${error.message}`);
    }
  }

  /** The first opening of an install or of a new version is slower: Windows checks every new file. */
  firstTimeNote() {
    if (this.lastOpening().version === require("electron").app.getVersion()) return "";
    return fs.existsSync(path.join(this.layout.dataDir, ".database-ready"))
      ? "É a primeira vez que esta versão abre, então pode demorar um pouquinho. Nas próximas é mais rápido."
      : "Na primeira vez pode demorar um pouquinho. Nas próximas é mais rápido.";
  }

  /** Moves the bar with what the backend says it has loaded; returns how many modules it had when ready. */
  followBoot(child) {
    const expected = this.lastOpening().modules || BOOT_MODULES;
    let count = 0;
    let rest = "";
    child.stdout.on("data", (data) => {
      if (rest === null) return;
      const lines = (rest + data).split("\n");
      rest = lines.pop();
      for (const line of lines) {
        const found = /^kortes-boot (\d+)( ready)?/.exec(line);
        if (!found) continue;
        count = Number(found[1]);
        const share = found[2] ? 1 : Math.min(1, count / expected);
        const at = AT.backend + (AT.answer - AT.backend) * share;
        this.status({ at, until: Math.min(at + 3, found[2] ? AT.frontend : AT.answer) });
        if (found[2]) rest = null;
        if (rest === null) break;
      }
    });
    return () => count || BOOT_MODULES;
  }

  get url() {
    return `http://127.0.0.1:${this.ports.frontend}`;
  }

  databaseUrl(secrets, scheme) {
    return `${scheme}://kortes:${secrets.postgresPassword}@127.0.0.1:${this.ports.postgres}/kortes`;
  }

  backendEnv(secrets) {
    const { layout } = this;
    return {
      KORTES_EDITION: "desktop",
      KORTES_DATA_DIR: layout.dataDir,
      LOG_DIR: path.join(layout.logsDir, "backend"),
      KORTES_DEVICE_ID: layout.machineId || "",
      KORTES_LICENSE_URL: process.env.KORTES_LICENSE_URL || "https://gemini.kikito.site/v1",
      KORTES_SITE_URL: process.env.KORTES_SITE_URL || "https://kortes.com.br",
      KORTES_APP_VERSION: require("electron").app.getVersion(),
      DATABASE_URL: this.databaseUrl(secrets, "postgresql+asyncpg"),
      REDIS_HOST: "127.0.0.1",
      REDIS_PORT: String(this.ports.redis),
      REDIS_PASSWORD: secrets.redisPassword,
      TEMP_DIR: layout.mediaDir,
      MEDIA_STORAGE: "local",
      CLIP_RENDER_QUEUE: "false",
      SELF_HOST: "true",
      BACKEND_AUTH_SECRET: secrets.backendAuthSecret,
      APP_SETTINGS_ENCRYPTION_KEY: secrets.settingsKey,
      CORS_ORIGINS: this.url,
      // faster-whisper keeps its models under XDG_CACHE_HOME/huggingface (~480 MB for "small").
      XDG_CACHE_HOME: layout.modelsDir,
      HF_HUB_DISABLE_TELEMETRY: "1",
      HF_HUB_DISABLE_SYMLINKS_WARNING: "1",
      WHISPER_ENGINE: "faster",
      WHISPER_MODEL_SIZE: process.env.KORTES_WHISPER_MODEL || "small",
      PYTHONUNBUFFERED: "1",
      // Without it Python reads and writes in the PC's own encoding: an "Á" in the user's name or in a video's
      // title kept the editor from opening, and an emoji in a caption failed the export.
      PYTHONUTF8: "1",
      PYTHONIOENCODING: "utf-8",
      // ffmpeg for the media work; deno for yt-dlp's YouTube JavaScript challenge.
      PATH: [layout.ffmpegDir, layout.denoDir, process.env.PATH].filter(Boolean).join(path.delimiter),
    };
  }

  async startPostgres(secrets) {
    const { layout } = this;
    const bin = (name) => path.join(layout.postgresBin, `${name}.exe`);
    const pgData = layout.postgresDataDir;
    const fresh = !fs.existsSync(path.join(pgData, "PG_VERSION"));
    if (fresh) {
      this.status({ message: "Criando o banco de dados…", at: AT.database, until: AT.queue });
      const pwFile = path.join(layout.dataDir, ".pgpass-init");
      fs.writeFileSync(pwFile, secrets.postgresPassword);
      try {
        await withPlainPath(path.join(layout.postgresBin, "..", "share"), (share) =>
          run(bin("initdb"), [
            "-D", pgData, "-U", "kortes", "--auth=scram-sha-256", `--pwfile=${pwFile}`,
            "--encoding=UTF8", "--locale=C", "-L", share,
          ]),
        );
      } finally {
        fs.rmSync(pwFile, { force: true });
      }
    }
    // pg_ctl starts Postgres detached, so it outlives a Kortes that was killed (the
    // installer closing it to update, a crash): that leftover holds the data folder and
    // the new start fails. Stop ours first ("status" exits 0 only while it runs).
    if (fs.existsSync(path.join(pgData, "postmaster.pid"))) {
      const running = await run(bin("pg_ctl"), ["status", "-D", pgData]).then(() => true, () => false);
      if (running) {
        this.status({ message: "Fechando o banco da sessão anterior…", at: AT.database, until: AT.queue });
        this.log("Postgres da sessão anterior ainda rodando; parando");
        try {
          await run(bin("pg_ctl"), ["stop", "-D", pgData, "-m", "fast", "-w", "-t", "30"]);
        } catch {
          await run(bin("pg_ctl"), ["stop", "-D", pgData, "-m", "immediate", "-w", "-t", "30"]).catch((error) =>
            this.log(`Postgres anterior não parou: ${error.message}`),
          );
        }
      }
    }
    await runAndForget(bin("pg_ctl"), [
      "start", "-w", "-t", "60", "-D", pgData, "-l", path.join(layout.logsDir, "postgres.log"),
      "-o", `-p ${this.ports.postgres} -h 127.0.0.1`,
    ]);
    this.postgresStarted = true;
    // Written only once the schema is in: a first run cut short starts the database over.
    const ready = path.join(layout.dataDir, ".database-ready");
    if (!fs.existsSync(ready)) {
      this.status({ message: "Criando o banco de dados…", at: AT.database, until: AT.queue });
      const env = { ...process.env, PGPASSWORD: secrets.postgresPassword };
      const psql = (args) => run(bin("psql"), ["-h", "127.0.0.1", "-p", String(this.ports.postgres), "-U", "kortes", ...args], { env });
      await psql(["-d", "postgres", "-c", "DROP DATABASE IF EXISTS kortes"]);
      await psql(["-d", "postgres", "-c", "CREATE DATABASE kortes"]);
      // The same schema the Docker image loads (the backend applies migrations on top).
      await psql(["-d", "kortes", "-v", "ON_ERROR_STOP=1", "-f", layout.initSql]);
      fs.writeFileSync(ready, new Date().toISOString());
    }
  }

  startRedis(secrets) {
    const { layout } = this;
    fs.mkdirSync(layout.redisDataDir, { recursive: true });
    this.spawnService("redis", layout.redisServer, [
      "--port", String(this.ports.redis),
      "--bind", "127.0.0.1",
      "--requirepass", secrets.redisPassword,
      "--dir", layout.redisDataDir,
      "--save", "",
      "--appendonly", "no",
    ]);
  }

  async stop() {
    this.stopping = true;
    for (const { name, child } of [...this.children].reverse()) {
      if (child.exitCode !== null) continue;
      if (process.platform === "win32") {
        // The whole tree: a venv's python.exe is a launcher that starts the real
        // Python as its child, which a plain kill would leave running.
        try {
          await run("taskkill", ["/pid", String(child.pid), "/T", "/F"]);
        } catch (error) {
          this.log(`${name} não fechou: ${error.message}`);
        }
      } else {
        child.kill();
      }
    }
    if (this.postgresStarted) {
      try {
        await run(path.join(this.layout.postgresBin, "pg_ctl.exe"), ["stop", "-D", this.layout.postgresDataDir, "-m", "fast", "-w"]);
      } catch (error) {
        this.log(`Postgres não parou: ${error.message}`);
      }
    }
  }
}

module.exports = { Services, freePort, steadyPort, withPlainPath };
