"use strict";
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("api", {
  load: (filePath) => ipcRenderer.invoke("load", filePath),
  analyze: (args) => ipcRenderer.invoke("analyze", args),
  chooseFile: () => ipcRenderer.invoke("chooseFile"),
  openReport: (p) => ipcRenderer.invoke("openReport", p),
  onBackendError: (cb) => ipcRenderer.on("backend-error", (_e, msg) => cb(msg)),
});
