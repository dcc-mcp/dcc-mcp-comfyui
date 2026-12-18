
import { app } from "../../scripts/app.js";

const route = "/dcc-mcp-sync/live-canvas";
const command = "dcc-mcp.live-canvas.toggle";
let publisher;
let timer;

function topology() {
  const workflow = app.canvas?.graph?.serialize() ?? app.graph.serialize();
  const nodes = (workflow.nodes ?? []).slice(0, 400).map((node) => ({
    id: String(node.id),
    title: Array.from(String(node.title || node.type || "Node")).slice(0, 96).join(""),
    position: Array.from(node.pos ?? [0, 0]).slice(0, 2).map((value) => Math.min(1_000_000, Math.max(-1_000_000, value))),
    size: Array.from(node.size ?? [160, 80]).slice(0, 2).map((size) => Math.min(10_000, Math.max(1, size))),
  }));
  const ids = new Set(nodes.map(({ id }) => id));
  const links = Object.values(workflow.links ?? {}).map((link) => ({
    source: String(Array.isArray(link) ? link[1] : link.origin_id),
    target: String(Array.isArray(link) ? link[3] : link.target_id),
  })).filter(({ source, target }) => ids.has(source) && ids.has(target)).slice(0, 800);
  return { nodes, links };
}

function notify(severity, detail) {
  app.extensionManager.toast.add({ severity, summary: "DCC-MCP Live Canvas", detail });
}

function post(payload, keepalive = false) {
  return fetch(route, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload), keepalive, signal: AbortSignal.timeout(2500),
  });
}

async function refresh(id) {
  try {
    if (document.visibilityState === "visible") {
      const response = await post({ publisher: id, canvas: topology() });
      if (!response.ok) throw new Error(await response.text());
    }
  } catch (error) {
    if (publisher === id) {
      publisher = undefined;
      notify("error", String(error?.message ?? error));
    }
    return;
  }
  if (publisher === id) timer = window.setTimeout(() => void refresh(id), 1200);
}

function stop() {
  const active = publisher;
  publisher = undefined;
  window.clearTimeout(timer);
  if (!active) return;
  return post({ publisher: active, stop: true }, true).catch(() => undefined);
}

let stopping;

app.registerExtension({
  name: "dcc-mcp.live-canvas",
  commands: [{
    id: command,
    label: "Toggle DCC-MCP Live Canvas sharing",
    function: () => {
      if (publisher) {
        stopping = stop()?.finally(() => { stopping = undefined; });
        notify("info", "Workflow layout sharing stopped.");
      } else if (!stopping) {
        publisher = crypto.randomUUID();
        void refresh(publisher);
        notify("info", "Sharing node layout and links with DCC-MCP Desktop.");
      }
    },
  }],
  menuCommands: [{ path: ["Extensions", "DCC-MCP"], commands: [command] }],
  setup() { window.addEventListener("pagehide", stop); },
});
