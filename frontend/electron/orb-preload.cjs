const { contextBridge, ipcRenderer } = require("electron");

// The orb runs sandboxed, so it can't read files: the main process hands it the backend key
// (the same key the main window uses to read IRA's state).
let agentKey = "";

contextBridge.exposeInMainWorld("iraOrb", {
  agentKey: () => agentKey,
  loadKey: async () => { agentKey = (await ipcRenderer.invoke("orb:agent-key")) || ""; return agentKey; },
  open: () => ipcRenderer.send("orb:open"),
  menu: () => ipcRenderer.send("orb:menu"),
  dragStart: (x, y) => ipcRenderer.send("orb:drag-start", x, y),
  dragTo: (x, y) => ipcRenderer.send("orb:drag-to", x, y),
  dragEnd: () => ipcRenderer.send("orb:drag-end")
});
