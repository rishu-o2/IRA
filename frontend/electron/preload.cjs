const { contextBridge, ipcRenderer } = require("electron");
const fs = require("node:fs");
const path = require("node:path");

// The local IRA backend creates this key on first start and requires it on every
// request, so web pages cannot drive the assistant. Read it lazily: the backend
// may start after this window.
const agentKeyFile = process.env.IRA_AGENT_KEY_FILE
  || path.join(process.env.APPDATA || path.join(require("node:os").homedir(), ".config"), "IRA", "agent.key");
let agentKey = "";
function readAgentKey() {
  if (!agentKey) {
    try { agentKey = fs.readFileSync(agentKeyFile, "utf8").trim(); } catch { agentKey = ""; }
  }
  return agentKey;
}

contextBridge.exposeInMainWorld("iraDesktop", {
  platform: process.platform,
  nativeSpeechSupported: () => ipcRenderer.invoke("ira:native-speech-supported"),
  onSpeechEvent: (callback) => {
    const listener = (_event, speechEvent) => callback(speechEvent);
    ipcRenderer.on("ira:speech-event", listener);
    return () => ipcRenderer.removeListener("ira:speech-event", listener);
  },
  onPushToTalk: (callback) => {
    const listener = () => callback();
    ipcRenderer.on("ira:push-to-talk", listener);
    return () => ipcRenderer.removeListener("ira:push-to-talk", listener);
  },
  showWindow: () => ipcRenderer.invoke("ira:show-window"),
  agentKey: () => readAgentKey()
});
