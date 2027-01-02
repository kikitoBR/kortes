// Kortes Desktop: a window around the local Kortes. Starts the services, shows
// the app, checks for updates, and shuts everything down on exit.

const { app, BrowserWindow, dialog, ipcMain, powerSaveBlocker, shell } = require("electron");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { layout } = require("./paths");
const { Services } = require("./services");
const { splashHtml } = require("./splash");

// Windows: Chromium's "is the window covered?" check sometimes decides the
// window is hidden and stops painting it, so Kortes looked frozen until an
// Alt+Tab forced a repaint. Painting is cheap here; always paint.
app.commandLine.appendSwitch("disable-features", "CalculateNativeWinOcclusion");

// The shortcut starts Kortes inside its own install folder. Whatever Kortes opens (a browser
// at a link) would inherit it and hold that folder after Kortes closed, in the way of an update.
if (app.isPackaged) {
  try {
    process.chdir(os.homedir());
  } catch {
    // Stays where it is.
  }
}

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

function showSplash(window, message) {
  window.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(splashHtml(message))}`);
}

/** One step of the opening: {message, at, until, note} (percentages; see splash.js). */
function setStatus(step) {
  if (step.message) log(step.message);
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.webContents
    .executeJavaScript(`window.kortesStep && window.kortesStep(${JSON.stringify(step)})`)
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
  // Only when starting that part again by itself did not work (services.js, revive).
  services.onCrash = async (name) => {
    if (quitting) return;
    const { response } = await dialog.showMessageBox(mainWindow, {
      type: "error",
      buttons: ["Reabrir o Kortes", "Agora não"],
      defaultId: 0,
      cancelId: 1,
      title: "O Kortes parou",
      message: `Uma parte do Kortes (${name}) parou várias vezes. Reabrir costuma resolver, e os vídeos em andamento continuam de onde pararam.`,
      detail: `Os detalhes estão em ${paths.logsDir}`,
    });
    if (response !== 0 || quitting) return;
    quitting = true;
    await services.stop();
    app.relaunch();
    app.quit();
  };

  try {
    const url = await services.start();
    await mainWindow.loadURL(url);
  } catch (error) {
    log(`Falha ao iniciar: ${error.stack || error.message}`);
    // A version that does not open must still be able to receive the one that fixes it.
    setupUpdates();
    const { response } = await dialog.showMessageBox(mainWindow, {
      type: "error",
      buttons: ["Tentar de novo", "Fechar"],
      defaultId: 0,
      cancelId: 1,
      title: "Não foi possível abrir o Kortes",
      message: error.message,
      detail: `Os detalhes estão em ${paths.logsDir}`,
    });
    quitting = true;
    await services.stop();
    if (response === 0) app.relaunch();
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
