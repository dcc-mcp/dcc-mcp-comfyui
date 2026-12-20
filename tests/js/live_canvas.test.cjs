const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function extension(nodes = []) {
  const requests = [];
  const events = {};
  let registered;
  const app = {
    graph: { serialize: () => ({ nodes, links: [] }) },
    extensionManager: { toast: { add() {} } },
    registerExtension(value) { registered = value; },
  };
  const source = fs.readFileSync(path.join(__dirname,
    "../../src/dcc_mcp_comfyui/comfyui_custom_nodes/dcc_mcp_sync/web/dcc_mcp_canvas.js"), "utf8");
  vm.runInNewContext(source.replace(/^import .*;$/m, ""), {
    app, document: { visibilityState: "visible" },
    crypto: { randomUUID: () => "publisher" }, AbortSignal,
    window: { setTimeout() {}, clearTimeout() {}, addEventListener(name, callback) { events[name] = callback; } },
    fetch(_url, options) {
      requests.push({ payload: JSON.parse(options.body), keepalive: options.keepalive });
      // Leave the publish unresolved to reproduce teardown during an in-flight request.
      return options.keepalive ? Promise.resolve({ ok: true }) : new Promise(() => {});
    },
  });
  registered.setup();
  return { requests, events, toggle: registered.commands[0].function };
}

test("titles retain complete Unicode code points at the server limit", () => {
  const client = extension([{ id: 1, title: "a".repeat(95) + "😀tail" }]);
  client.toggle();
  assert.equal(client.requests[0].payload.canvas.nodes[0].title, "a".repeat(95) + "😀");
});

test("coordinates are clamped to server bounds", () => {
  const client = extension([{ id: 1, pos: [-2_000_000, 2_000_000], size: [0, 20_000] }]);
  client.toggle();
  const node = client.requests[0].payload.canvas.nodes[0];
  assert.deepEqual(node.position, [-1_000_000, 1_000_000]);
  assert.deepEqual(node.size, [1, 10_000]);
});

test("pagehide sends a keepalive stop before a pending publish finishes", () => {
  const client = extension();
  client.toggle();
  client.events.pagehide();
  assert.equal(client.requests.length, 2);
  assert.deepEqual(client.requests[1], { payload: { publisher: "publisher", stop: true }, keepalive: true });
});
