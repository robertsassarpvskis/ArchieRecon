const { app, BrowserWindow, ipcMain, dialog } = require("electron");
const path = require("path");
const { spawn } = require("child_process");
const fs = require("fs");

// ── Detect Dev Mode ──────────────────────────────────────────────────────
const isDev = !app.isPackaged;

// ── Fix macOS app name ───────────────────────────────────────────────────
if (process.platform === "darwin") {
  app.setName("Archie Reconciler");
}

// ── Resolve Python interpreter ───────────────────────────────────────────
function getPythonPath() {
  if (!isDev) {
    // Production paths
    const macBinary = path.join(process.resourcesPath, "backend", "reconcile");
    if (fs.existsSync(macBinary)) return macBinary;

    const bundled = path.join(process.resourcesPath, "python", "python");
    if (fs.existsSync(bundled)) return bundled;
  }
  return process.platform === "win32" ? "python" : "python3";
}

// ── Resolve backend script path ──────────────────────────────────────────
function getScriptPath() {
  if (isDev) {
    return path.join(__dirname, "..", "backend", "reconcile.py");
  }
  return path.join(process.resourcesPath, "backend", "reconcile.py");
}

// ── Create Electron Window ───────────────────────────────────────────────
function createWindow() {
  const win = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    backgroundColor: "#0f0f0f",
    titleBarStyle: process.platform === "darwin" ? "hiddenInset" : "default",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
    show: false,
  });

  // ── Load URL depending on dev/production ───────────────────────────────
const startUrl = isDev
  ? process.env.ELECTRON_START_URL
  : `file://${path.join(process.resourcesPath, "app.asar", "frontend", "build", "index.html")}`;
  win.loadURL(startUrl);

  win.once("ready-to-show", () => win.show());

  if (isDev) {
    win.webContents.openDevTools();
  }
}

// ── IPC: File picker ─────────────────────────────────────────────────────
ipcMain.handle("dialog:openFile", async () => {
  const result = await dialog.showOpenDialog({
    filters: [{ name: "CSV Files", extensions: ["csv"] }],
    properties: ["openFile"],
  });
  return result.canceled ? null : result.filePaths[0];
});

// ── IPC: Save results ────────────────────────────────────────────────────
ipcMain.handle("dialog:saveFile", async (_, defaultName) => {
  const result = await dialog.showSaveDialog({
    defaultPath: defaultName || "invoice_match_results.json",
    filters: [{ name: "JSON Files", extensions: ["json"] }],
  });
  return result.canceled ? null : result.filePath;
});

ipcMain.handle("file:write", async (_, filePath, content) => {
  try {
    fs.writeFileSync(filePath, content, "utf8");
    return { ok: true };
  } catch (err) {
    return { ok: false, error: err.message };
  }
});

// ── IPC: Run Python script ───────────────────────────────────────────────
ipcMain.handle("python:run", async (event, { csvFile, dryRun, env }) => {
  return new Promise((resolve) => {
    const pythonPath = getPythonPath();
    const scriptPath = getScriptPath();

    const isBinary = !isDev && !pythonPath.includes("python");
    const args = isBinary ? [] : [scriptPath];
    if (dryRun) args.push("--dry-run");

    const childEnv = { ...process.env, ...(env || {}), CSV_FILE: csvFile, PYTHONUNBUFFERED: "1" };

    const jsonPath = path.join(path.dirname(csvFile), "invoice_match_results.json");
    try { fs.unlinkSync(jsonPath); } catch (_) {}

    const stdoutChunks = [];
    const stderrChunks = [];

    const child = spawn(pythonPath, args, {
      env: childEnv,
      cwd: path.dirname(csvFile),
    });

    child.stdout.on("data", (chunk) => {
      const text = chunk.toString();
      stdoutChunks.push(text);
      event.sender.send("python:log", { type: "stdout", text });
    });

    child.stderr.on("data", (chunk) => {
      const text = chunk.toString();
      stderrChunks.push(text);
      event.sender.send("python:log", { type: "stderr", text });
    });

    child.on("close", (code) => {
      const stdout = stdoutChunks.join("");
      const stderr = stderrChunks.join("");

      let results = null;
      if (fs.existsSync(jsonPath)) {
        try {
          results = JSON.parse(fs.readFileSync(jsonPath, "utf8"));
        } catch (_) {}
      }

      if (!results) {
        try {
          results = JSON.parse(stdout);
        } catch (_) {}
      }

      resolve({ exitCode: code, stdout, stderr, results, resultsPath: fs.existsSync(jsonPath) ? jsonPath : null });
    });

    child.on("error", (err) => {
      resolve({ exitCode: -1, stdout: "", stderr: err.message, results: null, resultsPath: null });
    });
  });
});

// ── App lifecycle ────────────────────────────────────────────────────────
app.whenReady().then(() => {
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});