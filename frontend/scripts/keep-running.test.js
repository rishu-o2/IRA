const assert = require("node:assert");
const test = require("node:test");
const { next, waitBefore } = require("./keep-running.js");

test("quitting from the tray is respected", () => {
  assert.deepStrictEqual(next({ code: 0, ranMs: 5000, failures: 3 }), { stop: true });
});

test("a crash or a kill is followed by a new start", () => {
  assert.deepStrictEqual(next({ code: 1, ranMs: 500, failures: 0 }), { stop: false, failures: 1, wait: 2 });
  assert.deepStrictEqual(next({ code: null, ranMs: 500, failures: 1 }), { stop: false, failures: 2, wait: 5 });
});

test("it slows down when it keeps failing, and starts fresh after a steady run", () => {
  assert.deepStrictEqual([0, 1, 2, 3, 4, 5, 50].map(waitBefore), [2, 5, 10, 20, 40, 60, 60]);
  assert.strictEqual(next({ code: 1, ranMs: 90_000, failures: 9 }).wait, 2);
});
