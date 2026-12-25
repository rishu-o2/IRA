const { spawn, spawnSync } = require("child_process");
const http = require("http");
const path = require("path");

const PORT = 5173;
const BACKEND_PORT = 8766;
const HOST = "127.0.0.1";
const DEV_URL = `http://${HOST}:${PORT}`;
const BACKEND_URL = `http://${HOST}:${BACKEND_PORT}/health`;

function checkServer(url) {
  return new Promise((resolve) => {
    http
      .get(url, (response) => {
        response.resume();
        resolve(response.statusCode >= 200 && response.statusCode < 500);
      })
      .on("error", () => resolve(false));
  });
}

function spawnBackend() {
  const nodeCmd = process.execPath;
  const child = spawn(nodeCmd, [path.join("scripts", "backend-keepalive.js")], {
    stdio: "inherit",
    windowsHide: true,
    shell: false,
  });

  child.on("exit", (code) => {
    if (code !== 0 && code !== null) {
      console.error(`IRA backend keeper stopped with code ${code}.`);
    }
  });

  return child;
}

function spawnVite() {
  const viteCmd = process.platform === "win32" ? path.join("node_modules", ".bin", "vite.cmd") : path.join("node_modules", ".bin", "vite");
  const child = spawn(viteCmd, ["--host", "0.0.0.0", "--port", String(PORT)], {
    stdio: "inherit",
    shell: process.platform === "win32",
  });
  child.on("exit", (code) => {
    if (code !== 0) {
      process.exit(code);
    }
  });
  return child;
}

// "Quit IRA" means all of it: without this the backend would keep the microphone on, out of sight.
function stopAll(children) {
  for (const child of children) {
    if (child && child.pid) spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true });
  }
}

function spawnElectron(others) {
  const electronCmd = require("electron");
  const electronArgs = [".", ...process.argv.slice(2).filter((arg) => arg !== "--supervised")];
  // The app writes its own start-at-login file and needs to know which Node.js to put in it. npm sets
  // this; started without npm it was missing, and the file was rewritten to one that needs npm.
  const electronEnv = { npm_node_execpath: process.execPath, ...process.env };

  delete electronEnv.ELECTRON_RUN_AS_NODE;
  delete electronEnv.ELECTRON_NO_ATTACH_CONSOLE;

  const child = spawn(electronCmd, electronArgs, {
    env: electronEnv,
    stdio: "inherit",
    windowsHide: false,
    shell: false,
  });
  child.on("exit", (code) => {
    // After a crash too: the next start then owns its backend, so quitting later really stops it.
    stopAll(others);
    process.exit(code === null ? 1 : code);
  });
  return child;
}

(async () => {
  if (process.platform === "win32" && !process.argv.includes("--supervised")) {
    // Hand over to the keeper, which has no window to close by accident and restarts IRA if it stops.
    spawn(process.execPath, [path.join(__dirname, "keep-running.js"), ...process.argv.slice(2)], {
      cwd: path.resolve(__dirname, ".."),
      detached: true,
      stdio: "ignore",
      windowsHide: true,
    }).unref();
    console.log("IRA is starting. Its log is %APPDATA%\\IRA\\desktop.log");
    return;
  }

  const backendUp = await checkServer(BACKEND_URL);
  let backendProcess = null;

  if (!backendUp) {
    console.log("Starting IRA backend on port 8766...");
    backendProcess = spawnBackend();

    const startTime = Date.now();
    while (Date.now() - startTime < 12000) {
      const ready = await checkServer(BACKEND_URL);
      if (ready) {
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 500));
    }

    if (!(await checkServer(BACKEND_URL))) {
      console.error("IRA backend did not start on port 8766.");
      process.exit(1);
    }
  } else {
    console.log("Reusing existing IRA backend on port 8766.");
  }

  const serverUp = await checkServer(DEV_URL);
  let viteProcess = null;

  if (!serverUp) {
    console.log("Starting Vite dev server on port 5173...");
    viteProcess = spawnVite();

    const startTime = Date.now();
    while (Date.now() - startTime < 20000) {
      const ready = await checkServer(DEV_URL);
      if (ready) {
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 500));
    }

    if (!(await checkServer(DEV_URL))) {
      console.error("Vite dev server did not start on port 5173.");
      process.exit(1);
    }
  } else {
    console.log("Reusing existing Vite server on port 5173.");
  }

  spawnElectron([backendProcess, viteProcess]);

  process.on("SIGINT", () => {
    if (backendProcess) {
      backendProcess.kill("SIGINT");
    }
    if (viteProcess) {
      viteProcess.kill("SIGINT");
    }
    process.exit();
  });
})();
