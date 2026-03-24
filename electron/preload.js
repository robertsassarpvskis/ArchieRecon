const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("electronAPI", {
  // File pickers
  openFile: () => ipcRenderer.invoke("dialog:openFile"),
  saveFile: (defaultName) => ipcRenderer.invoke("dialog:saveFile", defaultName),
  writeFile: (filePath, content) => ipcRenderer.invoke("file:write", filePath, content),

  // Python runner
  runPython: (opts) => ipcRenderer.invoke("python:run", opts),

  // Streaming log lines from Python stdout/stderr
  onLog: (callback) => {
    ipcRenderer.on("python:log", (_, data) => callback(data));
    return () => ipcRenderer.removeAllListeners("python:log");
  },
});
