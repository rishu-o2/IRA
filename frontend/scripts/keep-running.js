// Keeps IRA's laptop app running, out of sight.
//
// IRA used to live in a small minimised console window: closing that window, or one failed start at
// login, left the laptop without IRA and nothing brought it back ("I can't control your laptop").
// This runs without a window, starts the app, and starts it again when it stops by itself.
// "Quit IRA" in the tray menu ends with code 0: that is the owner's choice and is left alone.
const { spawn } = require("child_process");
const fs = require("fs");
const net = require("net");
const os = require("os");
const path = require("path");

const LOCK_PORT = 8767; // only one keeper at a time
const STEADY_MS = 60_000; // ran this long: the next stop is a fresh problem, not the same one again
const LOG_LIMIT = 2_000_000;

// Seconds to wait before start number `failures` + 1 when it keeps failing.
function waitBefore(failures) {
  return Math.min(60, [2, 5, 10, 20, 40][failures] ?? 60);
}

// What to do when the app ends: { stop } or { failures, wait }.
function next({ code, ranMs, failures }) {
  if (code === 0) return { stop: true };
  const count = ranMs >= STEADY_MS ? 0 : failures;
  return { stop: false, failures: count + 1, wait: waitBefore(count) };
}

function openLog() {
  const dir = path.join(process.env.APPDATA || path.join(os.homedir(), "AppData", "Roaming"), "IRA");
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, "desktop.log");
  try {
    if (fs.statSync(file).size > LOG_LIMIT) fs.renameSync(file, `${file}.old`);
  } catch {
    // no log yet
  }
  return fs.openSync(file, "a");
}

function keep(args) {
  const log = openLog();
  const say = (text) => fs.writeSync(log, `${new Date().toISOString()} [keeper] ${text}\n`);
  let failures = 0;
  const start = () => {
    const began = Date.now();
    say("starting IRA");
    const child = spawn(process.execPath, [path.join(__dirname, "desktop-start.js"), "--supervised", ...args], {
      cwd: path.resolve(__dirname, ".."),
      stdio: ["ignore", log, log],
      windowsHide: true,
    });
    let ended = false;
    const onEnd = (code) => {
      if (ended) return;
      ended = true;
      const plan = next({ code, ranMs: Date.now() - began, failures });
      if (plan.stop) {
        say("IRA was quit by the owner");
        process.exit(0);
      }
      failures = plan.failures;
      say(`IRA stopped (code ${code}); starting again in ${plan.wait} s`);
      setTimeout(start, plan.wait * 1000);
    };
    child.on("exit", onEnd);
    child.on("error", (error) => {
      say(`could not start: ${error.message}`);
      onEnd(1);
    });
  };
  start();
}

module.exports = { next, waitBefore };

if (require.main === module) {
  const lock = net.createServer();
  lock.on("error", () => process.exit(0)); // another keeper is already at work
  lock.listen(LOCK_PORT, "127.0.0.1", () => keep(process.argv.slice(2)));
}
