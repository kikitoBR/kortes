// The page's only door to Windows: pick the cuts' folder, open it in Explorer, and
// open Kortes with Windows ("Lives agendadas").
// Nothing else of Node or Electron reaches the page (sandboxed, context-isolated).
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("kortesDesktop", {
  pickFolder: (current) => ipcRenderer.invoke("kortes:pick-folder", typeof current === "string" ? current : ""),
  openFolder: (folder) => ipcRenderer.invoke("kortes:open-folder", typeof folder === "string" ? folder : ""),
  getOpenAtLogin: () => ipcRenderer.invoke("kortes:get-open-at-login"),
  setOpenAtLogin: (enabled) => ipcRenderer.invoke("kortes:set-open-at-login", enabled === true),
});
