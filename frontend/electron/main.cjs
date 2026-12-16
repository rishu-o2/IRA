const { app, BrowserWindow, ipcMain, session, globalShortcut, Menu, screen } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const readline = require("node:readline");

app.commandLine.appendSwitch("enable-experimental-web-platform-features");
app.commandLine.appendSwitch("enable-features", "WebSpeechAPI");
app.commandLine.appendSwitch("disable-gpu-shader-disk-cache");
app.commandLine.appendSwitch("disable-gpu-program-cache");

const shouldLoadFile = app.isPackaged || process.argv.includes("--load-file") || process.env.IRA_LOAD_FILE === "1";
const startMinimized = process.argv.includes("--start-minimized") || process.env.IRA_START_MINIMIZED === "1";
let mainWindow = null;

// Get the local dev server URL
const getDevServerURL = () => {
  const devUrl = process.env.VITE_DEV_SERVER_URL;
  if (devUrl && devUrl.trim()) return devUrl.trim();
  
  // Always use localhost for dev - it's accessible from the same machine
  return "http://localhost:5173";
};

const devServerURL = getDevServerURL();
let backendProcess = null;
let speechProcess = null;
let speechRestartTimer = null;

const allowMediaPermission = (permission) => {
  return ["camera", "microphone", "media", "videoCapture", "audioCapture"].includes(permission);
};

function setupPermissions() {
  const checker = (webContents, permission) => {
    if (allowMediaPermission(permission)) {
      console.log(`[IRA] Granting permission: ${permission}`);
      return true;
    }
    return false;
  };

  const requester = (webContents, permission, callback) => {
    if (allowMediaPermission(permission)) {
      console.log(`[IRA] Auto-granting requested permission: ${permission}`);
      callback(true);
      return;
    }
    callback(false);
  };

  session.defaultSession.setPermissionCheckHandler(checker);
  session.defaultSession.setPermissionRequestHandler(requester);
}

function checkBackend() {
  return new Promise((resolve) => {
    const request = http.get("http://127.0.0.1:8766/health", (response) => {
      response.resume();
      resolve(response.statusCode === 200);
    });

    request.on("error", () => resolve(false));
    request.setTimeout(800, () => {
      request.destroy();
      resolve(false);
    });
  });
}

function findPythonExecutable() {
  const candidates = [
    process.env.IRA_PYTHON,
    process.env.PYTHON,
    // The repo's own environment has the speech packages (faster-whisper, sounddevice, edge-tts).
    path.resolve(__dirname, "..", "..", ".venv", "Scripts", "python.exe"),
    path.join(process.env.LOCALAPPDATA || "", "Python", "pythoncore-3.14-64", "python.exe"),
    "py",
    "python"
  ].filter(Boolean);

  return candidates.find((candidate) => candidate === "py" || candidate === "python" || fs.existsSync(candidate));
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function installWindowsStartupShortcut() {
  if (process.platform !== "win32") {
    return;
  }

  try {
    const startupDir = path.join(app.getPath("appData"), "Microsoft", "Windows", "Start Menu", "Programs", "Startup");
    const frontendDir = path.resolve(__dirname, "..");
    // The node.exe that npm ran this app with (npm sets npm_node_execpath). Node is not always in
    // Program Files, and a wrong path here meant IRA silently never started at login.
    const nodeExe = process.env.npm_node_execpath;
    const startupFile = path.join(startupDir, "IRA.cmd");
    let command = "";

    if (app.isPackaged) {
      const exePath = process.execPath;
      command = [
        "@echo off",
        `start "" /min "${exePath}"`,
        ""
      ].join("\r\n");
    } else {
      command = [
        "@echo off",
        `cd /d "${frontendDir}"`,
        nodeExe && fs.existsSync(nodeExe)
          ? `start "" /min "${nodeExe}" scripts\\desktop-start.js --start-minimized`
          : `start "" /min cmd /c npm run desktop -- --start-minimized`,
        ""
      ].join("\r\n");
    }

    fs.mkdirSync(startupDir, { recursive: true });
    fs.writeFileSync(startupFile, command, "utf-8");
    console.log(`[IRA] Installed startup shortcut: ${startupFile}`);
  } catch (error) {
    console.warn("[IRA] Failed to install startup shortcut:", error);
  }
}

async function startBackend() {
  if (await checkBackend()) {
    console.log("[IRA] Reusing existing backend on port 8766.");
    return true;
  }

  const python = findPythonExecutable();
  if (!python) {
    console.warn("[IRA] Could not find Python to start the backend.");
    return false;
  }

  const backendDir = path.resolve(__dirname, "..", "..", "backend");
  const args = python === "py" ? ["-3", "-m", "ira.server"] : ["-m", "ira.server"];

  backendProcess = spawn(python, args, {
    cwd: backendDir,
    windowsHide: true,
    stdio: "ignore"
  });

  backendProcess.on("exit", (code) => {
    console.log(`[IRA] Backend process exited with code ${code}.`);
    backendProcess = null;
  });

  backendProcess.on("error", (error) => {
    console.warn("[IRA] Backend failed to start:", error.message);
    backendProcess = null;
  });

  for (let attempt = 0; attempt < 24; attempt += 1) {
    if (await checkBackend()) {
      return true;
    }
    await delay(500);
  }

  console.warn("[IRA] Backend did not become ready on port 8766.");
  return false;
}

function sendSpeechEvent(event) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("ira:speech-event", event);
  }
}

function startNativeSpeech() {
  if (process.platform !== "win32" || speechProcess) {
    return;
  }

  const scriptPath = path.resolve(__dirname, "..", "scripts", "windows-speech-listener.ps1");
  const powershell = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");

  speechProcess = spawn(
    powershell,
    ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", scriptPath],
    {
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"]
    }
  );

  sendSpeechEvent({ type: "status", status: "NATIVE VOICE STARTING" });

  const speechLines = readline.createInterface({ input: speechProcess.stdout });
  speechLines.on("line", (line) => {
    try {
      sendSpeechEvent(JSON.parse(line));
    } catch {
      sendSpeechEvent({ type: "status", status: line.trim() || "NATIVE LISTENING" });
    }
  });

  speechProcess.stderr.on("data", (chunk) => {
    const message = chunk.toString().trim();
    if (message) {
      sendSpeechEvent({ type: "error", error: message });
    }
  });

  speechProcess.on("error", (error) => {
    sendSpeechEvent({ type: "error", error: error.message });
    speechProcess = null;
  });

  speechProcess.on("exit", () => {
    speechProcess = null;
    sendSpeechEvent({ type: "status", status: "NATIVE VOICE RESTARTING" });

    if (!app.isQuitting) {
      speechRestartTimer = setTimeout(startNativeSpeech, 2000);
    }
  });
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1120,
    height: 760,
    minWidth: 880,
    minHeight: 620,
    show: !startMinimized,
    title: "IRA",
    backgroundColor: "#050b12",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      enableRemoteModule: false,
      sandbox: false
    }
  });

  mainWindow.on("close", (event) => {
    if (!app.isQuitting) {
      event.preventDefault();
      mainWindow.hide();
    }
  });

  if (shouldLoadFile) {
    mainWindow.loadFile(path.join(__dirname, "../dist/index.html"));
  } else {
    mainWindow.loadURL(devServerURL);
  }

  mainWindow.once("ready-to-show", () => {
    if (startMinimized) {
      mainWindow.hide();
      return;
    }

    mainWindow.show();
    mainWindow.focus();
  });
}

// -- floating orb ------------------------------------------------------------------------
// A small always-on-top circle showing what IRA is doing (adapted from OpenUltron's desktop
// widget, Apache 2.0). Click: open IRA. Drag: move it (the spot is remembered). Right-click: menu.
// IRA_ORB=0 turns it off.
const ORB_SIZE = 96;
let orbWindow = null;
let orbDrag = null;
const orbSettingsFile = () => path.join(app.getPath("userData"), "orb.json");

function readOrbSettings() {
  try { return JSON.parse(fs.readFileSync(orbSettingsFile(), "utf8")); } catch { return {}; }
}

function saveOrbSettings(change) {
  try { fs.writeFileSync(orbSettingsFile(), JSON.stringify({ ...readOrbSettings(), ...change })); } catch {}
}

function orbStartPosition() {
  const saved = readOrbSettings();
  const onScreen = screen.getAllDisplays().some(({ workArea: a }) =>
    saved.x >= a.x && saved.y >= a.y && saved.x + ORB_SIZE <= a.x + a.width && saved.y + ORB_SIZE <= a.y + a.height);
  if (onScreen) return { x: saved.x, y: saved.y };
  const area = screen.getPrimaryDisplay().workArea;  // bottom right, above the taskbar
  return { x: area.x + area.width - ORB_SIZE - 24, y: area.y + area.height - ORB_SIZE - 24 };
}

function createOrbWindow() {
  if (process.env.IRA_ORB === "0" || orbWindow) return;
  const { x, y } = orbStartPosition();
  orbWindow = new BrowserWindow({
    x, y, width: ORB_SIZE, height: ORB_SIZE, frame: false, transparent: true, resizable: false,
    alwaysOnTop: true, skipTaskbar: true, focusable: false, hasShadow: false, show: false,
    backgroundColor: "#00000000", title: "IRA orb",
    webPreferences: { preload: path.join(__dirname, "orb-preload.cjs"), contextIsolation: true, nodeIntegration: false }
  });
  orbWindow.setAlwaysOnTop(true, "floating");
  orbWindow.loadFile(path.join(__dirname, "orb.html"));
  orbWindow.once("ready-to-show", () => orbWindow && orbWindow.showInactive());
  orbWindow.on("closed", () => { orbWindow = null; });
}

function readAgentKey() {
  const file = process.env.IRA_AGENT_KEY_FILE || path.join(process.env.APPDATA || "", "IRA", "agent.key");
  try { return fs.readFileSync(file, "utf8").trim(); } catch { return ""; }
}

function backendRequest(method, route, body) {
  return new Promise((resolve) => {
    const key = readAgentKey();
    const data = body ? JSON.stringify(body) : "";
    const request = http.request({ host: "127.0.0.1", port: 8766, path: route, method, timeout: 3000,
      headers: { "X-IRA-Agent-Key": key, "Content-Type": "application/json", "Content-Length": Buffer.byteLength(data) } },
    (response) => {
      let text = "";
      response.on("data", (chunk) => { text += chunk; });
      response.on("end", () => { try { resolve(JSON.parse(text)); } catch { resolve(null); } });
    });
    request.on("error", () => resolve(null));
    request.on("timeout", () => { request.destroy(); resolve(null); });
    request.end(data);
  });
}

function setupOrbEvents() {
  ipcMain.on("orb:open", () => showMainWindow());
  // Only the orb window may ask for the key.
  ipcMain.handle("orb:agent-key", (event) => (orbWindow && event.sender === orbWindow.webContents ? readAgentKey() : ""));
  ipcMain.on("orb:drag-start", (_event, x, y) => {
    if (!orbWindow) return;
    const [wx, wy] = orbWindow.getPosition();
    orbDrag = { dx: x - wx, dy: y - wy };
  });
  ipcMain.on("orb:drag-to", (_event, x, y) => {
    if (orbWindow && orbDrag) orbWindow.setBounds({ x: Math.round(x - orbDrag.dx), y: Math.round(y - orbDrag.dy), width: ORB_SIZE, height: ORB_SIZE });
  });
  ipcMain.on("orb:drag-end", () => {
    orbDrag = null;
    if (!orbWindow) return;
    const [x, y] = orbWindow.getPosition();
    saveOrbSettings({ x, y });
  });
  ipcMain.on("orb:menu", async () => {
    if (!orbWindow) return;
    const voice = await backendRequest("GET", "/voice");
    const voiceOn = voice && voice.state && voice.state !== "off";
    const listening = voice && voice.listening !== false;
    Menu.buildFromTemplate([
      { label: "Open IRA", click: () => showMainWindow() },
      { label: "Listen now (push to talk)", enabled: Boolean(voiceOn), click: () => backendRequest("POST", "/voice/wake", {}) },
      { label: listening ? "Mute mic" : "Unmute mic", enabled: Boolean(voiceOn),
        click: () => backendRequest("POST", "/voice/listening", { on: !listening }) },
      { type: "separator" },
      { label: "Hide orb until IRA restarts", click: () => orbWindow && orbWindow.close() },
      { label: "Quit IRA", click: () => { app.isQuitting = true; app.quit(); } }
    ]).popup({ window: orbWindow });
  });
}

function showMainWindow() {
  if (!mainWindow) {
    createWindow();
    return;
  }

  mainWindow.show();
  mainWindow.focus();
}

const singleInstanceLock = app.requestSingleInstanceLock();

if (!singleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    showMainWindow();
  });
}

app.whenReady().then(async () => {
  // IRA has no use for Electron's default File / Edit / View / Window menu.
  Menu.setApplicationMenu(null);
  setupPermissions();
  ipcMain.handle("ira:show-window", () => {
    showMainWindow();
  });
  ipcMain.handle("ira:native-speech-supported", () => process.platform === "win32");
  globalShortcut.register("CommandOrControl+Shift+Space", () => {
    showMainWindow();
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send("ira:push-to-talk");
  });
  installWindowsStartupShortcut();
  // Login starts IRA only through the Startup-folder IRA.cmd (npm run desktop), which also keeps
  // the backend and the page server running. A second, direct "open at login" entry raced it:
  // this window started alone, the full start then quit as a second instance and took the
  // backend with it. Turning the setting off removes that entry.
  app.setLoginItemSettings({ openAtLogin: false });
  await startBackend();
  createWindow();
  setupOrbEvents();
  createOrbWindow();
  // startNativeSpeech(); // Disabled for single voice engine migration

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    } else {
      showMainWindow();
    }
  });
});

app.on("window-all-closed", () => {
  if (process.platform === "darwin") {
    return;
  }
});

app.on("before-quit", () => {
  app.isQuitting = true;
  globalShortcut.unregisterAll();

  if (backendProcess) {
    backendProcess.kill();
    backendProcess = null;
  }

  if (speechRestartTimer) {
    clearTimeout(speechRestartTimer);
    speechRestartTimer = null;
  }

  if (speechProcess) {
    speechProcess.kill();
    speechProcess = null;
  }
});
