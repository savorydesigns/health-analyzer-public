"use strict";
const { app, BrowserWindow, ipcMain, dialog, shell } = require("electron");
const path = require("path");
const { spawn } = require("child_process");

const PROJECT_ROOT = path.join(__dirname, "..");
const PYTHON = process.env.HEALTH_PYTHON || "python";

let win = null;
let py = null;
const pending = new Map();
let nextId = 1;
let buf = "";

function startBackend() {
  py = spawn(PYTHON, ["backend.py"], { cwd: PROJECT_ROOT, windowsHide: true });
  py.stdout.on("data", (chunk) => {
    buf += chunk.toString();
    let idx;
    while ((idx = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, idx);
      buf = buf.slice(idx + 1);
      if (!line.trim()) continue;
      let msg;
      try {
        msg = JSON.parse(line);
      } catch {
        continue; // non-JSON stray line; ignore
      }
      const p = pending.get(msg.id);
      if (!p) continue;
      pending.delete(msg.id);
      msg.ok ? p.resolve(msg.result) : p.reject(new Error(msg.error || "backend error"));
    }
  });
  py.stderr.on("data", (d) => console.error("[backend]", d.toString().trim()));
  py.on("exit", (code) => {
    for (const p of pending.values()) p.reject(new Error(`backend exited (code ${code})`));
    pending.clear();
  });
  py.on("error", (err) => {
    // e.g. python not found
    if (win) win.webContents.send("backend-error", String(err));
  });
}

function call(cmd, args) {
  return new Promise((resolve, reject) => {
    if (!py || py.killed) return reject(new Error("backend not running"));
    const id = nextId++;
    pending.set(id, { resolve, reject });
    py.stdin.write(JSON.stringify({ id, cmd, args }) + "\n");
  });
}

function createWindow() {
  win = new BrowserWindow({
    width: 1120,
    height: 840,
    minWidth: 920,
    minHeight: 700,
    backgroundColor: "#FAFAFA",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  win.setMenuBarVisibility(false);
  win.loadFile(path.join(__dirname, "renderer", "index.html"));
}

ipcMain.handle("load", (_e, filePath) => call("load", { path: filePath }));
ipcMain.handle("analyze", (_e, args) => call("analyze", args));
ipcMain.handle("chooseFile", async () => {
  const r = await dialog.showOpenDialog(win, {
    properties: ["openFile"],
    filters: [
      { name: "Medical records", extensions: ["pdf", "xml", "json"] },
      { name: "All files", extensions: ["*"] },
    ],
  });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle("openReport", (_e, p) => shell.openPath(p));

app.whenReady().then(() => {
  startBackend();
  createWindow();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (py) py.kill();
  app.quit();
});
