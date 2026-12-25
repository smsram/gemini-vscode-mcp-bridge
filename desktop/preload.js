const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("bridge", {
  getState: () => ipcRenderer.invoke("state:get"),
  saveEnv: (env) => ipcRenderer.invoke("env:save", env),
  startProxy: () => ipcRenderer.invoke("proxy:start"),
  stopProxy: () => ipcRenderer.invoke("proxy:stop"),
  restartProxy: () => ipcRenderer.invoke("proxy:restart"),
  enableFunnel: () => ipcRenderer.invoke("funnel:enable"),
  disableFunnel: () => ipcRenderer.invoke("funnel:disable"),
  runSetup: () => ipcRenderer.invoke("setup:run"),
  openVSCode: () => ipcRenderer.invoke("vscode:open"),
  openGemini: () => ipcRenderer.invoke("gemini:open"),
  openFolder: () => ipcRenderer.invoke("folder:open"),
  copyText: (text) => ipcRenderer.invoke("clipboard:write", text),
  clearLogs: () => ipcRenderer.invoke("logs:clear"),
  onLog: (cb) => {
    const handler = (_event, entry) => cb(entry);
    ipcRenderer.on("log:line", handler);
    return () => ipcRenderer.removeListener("log:line", handler);
  },
});
