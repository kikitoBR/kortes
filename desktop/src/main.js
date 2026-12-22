// Kortes Desktop: a window around the local Kortes. Starts the services, shows
// the app, checks for updates, and shuts everything down on exit.

const { app, BrowserWindow, dialog, ipcMain, powerSaveBlocker, shell } = require("electron");
const fs = require("node:fs");
const path = require("node:path");

const { layout } = require("./paths");
const { Services } = require("./services");

// Windows: Chromium's "is the window covered?" check sometimes decides the
// window is hidden and stops painting it, so Kortes looked frozen until an
// Alt+Tab forced a repaint. Painting is cheap here; always paint.
app.commandLine.appendSwitch("disable-features", "CalculateNativeWinOcclusion");

let mainWindow = null;
let services = null;
let quitting = false;

const UPDATE_CHECK_HOURS = 4;
const ACTIVITY_CHECK_SECONDS = 30;
// Windows starts Kortes with this flag when "Abrir com o Windows" is on.
const STARTUP_ARG = "--kortes-startup";

function log(line) {
  const paths = services?.layout;
  const message = `[${new Date().toISOString()}] ${line}\n`;
  process.stdout.write(message);
  if (paths) fs.appendFile(path.join(paths.logsDir, "kortes.log"), message, () => {});
}

const ICON = path.join(__dirname, "..", "build", "icon.ico");

// The Kortes scissors drawing themselves and snipping (same mark as the app's loaders).
const SPLASH_LOGO = `<svg viewBox="0 0 200 200" width="112" height="112" role="img" aria-label="Carregando">
  <g class="w">
    <g class="g" stroke="#9D9FA2" stroke-width="16.6" fill="none">
      <circle cx="44.3" cy="61.1" r="25" class="c" />
      <line x1="44.3" y1="86.1" x2="103.5" y2="86.1" class="s" />
      <line x1="150" y1="86.1" x2="180.7" y2="86.1" stroke-linecap="round" class="t" />
    </g>
    <g class="d" stroke="#1D2022" stroke-width="16.6" fill="none">
      <circle cx="77.7" cy="147.3" r="25" class="c" />
      <line x1="60.02" y1="129.62" x2="156.34" y2="33.3" stroke-linecap="round" class="b" />
    </g>
  </g>
</svg>`;

const SPLASH_CSS = `
  .w { transform-origin: 100px 100px; animation: breathe 1.4s ease-in-out infinite; }
  .g, .d { transform-origin: 103.5px 86.1px; }
  .g { animation: cut-g 1.4s cubic-bezier(.45,.05,.55,.95) infinite; }
  .d { animation: cut-d 1.4s cubic-bezier(.45,.05,.55,.95) infinite; }
  .c { stroke-dasharray: 160; animation: tc 1.4s ease-in-out infinite; }
  .s { stroke-dasharray: 65; animation: ts 1.4s ease-in-out infinite; }
  .t { stroke-dasharray: 36; animation: tt 1.4s ease-in-out infinite; }
  .b { stroke-dasharray: 142; animation: tb 1.4s ease-in-out infinite; }
  @keyframes breathe { 0%,100% { transform: scale(.96); opacity: .72 } 35%,72% { transform: scale(1); opacity: 1 } 55% { transform: scale(1.025); opacity: 1 } }
  @keyframes cut-g { 0%,38%,78%,100% { transform: rotate(0) } 56% { transform: rotate(-11deg) } }
  @keyframes cut-d { 0%,38%,78%,100% { transform: rotate(0) } 56% { transform: rotate(11deg) } }
  @keyframes tc { 0% { stroke-dashoffset: 160 } 34%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -160 } }
  @keyframes ts { 0%,8% { stroke-dashoffset: 65 } 36%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -65 } }
  @keyframes tt { 0%,14% { stroke-dashoffset: 36 } 38%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -36 } }
  @keyframes tb { 0%,10% { stroke-dashoffset: 142 } 36%,80% { stroke-dashoffset: 0 } 100% { stroke-dashoffset: -142 } }
  #m { transition: opacity .2s }`;

function showSplash(window, message) {
  const html = `<!doctype html><html lang="pt-BR"><meta charset="utf-8">
    <style>${SPLASH_CSS}</style>
    <body style="margin:0;height:100vh;display:grid;place-items:center;background:#faf8f5;
      font:15px system-ui,sans-serif;color:#1c1917;user-select:none;cursor:default">
      <div style="text-align:center">
        ${SPLASH_LOGO}
        <div style="margin-top:10px;font-size:28px;font-weight:700;letter-spacing:-.02em">Kortes</div>
        <div id="m" style="margin-top:10px;color:#78716c">${message}</div>
      </div></body></html>`;
  window.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`);
}

function setStatus(message) {
  log(message);
  if (!mainWindow) return;
  mainWindow.webContents
    .executeJavaScript(`document.getElementById("m") && (document.getElementById("m").textContent = ${JSON.stringify(message)})`)
    .catch(() => {});
}

// ---------------------------------------------------------------- what is running
/** {lives, videos, watching}: videos/lives being cut and scheduled channels being watched. */
async function activity() {
  const idle = { lives: 0, videos: 0, watching: 0 };
  if (!services?.ports?.backend) return idle;
  try {
    const response = await fetch(`http://127.0.0.1:${services.ports.backend}/desktop/activity`, {
      signal: AbortSignal.timeout(3000),
    });
    return response.ok ? { ...idle, ...(await response.json()) } : idle;
  } catch {
    return idle;
  }
}

/** What the person would interrupt, in words ("" when nothing is being cut). */
function workInProgress({ lives, videos }) {
  return [
    lives ? (lives === 1 ? "uma live" : `${lives} lives`) : "",
    videos ? (videos === 1 ? "um vídeo" : `${videos} vídeos`) : "",
  ].filter(Boolean).join(" e ");
}

let blocker = null;

/** The PC does not go to sleep by itself while something is cut or a channel is watched
 * (the screen may still turn off). */
async function keepAwake() {
  const now = await activity();
  const needed = now.lives + now.videos + now.watching > 0;
  if (needed && blocker === null) {
    blocker = powerSaveBlocker.start("prevent-app-suspension");
    log("o computador não vai dormir enquanto o Kortes trabalha");
  } else if (!needed && blocker !== null) {
    powerSaveBlocker.stop(blocker);
    blocker = null;
    log("o computador pode dormir de novo");
  }
}

/** Closing the window ends everything: say so when something would be interrupted. */
function confirmClose(window) {
  let asking = false;
  window.on("close", (event) => {
    if (quitting || !services) return;
    event.preventDefault();
    if (asking) return;
    asking = true;
    void (async () => {
      const now = await activity();
      const work = workInProgress(now);
      let response = 1;
      if (work || now.watching) {
        ({ response } = await dialog.showMessageBox(window, {
          type: "question",
          buttons: ["Minimizar e continuar", "Fechar o Kortes", "Cancelar"],
          defaultId: 0,
          cancelId: 2,
          title: "Fechar o Kortes?",
          message: work
            ? `O Kortes está cortando ${work}. Fechar agora interrompe o trabalho.`
            : "Com o Kortes fechado, as lives agendadas não são cortadas.",
          detail: work
            ? "Ele continua de onde parou quando você abrir de novo, mas o que acontecer na live enquanto estiver fechado se perde."
            : "Minimizado, ele continua conferindo os seus canais.",
        }));
      }
      asking = false;
      if (response === 0) window.minimize();
      if (response === 1) app.quit();
    })();
  });
  // Windows is shutting down or signing out: never hold it with a question.
  window.on("query-session-end", () => { quitting = true; });
}

function setupUpdates() {
  if (!app.isPackaged) return;
  let autoUpdater;
  try {
    ({ autoUpdater } = require("electron-updater"));
  } catch (error) {
    log(`Atualizações indisponíveis: ${error.message}`);
    return;
  }
  autoUpdater.logger = { info: log, warn: log, error: log, debug: () => {} };
  // Downloads in the background; installs when the person closes Kortes, or now if they choose.
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.on("update-downloaded", async (info) => {
    const work = workInProgress(await activity());
    const { response } = await dialog.showMessageBox(mainWindow, {
      type: "info",
      buttons: ["Reiniciar agora", work ? "Quando eu fechar" : "Depois"],
      defaultId: work ? 1 : 0,
      cancelId: 1,
      title: "Atualização pronta",
      message: `O Kortes ${info.version} está pronto para instalar.`,
      detail: work
        ? `O Kortes está cortando ${work}. Reiniciar agora interrompe o trabalho, que continua quando ele abrir de novo. Se preferir, a atualização entra sozinha quando você fechar o Kortes.`
        : "Seus vídeos, clipes e a licença continuam como estão. Se escolher Depois, a atualização entra quando você fechar o Kortes.",
    });
    if (response === 0) {
      quitting = true;
      await services?.stop();
      autoUpdater.quitAndInstall();
    }
  });
  const check = () => autoUpdater.checkForUpdates().catch((error) => log(`Falha ao procurar atualização: ${error.message}`));
  check();
  setInterval(check, UPDATE_CHECK_HOURS * 3600 * 1000);
}

async function start() {
  const paths = layout(app);
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 880,
    minWidth: 1024,
    minHeight: 680,
    title: "Kortes",
    icon: ICON,
    backgroundColor: "#faf8f5",
    autoHideMenuBar: true,
    // Keep timers and progress updates at full speed when the window is behind others.
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
      backgroundThrottling: false,
      // window.kortesDesktop: pick and open the cuts' folder (src/preload.js).
      preload: path.join(__dirname, "preload.js"),
    },
  });
  // If the page ever hangs or dies, say so in kortes.log; a dead page reloads itself.
  mainWindow.webContents.on("unresponsive", () => log("a página parou de responder"));
  mainWindow.webContents.on("responsive", () => log("a página voltou a responder"));
  mainWindow.webContents.on("render-process-gone", (_event, details) => {
    log(`a página caiu (${details.reason}); recarregando`);
    if (!quitting && mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.reload();
  });
  confirmClose(mainWindow);
  // Opened with Windows ("Lives agendadas"): start minimized in the taskbar.
  if (process.argv.includes(STARTUP_ARG)) mainWindow.minimize();
  showSplash(mainWindow, "Abrindo o Kortes…");

  // Links to other sites (AssemblyAI sign-up, help) open in the person's browser.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (!url.startsWith("http://127.0.0.1:")) shell.openExternal(url);
    return { action: "deny" };
  });

  if (paths.missing.length) {
    await dialog.showMessageBox(mainWindow, {
      type: "error",
      title: "Instalação incompleta",
      message: "Faltam arquivos do Kortes. Reinstale o programa.",
      detail: paths.missing.join(", "),
    });
    app.quit();
    return;
  }

  services = new Services(paths, log, setStatus);
  services.onCrash = (name, code) => {
    if (quitting) return;
    dialog.showMessageBox(mainWindow, {
      type: "error",
      title: "O Kortes parou",
      message: `Uma parte do Kortes (${name}) parou de funcionar. Feche e abra o programa de novo.`,
      detail: `Os detalhes estão em ${paths.logsDir}`,
    });
  };

  try {
    const url = await services.start();
    await mainWindow.loadURL(url);
  } catch (error) {
    log(`Falha ao iniciar: ${error.stack || error.message}`);
    await dialog.showMessageBox(mainWindow, {
      type: "error",
      title: "Não foi possível abrir o Kortes",
      message: error.message,
      detail: `Os detalhes estão em ${paths.logsDir}`,
    });
    quitting = true;
    await services.stop();
    app.quit();
    return;
  }
  void keepAwake();
  setInterval(() => void keepAwake(), ACTIVITY_CHECK_SECONDS * 1000);
  setupUpdates();
}

// Groups the window under the Kortes icon in the taskbar (not Electron's).
app.setAppUserModelId("site.kikito.kortes");

// One Kortes at a time: a second launch brings the open window forward.
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
  app.whenReady().then(start);
  app.on("window-all-closed", () => app.quit());
  app.on("before-quit", (event) => {
    if (quitting || !services) return;
    event.preventDefault();
    quitting = true;
    services.stop().finally(() => app.quit());
  });
}

// Configurações → "Pasta dos cortes": the page asks, Windows answers.
ipcMain.handle("kortes:pick-folder", async (event, current) => {
  const owner = BrowserWindow.fromWebContents(event.sender) || undefined;
  const result = await dialog.showOpenDialog(owner, {
    title: "Pasta onde salvar os cortes",
    defaultPath: current || app.getPath("videos"),
    properties: ["openDirectory", "createDirectory"],
  });
  return result.canceled || !result.filePaths.length ? null : result.filePaths[0];
});

ipcMain.handle("kortes:open-folder", async (_event, folder) => {
  if (!folder || !path.isAbsolute(folder)) return "Pasta inválida.";
  try {
    if (!fs.statSync(folder).isDirectory()) return "Não é uma pasta.";
  } catch {
    return "A pasta não existe mais.";
  }
  // shell.openPath answers "" when it opened, or the reason it did not.
  return shell.openPath(folder);
});

// "Lives agendadas" → "Abrir o Kortes junto com o Windows" (minimized, so the saved
// channels keep being watched after the PC restarts).
ipcMain.handle("kortes:get-open-at-login", () => {
  if (!app.isPackaged) return null;
  return app.getLoginItemSettings({ args: [STARTUP_ARG] }).openAtLogin;
});

ipcMain.handle("kortes:set-open-at-login", (_event, enabled) => {
  if (!app.isPackaged) return null;
  app.setLoginItemSettings({ openAtLogin: Boolean(enabled), args: [STARTUP_ARG] });
  return app.getLoginItemSettings({ args: [STARTUP_ARG] }).openAtLogin;
});
